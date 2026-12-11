from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRATCH_DB = "qa_2551_mig"


def _parts(dsn: str) -> dict[str, str]:
    url = dsn.split("://", 1)[1]
    creds, hostpart = url.split("@", 1)
    user, password = creds.split(":", 1)
    hostport, dbname = hostpart.split("/", 1)
    host, port = hostport.split(":")
    return {"user": user, "password": password, "host": host, "port": port, "dbname": dbname}


def _scratch() -> str:
    part = _parts(os.environ["PIC_TEST_DSN"])
    with psycopg.connect(
        host=part["host"], port=part["port"], user=part["user"], password=part["password"],
        dbname="postgres", autocommit=True,
    ) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)')
        conn.execute(f'CREATE DATABASE "{SCRATCH_DB}"')
    return f"postgresql+psycopg://{part['user']}:{part['password']}@{part['host']}:{part['port']}/{SCRATCH_DB}"


def _alembic(dsn: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=ROOT,
        env=dict(os.environ, PIC_TEST_DSN=dsn),
        capture_output=True,
        text=True,
        check=False,
    )


def _tables(dsn: str) -> set[str]:
    part = _parts(dsn)
    with psycopg.connect(
        host=part["host"], port=part["port"], user=part["user"], password=part["password"], dbname=part["dbname"]
    ) as conn:
        return {row[0] for row in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'").fetchall()}


@pytest.mark.skipif(not os.environ.get("PIC_TEST_DSN"), reason="PIC_TEST_DSN not set")
def test_migration_round_trip() -> None:
    dsn = _scratch()
    up = _alembic(dsn, "upgrade", "head")
    assert up.returncode == 0, up.stdout + up.stderr
    assert {"episode_chapters", "episode_guests", "episode_related_items"} <= _tables(dsn)
    down = _alembic(dsn, "downgrade", "base")
    assert down.returncode == 0, down.stdout + down.stderr
    assert not {"episode_chapters", "episode_guests", "episode_related_items"} & _tables(dsn)
    again = _alembic(dsn, "upgrade", "head")
    assert again.returncode == 0, again.stdout + again.stderr
    assert {"episode_chapters", "episode_guests", "episode_related_items"} <= _tables(dsn)


@pytest.mark.skipif(not os.environ.get("PIC_TEST_DSN"), reason="PIC_TEST_DSN not set")
def test_alembic_check_zero_drift() -> None:
    dsn = _scratch()
    assert _alembic(dsn, "upgrade", "head").returncode == 0
    check = _alembic(dsn, "check")
    assert check.returncode == 0, check.stdout + check.stderr
    assert "No new upgrade operations detected" in check.stdout + check.stderr
