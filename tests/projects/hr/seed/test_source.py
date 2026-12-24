import uuid
from contextlib import closing
from datetime import UTC, datetime
from decimal import Decimal

import psycopg2
import pytest
from psycopg2 import sql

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


def test_load_if_empty_loads_once(conn):
    """A second call leaves the rows of the first call."""
    assert source.load_if_empty(conn, generate()) is True
    before = _all_rows(conn)
    assert source.load_if_empty(conn, generate()) is False
    assert _all_rows(conn) == before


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


def _audit(conn, tables):
    """Log every insert, update and delete on ``tables`` into the table ``audit``, in order."""
    with conn, conn.cursor() as cur:
        cur.execute("CREATE TABLE audit (id serial, tbl text, op text, row jsonb)")
        cur.execute(
            "CREATE FUNCTION log_change() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN"
            " INSERT INTO audit (tbl, op, row) VALUES (TG_TABLE_NAME, TG_OP,"
            " to_jsonb(CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END)); RETURN NULL; END $$"
        )
        for table in tables:
            cur.execute(
                f"CREATE TRIGGER audit AFTER INSERT OR UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION log_change()"
            )


def test_drop_tables_deletes_rows_first(loaded):
    """Every row is deleted before the drop, so that logical replication sends a delete for it."""
    _audit(loaded, source.TABLES)

    source.drop_tables(loaded)

    assert _query(loaded, "SELECT op, count(*) FROM audit GROUP BY op") == [("DELETE", 433)]


def test_cdc_demo_inserts_updates_deletes(loaded):
    """The demo inserts, updates and deletes employee 999001 with an old mutatiedatum."""
    _audit(loaded, ["employee"])

    source.cdc_demo(loaded)

    changes = _query(
        loaded, "SELECT op, row->>'employee_id', row->>'achternaam', row->>'mutatiedatum' FROM audit ORDER BY id"
    )
    assert [(op, key) for op, key, _, _ in changes] == [
        ("INSERT", "999001"),
        ("UPDATE", "999001"),
        ("DELETE", "999001"),
    ]
    assert changes[0][2] != changes[1][2]
    assert {row[3] for row in changes} == {"2000-01-01T00:00:00+00:00"}
    assert _query(loaded, "SELECT count(*) FROM employee")[0][0] == 200


def test_cdc_demo_twice_succeeds(loaded):
    """The demo leaves no row behind, so it runs again."""
    source.cdc_demo(loaded)
    source.cdc_demo(loaded)
    assert _query(loaded, "SELECT count(*) FROM employee WHERE employee_id = '999001'")[0][0] == 0


def test_cdc_demo_without_init_fails(conn):
    """Without the employee table the demo fails and tells to run init."""
    with pytest.raises(source.SourceStateError, match="run init first"):
        source.cdc_demo(conn)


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


def test_cdc_update_keeps_mutatiedatum(loaded):
    """cdc-update changes only the surname of 100050."""
    select = "SELECT mutatiedatum FROM employee WHERE employee_id = %s"
    before = _query(loaded, select, (source.CDC_STEP_EMPLOYEE_ID,))
    source.cdc_update(loaded)
    after = _query(
        loaded,
        "SELECT achternaam, mutatiedatum FROM employee WHERE employee_id = %s",
        (source.CDC_STEP_EMPLOYEE_ID,),
    )
    assert after == [(source.CDC_STEP_SURNAME, before[0][0])]


def test_cdc_update_twice_fails(loaded):
    """A second cdc-update finds the new surname and fails."""
    source.cdc_update(loaded)
    with pytest.raises(source.SourceStateError, match=source.CDC_STEP_SURNAME):
        source.cdc_update(loaded)


def test_cdc_update_without_init_fails(conn):
    """cdc-update without init fails and tells to run init first."""
    with pytest.raises(source.SourceStateError, match="run init first"):
        source.cdc_update(conn)


def test_cdc_toggle_changes_surname_each_run(loaded):
    """Each run gives employee 100050 another surname and changes nothing else."""
    select = "SELECT achternaam FROM employee WHERE employee_id = '100050'"
    others = "SELECT * FROM employee WHERE employee_id <> '100050' ORDER BY 1"
    before = _query(loaded, others)
    mutated = _query(loaded, "SELECT mutatiedatum FROM employee WHERE employee_id = '100050'")
    surnames = [_query(loaded, select)[0][0]]
    for _ in range(3):
        source.cdc_toggle(loaded)
        surnames.append(_query(loaded, select)[0][0])
    assert surnames[1:] == ["Hofstra", "Postma", "Hofstra"]
    assert surnames[0] != surnames[1]
    assert _query(loaded, others) == before
    assert _query(loaded, "SELECT mutatiedatum FROM employee WHERE employee_id = '100050'") == mutated


