FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates git \
    && rm -rf /var/lib/apt/lists/*

ENV UV_TOOL_BIN_DIR=/usr/local/bin
RUN pip install --no-cache-dir uv fastapi==0.115.6 "uvicorn[standard]==0.34.0" \
    # Ne JAMAIS installer « agent-reach » depuis PyPI : c'est un autre projet.
    && uv tool install https://github.com/Panniantong/Agent-Reach/releases/latest/download/agent-reach.zip \
    && agent-reach version

WORKDIR /app
COPY app.py .
EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
