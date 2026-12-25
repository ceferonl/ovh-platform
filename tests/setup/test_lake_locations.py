"""Tests for the check that DuckLake and the Iceberg warehouse do not share a place."""

import pytest

from srdp.setup.lake_locations import LakeLocations, S3Location, check_lake_locations

# Each case: DuckLake bucket and prefix, Iceberg bucket and prefix. The chart test uses them too.
OVERLAPPING = [
    ("lake", "compose", "lake", "compose"),
    ("lake", "compose", "lake", "/compose/"),
    ("lake", "", "lake", "iceberg"),
    ("lake", "ducklake", "lake", ""),
    ("lake", "", "lake", ""),
    ("lake", "a", "lake", "a/b"),
    ("lake", "a/b/c", "lake", "a/b"),
]
SEPARATE = [
    ("ducklake", "compose", "iceberg", "compose"),
    ("ducklake", "", "iceberg", ""),
    ("lake", "compose", "lake", "compose2"),
    ("lake", "compose2", "lake", "compose"),
    ("lake", "a/b", "lake", "a/c"),
    ("lake", "b", "lake", "a/b"),
]
VARIABLES = ("DUCKLAKE_S3_BUCKET", "DUCKLAKE_S3_PREFIX", "ICEBERG_S3_BUCKET", "ICEBERG_S3_PREFIX")


@pytest.fixture
def locations(monkeypatch: pytest.MonkeyPatch) -> "type[LakeLocations]":
    """The settings class, without any lake setting of the host."""
    for name in ("DUCKLAKE_STORAGE_BACKEND", *VARIABLES):
        monkeypatch.delenv(name, raising=False)
    return LakeLocations


def use(monkeypatch: pytest.MonkeyPatch, case: tuple[str, ...], backend: str = "s3") -> None:
    """Set the environment of a deploy with these two places."""
    monkeypatch.setenv("DUCKLAKE_STORAGE_BACKEND", backend)
    for name, value in zip(VARIABLES, case, strict=True):
        monkeypatch.setenv(name, value)


@pytest.mark.parametrize("case", OVERLAPPING)
def test_overlap_is_refused(
    monkeypatch: pytest.MonkeyPatch, locations: type[LakeLocations], case: tuple[str, ...]
) -> None:
    """One bucket with an equal or a parent prefix fails, and the message names the settings of both."""
    use(monkeypatch, case)

    with pytest.raises(ValueError, match="another bucket or prefix") as exc:
        check_lake_locations(locations())

    assert all(name in str(exc.value) for name in VARIABLES)


@pytest.mark.parametrize("case", SEPARATE)
def test_separate_places_pass(
    monkeypatch: pytest.MonkeyPatch, locations: type[LakeLocations], case: tuple[str, ...]
) -> None:
    """Another bucket or a sibling prefix passes, also when one name starts with the other."""
    use(monkeypatch, case)

    check_lake_locations(locations())


def test_local_ducklake_has_no_bucket(monkeypatch: pytest.MonkeyPatch, locations: type[LakeLocations]) -> None:
    """DuckLake on local files cannot overlap, whatever the unused S3 settings say."""
    use(monkeypatch, OVERLAPPING[0], backend="local")

    check_lake_locations(locations())


def test_no_iceberg_bucket_passes(monkeypatch: pytest.MonkeyPatch, locations: type[LakeLocations]) -> None:
    """Without an Iceberg bucket, as in a chart without Lakekeeper, DuckLake may use its whole bucket."""
    use(monkeypatch, ("lake", "", "", ""))

    check_lake_locations(locations())


def test_location_shows_as_uri() -> None:
    """A location reads as the root that DuckDB uses."""
    assert [str(S3Location("lake", prefix)) for prefix in ("", "/a/b/")] == ["s3://lake/", "s3://lake/a/b/"]
