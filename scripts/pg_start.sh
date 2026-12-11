#!/bin/sh
# Start a PostgreSQL 16.4 cluster on TCP 127.0.0.1 with SCRAM password auth (self-contained).
set -eu
cd "$(dirname "$0")/.."
BASE=${PG_BASE:-$PWD/.pgdata}
PG_BIN=${PG_BIN:-/workspace/bounty-work/.pg16/root/bin}
PG_LIB=${PG_LIB:-/workspace/bounty-work/.pg16/root/lib}
PORT=${PG_PORT:-55705}
DB=${PG_DB:-qa_2551}
USER_=${PG_USER:-postgres}
PASS=${PG_PASSWORD:-maplesecret}
TEMPLATE=${PG_TEMPLATE:-/workspace/bounty-work/.pgt/data}
export LD_LIBRARY_PATH="$PG_LIB${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
mkdir -p "$BASE/sock"
if [ ! -s "$BASE/data/PG_VERSION" ]; then
  printf '%s' "$PASS" > "$BASE/pw"
  if ! "$PG_BIN/initdb" -D "$BASE/data" -U "$USER_" --auth-host=scram-sha-256 \
      --auth-local=trust --pwfile="$BASE/pw" -E UTF8 --locale=C >"$BASE/initdb.log" 2>&1; then
    rm -rf "$BASE/data"
    cp -a "$TEMPLATE" "$BASE/data"
  fi
fi
cat > "$BASE/data/pg_hba.conf" <<HBA
# local superuser access for provisioning, TCP requires SCRAM (password) auth
local   all             all                                     trust
host    all             all             127.0.0.1/32            scram-sha-256
host    all             all             ::1/128                 scram-sha-256
HBA
rm -f "$BASE/data/postmaster.pid"
"$PG_BIN/pg_ctl" -D "$BASE/data" -o "-p $PORT -k $BASE/sock -c listen_addresses=127.0.0.1 \
  -c fsync=off -c max_connections=100 -c password_encryption=scram-sha-256" \
  -l "$BASE/server.log" -w -t 60 start >/dev/null
"${PYTHON:-python3}" - "$BASE/sock" "$PORT" "$USER_" "$PASS" "$DB" <<'PY'
import sys

import psycopg
from psycopg import sql

sock, port, user, password, db = sys.argv[1:6]
with psycopg.connect(host=sock, port=port, user=user, dbname="postgres", autocommit=True) as conn:
    conn.execute(sql.SQL("ALTER USER {} PASSWORD {}").format(sql.Identifier(user), sql.Literal(password)))
    row = conn.execute("select datctype from pg_database where datname = %s", (db,)).fetchone()
    if row is not None and row[0] != "C.UTF-8":
        conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(db)))
        row = None
    if row is None:
        conn.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE template0 ENCODING 'UTF8' LC_COLLATE 'C.UTF-8' LC_CTYPE 'C.UTF-8'").format(
                sql.Identifier(db)
            )
        )
with psycopg.connect(host="127.0.0.1", port=port, user=user, password=password, dbname=db) as conn:
    print("postgres:", conn.execute("select version()").fetchone()[0])
PY
