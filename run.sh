#!/usr/bin/env bash
# Linux launcher. Same as: .venv/bin/python serve.py [--setup|--lan|--port N]
set -euo pipefail
cd "$(dirname "$0")"
exec .venv/bin/python serve.py "$@"
