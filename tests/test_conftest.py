"""Tests of the shared fixtures in tests/conftest.py."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tests.conftest import Postgres


def test_cluster_has_its_own_container(postgres: "Postgres", postgres_cluster: "Postgres") -> None:
    """postgres_cluster starts a container apart from the shared session one."""
    assert postgres_cluster.name != postgres.name
    assert postgres_cluster.port != postgres.port
