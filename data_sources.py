"""Data source layer — wraps Longbridge CLI (optional), Tencent API, yfinance."""
import calendar
import os
import shutil
import subprocess
import json
import re
import time
from typing import Optional
from datetime import date, datetime, time as clock, timedelta, timezone
from zoneinfo import ZoneInfo

import requests
import yfinance as yf

from market_calendar import CN_HOLIDAYS, HK_HALF_DAYS, HK_HOLIDAYS, US_EARLY_CLOSES, US_HOLIDAYS


# ─── Longbridge CLI ───────────────────────────────────────────────

def _longbridge_available() -> bool:
    """True if the optional Longbridge CLI is installed and not switched off. Never required.

    MCP_DISABLE_LONGBRIDGE=1 turns it off: set it wherever the server answers other people, so one
    person's brokerage login and data entitlement are never used for them.
    """
    if os.getenv("MCP_DISABLE_LONGBRIDGE", "").strip().lower() in ("1", "true", "yes", "on"):
        return False
    return shutil.which("longbridge") is not None


def _longbridge_quote(symbols: list[str]) -> dict:
    """Call `longbridge quote` and parse the table output."""
    try:
        result = subprocess.run(
            ["longbridge", "quote"] + symbols,
            capture_output=True, text=True, timeout=15,
        )
        if result.returncode != 0:
            return {"error": result.stderr.strip() or "longbridge quote failed"}

        lines = result.stdout.strip().split("\n")
        # Parse ONLY the first markdown table (main session) —
        # the CLI appends Extended Hours tables + release notes below
        rows = []
        headers = []
        table_done = False
        for line in lines:
            if not line.startswith("|"):
                if headers and rows:
                    table_done = True  # first table ended
                continue
            if table_done:
                break
            cells = [c.strip() for c in line.split("|")[1:-1]]
            if not headers:
                headers = cells
            elif not all(re.fullmatch(r"-+", c) for c in cells):
                rows.append(dict(zip(headers, cells)))

        return {"source": "longbridge", "data": rows}
    except subprocess.TimeoutExpired:
        return {"error": "longbridge timeout"}
    except Exception as e:
        return {"error": str(e)}


def _longbridge_kline(symbol: str, period: str = "3mo") -> dict:
    """Call `longbridge kline` for OHLCV data."""
    try:
        result = subprocess.run(
            ["longbridge", "kline", symbol, "--period", period],
            capture_output=True, text=True, timeout=15,
        )
        if result.returncode != 0:
            return {"error": result.stderr.strip() or "longbridge kline failed"}
        return {"source": "longbridge", "raw": result.stdout.strip()}
    except Exception as e:
        return {"error": str(e)}


def _longbridge_market_status() -> dict:
    """Get market open/close status."""
    try:
        result = subprocess.run(
            ["longbridge", "market-status"],
            capture_output=True, text=True, timeout=10,
        )
        if result.returncode != 0:
            return {"error": result.stderr.strip()}
        return {"source": "longbridge", "data": result.stdout.strip()}
    except Exception as e:
        return {"error": str(e)}


# ─── Symbol helpers (pure, unit-testable) ────────────────────────

_TENCENT_CODE_MAP = {
    "SH": lambda c: f"sh{c}",   # Shanghai → sh600519
    "SZ": lambda c: f"sz{c}",   # Shenzhen → sz000001
    "HK": lambda c: f"hk{c}",   # Hong Kong → hk00700
}


def _parse_symbol(symbol: str) -> Optional[tuple[str, str]]:
    """Parse CODE.MARKET format. Returns (code, market) or None if invalid.

    Valid markets: SH, SZ, HK, US.
    """
    if not symbol or not isinstance(symbol, str):
        return None
    parts = symbol.split(".")
    if len(parts) != 2:
        return None
    code, market = parts
    if not code or market not in ("SH", "SZ", "HK", "US"):
        return None
    return code, market


def _tencent_symbol(symbol: str) -> Optional[str]:
    """Map CODE.MARKET to Tencent's internal code (e.g. 0700.HK → hk00700).

    HK codes are zero-padded to 5 digits. Returns None for unsupported markets.
    """
    parsed = _parse_symbol(symbol)
    if parsed is None:
        return None
    code, market = parsed
    mapper = _TENCENT_CODE_MAP.get(market)
    if mapper is None:
        return None
    if market == "HK" and len(code) < 5:
        code = code.zfill(5)
    return mapper(code)


