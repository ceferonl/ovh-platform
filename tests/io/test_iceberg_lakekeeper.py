"""Writes, versions and drops of ``IcebergCatalog`` on a real Lakekeeper, see ``just iceberg-probe-test``."""

import threading
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

import duckdb
import polars as pl
import pytest
from polars.testing import assert_frame_equal

from srdp.io.iceberg import IcebergCatalog, LakeRegisterError

if TYPE_CHECKING:
    from tests.lakekeeper import IcebergLake

pytestmark = pytest.mark.lakekeeper

ORDERS = "ducklake.silver.orders"
REGISTER = 'ducklake._lake."silver__orders"'


@pytest.fixture
def conn(iceberg_lake: "IcebergLake"):
    """A connection of the writer."""
    with iceberg_lake.writer.connect(writer=True) as connection:
        yield connection


def _write(lake: "IcebergLake", conn: duckdb.DuckDBPyConnection, frame: pl.DataFrame, ref: str = ORDERS) -> None:
    """Write a frame the way the IO manager does."""
    lake.writer.ensure_schema(conn, ref.split(".")[1])
    conn.register("_data", frame)
    lake.writer.replace_table(conn, ref, "_data")


def _rows(conn: duckdb.DuckDBPyConnection, version: int | None = None) -> list[tuple]:
    at = "" if version is None else f" AT (VERSION => {version})"
    return conn.execute(f"SELECT * FROM {ORDERS}{at} ORDER BY ALL").fetchall()


def _columns(conn: duckdb.DuckDBPyConnection) -> dict[str, str]:
    return {name: kind for name, kind, *_ in conn.execute(f"DESCRIBE {ORDERS}").fetchall()}


def _snapshots(conn: duckdb.DuckDBPyConnection) -> list[int]:
    """Return every snapshot of the table, newest first."""
    query = f"SELECT snapshot_id FROM iceberg_snapshots({ORDERS}) ORDER BY sequence_number DESC"
    return [snapshot for (snapshot,) in conn.execute(query).fetchall()]


def _versions(catalog: IcebergCatalog, conn: duckdb.DuckDBPyConnection, limit: int = 10) -> list[int]:
    return [version.snapshot_id for version in catalog.table_versions(conn, "silver", "orders", limit)]


# Versions


def test_reader_reads_the_versions(iceberg_lake, conn):
    """The reader gets one version per write, newest first, up to the limit, and can read each of them."""
    started = datetime.now(UTC)
    for order_id in (1, 2, 3):
        _write(iceberg_lake, conn, pl.DataFrame({"id": [order_id]}))

    with iceberg_lake.reader.connect() as reader:
        versions = iceberg_lake.reader.table_versions(reader, "silver", "orders", 10)
        assert [_rows(reader, version.snapshot_id) for version in versions] == [[(3,)], [(2,)], [(1,)]]
        assert _versions(iceberg_lake.reader, reader, limit=2) == [version.snapshot_id for version in versions[:2]]
    assert started < versions[0].snapshot_time < started + timedelta(minutes=5)
    # The first write gives one snapshot, and each overwrite two.
    assert len(_snapshots(conn)) == 5


def test_no_register_gives_no_versions(iceberg_lake):
    """A table that nobody wrote has no versions, also before the schema _lake exists."""
    with iceberg_lake.reader.connect() as reader:
        assert _versions(iceberg_lake.reader, reader) == []


def test_refused_read_is_not_empty(iceberg_lake, conn):
    """A reader whose S3 key is refused gets the error, not an empty list of versions."""
    _write(iceberg_lake, conn, pl.DataFrame({"id": [1]}))
    reader = iceberg_lake.reader
    refused = IcebergCatalog(reader._settings, reader._s3.model_copy(update={"key_id": "GK" + "0" * 24}))

    with refused.connect() as connection, pytest.raises(duckdb.HTTPException, match="403"):
        _versions(refused, connection)


def test_empty_over_empty_adds_no_version(iceberg_lake, conn):
    """An overwrite without a new snapshot leaves the register as it is."""
    empty = pl.DataFrame(schema={"id": pl.Int64})
    _write(iceberg_lake, conn, empty)
    assert _versions(iceberg_lake.writer, conn) == []  # Iceberg makes no snapshot for a new, empty table.
    _write(iceberg_lake, conn, pl.DataFrame({"id": [1]}))
    _write(iceberg_lake, conn, empty)
    before = _versions(iceberg_lake.writer, conn)

    _write(iceberg_lake, conn, empty)

    assert len(before) == 2
    assert _versions(iceberg_lake.writer, conn) == before
    assert conn.execute(f"SELECT count(*) FROM {REGISTER}").fetchall() == [(2,)]