def test_cdc_toggle_keeps_cdc_update_usable(loaded):
    """The demo step cdc-update still works after a toggle, and the toggle works after it."""
    source.cdc_toggle(loaded)
    source.cdc_update(loaded)
    source.cdc_toggle(loaded)
    assert _query(loaded, "SELECT achternaam FROM employee WHERE employee_id = '100050'") == [("Hofstra",)]


def test_cdc_toggle_without_employee_fails(loaded):
    """Without the employee there is no change, so the toggle fails."""
    source.cdc_delete(loaded)
    with pytest.raises(source.SourceStateError, match="100050"):
        source.cdc_toggle(loaded)


def test_cdc_toggle_without_init_fails(conn):
    """cdc-toggle without init fails and tells to run init first."""
    with pytest.raises(source.SourceStateError, match="run init first"):
        source.cdc_toggle(conn)


def test_cdc_delete_keeps_the_contract(loaded):
    """cdc-delete removes the employee and leaves contract 100050-1."""
    before = {table: _query(loaded, f"SELECT * FROM {table} ORDER BY 1") for table in ("organisation_unit", "contract")}
    source.cdc_delete(loaded)
    after = {table: _query(loaded, f"SELECT * FROM {table} ORDER BY 1") for table in ("organisation_unit", "contract")}
    assert after == before
    assert _query(loaded, "SELECT count(*) FROM employee")[0][0] == 199
    assert _query(loaded, "SELECT count(*) FROM employee WHERE employee_id = %s", (source.CDC_STEP_EMPLOYEE_ID,)) == [
        (0,)
    ]


def test_cdc_delete_twice_fails(loaded):
    """A second cdc-delete finds no employee and fails."""
    source.cdc_delete(loaded)
    with pytest.raises(source.SourceStateError, match=source.CDC_STEP_EMPLOYEE_ID):
        source.cdc_delete(loaded)


def test_cdc_delete_without_contract_fails(loaded):
    """cdc-delete fails when contract 100050-1 is missing."""
    with loaded, loaded.cursor() as cur:
        cur.execute("DELETE FROM contract WHERE contract_id = %s", (source.CDC_STEP_CONTRACT_ID,))
    with pytest.raises(source.SourceStateError, match=source.CDC_STEP_CONTRACT_ID):
        source.cdc_delete(loaded)


@pytest.fixture
def cdc_role(loaded):
    """Make the role hr_cdc with a synthetic password on a loaded source that PUBLIC cannot use."""
    with loaded, loaded.cursor() as cur:
        cur.execute("CREATE ROLE hr_cdc LOGIN REPLICATION PASSWORD 'synthetic'")
        cur.execute("SELECT current_database()")
        database = sql.Identifier(cur.fetchone()[0])
        cur.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(database))
        cur.execute("REVOKE USAGE ON SCHEMA public FROM PUBLIC")
    yield loaded
    loaded.rollback()
    with loaded, loaded.cursor() as cur:
        cur.execute("DROP OWNED BY hr_cdc")
        cur.execute("DROP ROLE hr_cdc")


def _publication(conn):
    return _query(
        conn,
        "SELECT p.oid, t.tablename FROM pg_publication p JOIN pg_publication_tables t USING (pubname)"
        " WHERE p.pubname = 'hr_cdc' ORDER BY t.tablename",
    )


def test_cdc_publication_lists_source_tables(conn, cdc_role):
    """The publication hr_cdc holds exactly organisation_unit, employee and contract."""
    source.ensure_cdc_publication(conn)
    assert [table for _, table in _publication(conn)] == ["contract", "employee", "organisation_unit"]


def test_cdc_publication_is_idempotent(conn, cdc_role):
    """A second run changes nothing and raises nothing."""
    source.ensure_cdc_publication(conn)
    before = _publication(conn)
    source.ensure_cdc_publication(conn)
    assert _publication(conn) == before


def test_cdc_role_can_read_source(conn, cdc_role, postgres):
    """hr_cdc can connect to the source database and select from employee."""
    source.ensure_cdc_publication(conn)
    dsn = f"postgresql://hr_cdc:synthetic@127.0.0.1:{postgres.port}/{conn.info.dbname}"
    with closing(psycopg2.connect(dsn)) as reader:
        for table in source.TABLES:
            assert _query(reader, f"SELECT count(*) FROM {table}")[0][0] > 0


def test_cdc_publication_needs_role(conn):
    """Without role hr_cdc the command raises SourceStateError naming padc-apply."""
    source.load(conn, generate())
    with pytest.raises(source.SourceStateError, match="role hr_cdc does not exist, run just padc-apply dev"):
        source.ensure_cdc_publication(conn)
