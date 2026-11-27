"""Asia Market Data MCP Server — Phase 1 (validation, no payment gate).
Uses FastMCP for reliable MCP protocol handling."""
import json
import os
import time
from datetime import datetime, timezone
from functools import wraps
from fastmcp import FastMCP
from data_sources import get_quote, get_kline, get_market_status, get_market_summary
from config import SERVER_VERSION

# ─── Usage Logging ────────────────────────────────────────────────
LOG_DIR = os.path.expanduser("~/mcp-finance/logs")
os.makedirs(LOG_DIR, exist_ok=True)

def log_tool_call(tool_name: str, args: dict, result: dict):
    """Append a JSONL log entry for each tool call."""
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "tool": tool_name,
        "args": args,
        "ok": "error" not in result,
        "source_size": len(json.dumps(result)),
    }
    log_file = os.path.join(LOG_DIR, f"{datetime.now(timezone.utc).strftime('%Y-%m-%d')}.jsonl")
    with open(log_file, "a") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")

# ─── FastMCP Server ───────────────────────────────────────────────
mcp = FastMCP(
    name="asia-market-data",
    version=SERVER_VERSION,
    instructions=(
        "Financial market data for A-share (China), Hong Kong, and US markets. "
        "Provides latest available quotes, K-line/candlestick data, market status, "
        "and global market summaries. "
        "All data and schedules are unofficial, may be delayed, for information only — not financial advice. "
        "Symbol format: CODE.MARKET (e.g. 600519.SH, 0700.HK, NVDA.US). "
        "Supported markets: SH (Shanghai), SZ (Shenzhen), HK (Hong Kong), US (United States)."
    ),
)


READ_ONLY = {"readOnlyHint": True, "openWorldHint": True}   # MCP tool annotation names are camelCase

@mcp.tool(annotations={**READ_ONLY, "idempotentHint": True})
def stock_quote(symbol: str) -> str:
    """Get the latest available quote (price, change, day range, volume) for one stock in a single market.

    Reads from free public feeds (Tencent for A-share/HK, yfinance for US);
    no API keys involved. Data is unofficial and may be delayed; where the
    response has a "timestamp" field it shows when the quote is from. Invalid
    or unknown symbols return an {"error": ...} object instead of raising.

    Use this for ONE symbol. Use stock_quote_batch when the request names
    multiple symbols — it returns one call's worth of data for up to 20 at
    once. Use kline instead for historical bars, market_summary for index
    snapshots. This tool is read-only and safe to call repeatedly.
    Requires no authentication.

    Args:
        symbol: Stock symbol in CODE.MARKET format — market is one of
            SH (Shanghai), SZ (Shenzhen), HK (Hong Kong), US (US listings).
            Examples: "600519.SH", "0700.HK", "NVDA.US". HK codes may omit
            leading zeros ("0700.HK" == "00700.HK").
    """
    result = get_quote(symbol)
    log_tool_call("stock_quote", {"symbol": symbol}, result)
    return json.dumps(result, ensure_ascii=False, indent=2)


@mcp.tool(annotations={**READ_ONLY, "idempotentHint": True})
def stock_quote_batch(symbols: str) -> str:
    """Get latest available quotes for up to 20 stocks in one call, in symbol order.

    Same data and sources as stock_quote, just batched: each list element is
    one quote object (or an {"error": ...} object for that symbol — one bad
    symbol never fails the batch). No API keys involved; data is unofficial
    and may be delayed.

    Use this when a request mentions MORE THAN ONE stock, and stock_quote
    when it names exactly one — results are identical per symbol, so the
    batch simply saves round-trips. Requests naming more than 20 symbols
    are truncated at 20 and the response includes a "note" saying how many
    were skipped. Read-only and safe to call repeatedly.

    Args:
        symbols: Comma-separated CODE.MARKET symbols, e.g.
            "600519.SH,0700.HK,AAPL.US". Whitespace around commas is fine.
    """
    symbol_list = [s.strip() for s in symbols.split(",") if s.strip()]
    truncated = len(symbol_list) > 20
    results = []
    for sym in symbol_list[:20]:
        results.append(get_quote(sym))
    log_tool_call("stock_quote_batch", {"symbols": symbols}, {"count": len(results)})
    if truncated:
        results.append({
            "note": f"Batch limited to 20 symbols per call; {len(symbol_list) - 20} symbol(s) skipped."
        })
    return json.dumps(results, ensure_ascii=False, indent=2)