def test_new_table_starts_a_new_history(iceberg_lake, conn):
    """A table that was dropped by hand gets no versions of its predecessor, whose snapshots are gone."""
    _write(iceberg_lake, conn, pl.DataFrame({"id": [1]}))
    conn.execute(f"DROP TABLE {ORDERS}")

    _write(iceberg_lake, conn, pl.DataFrame({"id": [2]}))

    assert _versions(iceberg_lake.writer, conn) == _snapshots(conn)


def test_failed_register_hides_snapshot(iceberg_lake, conn):
    """A failing register write raises LakeRegisterError and adds no version."""
    _write(iceberg_lake, conn, pl.DataFrame({"id": [1]}))
    before = _versions(iceberg_lake.writer, conn)
    conn.execute(f"ALTER TABLE {REGISTER} RENAME COLUMN recorded_at TO broken")

    with pytest.raises(LakeRegisterError) as error:
        _write(iceberg_lake, conn, pl.DataFrame({"id": [2]}))

    conn.execute(f"ALTER TABLE {REGISTER} RENAME COLUMN broken TO recorded_at")
    assert ORDERS in str(error.value)
    assert str(_snapshots(conn)[0]) in str(error.value)
    assert isinstance(error.value.__cause__, duckdb.Error)
    assert _rows(conn) == [(2,)]
    assert _versions(iceberg_lake.writer, conn) == before


def test_parallel_first_writes(iceberg_lake):
    """Steps that all make the first version of their own table do not fail on the shared schema _lake."""
    tables = [f"t{number}" for number in range(4)]
    barrier = threading.Barrier(len(tables))
    errors: list[Exception] = []

    def write(table: str) -> None:
        with iceberg_lake.writer.connect(writer=True) as connection:
            barrier.wait()
            try:
                _write(iceberg_lake, connection, pl.DataFrame({"id": [1]}), f"ducklake.silver.{table}")
            except duckdb.Error as err:
                errors.append(err)

    threads = [threading.Thread(target=write, args=(table,)) for table in tables]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    with iceberg_lake.reader.connect() as reader:
        assert [len(iceberg_lake.reader.table_versions(reader, "silver", table, 10)) for table in tables] == [1] * 4


# Rights of the reader

NEW_TABLE = "CREATE TABLE ducklake.silver.by_reader (id INTEGER)"
NEW_SCHEMA = "CREATE SCHEMA ducklake.by_reader"
# What the error of Lakekeeper names, and the error of Garage for a key that only reads.
REFUSED_COMMIT = r"(?s)Forbidden_403.*Table action `can_commit` forbidden"
REFUSED_UPLOAD = r"error uploading to 's3://.*HTTP 403 Forbidden"


def _as_reader(lake: "IcebergLake", s3_key: str) -> IcebergCatalog:
    """Return the catalog with the login of the reader, and the S3 key of the reader or the writer."""
    return IcebergCatalog(lake.reader._settings, getattr(lake, s3_key)._s3)


def _schemas(conn: duckdb.DuckDBPyConnection) -> set[str]:
    names = conn.execute("SELECT schema_name FROM duckdb_schemas() WHERE database_name = 'ducklake'")
    return {name for (name,) in names.fetchall()}


@pytest.mark.parametrize(("s3_key", "refused_insert"), [("reader", REFUSED_UPLOAD), ("writer", REFUSED_COMMIT)])
def test_reader_cannot_write_or_drop(iceberg_lake, conn, s3_key, refused_insert):
    """With authorization on, Lakekeeper refuses each change of the reader, also with an S3 key that writes."""
    _write(iceberg_lake, conn, pl.DataFrame({"id": [1]}))
    refusals = {
        f"INSERT INTO {ORDERS} VALUES (2)": refused_insert,
        f"ALTER TABLE {ORDERS} ADD COLUMN extra INTEGER": REFUSED_COMMIT,
        NEW_TABLE: r"Forbidden_403.*`can_create_table` forbidden",
        NEW_SCHEMA: r"Forbidden_403.*`can_create_namespace` forbidden",
        f"DROP TABLE {ORDERS}": r"Forbidden_403.*`can_drop` forbidden",
    }

    with _as_reader(iceberg_lake, s3_key).connect() as reader:
        assert _rows(reader) == [(1,)]
        for statement, refusal in refusals.items():
            with pytest.raises(duckdb.Error, match=refusal):
                reader.execute(statement)

    with iceberg_lake.writer.connect() as after:
        assert _rows(after) == [(1,)]
        assert _columns(after) == {"id": "BIGINT"}
        assert after.execute("SELECT table_name FROM duckdb_tables() WHERE schema_name = 'silver'").fetchall() == [
            ("orders",)
        ]
        assert "by_reader" not in _schemas(after)


