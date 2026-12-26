"""Film the integration layer on dev in stages, while the managed Kafka is on."""

import sys
from collections.abc import Sequence
from functools import partial
from pathlib import Path

from film import FilmSegment
from install_plan import cut_scene
from integration_plan import (
    HEADING,
    INTEGRATION_SCENES,
    Delivery,
    closing_page,
    delivery_table,
    event_table,
    git_revision,
    parse_delivery,
    parse_event,
    release_table,
    workload_table,
)
from pydantic import Field
from record import SystemClock
from record_platform import browser_context
from recording_plan import RECORDING_LIMIT_SECONDS, title_page
from secret_guard import read_env_file
from stage_recorder import (
    Command,
    PreparedStage,
    StagedVideo,
    StageFilm,
    StageSettings,
    Studio,
    film_page,
    film_terminal,
    open_stage,
    run_command,
    run_stages,
)

from stack import Clock

ENVIRONMENT = "dev"
# The chain runs every ten minutes, and `padd-uc3-check` waits at most 20 minutes for the file.
RECIPE_TIMEOUT_SECONDS = 1500
UC3_COMMAND = ("just", "padd-uc3-check", ENVIRONMENT)
SOAP_COMMAND = ("just", "padd-soap-send", ENVIRONMENT)
KUBECTL_TIMEOUT = "--request-timeout=10s"
SCENES = {scene.key: scene for scene in INTEGRATION_SCENES}


class IntegrationSettings(StageSettings):
    """Settings of the video, read from the environment.

    Attributes:
        platform_dir: Folder with the secrets and the kubeconfig of dev.
    """

    platform_dir: Path = Field(default_factory=lambda: Path.home() / ".config/platform")


class IntegrationFilm:
    """Films each stage of the integration layer."""

    def __init__(self, kubeconfig: Path, command: Command, recipe: Command, clock: Clock) -> None:
        """Store the kubeconfig of the integration cluster, both functions that run a program, and the clock."""
        self._kubeconfig = kubeconfig
        self._command = command
        self._recipe = recipe
        self._clock = clock

    def rollout(self, studio: Studio) -> list[FilmSegment]:
        """Film the title page, the releases of Flux and the programs of the chain."""
        revision = git_revision(self._kubectl("flux-system", "kustomization", "apps"))
        releases = release_table(self._kubectl("integration", "helmreleases"), revision)
        workloads = workload_table(self._kubectl("integration", "deployments"))
        stage = open_stage(studio, browser_context(studio.browser))
        return [
            *film_page(stage, SCENES["title"], title_page(studio.meta, HEADING)),
            *film_terminal(
                stage, SCENES["releases"], ("kubectl get helmreleases", releases), "releases: Flux applied git"
            ),
            *film_terminal(
                stage, SCENES["workloads"], ("kubectl get deployments", workloads), "workloads: every pod is ready"
            ),
        ]

    def uc3(self) -> StageFilm:
        """Change the HR source, wait for the file, and return the function that films the result."""
        log, seconds = self._timed(UC3_COMMAND)
        return partial(self._film_uc3, parse_delivery(log), seconds)

    def soap(self) -> StageFilm:
        """Send the SOAP message, wait for the event, and return the function that films the result."""
        log, seconds = self._timed(SOAP_COMMAND)
        return partial(self._film_soap, event_table(parse_event(log)), seconds)

    def _film_uc3(self, delivery: Delivery, seconds: float, studio: Studio) -> list[FilmSegment]:
        stage = open_stage(studio, browser_context(studio.browser))
        scene = cut_scene(SCENES["uc3"], seconds)
        check = f"uc3: a new file with {delivery.lines} lines after {seconds:.0f} s"
        return film_terminal(stage, scene, (" ".join(UC3_COMMAND), delivery_table(delivery)), check)

    def _film_soap(self, table: str, seconds: float, studio: Studio) -> list[FilmSegment]:
        stage = open_stage(studio, browser_context(studio.browser))
        scene = cut_scene(SCENES["soap"], seconds)
        return [
            *film_terminal(stage, scene, (" ".join(SOAP_COMMAND), table), f"soap: a new message after {seconds:.0f} s"),
            *film_page(stage, SCENES["closing"], closing_page()),
        ]

    def _timed(self, argv: Sequence[str]) -> tuple[str, float]:
        started = self._clock.monotonic()
        return self._recipe(argv), self._clock.monotonic() - started

    def _kubectl(self, namespace: str, *what: str) -> str:
        options = [f"--kubeconfig={self._kubeconfig}", KUBECTL_TIMEOUT, f"--namespace={namespace}"]
        return self._command(["kubectl", *options, "get", *what, "-o", "json"])


def integration_video() -> StagedVideo:
    """Read the settings and describe the video.

    Raises:
        ValidationError: A setting has a wrong value.
        FileNotFoundError: The secrets file is missing.
    """
    settings = IntegrationSettings()
    kubeconfig = settings.platform_dir / f"kubeconfig-padd-{ENVIRONMENT}.yaml"
    recipe = partial(run_command, timeout_seconds=RECIPE_TIMEOUT_SECONDS)
    film = IntegrationFilm(kubeconfig, run_command, recipe, SystemClock())
    return StagedVideo(
        name="video-7-integratielaag",
        environment="OVHcloud, omgeving dev",
        limit_seconds=RECORDING_LIMIT_SECONDS,
        output_root=settings.output_root,
        known=read_env_file(settings.platform_dir / f"ovhcloud-{ENVIRONMENT}.secrets"),
        stages={
            "rollout": film.rollout,
            "uc3": PreparedStage(film.uc3),
            "soap": PreparedStage(film.soap),
        },
    )


if __name__ == "__main__":
    sys.exit(run_stages(sys.argv[1:], integration_video))