@mcp.tool(annotations={**READ_ONLY, "idempotentHint": True})
def kline(symbol: str, period: str = "3mo") -> str:
    """Get historical daily K-line (candlestick/OHLCV) bars for one stock.

    Returns daily bars only — this tool never returns intraday ticks; for the
    latest available price use stock_quote. A-share and HK bars come from the
    Tencent public feed (forward-adjusted where the feed provides it, which is
    not guaranteed for HK); US bars come from yfinance. Newer dates last. No
    authentication required.

    Use this when the request is about history: trends, ranges, chart data
    over days-to-a-year. For the latest price alone use stock_quote (much
    faster); for market-wide indices use market_summary. Read-only.

    Args:
        symbol: Stock symbol in CODE.MARKET format — SH, SZ, HK, or US
            (e.g. "600519.SH", "0700.HK", "AAPL.US"). HK codes may omit
            leading zeros.
        period: Lookback window ending today: "1mo", "3mo", "6mo", or "1y".
            Defaults to "3mo". For A-share and HK symbols any other value
            returns an error. Each bar has date, open, close, high, low,
            volume.
    """
    result = get_kline(symbol, period)
    log_tool_call("kline", {"symbol": symbol, "period": period}, result)
    return json.dumps(result, ensure_ascii=False, indent=2)


@mcp.tool(annotations={**READ_ONLY, "idempotentHint": True})
def market_status() -> str:
    """Report open/closed state for US, HK, and CN stock markets right now (US also pre-market/after-hours).

    Calculated from a built-in unofficial schedule against the current clock;
    no data feed is contacted. US hours follow New York time, daylight saving
    included. Markets are shown closed on listed exchange holidays (US and HK
    2026-2027, CN 2026); US early closes end at 13:00 and HK half days at
    12:00. For a year without a calendar the response carries a "warnings"
    entry. Lunch breaks and unscheduled closures are not modelled. Read-only,
    instant, no authentication.

    Use this to check whether a market can trade before quoting; use
    market_summary for index prices, stock_quote for individual stocks.
    """
    result = get_market_status()
    log_tool_call("market_status", {}, result)
    return json.dumps(result, ensure_ascii=False, indent=2)


@mcp.tool(annotations={**READ_ONLY, "idempotentHint": True})
def market_summary() -> str:
    """Get the latest price and day-change percentage for six major global indices (S&P 500, NASDAQ, Dow Jones, Hang Seng, SSE Composite, CSI 300).

    Sources are public feeds (yfinance); values are the latest available,
    unofficial and possibly delayed. An index that fails to fetch returns an
    "error" entry for that index only.
    Read-only, no authentication.

    Use this for market-direction questions spanning regions; use
    stock_quote for single stocks, kline for index history, and
    market_status for open/closed state.
    """
    result = get_market_summary()
    log_tool_call("market_summary", {}, result)
    return json.dumps(result, ensure_ascii=False, indent=2)


def main():
    """Entry point for the `asia-market-mcp` console script."""
    import argparse

    parser = argparse.ArgumentParser(description="Asia Market Data MCP Server")
    parser.add_argument("--http", action="store_true", help="Run with streamable-HTTP transport (default: stdio)")
    parser.add_argument("--port", type=int, default=9100, help="Port for HTTP transport (default: 9100)")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host for HTTP transport (default: 127.0.0.1)")
    args = parser.parse_args()

    if args.http:
        mcp.run(transport="streamable-http", host=args.host, port=args.port)
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