def test_reader_writes_without_authorization(iceberg_lake_allowall):
    """With ``allowall`` the login of the reader changes the catalog, and only its S3 key still stops new files."""
    lake = iceberg_lake_allowall
    with lake.writer.connect(writer=True) as conn:
        _write(lake, conn, pl.DataFrame({"id": [1]}))

    with _as_reader(lake, "reader").connect() as reader:
        with pytest.raises(duckdb.HTTPException, match=REFUSED_UPLOAD):
            reader.execute(f"INSERT INTO {ORDERS} VALUES (2)")
        reader.execute(NEW_TABLE)
        reader.execute(NEW_SCHEMA)
    with _as_reader(lake, "writer").connect() as reader:
        reader.execute(f"INSERT INTO {ORDERS} VALUES (2)")

    with lake.writer.connect() as after:
        assert _rows(after) == [(1,), (2,)]
        assert after.execute("SELECT count(*) FROM ducklake.silver.by_reader").fetchall() == [(0,)]
        assert "by_reader" in _schemas(after)
    with _as_reader(lake, "reader").connect() as reader:
        reader.execute(f"DROP TABLE {ORDERS}")
    with lake.writer.connect() as after, pytest.raises(duckdb.CatalogException, match="orders does not exist"):
        _rows(after)


# Overwrites


def test_overwrite_follows_the_schema(iceberg_lake, conn):
    """An overwrite adds, drops, widens and retypes columns, and the old version keeps its own."""
    _write(iceberg_lake, conn, pl.DataFrame({"gone": ["x"], "wide": pl.Series([1], dtype=pl.Int32), "kind": [7]}))

    _write(iceberg_lake, conn, pl.DataFrame({"new": [True], "kind": ["seven"], "wide": [2**40]}))

    assert _columns(conn) == {"wide": "BIGINT", "new": "BOOLEAN", "kind": "VARCHAR"}
    assert conn.execute(f"SELECT new, kind, wide FROM {ORDERS}").fetchall() == [(True, "seven", 2**40)]
    assert _rows(conn, _versions(iceberg_lake.writer, conn)[1]) == [("x", 1, 7)]


@pytest.mark.parametrize(
    ("after", "columns"),
    [
        (pl.DataFrame({"code": ["a"]}), {"code": "VARCHAR"}),
        (pl.DataFrame({"id": ["a"]}), {"id": "VARCHAR"}),
        (pl.DataFrame({"ID": ["a"]}), {"ID": "VARCHAR"}),
    ],
    ids=["other-name", "other-type", "other-case"],
)
def test_overwrite_changes_the_only_column(iceberg_lake, conn, after, columns):
    """A table whose every column changes is never without a column on the way."""
    _write(iceberg_lake, conn, pl.DataFrame({"id": [1]}))

    _write(iceberg_lake, conn, after)

    assert _columns(conn) == columns
    assert _rows(conn) == [("a",)]
    assert _rows(conn, _versions(iceberg_lake.writer, conn)[1]) == [(1,)]


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("SELECT 'x' AS extra, error('source failed')::BIGINT AS id", "source failed"),
        ("SELECT 1::UBIGINT AS id, 'x' AS extra", "UBIGINT"),
        ("SELECT 1 AS id, {'a': 1} AS nested, 'x' AS extra", "Nested Types"),
    ],
    ids=["source-error", "refused-type", "nested-column"],
)
def test_failed_overwrite_keeps_the_table(iceberg_lake, conn, source, message):
    """A failing overwrite undoes its schema change, keeps rows and versions, and leaves a usable connection."""
    _write(iceberg_lake, conn, pl.DataFrame({"id": [1]}))
    before = _versions(iceberg_lake.writer, conn)
    conn.execute(f"CREATE TEMP VIEW broken AS {source}")

    with pytest.raises(duckdb.Error, match=message):
        iceberg_lake.writer.replace_table(conn, ORDERS, "broken")

    assert _columns(conn) == {"id": "BIGINT"}
    assert _rows(conn) == [(1,)]
    assert _versions(iceberg_lake.writer, conn) == before
    _write(iceberg_lake, conn, pl.DataFrame({"id": [2]}))
    assert _rows(conn) == [(2,)]


def test_lost_commit_race_is_raised(iceberg_lake, conn):
    """A commit that loses from another writer raises its own error, and the connection stays usable."""
    _write(iceberg_lake, conn, pl.DataFrame({"id": [1]}))

    def overwrite_first() -> int:
        with iceberg_lake.writer.connect(writer=True) as other:
            other.execute(f"DELETE FROM {ORDERS}")
        return 2

    conn.create_function("overwrite_first", overwrite_first, side_effects=True)
    conn.execute("CREATE TEMP VIEW slow AS SELECT overwrite_first() AS id")

    with pytest.raises(duckdb.TransactionException, match="conflicts with a concurrent commit"):
        iceberg_lake.writer.replace_table(conn, ORDERS, "slow")

    _write(iceberg_lake, conn, pl.DataFrame({"id": [3]}))
    assert _rows(conn) == [(3,)]


