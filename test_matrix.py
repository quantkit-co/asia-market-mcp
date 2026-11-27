#!/usr/bin/env python3
"""External-user test matrix for asia-market-data.

Asserts on DATA VALUES, not just protocol success.
This is the gate that would have caught:
  - US quote returning '---------' (separator row parsed as data)
  - A-share kline returning count=0 (qfqday key mismatch)

Run before every deploy and before telling the user 'done':
    python3 test_matrix.py
"""
import json
import re
import sys

import requests

BASE = "http://127.0.0.1:9100/mcp"
HDRS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}

_session = None
_rpc_id = 100


def _rpc(method, params=None):
    global _session, _rpc_id
    _rpc_id += 1
    body = {"jsonrpc": "2.0", "id": _rpc_id, "method": method}
    if params:
        body["params"] = params
    h = dict(HDRS)
    if _session:
        h["Mcp-Session-Id"] = _session
    r = requests.post(BASE, json=body, headers=h, timeout=45)
    if r.headers.get("Mcp-Session-Id"):
        _session = r.headers["Mcp-Session-Id"]
    # Robust SSE parse: decode from BYTES (content-type has no charset, and
    # requests' guessed encoding mangles CJK, splitting multibyte chars mid-byte)
    text = r.content.decode("utf-8")
    payloads = []
    for ev in re.split(r"\r?\nevent:", text):
        for line in ev.splitlines():
            if line.startswith("data:"):
                payloads.append(line[5:].strip())
    for candidate in ("".join(payloads), payloads[0] if payloads else ""):
        if candidate:
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                continue
    raise AssertionError(f"unparseable SSE response: {text[:200]}")


def _call(name, args):
    resp = _rpc("tools/call", {"name": name, "arguments": args})
    if "error" in resp:
        raise AssertionError(f"{name} RPC error: {resp['error']}")
    return json.loads(resp["result"]["content"][0]["text"])


def _is_dash(v):
    return isinstance(v, str) and set(v.strip()) <= {"-"}


# ---- session bootstrap: initialize + notifications/initialized ----
init = _rpc("initialize", {
    "protocolVersion": "2025-03-26",
    "capabilities": {},
    "clientInfo": {"name": "test-matrix", "version": "1.0"},
})
assert "result" in init, f"initialize failed: {init}"
requests.post(
    BASE,
    json={"jsonrpc": "2.0", "method": "notifications/initialized"},
    headers={**HDRS, "Mcp-Session-Id": _session},
    timeout=15,
)

results = []


def check(label, fn):
    try:
        fn()
        results.append((label, True, ""))
    except Exception as e:
        results.append((label, False, f"{type(e).__name__}: {e}"))


# ---- stock_quote per market: assert REAL values ----
def _quote_ok(market, code, min_price, name_hint):
    d = _call("stock_quote", {"symbol": f"{code}.{market}"})
    src = d.get("source", "")
    if src == "longbridge":
        rows = d.get("data") or []
        assert rows, "longbridge returned no data rows"
        last = rows[0].get("Last", "")
        assert not _is_dash(last), f"price is dashes: {rows[0]}"
        assert float(last) >= min_price, f"price {last} implausible"
        assert not _is_dash(rows[0].get("Symbol", "-")), "symbol field is dashes"
    else:
        price = d.get("last_price", 0)
        assert price and price >= min_price, f"price {price} implausible"
        name = d.get("name", "")
        assert name and not _is_dash(name), f"name missing/dashes: {name!r}"
        if name_hint:
            assert name_hint in name, f"name {name!r} missing hint {name_hint!r}"


check("quote A-share 600519.SH (茅台 ≥ 500 CNY)", lambda: _quote_ok("SH", "600519", 500, "茅台"))
check("quote HK 0700.HK (腾讯 ≥ 100 HKD)", lambda: _quote_ok("HK", "0700", 100, "腾讯"))
check("quote US AAPL.US (≥ 50 USD)", lambda: _quote_ok("US", "AAPL", 50, None))

# ---- batch: one entry per symbol, all real ----
def _batch_ok():
    d = _call("stock_quote_batch", {"symbols": "600519.SH,0700.HK,AAPL.US"})
    assert isinstance(d, list) and len(d) == 3, f"expected 3 rows, got {len(d)}"
    for row in d:
        if row.get("source") == "longbridge":
            assert (row.get("data") or []) and not _is_dash(row["data"][0].get("Last", "-")), f"dash row: {row}"
        else:
            assert row.get("last_price", 0) > 0, f"zero price: {row.get('symbol')}"


check("batch 3 markets all real", _batch_ok)

# ---- kline per market: assert count and prices ----
def _kline_ok(symbol, min_rows):
    d = _call("kline", {"symbol": symbol, "period": "3mo"})
    n = d.get("count", 0)
    assert n >= min_rows, f"kline count {n} < {min_rows}"
    sample = d["klines"][0]
    assert sample["close"] > 0 and sample["open"] > 0, f"zero OHLC: {sample}"


check("kline A-share ≥ 40 rows", lambda: _kline_ok("600519.SH", 40))
check("kline HK ≥ 40 rows", lambda: _kline_ok("0700.HK", 40))

# ---- market_status / summary ----
def _status_ok():
    d = _call("market_status", {})
    markets = d.get("markets", {})
    assert set(markets) == {"US", "HK", "CN"}, f"missing markets: {list(markets)}"
    assert all(v in ("open", "closed", "pre_market", "after_hours") for v in markets.values())


def _summary_ok():
    d = _call("market_summary", {})
    idx = d.get("indices", {})
    assert len(idx) >= 3, f"too few indices: {list(idx)}"
    for name, row in idx.items():
        assert row.get("price", 0) > 0, f"{name} price zero"


check("market_status covers US/HK/CN", _status_ok)
check("market_summary has ≥3 live indices", _summary_ok)

# ---- report ----
failed = [r for r in results if not r[1]]
for label, ok, err in results:
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"  → {err}" if err else ""))
print(f"\n{len(results) - len(failed)}/{len(results)} passed")
sys.exit(1 if failed else 0)
