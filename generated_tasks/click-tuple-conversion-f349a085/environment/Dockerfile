FROM python:3.12-slim

# git is required by solution/solve.sh (`git apply`)
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY repo/ /app/

RUN pip install --no-cache-dir -e . pytest

WORKDIR /app
