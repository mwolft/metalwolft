#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
if [[ "$(git branch --show-current)" != "develop" ]]; then
  echo 'BLOCKED: switch to develop.' >&2
  exit 1
fi

local_db='metalwolft_delivery_phase1_test'
local_url="postgresql://gitpod:${LOCAL_DB_PASSWORD:-postgres}@db:5432/${local_db}"
python -c 'import ipaddress, socket; addresses = {item[4][0] for item in socket.getaddrinfo("db", 5432)}; assert addresses and all(ipaddress.ip_address(ip).is_private for ip in addresses), "db must resolve only to private addresses"'

run_local() {
  env -i PATH="$PATH" HOME="$HOME" USER="${USER:-gitpod}" LANG="${LANG:-C.UTF-8}" \
    PGPASSWORD="${LOCAL_DB_PASSWORD:-postgres}" APP_ENV=test DATABASE_URL="$local_url" \
    TEST_DATABASE_URL="$local_url" PYTHONPATH=src PIPENV_DONT_LOAD_ENV=1 \
    FLASK_SKIP_DOTENV=1 PYTHON_DOTENV_DISABLED=1 FORCE_HTTPS=false \
    MAIL_SUPPRESS_SEND=true MAIL_SERVER=127.0.0.1 MAIL_PORT=1 \
    FLASK_APP_KEY=local-delivery-demo-only JWT_SECRET_KEY=local-delivery-demo-only \
    ADMIN_USER=delivery-demo ADMIN_PW=local-delivery-demo-only \
    "$@"
}

if [[ "$(run_local psql -h db -p 5432 -U gitpod -d postgres -Atqc "SELECT current_database() || ':' || current_user")" != 'postgres:gitpod' ]]; then
  echo 'BLOCKED: local PostgreSQL identity mismatch.' >&2
  exit 1
fi

if [[ "$(run_local psql -h db -p 5432 -U gitpod -d postgres -Atqc "SELECT count(*) FROM pg_database WHERE datname = '${local_db}'")" == '0' ]]; then
  run_local createdb -h db -p 5432 -U gitpod "$local_db"
fi
if [[ "$(run_local psql -h db -p 5432 -U gitpod -d "$local_db" -Atqc "SELECT current_database() || ':' || current_user")" != "${local_db}:gitpod" ]]; then
  echo 'BLOCKED: dedicated test database identity mismatch.' >&2
  exit 1
fi
echo 'PASS: dedicated local PostgreSQL database and role verified.'

run_local pipenv sync --dev
revision=$(run_local psql -h db -p 5432 -U gitpod -d "$local_db" -Atqc \
  "SELECT to_regclass('public.alembic_version') IS NOT NULL")
if [[ "$revision" == 'f' ]]; then
  run_local pipenv run flask --app app db -d src/migrations upgrade e0a1b2c3d4e5
fi
revision=$(run_local psql -h db -p 5432 -U gitpod -d "$local_db" -Atqc \
  'SELECT version_num FROM alembic_version')
if [[ "$revision" == 'e0a1b2c3d4e5' ]]; then
  run_local psql -h db -p 5432 -U gitpod -d "$local_db" -v ON_ERROR_STOP=1 -qAtc \
    "INSERT INTO delivery_estimate_config (delivery_days, range_days, is_active) SELECT 18, 4, true WHERE NOT EXISTS (SELECT 1 FROM delivery_estimate_config)"
  before=$(run_local psql -h db -p 5432 -U gitpod -d "$local_db" -Atqc \
    "SELECT string_agg(id || ':' || delivery_days || ':' || range_days, ',' ORDER BY id) FROM delivery_estimate_config")
  run_local pipenv run flask --app app db -d src/migrations upgrade f1d2e3a4b5c6
  after=$(run_local psql -h db -p 5432 -U gitpod -d "$local_db" -Atqc \
    "SELECT string_agg(id || ':' || delivery_days || ':' || range_days, ',' ORDER BY id) FROM delivery_estimate_config")
  if [[ "$before" != "$after" ]]; then
    echo 'BLOCKED: original delivery parameters changed during migration.' >&2
    exit 1
  fi
  echo 'PASS: base and interval values preserved by migration.'
elif [[ "$revision" != 'f1d2e3a4b5c6' ]]; then
  echo 'BLOCKED: unexpected Alembic revision in local test database.' >&2
  exit 1
fi

run_local psql -h db -p 5432 -U gitpod -d "$local_db" -v ON_ERROR_STOP=1 \
  -f scripts/delivery_estimate_local_boe_2026_2027.psql >/dev/null
echo 'PASS: reviewed BOE fixture for 2026 and 2027 loaded locally.'
run_local pipenv run python -m pytest -q \
  tests/test_delivery_estimate_context.py \
  tests/test_delivery_estimate_cache.py \
  tests/test_delivery_estimate_endpoint.py \
  tests/test_cart_delivery_estimate_endpoint.py \
  tests/test_admin_dashboard_reliability.py \
  tests/test_flask_admin_navigation.py
run_local node --test tests/test_admin_delivery_estimate.mjs
run_local node apps/web-next/lib/delivery-estimate.test.mjs
run_local node apps/web-next/lib/delivery-revalidation-auth.test.mjs

if [[ "${1:-}" == 'serve' ]]; then
  echo 'Open the private port 3001 at /admin/ with the local demo credentials in this script.'
  run_local python src/app.py
fi
