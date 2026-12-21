import uuid
from datetime import UTC, datetime
from decimal import Decimal

import psycopg2
import pytest

from seed import source
from seed.generate import generate


@pytest.fixture
def conn(postgres):
    """Connect to a fresh database on the throwaway Postgres."""
    database = f"hr_{uuid.uuid4().hex[:8]}"
    postgres.createdb(database)
    connection = psycopg2.connect(f"postgresql://postgres:pw@127.0.0.1:{postgres.port}/{database}")
    yield connection
    connection.close()


@pytest.fixture
def loaded(conn):
    source.load(conn, generate())
    return conn


def _query(conn, query, params=None):
    with conn, conn.cursor() as cur:
        cur.execute(query, params)
        return cur.fetchall()


def _all_rows(conn):
    return [_query(conn, f"SELECT * FROM {table} ORDER BY 1") for table in source.TABLES]


def test_load_creates_and_fills_tables(loaded):
    """Loading gives 21, 200 and 212 rows."""
    counts = [_query(loaded, f"SELECT count(*) FROM {table}")[0][0] for table in source.TABLES]
    assert counts == [21, 200, 212]


def test_load_refuses_filled_tables(loaded):
    """A second load fails and tells to run reset first."""
    with pytest.raises(source.SourceStateError, match="run reset first"):
        source.load(loaded, generate())
    assert _query(loaded, "SELECT count(*) FROM contract")[0][0] == 212


def test_reset_then_init_gives_same_rows(loaded):
    """Load, drop and load again give the same rows."""
    before = _all_rows(loaded)
    source.drop_tables(loaded)
    source.load(loaded, generate())
    assert _all_rows(loaded) == before


def test_drop_tables_on_empty_source(conn):
    """Dropping on an empty source succeeds, also twice."""
    source.drop_tables(conn)
    source.drop_tables(conn)
    assert _query(conn, "SELECT to_regclass('contract')") == [(None,)]


def test_mutate_fte_sets_one_and_now(loaded):
    """The mutation sets fte 1.0 and a fresh mutatiedatum on 100042-1."""
    source.mutate_fte(loaded)
    [(fte, mutated)] = _query(loaded, "SELECT fte, mutatiedatum FROM contract WHERE contract_id = '100042-1'")
    assert fte == Decimal("1.0")
    assert mutated > datetime(2026, 11, 30, tzinfo=UTC)


def test_mutate_fte_twice_fails(loaded):
    """A second mutation fails, because the fte is no longer 0.6."""
    source.mutate_fte(loaded)
    with pytest.raises(source.SourceStateError, match="100042-1"):
        source.mutate_fte(loaded)


def test_mutate_fte_without_init_fails(conn):
    """The mutation on an empty source tells to run init first."""
    with pytest.raises(source.SourceStateError, match="run init first"):
        source.mutate_fte(conn)


def test_inject_bad_adds_three_rows(loaded):
    """Injecting adds the three bad contracts with a fresh mutatiedatum."""
    source.inject_bad(loaded)
    rows = _query(
        loaded,
        "SELECT contract_id, fte, einddatum < startdatum, kostenplaats, mutatiedatum > '2026-11-30'"
        " FROM contract WHERE contract_id LIKE '%%-9' ORDER BY 1",
    )
    assert [row[0] for row in rows] == ["100017-9", "100063-9", "100121-9"]
    assert rows[0][1] is None
    assert rows[1][2] is True
    assert rows[2][3] == "9999"
    assert all(row[4] for row in rows)


def test_inject_bad_twice_fails(loaded):
    """A second injection fails and names the existing rows."""
    source.inject_bad(loaded)
    with pytest.raises(source.SourceStateError, match="100017-9"):
        source.inject_bad(loaded)


def test_fix_bad_repairs_three_rows(loaded):
    """Fixing gives the three contracts an fte, a later end and the unit's cost centre."""
    source.inject_bad(loaded)
    source.fix_bad(loaded)
    rows = _query(
        loaded,
        "SELECT c.fte, c.einddatum >= c.startdatum OR c.einddatum IS NULL, c.kostenplaats = o.kostenplaats"
        " FROM contract c JOIN organisation_unit o USING (org_unit_id) WHERE contract_id LIKE '%%-9' ORDER BY 1",
    )
    assert len(rows) == 3
    assert all(fte is not None and ends_after and own_centre for fte, ends_after, own_centre in rows)


def test_fix_bad_without_inject_fails(loaded):
    """Fixing before injecting fails and names the missing row."""
    with pytest.raises(source.SourceStateError, match="100017-9"):
        source.fix_bad(loaded)


def test_fix_bad_twice_fails_without_change(loaded):
    """A second fix fails without a change, because the rows are already fixed."""
    source.inject_bad(loaded)
    source.fix_bad(loaded)
    before = _all_rows(loaded)
    with pytest.raises(source.SourceStateError, match="injected state"):
        source.fix_bad(loaded)
    assert _all_rows(loaded) == before
