"""Offline tests for the runner per target in `e2e/targets.py`."""

import pytest

from stack import API_CONTAINER, DAGSTER_CONTAINER, CommandError, StackError
from targets import KUBERNETES_WORKLOADS, TargetSettings, kubectl_argv


def test_kubectl_argv_maps_exec() -> None:
    """A docker exec with -i becomes kubectl exec on the workload."""
    argv = ["exec", "-i", DAGSTER_CONTAINER, "python", "-c", "x"]
    assert kubectl_argv(argv, "srdp") == [
        "-n",
        "srdp",
        "exec",
        "-i",
        KUBERNETES_WORKLOADS[DAGSTER_CONTAINER],
        "--",
        "python",
        "-c",
        "x",
    ]


def test_kubectl_argv_without_stdin() -> None:
    """A docker exec without -i gets no -i."""
    assert kubectl_argv(["exec", API_CONTAINER, "python"], "ns") == [
        "-n",
        "ns",
        "exec",
        KUBERNETES_WORKLOADS[API_CONTAINER],
        "--",
        "python",
    ]


def test_kubectl_argv_unknown_container() -> None:
    """A container without a workload raises StackError with its name."""
    with pytest.raises(StackError, match="srdp-gold-event-listener"):
        kubectl_argv(["exec", "srdp-gold-event-listener", "python"], "srdp")


def test_kubectl_argv_rejects_non_exec() -> None:
    """Only docker exec can be translated."""
    with pytest.raises(StackError, match="compose"):
        kubectl_argv(["compose", "run", "soap-stub"], "srdp")


def test_target_defaults_to_compose(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without SRDP_TESTSET_TARGET the target is compose."""
    monkeypatch.delenv("SRDP_TESTSET_TARGET", raising=False)
    assert TargetSettings().target == "compose"


def test_command_error_names_program() -> None:
    """CommandError names the program it ran."""
    assert str(CommandError(["get", "pods"], 1, "kubectl")) == "kubectl get pods exited with 1"


def test_gateway_url_defaults_to_the_public_host(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without SRDP_TESTSET_GATEWAY_URL the gateway is the public host of the domain."""
    monkeypatch.delenv("SRDP_TESTSET_GATEWAY_URL", raising=False)
    assert TargetSettings().gateway_base("x.example") == "https://gateway.x.example"


def test_gateway_url_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """SRDP_TESTSET_GATEWAY_URL replaces the public host."""
    monkeypatch.setenv("SRDP_TESTSET_GATEWAY_URL", "http://127.0.0.1:18082")
    assert TargetSettings().gateway_base("x.example") == "http://127.0.0.1:18082"
