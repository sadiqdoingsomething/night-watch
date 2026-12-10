#!/usr/bin/env bash
# Start the Night Watch service.  PORT env var, default 8000.
cd "$(dirname "$0")"
exec python3 app.py
