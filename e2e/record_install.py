"""Film a fresh installation of the platform on OVHcloud in stages. The recorder only reads."""

import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from film import FilmSegment
from install_plan import (
    ANSWERS_COMMAND,
    APPLY_COMMAND,
    INSTALL_LIMIT_SECONDS,
    INSTALL_SCENES,
    NODES_COMMAND,
    PODS_COMMAND,
    STAGES,
    STATE_COMMAND,
    apply_summary,
    check_answers,
    check_fresh_apply,
    cut_scene,
    install_closing_page,
    install_cut_page,
    install_title_page,
    node_table,
    pod_table,
    state_count,
)
from platform_plan import PlatformCheckError, check_latest_run, latest_run_query
from playwright.sync_api import Page
from pydantic import Field
from recipe_log import read_recipe_run
from record import LOGIN_NAME_FIELD, RUN_SUCCESS_TEXT, SCREEN_TIMEOUT_MS, TOOL_TIMEOUT_SECONDS, Screens, login
from record_platform import HUB_CARD, REPO_ROOT, RING_INSIDE_SCRIPT, RUN_ROW, Stage, browser_context, show
from record_session import LoginError, load_viewer, run_tool
from secret_guard import read_env_file
from stage_recorder import (
    StagedVideo,
    StageSettings,
    Studio,
    film_page,
    film_scene,
    film_terminal,
    open_stage,
    run_stages,
)

from etl.location import CODE_LOCATION_NAME
from srdp.orchestration.chain import CHAIN_JOB_NAME

VIDEO_NAME = "video-4-installatie-ovhcloud"
APPLY_RECIPE = "prod-apply"
NAMESPACE = "srdp"
SCENES = {scene.key: scene for scene in INSTALL_SCENES}

Command = Callable[[Sequence[str]], str]


class InstallSettings(StageSettings):
    """Settings of the installation video, read from the environment.

    Attributes:
        domain: Base domain of the platform. Only the stages `login` and `chain` need it.
        kube_region: Region of the cluster, for the title page.
        kubeconfig: Kubeconfig of the cluster.
        install_logs: Folder with the files `prod-apply.log`, `.start`, `.end` and `.rc`.
        viewer_file: File with the login of `demo-viewer` on this platform, from `just prod-demo-viewer`.
    """

    domain: str = ""
    kube_region: str = "GRA11"
    kubeconfig: Path = REPO_ROOT / "deploy/opentofu/ovhcloud/kubeconfig.yaml"
    install_logs: Path = Field(default_factory=lambda: Path.home() / ".config/platform/ovhcloud-install-logs")
    viewer_file: Path = Field(default_factory=lambda: Path.home() / ".config/platform/ovhcloud/demo-viewer.secrets")


def run_command(argv: Sequence[str]) -> str:
    """Run a program and return its standard output.

    Raises:
        RuntimeError: The program failed. The message holds no output.
    """
    return run_tool(argv, TOOL_TIMEOUT_SECONDS).decode()


