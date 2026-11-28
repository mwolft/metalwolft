#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
if [[ "$(git branch --show-current)" != "develop" ]]; then
  echo 'BLOCKED: switch to develop.' >&2
  exit 1
fi

local_db='metalwolft_delivery_phase1_test'
local_url="postgresql://gitpod:${LOCAL_DB_PASSWORD:-postgres}@db:5432/${local_db}"
baseline_commit='f53541d42ad81e5a64231242a3c734dd9c0b12f6'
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

psql_local() {
  run_local psql -h db -p 5432 -U gitpod -d "$local_db" -v ON_ERROR_STOP=1 "$@"
}

if [[ "$(run_local psql -h db -p 5432 -U gitpod -d postgres -Atqc "SELECT current_database() || ':' || current_user")" != 'postgres:gitpod' ]]; then
  echo 'BLOCKED: local PostgreSQL identity mismatch.' >&2
  exit 1
fi
server_addr=$(run_local psql -h db -p 5432 -U gitpod -d postgres -Atqc 'SELECT inet_server_addr()')
run_local python -c 'import ipaddress, socket, sys; resolved = {row[4][0] for row in socket.getaddrinfo("db", 5432)}; assert sys.argv[1] in resolved and ipaddress.ip_address(sys.argv[1]).is_private, "unexpected PostgreSQL server address"' "$server_addr"

if [[ "$(run_local psql -h db -p 5432 -U gitpod -d postgres -Atqc "SELECT count(*) FROM pg_database WHERE datname = '${local_db}'")" == '0' ]]; then
  run_local createdb -h db -p 5432 -U gitpod "$local_db"
fi
if [[ "$(run_local psql -h db -p 5432 -U gitpod -d "$local_db" -Atqc "SELECT current_database() || ':' || current_user")" != "${local_db}:gitpod" ]]; then
  echo 'BLOCKED: dedicated test database identity mismatch.' >&2
  exit 1
fi
echo 'PASS: dedicated local PostgreSQL database and role verified.'

run_local pipenv sync --dev
has_version=$(psql_local -Atqc "SELECT to_regclass('public.alembic_version') IS NOT NULL")
revision=''
if [[ "$has_version" == 't' ]]; then
  if [[ "$(psql_local -Atqc 'SELECT count(*) FROM alembic_version')" -gt 1 ]]; then
    echo 'BLOCKED: local database has multiple Alembic revisions.' >&2
    exit 1
  fi
  revision=$(psql_local -Atqc 'SELECT version_num FROM alembic_version')
fi

if [[ "$revision" != 'e0a1b2c3d4e5' && "$revision" != 'f1d2e3a4b5c6' ]]; then
  # The historical chain assumes a pre-existing schema. A failed attempt may leave
  # alembic_version or other empty tables behind; reset only this dedicated DB.
  psql_local -q <<'SQL'
DO $$
DECLARE table_name text;
DECLARE contains_rows boolean;
BEGIN
  IF current_database() <> 'metalwolft_delivery_phase1_test' OR current_user <> 'gitpod' THEN
    RAISE EXCEPTION 'Refusing recovery outside the dedicated local test database';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_tables WHERE schemaname NOT IN ('public', 'pg_catalog', 'information_schema')) THEN
    RAISE EXCEPTION 'Unexpected non-public schema; refusing automatic recovery';
  END IF;
  FOR table_name IN SELECT tablename FROM pg_tables WHERE schemaname = 'public' LOOP
    IF table_name = 'alembic_version' THEN
      CONTINUE;
    END IF;
    EXECUTE format('SELECT EXISTS (SELECT 1 FROM public.%I LIMIT 1)', table_name) INTO contains_rows;
    IF contains_rows THEN
      RAISE EXCEPTION 'Local database has data; refusing automatic recovery';
    END IF;
  END LOOP;
END $$;
SQL
  run_local dropdb -h db -p 5432 -U gitpod "$local_db"
  run_local createdb -h db -p 5432 -U gitpod "$local_db"
  if [[ "$(psql_local -Atqc "SELECT current_database() || ':' || current_user")" != "${local_db}:gitpod" ]]; then
    echo 'BLOCKED: recovered database identity mismatch.' >&2
    exit 1
  fi
  baseline_dir=$(mktemp -d)
  trap 'rm -rf -- "$baseline_dir"' EXIT
  git cat-file -e "${baseline_commit}:src/migrations/versions/e0a1b2c3d4e5_add_design_deliverables.py"
  git archive "$baseline_commit" src scripts/design_v2_demo.py | tar -x -C "$baseline_dir"
  venv_python=$(run_local pipenv --py)
  (cd "$baseline_dir" && run_local "$venv_python" -c \
    'from scripts.design_v2_demo import load_app, ensure_schema; app, db = load_app(); ensure_schema(app, db, create=True)')
  revision=$(psql_local -Atqc 'SELECT version_num FROM alembic_version')
  if [[ "$revision" != 'e0a1b2c3d4e5' ]]; then
    echo 'BLOCKED: baseline did not produce the expected previous Alembic revision.' >&2
    exit 1
  fi
  echo 'PASS: isolated pre-hito schema initialized at e0a1b2c3d4e5.'
fi

if [[ "$revision" == 'e0a1b2c3d4e5' ]]; then
  psql_local -qAtc \
    "INSERT INTO delivery_estimate_config (delivery_days, range_days, is_active) SELECT 18, 4, true WHERE NOT EXISTS (SELECT 1 FROM delivery_estimate_config)"
  before=$(psql_local -Atqc \
    "SELECT string_agg(id || ':' || delivery_days || ':' || range_days, ',' ORDER BY id) FROM delivery_estimate_config")
  run_local pipenv run flask --app app db -d src/migrations upgrade f1d2e3a4b5c6
  after=$(psql_local -Atqc \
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

if [[ "$(psql_local -Atqc 'SELECT version_num FROM alembic_version')" != 'f1d2e3a4b5c6' ]]; then
  echo 'BLOCKED: new migration did not reach the expected revision.' >&2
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
  tests/test_product_price_admin.py \
  tests/test_flask_admin_navigation.py
run_local node --test tests/test_admin_delivery_estimate.mjs
run_local node --test tests/test_admin_product_prices.mjs
run_local node apps/web-next/lib/delivery-estimate.test.mjs
run_local node apps/web-next/lib/delivery-revalidation-auth.test.mjs
run_local node apps/web-next/lib/product-price-revalidation.test.mjs

if [[ "${1:-}" == 'serve' ]]; then
  run_local pipenv run python scripts/seed_delivery_commitments_demo.py
  run_local pipenv run python scripts/seed_product_price_demo.py
  echo 'Open the private port 3001 at /admin/ with the local demo credentials in this script.'
  run_local pipenv run python src/app.py
fi
