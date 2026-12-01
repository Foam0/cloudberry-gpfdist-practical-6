#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
set +u
source /usr/cloudberry-db/cloudberry-env.sh
set -u
export PGHOST=${PGHOST:-team-05-nn} PGPORT=${PGPORT:-5432}
export PGUSER=team27 PGDATABASE=idp PGCONNECT_TIMEOUT=15
export PGOPTIONS='-c statement_timeout=300000'
export LC_ALL=C.UTF-8

mkdir -p "$HOME/.cache"
exec 9>"$HOME/.cache/team27-homework6.lock"
flock -n 9 || { echo 'Другой запуск team27 уже выполняется' >&2; exit 1; }
identity=$(psql -XAt -v ON_ERROR_STOP=1 -c 'SELECT current_user,current_database()')
[[ "$identity" == 'team27|idp' ]] || { echo 'Неверная учётная запись или БД' >&2; exit 1; }

SOURCE=/srv/gpfdist/taxi_small.csv
TARGET=/srv/gpfdist/team27/taxi_small.csv
RUN_DIR="$ROOT/results/$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$RUN_DIR"
cleanup() {
    status=$?
    trap - EXIT
    psql -X -v ON_ERROR_STOP=1 -f "$ROOT/sql/cleanup.sql" >"$RUN_DIR/cleanup.log" 2>&1 || status=1
    rm -f -- "$TARGET" || status=1
    exit "$status"
}
trap cleanup EXIT

python3 "$ROOT/scripts/verify.py" --source "$SOURCE" --out "$RUN_DIR/source.json" --baseline-only
expected_rows=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["source"]["rows"])' "$RUN_DIR/source.json")
cp -- "$SOURCE" "$TARGET"
chmod 644 "$TARGET"
cmp -- "$SOURCE" "$TARGET"

psql -X -v ON_ERROR_STOP=1 -v expected_rows="$expected_rows" \
    -v csv_url='gpfdist://10.5.0.10:8081/team27/taxi_small.csv' \
    -f "$ROOT/sql/load.sql" | tee "$RUN_DIR/load.log"
psql -X -v ON_ERROR_STOP=1 -f "$ROOT/sql/analytics.sql" | tee "$RUN_DIR/analytics.log"
python3 "$ROOT/scripts/verify.py" --source "$SOURCE" --out "$RUN_DIR/verification.json"

# Уборка до финальной проверки; trap повторит её и при сбое.
psql -X -v ON_ERROR_STOP=1 -f "$ROOT/sql/cleanup.sql"
rm -f -- "$TARGET"
[[ ! -e "$TARGET" ]]
external=$(psql -XAt -v ON_ERROR_STOP=1 -c "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='team27' AND c.relname='team27_ext'")
[[ "$external" == 0 ]]
python3 - "$RUN_DIR/verification.json" <<'PY'
import json, sys
from pathlib import Path
p = Path(sys.argv[1]); data = json.loads(p.read_text())
data['cleanup'] = {'external_table_removed': True, 'temporary_csv_removed': True}
p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
PY
echo "PASS: $RUN_DIR/verification.json"
