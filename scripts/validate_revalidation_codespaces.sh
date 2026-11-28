#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
repo_root="$PWD"
if [[ "$(git branch --show-current)" != develop ]]; then
  echo 'BLOCKED: use develop.' >&2
  exit 1
fi
if [[ -z "${CODESPACES:-}" ]]; then
  echo 'BLOCKED: run this only inside Codespaces.' >&2
  exit 1
fi
if ! command -v flock >/dev/null || ! command -v setsid >/dev/null; then
  echo 'BLOCKED: Codespaces must provide flock and setsid.' >&2
  exit 1
fi
exec 9>"$repo_root/.cache-validation.lock"
if ! flock -n 9; then
  echo 'BLOCKED: another cache validator is already running.' >&2
  exit 1
fi
python - <<'PY'
import socket

for port in (3001, 3002):
    with socket.socket() as sock:
        if sock.connect_ex(("127.0.0.1", port)) == 0:
            raise SystemExit("BLOCKED: stop existing servers on ports 3001 and 3002 first")
PY

# The existing validator creates and verifies the dedicated local DB, migration,
# BOE fixture and synthetic data without inheriting the terminal DATABASE_URL.
bash scripts/validate_delivery_estimate_codespaces.sh
local_url="postgresql://gitpod:${LOCAL_DB_PASSWORD:-postgres}@db:5432/metalwolft_delivery_phase1_test"
local_api='http://127.0.0.1:3001'
secret="$(openssl rand -hex 32)"
if [[ ${#secret} -lt 32 ]]; then
  echo 'BLOCKED: local secret generation failed.' >&2
  exit 1
fi

local_env=(env -i PATH="$PATH" HOME="$HOME" USER="${USER:-gitpod}" LANG="${LANG:-C.UTF-8}"
  APP_ENV=test DATABASE_URL="$local_url" TEST_DATABASE_URL="$local_url" PYTHONPATH=src
  PIPENV_DONT_LOAD_ENV=1 FLASK_SKIP_DOTENV=1 PYTHON_DOTENV_DISABLED=1 FORCE_HTTPS=false
  MAIL_SUPPRESS_SEND=true MAIL_SERVER=127.0.0.1 MAIL_PORT=1
  FLASK_APP_KEY=local-delivery-demo-only JWT_SECRET_KEY=local-delivery-demo-only
  ADMIN_USER=delivery-demo ADMIN_PW=local-delivery-demo-only
  DELIVERY_ESTIMATE_REVALIDATION_SECRET="$secret"
  DELIVERY_ESTIMATE_REVALIDATION_URL='http://127.0.0.1:3002/api/internal/revalidate-delivery-estimate')
web_env=(env -i PATH="$PATH" HOME="$HOME" USER="${USER:-gitpod}" LANG="${LANG:-C.UTF-8}"
  NODE_ENV=production MW_CACHE_VALIDATION_BUILD=1
  API_URL="$local_api" NEXT_PUBLIC_API_URL="$local_api"
  REACT_APP_BACKEND_URL="$local_api" DELIVERY_ESTIMATE_REVALIDATION_SECRET="$secret")

flask_pid=''
next_pid=''
config_backup=''
cleanup() {
  [[ -z "$next_pid" ]] || kill -- "-$next_pid" 2>/dev/null || true
  [[ -z "$flask_pid" ]] || kill -- "-$flask_pid" 2>/dev/null || true
  wait "$next_pid" "$flask_pid" 2>/dev/null || true
  if [[ -n "$config_backup" ]]; then
    for name in tsconfig.json next-env.d.ts tsconfig.tsbuildinfo; do
      target="$repo_root/apps/web-next/$name"
      if [[ -f "$config_backup/$name" ]]; then
        cp -p -- "$config_backup/$name" "$target"
      else
        rm -f -- "$target"
      fi
    done
    rm -rf -- "$config_backup"
    config_backup=''
  fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

"${local_env[@]}" pipenv run python scripts/seed_delivery_commitments_demo.py
"${local_env[@]}" pipenv run python scripts/seed_product_price_demo.py
setsid "${local_env[@]}" pipenv run python src/app.py >/tmp/metalwolft-revalidation-flask.log 2>&1 &
flask_pid=$!
for _ in {1..30}; do
  if curl -fsS "$local_api/api/delivery-estimate" >/dev/null 2>&1; then break; fi
  sleep 1
done
if ! curl -fsS "$local_api/api/delivery-estimate" >/dev/null; then
  echo 'BLOCKED: local Flask did not become ready; see /tmp/metalwolft-revalidation-flask.log.' >&2
  exit 1
fi
"${local_env[@]}" pipenv run python scripts/check_cache_validation_catalog.py

cd apps/web-next
if [[ -L .next-cache-validation ]]; then
  echo 'BLOCKED: isolated Next.js build directory is a symlink.' >&2
  exit 1
fi
rm -rf -- .next-cache-validation
pending_backup="$(mktemp -d)"
for name in tsconfig.json next-env.d.ts tsconfig.tsbuildinfo; do
  if [[ -f "$name" ]]; then cp -p -- "$name" "$pending_backup/$name"; fi
done
config_backup="$pending_backup"
"${web_env[@]}" npm ci --include=dev --no-audit --no-fund
installed_next="$("${web_env[@]}" node -p 'require("./node_modules/next/package.json").version')"
if [[ "$installed_next" != '15.5.28' ]]; then
  echo 'BLOCKED: npm did not install the Next.js version pinned by the project.' >&2
  exit 1
fi
"${web_env[@]}" npm run typecheck
if ! "${web_env[@]}" npm run build; then
  echo 'BLOCKED: Next.js production build failed in its isolated build directory.' >&2
  exit 1
fi
for manifest in BUILD_ID routes-manifest.json server/pages-manifest.json; do
  if [[ ! -s ".next-cache-validation/$manifest" ]]; then
    echo "BLOCKED: Next.js build did not produce $manifest." >&2
    exit 1
  fi
done
setsid "${web_env[@]}" npm run start >/tmp/metalwolft-revalidation-next.log 2>&1 &
next_pid=$!
for _ in {1..30}; do
  if curl -fsS 'http://127.0.0.1:3002/plazos-entrega-rejas-a-medida' >/dev/null 2>&1; then break; fi
  if ! kill -0 "$next_pid" 2>/dev/null; then break; fi
  sleep 1
done
cd ../..
if ! curl -fsS 'http://127.0.0.1:3002/plazos-entrega-rejas-a-medida' >/dev/null; then
  echo 'BLOCKED: production-mode Next.js did not become ready; see /tmp/metalwolft-revalidation-next.log.' >&2
  exit 1
fi

"${local_env[@]}" pipenv run python scripts/validate_revalidation_e2e.py
echo 'PASS: local production-mode revalidation validated; no Neon connection used.'
