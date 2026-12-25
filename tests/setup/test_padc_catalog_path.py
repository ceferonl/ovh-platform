"""Tests for the check and the change of the data path in the DuckLake catalog."""

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field

import pytest

from srdp.setup.padc_catalog_path import PathRow, check, find_absolute, next_data_path, set_data_path

OLD, NEW = "s3://old/dev/", "s3://new/dev/"


@dataclass
class FakeCursor:
    """Catalog double: the stored data paths and the path rows of each table."""

    stored: list[str]
    paths: dict[str, list[tuple[str, bool]]] = field(default_factory=dict)
    updates: list[Sequence[str]] = field(default_factory=list)
    rowcount: int = -1
    result: list[tuple[str | bool, ...]] = field(default_factory=list)

    def execute(self, query: str, params: Sequence[str] = ()) -> None:
        """Answer a select, or apply an update of the data path."""
        if query.startswith("UPDATE"):
            self.updates.append(params)
            value, _key = params
            self.rowcount = len(self.stored)
            self.stored = [value for _ in self.stored]
        elif "ducklake_metadata" in query:
            self.result = [(value,) for value in self.stored]
        else:
            self.result = list(self.paths.get(query.rsplit(maxsplit=1)[-1], []))

    def fetchall(self) -> list[tuple[str | bool, ...]]:
        """Return the rows of the last select."""
        return self.result


def test_find_absolute_names_every_row() -> None:
    rows = [
        PathRow("ducklake_data_file", "x.parquet", relative=True),
        PathRow("ducklake_files_scheduled_for_deletion", "s3://old/y", relative=False),
    ]
    assert find_absolute(rows) == ["ducklake_files_scheduled_for_deletion: s3://old/y"]


@pytest.mark.parametrize(("stored", "expected"), [(OLD, NEW), (NEW, None)])
def test_next_data_path(stored: str, expected: str | None) -> None:
    assert next_data_path(stored, OLD, NEW) == expected


def test_next_data_path_refuses_unknown() -> None:
    with pytest.raises(ValueError, match="s3://other/"):
        next_data_path("s3://other/", OLD, NEW)


def test_next_data_path_needs_end_slash() -> None:
    """DuckLake puts the schema path directly after the data path."""
    with pytest.raises(ValueError, match="must end in /"):
        next_data_path(OLD, OLD, "s3://new/dev")


def test_check_prints_stored_path(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    assert check(FakeCursor([OLD])) == OLD
    assert f"data_path: {OLD}" in caplog.messages


@pytest.mark.parametrize(
    "table",
    [
        "ducklake_schema",
        "ducklake_table",
        "ducklake_data_file",
        "ducklake_delete_file",
        "ducklake_files_scheduled_for_deletion",
    ],
)
def test_check_refuses_absolute_path(table: str) -> None:
    cursor = FakeCursor([OLD], {table: [("s3://old/dev/x", False)]})
    with pytest.raises(ValueError, match=f"{table}: s3://old/dev/x"):
        check(cursor)


@pytest.mark.parametrize("stored", [[], [OLD, OLD]])
def test_check_needs_one_data_path(stored: list[str]) -> None:
    with pytest.raises(RuntimeError, match="one data_path row"):
        check(FakeCursor(stored))


def test_set_updates_once() -> None:
    """The second run changes nothing."""
    cursor = FakeCursor([OLD])
    set_data_path(cursor, OLD, NEW)
    set_data_path(cursor, OLD, NEW)
    assert cursor.stored == [NEW]
    assert cursor.updates == [[NEW, "data_path"]]


def test_set_refuses_absolute_path() -> None:
    cursor = FakeCursor([OLD], {"ducklake_data_file": [("s3://old/dev/x", False)]})
    with pytest.raises(ValueError, match="absolute"):
        set_data_path(cursor, OLD, NEW)
    assert cursor.updates == []
