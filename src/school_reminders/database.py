"""Open Supabase Postgres connections for the application."""

from __future__ import annotations

import os
import runpy
from typing import TYPE_CHECKING

from school_reminders.local_config import local_secret_path, read_local_env

if TYPE_CHECKING:
    from psycopg import Connection


class DatabaseConnectionError(ValueError):
    """A database connection failure with a safe diagnostic for logs."""


def connect_database() -> Connection:
    """Open a connection using the environment, existing Python config, or .env."""
    import psycopg

    database_url = os.getenv("SUPABASE_DB_URL")
    if not database_url:
        configuration_path = local_secret_path("supabase_config.py")
        if configuration_path.is_file():
            database_url = runpy.run_path(str(configuration_path)).get("SUPABASE_DB_URL")
        else:
            database_url = read_local_env().get("SUPABASE_DB_URL")
        if not database_url:
            raise DatabaseConnectionError("Set SUPABASE_DB_URL in the environment or the project's .secrets settings.")

    if not isinstance(database_url, str) or not database_url.startswith(("postgresql://", "postgres://")):
        raise DatabaseConnectionError(
            "SUPABASE_DB_URL is not a PostgreSQL connection string. Use the Supabase Session pooler URI."
        )
    try:
        return psycopg.connect(database_url, connect_timeout=15)
    except psycopg.Error as error:
        code = error.sqlstate
        if code in {"28P01", "28000"}:
            detail = "Postgres rejected authentication. Check the database password and pooler username."
        elif code == "3D000":
            detail = "Postgres could not find the database named in the connection URI."
        elif code and code.startswith("08"):
            detail = "The Postgres connection failed. Check the pooler host, port, network access and SSL settings."
        else:
            detail = "The Postgres connection failed. Check the Session pooler URI and database password."
        safe_code = f" (SQLSTATE {code})" if code else ""
        raise DatabaseConnectionError(f"{detail}{safe_code}") from error
