"""Offline unit tests — no network, no Longbridge binary required.

These are the tests CI runs. Live-endpoint checks live in test_matrix.py
(run manually against a real server).
"""
import pytest

from data_sources import _parse_symbol, get_market_status  # noqa: F401


# ─── symbol parsing ───────────────────────────────────────────────

@pytest.mark.parametrize("symbol,code,market", [
    ("600519.SH", "600519", "SH"),
    ("000001.SZ", "000001", "SZ"),
    ("0700.HK", "0700", "HK"),
    ("00700.HK", "00700", "HK"),
    ("NVDA.US", "NVDA", "US"),
])
def test_parse_symbol_valid(symbol, code, market):
    assert _parse_symbol(symbol) == (code, market)


@pytest.mark.parametrize("bad", ["600519", "600519.SH.SS", "", ".SH", "SH"])
def test_parse_symbol_invalid(bad):
    assert _parse_symbol(bad) is None


# ─── HK code padding rule ─────────────────────────────────────────

def test_hk_padding():
    from data_sources import _tencent_symbol
    assert _tencent_symbol("0700.HK") == "hk00700"
    assert _tencent_symbol("00700.HK") == "hk00700"
    assert _tencent_symbol("600519.SH") == "sh600519"
    assert _tencent_symbol("000001.SZ") == "sz000001"


# ─── market status calculation (pure, deterministic) ──────────────

def test_market_status_structure():
    result = get_market_status()
    assert result["source"] == "calculated"
    assert set(result["markets"].keys()) == {"US", "HK", "CN"}
    for state in result["markets"].values():
        assert state in ("open", "pre_market", "after_hours", "closed")
    assert "utc_now" in result


def test_market_status_weekend_closed():
    from datetime import datetime, timezone
    # Find next Saturday 12:00 UTC
    from datetime import timedelta
    now = datetime.now(timezone.utc)
    days_ahead = (5 - now.weekday()) % 7 or 7
    sat = now + timedelta(days=days_ahead)
    weekend = sat.replace(hour=12, minute=0, second=0, microsecond=0)
    result = get_market_status(at=weekend)
    assert result["markets"] == {"US": "closed", "HK": "closed", "CN": "closed"}


def test_market_status_us_open_hours():
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    days_ahead = (0 - now.weekday()) % 7 or 7  # next Monday
    monday = (now + timedelta(days=days_ahead)).replace(hour=15, minute=0, second=0, microsecond=0)
    result = get_market_status(at=monday)
    assert result["markets"]["US"] == "open"


# ─── kline period (A-share / HK), network mocked ──────────────────

def _fake_feed(monkeypatch, node_key, tc_code, dates):
    """Stand in for the Tencent kline endpoint; returns the list of requested URLs."""
    import data_sources

    urls = []

    class Response:
        status_code = 200

        def json(self):
            bars = [[day, "1", "2", "3", "0.5", "100"] for day in dates]
            return {"data": {tc_code: {node_key: bars}}}

    def get(url, **kwargs):
        urls.append(url)
        return Response()

    monkeypatch.setattr(data_sources.requests, "get", get)
    return urls