def _tencent_quote(symbol: str) -> dict:
    """Fetch the latest available quote from the Tencent public quote feed (unofficial, may be delayed)."""
    parsed = _parse_symbol(symbol)
    if parsed is None:
        return {"error": f"Invalid symbol format: {symbol}. Use CODE.MARKET (e.g. 600519.SH)"}
    code, market = parsed
    if market not in _TENCENT_CODE_MAP:
        return {"error": f"Unsupported market: {market}. Use SH, SZ, or HK."}

    tc_code = _tencent_symbol(symbol)
    url = f"https://qt.gtimg.cn/q={tc_code}"

    try:
        resp = requests.get(url, timeout=10,
                           headers={"User-Agent": "Mozilla/5.0"})
        if resp.status_code != 200:
            return {"error": f"Tencent API returned {resp.status_code}"}

        # Parse Tencent response: v_sh600519="1~贵州茅台~600519~1800.00~..."
        text = resp.text.strip()
        match = re.search(r'"(.+)"', text)
        if not match:
            return {"error": "Empty response from Tencent"}

        fields = match.group(1).split("~")
        if len(fields) < 10:
            return {"error": f"Unexpected field count: {len(fields)}"}

        # HK and A-share have different field layouts
        if market == "HK":
            return {
                "source": "tencent",
                "symbol": symbol,
                "name": fields[1],
                "code": fields[2],
                "last_price": float(fields[3]) if fields[3] else 0,
                "prev_close": float(fields[4]) if fields[4] else 0,
                "open": float(fields[5]) if fields[5] else 0,
                "volume": int(float(fields[6])) if fields[6] else 0,
                "high": float(fields[33]) if len(fields) > 33 and fields[33] else 0,
                "low": float(fields[34]) if len(fields) > 34 and fields[34] else 0,
                "turnover": float(fields[37]) if len(fields) > 37 and fields[37] else 0,
                "change": float(fields[31]) if len(fields) > 31 and fields[31] else 0,
                "change_pct": float(fields[32]) if len(fields) > 32 and fields[32] else 0,
                "timestamp": fields[30] if len(fields) > 30 else "",
            }
        else:
            # A-share layout
            return {
                "source": "tencent",
                "symbol": symbol,
                "name": fields[1],
                "code": fields[2],
                "last_price": float(fields[3]) if fields[3] else 0,
                "prev_close": float(fields[4]) if fields[4] else 0,
                "open": float(fields[5]) if fields[5] else 0,
                "volume": int(fields[6]) if fields[6] else 0,
                "buy_volume": int(fields[7]) if fields[7] else 0,
                "sell_volume": int(fields[8]) if fields[8] else 0,
                "bid1": float(fields[9]) if fields[9] else 0,
                "ask1": float(fields[19]) if fields[19] else 0,
                "high": float(fields[33]) if fields[33] else 0,
                "low": float(fields[34]) if fields[34] else 0,
                "turnover": float(fields[37]) if fields[37] else 0,  # in 10k CNY
                "change": float(fields[31]) if fields[31] else 0,
                "change_pct": float(fields[32]) if fields[32] else 0,
                "market_cap": float(fields[45]) if len(fields) > 45 and fields[45] else 0,  # in 100M CNY
                "timestamp": fields[30] if len(fields) > 30 else "",
            }
    except Exception as e:
        return {"error": str(e)}


# kline periods, in calendar months back from today
_PERIOD_MONTHS = {"1mo": 1, "3mo": 3, "6mo": 6, "1y": 12}
_CHINA_TZ = timezone(timedelta(hours=8))   # Shanghai, Shenzhen and Hong Kong: no daylight saving


def _months_before(day: date, months: int) -> date:
    """The same day of the month `months` earlier, or that month's last day if it is shorter."""
    y, m = divmod(day.year * 12 + day.month - 1 - months, 12)
    return date(y, m + 1, min(day.day, calendar.monthrange(y, m + 1)[1]))


