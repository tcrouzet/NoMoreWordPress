#!/bin/bash
set -euo pipefail

project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$project_dir"
exec "$project_dir/venv/bin/python" "$project_dir/tools/pdf_export.py" "${1:-tcrouzet}"
