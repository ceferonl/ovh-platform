"""Pick the runner of the target: `docker exec` for Compose, `kubectl exec` for Kubernetes."""

from collections.abc import Mapping, Sequence
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

from stack import API_CONTAINER, DAGSTER_CONTAINER, Runner, StackError, command_runner, docker_runner

KUBERNETES_WORKLOADS: Mapping[str, str] = {
    DAGSTER_CONTAINER: "deploy/srdp-dagster-user-deployments-hr",
    API_CONTAINER: "deploy/api",
}


class TargetSettings(BaseSettings):
    """Target of the test set, read from the environment.

    Attributes:
        target: Stack that the checks run against.
        namespace: Kubernetes namespace of the SRDP release.
        gateway_url: Base URL of a gateway without a public host, such as a local port-forward.
    """

    model_config = SettingsConfigDict(env_prefix="SRDP_TESTSET_")

    target: Literal["compose", "kubernetes"] = "compose"
    namespace: str = "srdp"
    gateway_url: str | None = None

    def gateway_base(self, domain: str) -> str:
        """Return the base URL of the gateway.

        Args:
            domain: Domain of the stack.

        Returns:
            `gateway_url` when it is set, otherwise the public host of the domain.
        """
        return self.gateway_url or f"https://gateway.{domain}"


def kubectl_argv(docker_argv: Sequence[str], namespace: str) -> list[str]:
    """Translate a `docker exec` argv into a `kubectl exec` argv.

    Args:
        docker_argv: Argv after `docker`, as `["exec", "-i"?, container, *command]`.
        namespace: Kubernetes namespace of the workload.

    Returns:
        The argv after `kubectl`.

    Raises:
        StackError: The call is not `docker exec` or the container has no workload.
    """
    if not docker_argv or docker_argv[0] != "exec":
        msg = f"cannot run docker {docker_argv[0] if docker_argv else ''} on kubernetes"
        raise StackError(msg)
    rest = list(docker_argv[1:])
    stdin_flag = ["-i"] if rest[:1] == ["-i"] else []
    container, *command = rest[len(stdin_flag) :]
    workload = KUBERNETES_WORKLOADS.get(container)
    if workload is None:
        msg = f"container {container} has no workload on kubernetes"
        raise StackError(msg)
    return ["-n", namespace, "exec", *stdin_flag, workload, "--", *command]


def kubectl_runner(namespace: str, timeout_seconds: float = 120) -> Runner:
    """Build a runner that turns `docker exec` calls into `kubectl exec` calls.

    Args:
        namespace: Kubernetes namespace of the workloads.
        timeout_seconds: Time limit of one call.

    Returns:
        A function with the signature of `docker_runner`.
    """
    run = command_runner("kubectl", timeout_seconds)

    def run_kubectl(argv: Sequence[str], stdin: bytes | None) -> bytes:
        return run(kubectl_argv(argv, namespace), stdin)

    return run_kubectl


def target_runner(settings: TargetSettings) -> Runner:
    """Build the runner of the configured target.

    Args:
        settings: Target settings.

    Returns:
        The Docker runner for `compose`, the kubectl runner for `kubernetes`.
    """
    if settings.target == "kubernetes":
        return kubectl_runner(settings.namespace)
    return docker_runner()
