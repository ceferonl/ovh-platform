import pytest
from pydantic import ValidationError

from srdp.io.lake import LakeSettings, get_lake_catalog, table_ref


def test_lake_format_defaults_to_ducklake(monkeypatch):
    """Without LAKE_FORMAT the format is ducklake."""
    monkeypatch.delenv("LAKE_FORMAT", raising=False)
    assert LakeSettings(_env_file=None).format == "ducklake"


def test_lake_format_rejects_unknown(monkeypatch):
    """LAKE_FORMAT=Iceberg fails with the bad value in the error."""
    monkeypatch.setenv("LAKE_FORMAT", "Iceberg")
    with pytest.raises(ValidationError, match="Iceberg"):
        LakeSettings(_env_file=None)


def test_table_ref_uses_alias():
    """A two-part key maps to ducklake.<schema>.<table>."""
    assert table_ref(["raw", "eu", "orders"]) == "ducklake.raw.eu_orders"


def test_table_ref_defaults_to_main_schema():
    """A one-part key lands in the main schema."""
    assert table_ref(["orders"]) == "ducklake.main.orders"


def test_factory_rejects_iceberg_for_now():
    """The factory raises for iceberg instead of falling back to another format."""
    with pytest.raises(NotImplementedError, match="iceberg"):
        get_lake_catalog(LakeSettings(format="iceberg", _env_file=None))
