#!/usr/bin/env bash
# Start an unmodified ERPNext on this computer only, then add the made-up data.
set -euo pipefail
cd "$(dirname "$0")"

commit=2555cfab0968e35a770920191ec22b893312d19e
curl -fsSL "https://raw.githubusercontent.com/frappe/frappe_docker/$commit/pwd.yml" -o pwd.yml
docker compose -p erpnext-demo -f pwd.yml -f compose.override.yml up -d --quiet-pull
docker wait "$(docker compose -p erpnext-demo -f pwd.yml ps -aq create-site)"
cd ..
uv run python infra/seed.py
