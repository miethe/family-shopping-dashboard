#!/usr/bin/env bash
# Restore a dump into an isolated disposable PostgreSQL container and check migration invariants.
set -euo pipefail

if [[ $# != 2 ]]; then
  echo "Usage: $0 PG_DUMP_FILE SCRATCH_CONTAINER_NAME" >&2
  exit 2
fi
dump=$1
container=$2
[[ -f "$dump" ]] || { echo "Dump file not found" >&2; exit 2; }
# Never remove or reuse a container that existed before this invocation.
if docker inspect "$container" >/dev/null 2>&1; then
  echo "Container already exists: $container" >&2
  exit 2
fi
api_dir=$(cd "$(dirname "$0")/.." && pwd)
tmpdir=$(mktemp -d)
created=0
cleanup() {
  if [[ $created == 1 ]]; then docker rm -f "$container" >/dev/null; fi
  rm -rf "$tmpdir"
}
trap cleanup EXIT

docker run -d --name "$container" -e POSTGRES_PASSWORD=rehearsal \
  -e POSTGRES_DB=rehearsal -p 127.0.0.1::5432 postgres:16 >/dev/null
created=1
for _ in {1..60}; do
  if docker exec "$container" pg_isready -U postgres -d rehearsal >/dev/null 2>&1; then break; fi
  sleep 1
done
docker exec "$container" pg_isready -U postgres -d rehearsal >/dev/null
# pg_restore supports custom, directory and tar dumps; plain SQL uses psql.
if docker exec -i "$container" pg_restore -l < "$dump" >/dev/null 2>&1; then
  if ! docker exec -i "$container" pg_restore --exit-on-error --no-owner --no-privileges -U postgres -d rehearsal < "$dump" > "$tmpdir/restore.log" 2>&1; then
    echo "Restore failed; diagnostic output suppressed because it may contain dump data." >&2
    exit 1
  fi
else
  if ! docker exec -i "$container" psql -X -v ON_ERROR_STOP=1 -U postgres -d rehearsal < "$dump" > "$tmpdir/restore.log" 2>&1; then
    echo "Restore failed; diagnostic output suppressed because it may contain dump data." >&2
    exit 1
  fi
fi
psql_in_container() { docker exec -i "$container" psql -X -v ON_ERROR_STOP=1 -U postgres -d rehearsal "$@"; }
counts() {
  psql_in_container -At <<'SQL'
SELECT format('SELECT %L || ''|'' || count(*) FROM %I.%I;', schemaname || '.' || tablename, schemaname, tablename)
FROM pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema') ORDER BY 1
\gexec
SQL
}
echo 'Before revision:'
psql_in_container -c 'SELECT * FROM alembic_version;'
counts | sort > "$tmpdir/before"
echo 'Before row counts:'
cat "$tmpdir/before"
port=$(docker port "$container" 5432/tcp | sed -n 's/.*://p' | head -1)
[[ "$port" =~ ^[0-9]+$ ]] || { echo 'Unable to find scratch port' >&2; exit 1; }
(cd "$api_dir" && DATABASE_URL="postgresql+psycopg://postgres:rehearsal@127.0.0.1:$port/rehearsal" uv run alembic upgrade head)
echo 'After revision:'
psql_in_container -c 'SELECT * FROM alembic_version;'
counts | sort > "$tmpdir/after"
echo 'After row counts:'
cat "$tmpdir/after"
echo 'Schema shape:'
psql_in_container -c "SELECT table_schema, table_name, column_name, data_type, is_nullable FROM information_schema.columns WHERE table_schema NOT IN ('pg_catalog', 'information_schema') ORDER BY table_schema, table_name, ordinal_position;"
# New additive tables are allowed only when empty; all existing counts must match.
python3 - "$tmpdir/before" "$tmpdir/after" <<'PYCOUNTS'
import sys

def read(path):
    with open(path, encoding="utf-8") as stream:
        return dict(line.rstrip("\n").rsplit("|", 1) for line in stream)

before, after = map(read, sys.argv[1:])
errors = [name for name, count in before.items() if after.get(name) != count]
errors += [name for name in after.keys() - before.keys() if after[name] != "0"]
if errors:
    print("Row counts changed: " + ", ".join(sorted(errors)), file=sys.stderr)
    raise SystemExit(1)
print("Existing row counts unchanged; new tables are empty.")
PYCOUNTS
