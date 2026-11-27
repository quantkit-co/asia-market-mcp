#!/usr/bin/env python3
"""View MCP server usage logs."""
import json
import os
import sys
from datetime import datetime, timedelta
from collections import Counter

LOG_DIR = os.path.expanduser("~/mcp-finance/logs")

def show_summary(days=7):
    """Show usage summary for the last N days."""
    tool_counts = Counter()
    total_calls = 0
    dates_seen = set()
    
    for d in range(days):
        date = (datetime.utcnow() - timedelta(days=d)).strftime("%Y-%m-%d")
        log_file = os.path.join(LOG_DIR, f"{date}.jsonl")
        if not os.path.exists(log_file):
            continue
        dates_seen.add(date)
        with open(log_file) as f:
            for line in f:
                try:
                    entry = json.loads(line.strip())
                    tool_counts[entry["tool"]] += 1
                    total_calls += 1
                except json.JSONDecodeError:
                    pass
    
    print(f"=== MCP Usage Summary (last {days} days) ===")
    print(f"Total calls: {total_calls}")
    print(f"Active days: {len(dates_seen)}")
    print(f"\nCalls by tool:")
    for tool, count in tool_counts.most_common():
        print(f"  {tool}: {count}")

def show_recent(n=20):
    """Show the N most recent log entries."""
    # Find the most recent log file
    if not os.path.exists(LOG_DIR):
        print("No logs found.")
        return
    
    files = sorted([f for f in os.listdir(LOG_DIR) if f.endswith(".jsonl")], reverse=True)
    if not files:
        print("No logs found.")
        return
    
    print(f"=== Recent Calls (from {files[0]}) ===")
    with open(os.path.join(LOG_DIR, files[0])) as f:
        lines = f.readlines()
    for line in lines[-n:]:
        try:
            entry = json.loads(line.strip())
            ts = entry["ts"][:19]
            tool = entry["tool"]
            args = entry.get("args", {})
            ok = "✓" if entry.get("ok", True) else "✗"
            print(f"  {ts} {ok} {tool}({args})")
        except json.JSONDecodeError:
            pass

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "recent":
        n = int(sys.argv[2]) if len(sys.argv) > 2 else 20
        show_recent(n)
    else:
        days = int(sys.argv[1]) if len(sys.argv) > 1 else 7
        show_summary(days)
