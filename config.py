"""Configuration for Asia Market Data MCP Server."""
import os

# Server
HOST = os.getenv("MCP_HOST", "0.0.0.0")
PORT = int(os.getenv("MCP_PORT", "9100"))
SERVER_NAME = "asia-market-data"
SERVER_VERSION = "0.3.1"
PYPROJECT_VERSION = SERVER_VERSION  # keep pyproject.toml in sync

# Data source priorities
# Longbridge: optional CLI for HK/US quotes
# Tencent: A-share and HK public quotes (free, no key needed; unofficial, may be delayed)
# yfinance: global fallback (free, rate-limited)