class InstallFilm:
    """Films each stage of the installation and checks what it shows."""

    def __init__(self, settings: InstallSettings, command: Command) -> None:
        """Store the settings and the function that runs a program."""
        self._settings = settings
        self._command = command

    def empty(self, studio: Studio) -> list[FilmSegment]:
        """Film the title page and the empty OpenTofu state."""
        count = state_count(self._command(["just", "prod-state-list"]))
        stage = _guest(studio)
        return [
            *film_page(stage, SCENES["title"], install_title_page(studio.meta)),
            *film_terminal(stage, SCENES["state"], (STATE_COMMAND, count), "state: OpenTofu lists no resources"),
        ]

    def cluster(self, studio: Studio) -> list[FilmSegment]:
        """Film the summary of `prod-apply` with its real length, and the nodes."""
        run = read_recipe_run(self._settings.install_logs, APPLY_RECIPE)
        check_fresh_apply(run, studio.started_at)
        summary = apply_summary(run.log)
        nodes = node_table(self._kubectl("get", "nodes"))
        stage = _guest(studio)
        apply = cut_scene(SCENES["apply"], run.seconds)
        return [
            *film_terminal(stage, apply, (APPLY_COMMAND, summary), f"apply: took {run.seconds:.0f} s"),
            *film_terminal(stage, SCENES["nodes"], (NODES_COMMAND, nodes), "nodes: every node is ready"),
        ]

    def platform(self, studio: Studio) -> list[FilmSegment]:
        """Film the pods of the platform."""
        pods = pod_table(self._kubectl("get", "pods", "--namespace", NAMESPACE))
        check = "pods: the login, Dagster and the API have a ready pod"
        return film_terminal(_guest(studio), SCENES["pods"], (PODS_COMMAND, pods), check)

    def login(self, studio: Studio) -> list[FilmSegment]:
        """Film the empty login page, the page for the cut and the hub of a signed-in user."""
        hub = f"https://{self._domain()}"
        guest = _guest(studio)
        # The login comes first, so that a wrong account stops the stage before the film starts.
        member = self._member(studio)

        def empty_field() -> None:
            show(guest.page, hub, LOGIN_NAME_FIELD)
            if guest.page.locator(LOGIN_NAME_FIELD).input_value(timeout=SCREEN_TIMEOUT_MS):
                msg = "the login page has a name in its field"
                raise PlatformCheckError(msg)
            guest.camera.highlight(LOGIN_NAME_FIELD)

        return [
            *film_scene(guest, SCENES["login"], [empty_field], "login: the login page has an empty field"),
            *film_page(guest, SCENES["cut"], install_cut_page()),
            *film_scene(
                member,
                SCENES["hub"],
                [lambda: show(member.page, hub, HUB_CARD)],
                "hub: the signed-in user sees the start page",
            ),
        ]

    def chain(self, studio: Studio) -> list[FilmSegment]:
        """Film the newest run of the chain in the run list of Dagster."""
        dagster = Screens(self._domain()).host("dagster")
        page, camera = member = self._member(studio)

        def ring_run() -> None:
            row = RUN_ROW.format(run_id=newest_run(page, dagster))
            url = f"{dagster}/locations/{CODE_LOCATION_NAME}/jobs/{CHAIN_JOB_NAME}/runs"
            show(page, url, f"{row} >> text={RUN_SUCCESS_TEXT}")
            camera.highlight(row)
            page.locator(row).evaluate(RING_INSIDE_SCRIPT, timeout=SCREEN_TIMEOUT_MS)

        return film_scene(member, SCENES["run"], [ring_run], f"run: the newest {CHAIN_JOB_NAME} ended with success")

    def answers(self, studio: Studio) -> list[FilmSegment]:
        """Film the three status codes of the API and the closing page."""
        recipe = ["just", "--set", "kubeconfig", str(self._settings.kubeconfig), "prod-oeapi-check"]
        line = check_answers(self._command(recipe))
        stage = _guest(studio)
        return [
            *film_terminal(stage, SCENES["answers"], (ANSWERS_COMMAND, line), f"answers: {line}"),
            *film_page(stage, SCENES["closing"], install_closing_page()),
        ]

    def _kubectl(self, *arguments: str) -> str:
        return self._command(["kubectl", "--kubeconfig", str(self._settings.kubeconfig), *arguments, "-o", "json"])

    def _domain(self) -> str:
        if not self._settings.domain:
            msg = "this stage needs SRDP_DOMAIN, run it with `just demo-record-install`"
            raise ValueError(msg)
        return self._settings.domain

    def _member(self, studio: Studio) -> Stage:
        """Sign in off camera and open a page of the signed-in user."""
        domain = self._domain()
        viewer = load_viewer(self._settings.viewer_file)
        context = browser_context(studio.browser)
        try:
            login(context, viewer, Screens(domain), domain)
        except LoginError:
            msg = f"the login failed, check the file of the viewer in {self._settings.viewer_file.parent}"
            # The cause is dropped on purpose: its text names the file of another platform.
            raise LoginError(msg) from None
        return open_stage(studio, context)


def _guest(studio: Studio) -> Stage:
    return open_stage(studio, browser_context(studio.browser))


def newest_run(page: Page, dagster: str) -> str:
    """Ask Dagster for the newest run of the chain.

    Args:
        page: A page of the signed-in user.
        dagster: Base URL of Dagster.

    Returns:
        ID of the run.

    Raises:
        PlatformCheckError: The run is missing, has no success or ended too long ago.
    """
    query = latest_run_query(CHAIN_JOB_NAME)
    response = page.request.post(f"{dagster}/graphql", data={"query": query}, timeout=SCREEN_TIMEOUT_MS)
    return check_latest_run(response.json(), datetime.now(tz=UTC), CHAIN_JOB_NAME)


def known_values(settings: InstallSettings) -> dict[str, str]:
    """Return the values that may not show in the video or the log: the domain and the login of the viewer.

    Args:
        settings: Settings of the video. The viewer file may be missing.

    Returns:
        The values by name.
    """
    viewer = read_env_file(settings.viewer_file) if settings.viewer_file.is_file() else {}
    return {"domain": settings.domain, **viewer}


def install_video() -> StagedVideo:
    """Read the settings and describe the video.

    Returns:
        The video with one function per stage.

    Raises:
        ValidationError: A setting has a wrong value.
    """
    settings = InstallSettings()
    film = InstallFilm(settings, run_command)
    return StagedVideo(
        name=VIDEO_NAME,
        environment=f"OVHcloud, regio {settings.kube_region}",
        limit_seconds=INSTALL_LIMIT_SECONDS,
        output_root=settings.output_root,
        known=known_values(settings),
        stages={stage: getattr(film, stage) for stage in STAGES},
    )


if __name__ == "__main__":
    sys.exit(run_stages(sys.argv[1:], install_video))