def _tencent_kline(symbol: str, period: str = "3mo", today: Optional[date] = None) -> dict:
    """Fetch daily K-line data from the Tencent public feed for the requested period.

    Args:
        today: end date in China/Hong Kong time (defaults to the current one). Injectable for testing.
    """
    tc_code = _tencent_symbol(symbol)
    if tc_code is None:
        return {"error": f"Invalid symbol: {symbol}"}
    if period not in _PERIOD_MONTHS:
        return {"error": f"Unsupported period: {period}. Use one of {', '.join(_PERIOD_MONTHS)}."}
    end = today or datetime.now(_CHINA_TZ).date()
    start = _months_before(end, _PERIOD_MONTHS[period])
    limit = (end - start).days + 1      # a ceiling on bars: there is at most one per calendar day

    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={tc_code},day,{start},{end},{limit},qfq"

    try:
        resp = requests.get(url, timeout=10,
                           headers={"User-Agent": "Mozilla/5.0"})
        if resp.status_code != 200:
            return {"error": f"Tencent kline API returned {resp.status_code}"}

        data = resp.json()
        node = data.get("data", {}).get(tc_code, {})
        if "qfqday" in node:
            key = "qfqday"
        elif f"qfq{tc_code}" in node:
            key = f"qfq{tc_code}"
        else:
            key = "day"
        klines = [k for k in node.get(key, []) if start.isoformat() <= k[0] <= end.isoformat()]

        return {
            "source": "tencent",
            "symbol": symbol,
            "period": period,
            "count": len(klines),
            "klines": [
                {
                    "date": k[0],
                    "open": float(k[1]),
                    "close": float(k[2]),
                    "high": float(k[3]),
                    "low": float(k[4]),
                    "volume": float(k[5]) if len(k) > 5 else 0,
                }
                for k in klines
            ],
        }
    except Exception as e:
        return {"error": str(e)}


# ─── yfinance fallback ────────────────────────────────────────────

def _yfinance_symbol(symbol: str) -> str:
    """Yahoo's spelling of a CODE.MARKET symbol: .SH is .SS, US tickers carry no suffix, .SZ and .HK are unchanged."""
    if symbol.endswith(".US"):
        return symbol[:-3]
    return symbol.replace(".SH", ".SS")


def _yfinance_quote(symbol: str) -> dict:
    """Fetch quote via yfinance (slowest, but most universal)."""
    yf_symbol = _yfinance_symbol(symbol)
    try:
        ticker = yf.Ticker(yf_symbol)
        info = ticker.fast_info
        return {
            "source": "yfinance",
            "symbol": symbol,
            "last_price": float(info.get("lastPrice", 0)) if hasattr(info, "get") else 0,
            "prev_close": float(info.get("previousClose", 0)) if hasattr(info, "get") else 0,
            "market_cap": float(info.get("marketCap", 0)) if hasattr(info, "get") else 0,
        }
    except Exception as e:
        return {"error": str(e)}


# ─── Unified API ──────────────────────────────────────────────────

def get_quote(symbol: str) -> dict:
    """Get the latest available quote (may be delayed) with automatic source selection.

    Free tier (works for anyone): Tencent (SH/SZ/HK) → yfinance (fallback).
    Optional enhancement: Longbridge CLI (US priority, HK secondary) is used
    automatically when the binary is installed; never required.
    """
    parsed = _parse_symbol(symbol)
    if parsed is None:
        return {"error": f"Invalid symbol: {symbol}. Use CODE.MARKET"}

    market = parsed[1]
    has_longbridge = _longbridge_available()

    # Route to best source by market
    if market in ("SH", "SZ"):
        # A-share: Tencent (fast, free) → yfinance (fallback)
        result = _tencent_quote(symbol)
        if "error" not in result:
            return result
        return _yfinance_quote(symbol)

    elif market == "HK":
        # HK: Tencent (fast) → Longbridge (optional) → yfinance
        result = _tencent_quote(symbol)
        if "error" not in result:
            return result
        if has_longbridge:
            result = _longbridge_quote([symbol])
            if "error" not in result and result.get("data"):
                return result
        return _yfinance_quote(symbol)

    elif market == "US":
        # US: Longbridge (optional) → yfinance (always available)
        if has_longbridge:
            result = _longbridge_quote([symbol])
            if "error" not in result and result.get("data"):
                return result
        return _yfinance_quote(symbol)

    else:
        return {"error": f"Unsupported market: {market}"}


def get_kline(symbol: str, period: str = "3mo") -> dict:
    """Get K-line/candlestick data."""
    parsed = _parse_symbol(symbol)
    if parsed is None:
        return {"error": f"Invalid symbol: {symbol}"}

    market = parsed[1]

    if market in ("SH", "SZ", "HK"):
        return _tencent_kline(symbol, period)
    else:
        # For US stocks, use yfinance
        yf_symbol = _yfinance_symbol(symbol)
        try:
            ticker = yf.Ticker(yf_symbol)
            df = ticker.history(period=period)
            klines = []
            for date, row in df.iterrows():
                klines.append({
                    "date": date.strftime("%Y-%m-%d"),
                    "open": round(float(row["Open"]), 4),
                    "close": round(float(row["Close"]), 4),
                    "high": round(float(row["High"]), 4),
                    "low": round(float(row["Low"]), 4),
                    "volume": int(row["Volume"]),
                })
            return {"source": "yfinance", "symbol": symbol, "count": len(klines), "klines": klines}
        except Exception as e:
            return {"error": str(e)}


