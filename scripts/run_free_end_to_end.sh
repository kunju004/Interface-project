#!/usr/bin/env bash
set -euo pipefail
export LIVE_PROVIDER=gemini
exec "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/run_live_end_to_end.sh"
