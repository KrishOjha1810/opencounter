#!/bin/sh
# Run without Docker: mock Tally on 9000 and the app on 8080.
cd "$(dirname "$0")/.."
[ -d models/stt-swift ] || .venv/bin/python scripts/fetch_models.py
.venv/bin/uvicorn mocktally.server:app --port 9000 &
MOCK=$!
trap 'kill $MOCK' EXIT
OC_TALLY_URL=http://127.0.0.1:9000 .venv/bin/uvicorn app.main:app --port 8080