def _cash_session(local: datetime, closes: clock, holidays: dict, half_days: dict, market: str) -> tuple[str, Optional[str], Optional[str]]:
    """(status, holiday name, warning) for a China/Hong Kong cash market at the local time `local`."""
    if local.weekday() >= 5:
        return "closed", None, None
    year, day = local.year, local.strftime("%m-%d")
    warning = None if year in holidays else f"No {market} holiday calendar for {year}: a weekday holiday would show as open."
    name = holidays.get(year, {}).get(day)
    if name:
        return "closed", name, warning
    if day in half_days.get(year, ()):
        closes = clock(12, 0)
    return ("open" if clock(9, 30) <= local.time() < closes else "closed"), None, warning


def _us_session(local: datetime) -> tuple[str, Optional[str], Optional[str]]:
    """(status, holiday name, warning) for the NYSE/NASDAQ cash market at the New York time `local`."""
    if local.weekday() >= 5:
        return "closed", None, None
    year, day = local.year, local.strftime("%m-%d")
    warning = None if year in US_HOLIDAYS else f"No US holiday calendar for {year}: a weekday holiday would show as open."
    name = US_HOLIDAYS.get(year, {}).get(day)
    if name:
        return "closed", name, warning
    early = day in US_EARLY_CLOSES.get(year, ())
    closes, late_ends = (clock(13, 0), clock(17, 0)) if early else (clock(16, 0), clock(20, 0))
    now = local.time()
    for status, start, end in (("pre_market", clock(4, 0), clock(9, 30)), ("open", clock(9, 30), closes), ("after_hours", closes, late_ends)):
        if start <= now < end:
            return status, None, warning
    return "closed", None, warning


def get_market_status(at: Optional[datetime] = None) -> dict:
    """Get global market open/close status from an unofficial built-in schedule.

    US: 09:30 to 16:00 New York time (daylight saving included), pre-market from 04:00 and after-hours to 20:00.
    HK and CN: 09:30 to 16:00 / 15:00 local time (01:30 to 08:00 / 07:00 UTC). All three are closed on the
    exchange holidays listed in market_calendar.py; US early closes end at 13:00 and HK half days at 12:00.
    Lunch breaks and unscheduled closures (such as severe weather) are not modelled.

    Args:
        at: Optional datetime to evaluate (naive values are UTC; defaults to now). Injectable
            for deterministic testing.
    """
    now = at or datetime.now(timezone.utc)
    # naive values are UTC
    if now.tzinfo is not None:
        now = now.astimezone(timezone.utc).replace(tzinfo=None)
    utc = now.replace(tzinfo=timezone.utc)
    status, holidays, warnings = {}, {}, []

    status["US"], name, warning = _us_session(utc.astimezone(ZoneInfo("America/New_York")))
    if name:
        holidays["US"] = name
    if warning:
        warnings.append(warning)

    local = utc.astimezone(_CHINA_TZ)
    for market, closes, closed_days, half_days in (("HK", clock(16, 0), HK_HOLIDAYS, HK_HALF_DAYS), ("CN", clock(15, 0), CN_HOLIDAYS, {})):
        status[market], name, warning = _cash_session(local, closes, closed_days, half_days, market)
        if name:
            holidays[market] = name
        if warning:
            warnings.append(warning)

    result = {
        "source": "calculated",
        "markets": status,
        "utc_now": now.isoformat(),
        "note": "Unofficial schedule, for information only. Lunch breaks and unscheduled closures (such as severe weather) are not modelled.",
    }
    if holidays:
        result["holidays"] = holidays
    if warnings:
        result["warnings"] = warnings
    return result


def get_market_summary() -> dict:
    """Get a summary of major indices across all markets."""
    symbols = {
        "S&P 500": "^GSPC",
        "NASDAQ": "^IXIC",
        "Dow Jones": "^DJI",
        "Hang Seng": "^HSI",
        "SSE Composite": "000001.SH",
        "CSI 300": "000300.SH",
    }

    results = {}
    for name, sym in symbols.items():
        try:
            yf_sym = sym.replace(".SH", ".SS")
            ticker = yf.Ticker(yf_sym)
            info = ticker.fast_info
            price = float(info.get("lastPrice", 0)) if hasattr(info, "get") else 0
            prev = float(info.get("previousClose", 0)) if hasattr(info, "get") else 0
            change_pct = ((price - prev) / prev * 100) if prev else 0
            results[name] = {
                "symbol": sym,
                "price": round(price, 2),
                "change_pct": round(change_pct, 2),
            }
        except Exception as e:
            results[name] = {"symbol": sym, "error": str(e)}

    return {"source": "yfinance", "indices": results}
