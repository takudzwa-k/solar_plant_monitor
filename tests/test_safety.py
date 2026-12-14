"""Safety tests for schema reset protection."""

from __future__ import annotations

import pytest

from app.db import get_connection, reset_schema


def test_reset_schema_refuses_non_test_database() -> None:
    """reset_schema must refuse to run on any database not ending with '_test'."""
    # Connect to the default main database (whose name is 'solar', not ending in '_test').
    with get_connection(dbname="solar") as conn:
        with pytest.raises(RuntimeError, match="Refusing to reset schema"):
            reset_schema(conn)
