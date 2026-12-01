"""Database connection and schema management."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from .config import Config, get_config

log = logging.getLogger("jobhunt.db")

SCHEMA_PATH = Path(__file__).resolve().parent / "sql" / "schema.sql"


class SchemaError(RuntimeError):
    """The database holds a layout this version cannot use."""


def connect(cfg: Config | None = None) -> psycopg.Connection:
    cfg = cfg or get_config()
    return psycopg.connect(cfg.database_url, row_factory=dict_row)


@contextmanager
def connection(cfg: Config | None = None) -> Iterator[psycopg.Connection]:
    conn = connect(cfg)
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(cfg: Config | None = None) -> None:
    """Create any missing tables. Safe to run repeatedly."""
    with connection(cfg) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('candidates') IS NOT NULL AS legacy")
            if cur.fetchone()["legacy"]:
                raise SchemaError(
                    "this database was created by a pre-release multi-candidate version; "
                    "point DATABASE_URL at a new, empty database"
                )
            cur.execute(SCHEMA_PATH.read_text(encoding="utf-8"))
    log.info("Schema is up to date")