def test_hr_types_survive_an_overwrite(iceberg_lake, conn):
    """The column types of the HR assets, nested ones included, come back unchanged after two writes."""
    frame = pl.DataFrame(
        {
            "code": [{"codeType": "identifier", "code": "E1"}],
            "other_codes": [[{"codeType": "abbreviation", "code": "ICT"}]],
            "affiliations": [["employee"]],
            "level": pl.Series([2], dtype=pl.Int32),
            "employees": [3],
            "fte": pl.Series([Decimal("0.8000")], dtype=pl.Decimal(38, 4)),
            "start": [date(2027, 1, 4)],
            "modified_at": [datetime(2026, 11, 5, 9, 30, 0, 123456, tzinfo=UTC)],
            "is_current": [True],
            "name": [None],
        },
        schema_overrides={"name": pl.String},
    )
    _write(iceberg_lake, conn, frame)
    _write(iceberg_lake, conn, frame)

    written = conn.sql(f"SELECT * FROM {ORDERS}").pl()
    assert_frame_equal(written.with_columns(pl.col("modified_at").dt.convert_time_zone("UTC")), frame)


def test_narrow_integers_keep_their_column(iceberg_lake, conn):
    """Iceberg stores a narrow integer wider, also in a struct, and a second write accepts that column."""
    frame = pl.DataFrame(
        {"id": [1], "nested": [{"n": 1}]}, schema={"id": pl.Int16, "nested": pl.Struct({"n": pl.Int8})}
    )
    _write(iceberg_lake, conn, frame)
    _write(iceberg_lake, conn, frame)

    assert _columns(conn) == {"id": "INTEGER", "nested": "STRUCT(n INTEGER)"}
    assert _rows(conn) == [(1, {"n": 1})]


# Reset


def test_drop_schemas_drops_register(iceberg_lake, conn):
    """After drop_schemas, table_versions is empty, and a new table starts a new history."""
    _write(iceberg_lake, conn, pl.DataFrame({"id": [1]}))
    _write(iceberg_lake, conn, pl.DataFrame({"id": [2]}))

    iceberg_lake.writer.drop_schemas(conn, ["silver", "gold"])

    assert _versions(iceberg_lake.writer, conn) == []
    assert conn.execute("SELECT schema_name FROM duckdb_schemas() WHERE database_name = 'ducklake'").fetchall() == []
    _write(iceberg_lake, conn, pl.DataFrame({"id": [3]}))
    [version] = _versions(iceberg_lake.writer, conn)
    assert _rows(conn, version) == [(3,)]


def test_drop_schemas_keeps_other_schemas(iceberg_lake, conn):
    """Only the given schemas go, with the registers of all tables."""
    _write(iceberg_lake, conn, pl.DataFrame({"id": [1]}))
    _write(iceberg_lake, conn, pl.DataFrame({"id": [1]}), "ducklake.gold.orders")

    iceberg_lake.writer.drop_schemas(conn, ["gold"])

    assert _rows(conn) == [(1,)]
    tables = conn.execute("SELECT schema_name, table_name FROM duckdb_tables() WHERE database_name = 'ducklake'")
    assert tables.fetchall() == [("silver", "orders")]


@pytest.mark.parametrize("in_catalog", [True, False])
def test_drop_schemas_removes_dlt_files(iceberg_lake, conn, in_catalog):
    """The files that dlt keeps on the path of a schema go, also when the catalog no longer has that schema."""
    if in_catalog:
        iceberg_lake.writer.ensure_schema(conn, "bronze")
    iceberg_lake.put(
        "bronze/hr_employee/data/1.parquet",
        "bronze/hr_employee/metadata/v1.metadata.json",
        "bronze/_dlt_pipeline_state/1.jsonl",
        "bronze2/hr_employee/data/1.parquet",
        "bronze.txt",
    )

    iceberg_lake.writer.drop_schemas(conn, ["bronze", "silver"])

    assert iceberg_lake.keys("") == ["bronze.txt", "bronze2/hr_employee/data/1.parquet"]


def test_drop_schemas_reports_a_refused_delete(iceberg_lake, conn):
    """A key that may not delete files fails the reset, so nobody takes the old files for gone."""
    iceberg_lake.put("bronze/hr_employee/data/1.parquet")
    writer, reader = iceberg_lake.writer, iceberg_lake.reader
    read_only = IcebergCatalog(writer._settings, reader._s3)

    with pytest.raises(OSError, match="ACCESS_DENIED"):
        read_only.drop_schemas(conn, ["bronze"])
