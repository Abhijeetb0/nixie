#!/usr/bin/env bash
# Nixie quick start — desktop app window (Linux/macOS)
cd "$(dirname "$0")"
source .venv/bin/activate 2>/dev/null || true
exec nixie app "$@"
