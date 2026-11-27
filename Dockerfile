FROM debian:trixie-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-venv python3-pip curl \
    && rm -r -f /var/lib/apt/lists/*

RUN curl -LsSf https://astral.sh/uv/install.sh | sh \
    && mv /root/.local/bin/uv /usr/local/bin/uv \
    && mv /root/.local/bin/uvx /usr/local/bin/uvx

WORKDIR /app

COPY requirements.txt .
RUN uv venv .venv && uv pip install --python .venv/bin/python -r requirements.txt

COPY server.py data_sources.py config.py market_calendar.py ./

CMD [".venv/bin/python", "server.py"]