@pytest.mark.parametrize("symbol,tc_code,node_key", [
    ("600519.SH", "sh600519", "qfqday"),
    ("000001.SZ", "sz000001", "qfqday"),
    ("0700.HK", "hk00700", "day"),
])
@pytest.mark.parametrize("period,start,limit", [
    ("1mo", "2026-10-27", 32),
    ("3mo", "2026-08-27", 93),
    ("6mo", "2026-05-27", 185),
    ("1y", "2025-11-27", 366),
])
def test_kline_period_sets_window(monkeypatch, symbol, tc_code, node_key, period, start, limit):
    from datetime import date, timedelta
    from data_sources import _tencent_kline

    day_before = (date.fromisoformat(start) - timedelta(days=1)).isoformat()
    urls = _fake_feed(monkeypatch, node_key, tc_code, [day_before, start, "2026-11-27"])
    result = _tencent_kline(symbol, period, today=date(2026, 11, 27))
    assert urls == [f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={tc_code},day,{start},2026-11-27,{limit},qfq"]
    assert result["period"] == period
    assert [bar["date"] for bar in result["klines"]] == [start, "2026-11-27"]   # nothing older than the window
    assert result["count"] == 2
    assert result["klines"][0] == {"date": start, "open": 1.0, "close": 2.0, "high": 3.0, "low": 0.5, "volume": 100.0}


@pytest.mark.parametrize("symbol", ["600519.SH", "000001.SZ", "0700.HK"])
def test_get_kline_passes_period_through(monkeypatch, symbol):
    import data_sources

    seen = []
    monkeypatch.setattr(data_sources, "_tencent_kline", lambda s, p: seen.append((s, p)) or {})
    for period in ("1mo", "3mo", "6mo", "1y"):
        data_sources.get_kline(symbol, period)
    data_sources.get_kline(symbol)
    assert seen == [(symbol, p) for p in ("1mo", "3mo", "6mo", "1y", "3mo")]


@pytest.mark.parametrize("period", ["5y", "1d", "", "3MO"])
def test_kline_unsupported_period_is_an_error(monkeypatch, period):
    from data_sources import get_kline

    urls = _fake_feed(monkeypatch, "day", "hk00700", [])
    result = get_kline("0700.HK", period)
    assert result == {"error": f"Unsupported period: {period}. Use one of 1mo, 3mo, 6mo, 1y."}
    assert urls == []


@pytest.mark.parametrize("today,months,expected", [
    ((2026, 3, 31), 1, (2026, 2, 28)),
    ((2028, 3, 31), 1, (2028, 2, 29)),
    ((2026, 1, 15), 1, (2025, 12, 15)),
    ((2028, 2, 29), 12, (2027, 2, 28)),
])
def test_months_before(today, months, expected):
    from datetime import date
    from data_sources import _months_before

    assert _months_before(date(*today), months) == date(*expected)


# ─── HK / CN sessions and holidays (fixed UTC instants) ───────────

def _status(*utc):
    from datetime import datetime, timezone
    return get_market_status(at=datetime(*utc, tzinfo=timezone.utc))


@pytest.mark.parametrize("hh,mm,hk,cn", [
    (1, 0, "closed", "closed"),    # 09:00 local: the old code said open
    (1, 29, "closed", "closed"),
    (1, 30, "open", "open"),       # 09:30 local
    (6, 59, "open", "open"),
    (7, 0, "open", "closed"),      # CN closes 15:00
    (7, 59, "open", "closed"),
    (8, 0, "closed", "closed"),    # HK closes 16:00
])
def test_hk_cn_session_edges(hh, mm, hk, cn):
    markets = _status(2026, 11, 27, hh, mm)["markets"]
    assert (markets["HK"], markets["CN"]) == (hk, cn)


def test_naive_input_is_utc_and_zones_are_converted():
    from datetime import datetime, timedelta, timezone
    hkt = timezone(timedelta(hours=8))
    assert get_market_status(at=datetime(2026, 11, 27, 1, 30))["markets"]["HK"] == "open"
    assert get_market_status(at=datetime(2026, 11, 27, 9, 30, tzinfo=hkt))["markets"]["HK"] == "open"


@pytest.mark.parametrize("day,hk,cn,holidays", [
    ((2026, 7, 1), "closed", "open", {"HK"}),
    ((2026, 2, 20), "open", "closed", {"CN"}),
    ((2026, 10, 1), "closed", "closed", {"HK", "CN"}),
    ((2027, 3, 26), "closed", "open", {"HK"}),
])
def test_exchange_holidays(day, hk, cn, holidays):
    result = _status(*day, 2, 0)
    assert (result["markets"]["HK"], result["markets"]["CN"]) == (hk, cn)
    assert set(result["holidays"]) == holidays


@pytest.mark.parametrize("day", [(2026, 2, 16), (2026, 12, 24), (2026, 12, 31), (2027, 2, 5)])
def test_hk_half_day_ends_at_noon(day):
    assert _status(*day, 3, 59)["markets"]["HK"] == "open"
    assert _status(*day, 4, 0)["markets"]["HK"] == "closed"
    assert _status(*day, 5, 30)["markets"]["HK"] == "closed"      # no afternoon session


def test_uncovered_year_warns_instead_of_guessing():
    cn_only = _status(2027, 6, 15, 2, 0)                    # 22:00 on 14 June in New York
    assert cn_only["markets"] == {"US": "closed", "HK": "open", "CN": "open"}
    assert cn_only["warnings"] == ["No CN holiday calendar for 2027: a weekday holiday would show as open."]
    assert len(_status(2028, 6, 15, 14, 0)["warnings"]) == 3
    assert "warnings" not in _status(2026, 11, 27, 2, 0)
    assert "Unofficial" in cn_only["note"]


def test_calendar_entries_are_weekdays():
    from datetime import date
    from market_calendar import CN_HOLIDAYS, HK_HALF_DAYS, HK_HOLIDAYS, US_EARLY_CLOSES, US_HOLIDAYS

    for calendar_by_year in (HK_HOLIDAYS, CN_HOLIDAYS, HK_HALF_DAYS, US_HOLIDAYS, US_EARLY_CLOSES):
        for year, days in calendar_by_year.items():
            for day in days:
                assert date.fromisoformat(f"{year}-{day}").weekday() < 5, (year, day)
    for half, full in ((HK_HALF_DAYS, HK_HOLIDAYS), (US_EARLY_CLOSES, US_HOLIDAYS)):
        for year, days in half.items():
            assert not days & set(full[year])


# ─── what MCP clients see ─────────────────────────────────────────

def test_server_info_annotations_and_wording(monkeypatch, tmp_path):
    import asyncio
    import importlib
    import json
    from pathlib import Path

    monkeypatch.setenv("HOME", str(tmp_path))          # server.py creates its log folder under HOME on import
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    server = importlib.import_module("server")
    from fastmcp import Client
    from config import SERVER_VERSION

    async def fetch():
        async with Client(server.mcp) as client:
            tools = await client.list_tools()
            # FastMCP 3 fills initialize_result; FastMCP 4's newer handshake leaves it empty
            init = client.initialize_result
            info = (init.serverInfo.version, init.instructions) if init else (client.server_info.version, client.instructions)
            return info, [tool.model_dump(by_alias=True, exclude_none=True) for tool in tools]

    (version, instructions), tools = asyncio.run(fetch())
    phrase = "unofficial, may be delayed, for information only — not financial advice"
    assert version == SERVER_VERSION
    assert phrase in instructions
    assert sorted(t["name"] for t in tools) == ["kline", "market_status", "market_summary", "stock_quote", "stock_quote_batch"]
    for tool in tools:
        assert tool["annotations"] == {"readOnlyHint": True, "openWorldHint": True, "idempotentHint": True}, tool["name"]

    root = Path(__file__).resolve().parents[1]
    for name in ("README.md", "glama.json", "pyproject.toml", "server.json"):
        assert phrase in (root / name).read_text(encoding="utf-8").lower(), name
    manifest = json.loads((root / "server.json").read_text(encoding="utf-8"))
    assert manifest["version"] == SERVER_VERSION and len(manifest["description"]) <= 100
    assert f'version = "{SERVER_VERSION}"' in (root / "pyproject.toml").read_text(encoding="utf-8")


# ─── US session: New York time, holidays, early closes ────────────

@pytest.mark.parametrize("utc,state", [
    # summer (EDT, UTC-4): 15 July 2026
    ((2026, 7, 15, 7, 59), "closed"), ((2026, 7, 15, 8, 0), "pre_market"), ((2026, 7, 15, 13, 29), "pre_market"),
    ((2026, 7, 15, 13, 30), "open"), ((2026, 7, 15, 19, 59), "open"), ((2026, 7, 15, 20, 0), "after_hours"),
    ((2026, 7, 15, 23, 59), "after_hours"), ((2026, 7, 16, 0, 0), "closed"),
    # winter (EST, UTC-5): 15 January 2027; after-hours runs into the next UTC day
    ((2027, 1, 15, 8, 59), "closed"), ((2027, 1, 15, 9, 0), "pre_market"), ((2027, 1, 15, 14, 29), "pre_market"),
    ((2027, 1, 15, 14, 30), "open"), ((2027, 1, 15, 20, 59), "open"), ((2027, 1, 15, 21, 0), "after_hours"),
    ((2027, 1, 16, 0, 59), "after_hours"), ((2027, 1, 16, 1, 0), "closed"),
    # the weeks the clocks change
    ((2026, 3, 6, 13, 45), "pre_market"), ((2026, 3, 9, 13, 45), "open"),
    ((2026, 10, 30, 13, 45), "open"), ((2026, 11, 2, 13, 45), "pre_market"),
])
def test_us_session_follows_new_york_time(utc, state):
    assert _status(*utc)["markets"]["US"] == state


@pytest.mark.parametrize("day,name", [
    ((2026, 11, 26), "Thanksgiving Day"), ((2026, 7, 3), "Independence Day (observed)"), ((2027, 3, 26), "Good Friday"),
])
def test_us_holiday_is_closed(day, name):
    for hour in (10, 15, 21):
        result = _status(*day, hour, 0)
        assert result["markets"]["US"] == "closed"
        assert result["holidays"]["US"] == name


@pytest.mark.parametrize("utc,state", [
    ((2026, 11, 27, 17, 59), "open"), ((2026, 11, 27, 18, 0), "after_hours"),   # 13:00 EST
    ((2026, 11, 27, 22, 0), "closed"),                                          # 17:00 EST
])
def test_us_early_close(utc, state):
    assert _status(*utc)["markets"]["US"] == state


def test_us_uncovered_year_warns():
    assert "No US holiday calendar for 2028: a weekday holiday would show as open." in _status(2028, 6, 15, 14, 0)["warnings"]


# ─── US symbols on the free path, and the Longbridge switch ───────

class _FakeTicker:
    asked: list = []

    def __init__(self, symbol):
        type(self).asked.append(symbol)
        self.fast_info = {"lastPrice": 10.0, "previousClose": 9.0, "marketCap": 100.0}

    def history(self, period):
        import pandas as pd
        return pd.DataFrame([{"Open": 1, "High": 3, "Low": 0.5, "Close": 2, "Volume": 100}], index=pd.to_datetime(["2026-11-25"]))


@pytest.fixture
def free_sources(monkeypatch):
    """Longbridge installed but switched off; yfinance faked; any Longbridge process call fails the test."""
    import data_sources

    _FakeTicker.asked = []
    monkeypatch.setenv("MCP_DISABLE_LONGBRIDGE", "1")
    monkeypatch.setattr(data_sources.shutil, "which", lambda name: "/usr/local/bin/" + name)
    monkeypatch.setattr(data_sources.subprocess, "run", lambda *a, **k: pytest.fail(f"external command called: {a}"))
    monkeypatch.setattr(data_sources.yf, "Ticker", _FakeTicker)
    return data_sources


@pytest.mark.parametrize("symbol,yahoo", [
    ("NVDA.US", "NVDA"), ("BRK-B.US", "BRK-B"), ("600519.SH", "600519.SS"), ("000001.SZ", "000001.SZ"), ("0700.HK", "0700.HK"),
])
def test_yfinance_symbol(symbol, yahoo):
    from data_sources import _yfinance_symbol
    assert _yfinance_symbol(symbol) == yahoo


@pytest.mark.parametrize("period", ["1mo", "3mo", "6mo", "1y"])
def test_us_kline_asks_yahoo_for_the_bare_ticker(free_sources, period):
    result = free_sources.get_kline("NVDA.US", period)
    assert _FakeTicker.asked == ["NVDA"]
    assert (result["source"], result["symbol"], result["count"]) == ("yfinance", "NVDA.US", 1)


def test_us_quote_asks_yahoo_for_the_bare_ticker(free_sources):
    result = free_sources.get_quote("NVDA.US")
    assert _FakeTicker.asked == ["NVDA"]
    assert (result["source"], result["symbol"], result["last_price"]) == ("yfinance", "NVDA.US", 10.0)


def test_disabled_longbridge_is_never_the_hk_fallback(free_sources, monkeypatch):
    monkeypatch.setattr(free_sources, "_tencent_quote", lambda s: {"error": "down"})
    assert free_sources.get_quote("0700.HK")["source"] == "yfinance"


@pytest.mark.parametrize("value,available", [
    (None, True), ("", True), ("0", True), ("1", False), ("true", False), (" YES ", False), ("on", False),
])
def test_longbridge_switch(monkeypatch, value, available):
    import data_sources

    monkeypatch.setattr(data_sources.shutil, "which", lambda name: "/usr/local/bin/longbridge")
    if value is None:
        monkeypatch.delenv("MCP_DISABLE_LONGBRIDGE", raising=False)
    else:
        monkeypatch.setenv("MCP_DISABLE_LONGBRIDGE", value)
    assert data_sources._longbridge_available() is available
