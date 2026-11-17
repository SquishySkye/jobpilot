#!/usr/bin/env bash
# Startet Jobpilot mit dem System-Python, das die nativen GTK-Pakete bereitstellt.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
exec /usr/bin/python3 -m jobpilot "$@"
