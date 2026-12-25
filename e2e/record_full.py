"""Film the whole HR chain on the Compose stack, with a failed delivery and its recovery."""

import logging
import os
import shutil
import sys
import time
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

import httpx
import polars as pl
from film import FilmMeta, FilmSegment, finish_film
from film_screen import FilmScreen, ScanGapError
from full_plan import (
    DEAD_LETTER_COMMAND,
    DELIVERY_COMMAND,
    FILES_COMMAND,
    FULL_SCENES,
    PANELS,
    REPLAY_COMMAND,
    Panel,
    check_any_delivery,
    check_cdc,
    check_dead_letter,
    check_delivery,
    check_panel,
    dead_letter_lines,
    dead_letter_seconds,
    delivery_file,
    delivery_lines,
    file_lines,
    full_closing_page,
    replay_lines,
    with_seconds,
)
from platform_plan import PlatformScene
from playwright.sync_api import Browser, BrowserContext, sync_playwright
from playwright.sync_api import Error as PlaywrightError
from pydantic import BaseModel, SecretStr
from record import (
    LAYER_QUERIES,
    NOISY_LOGGERS,
    RUN_SUCCESS_TEXT,
    SCENES_DIR_MODE,
    SCREEN_TIMEOUT_MS,
    TOKEN_NAME,
    TOOL_TIMEOUT_SECONDS,
    VIEWPORT,
    DuckDbScreen,
    Gateway,
    RecordSettings,
    Screens,
    Stack,
    SystemClock,
    check_probe,
    check_tools,
    cookie_values,
    gateway_items,
    jq_output,
    login,
    open_screen,
    prepare_start,
    trusted_ca_home,
    warm_up,
)
from record_platform import (
    LABEL_NAME,
    Shot,
    Stage,
    check_log,
    masked_playwright,
    removed_on_error,
    save_label,
    shoot,
    show,
    show_local,
)
from record_session import (
    LOG_FORMAT,
    SCENES_DIR_NAME,
    exit_on_stop_signals,
    load_viewer,
    logged_output,
    output_dir_for,
    run_tool,
    seed_published,
)
from recording_plan import (
    GATEWAY_COMMAND,
    MUTATION_COMMAND,
    QUERIES,
    RecordingCheckError,
    RecordingMeta,
    check_gateway,
    check_layers,
    check_seed_output,
    check_start,
    employee_summary,
    title_page,
)
from secret_guard import SecretGuard, check_debug_env, load_known_secrets

from oeapi import ENV_FILE_PATH, DemoSettings, demo_http_client, fetch_token, load_accounts
from srdp.orchestration.chain import CHAIN_JOB_NAME
from stack import (
    Chain,
    Clock,
    RunLimits,
    Runner,
    command_runner,
    docker_graphql,
    docker_runner,
    read_frame,
    stopped_schedule,
)

logger = logging.getLogger(__name__)

VIDEO_STEM = "video-1-hr-keten"
FILM_LIMIT_SECONDS = 360
MAX_RETAKES = 2
SCENES = {scene.key: scene for scene in FULL_SCENES}
RECEIVER = "uc3-sftp-receiver"
CAMEL = "uc3-camel"
# `uc3-replay` builds an image.
JUST_TIMEOUT_SECONDS = 600
WAIT_SECONDS = 300
POLL_SECONDS = 5
# Time for Prometheus to read the counters of uc3-camel before the replay restarts it.
SCRAPE_SECONDS = 120
PROMETHEUS_CONTAINER = "srdp-prometheus"
PROMETHEUS_URL = "http://localhost:9090"
PANEL_STEP = "15s"
RUN_TIMES = """
query RunTimes($runId: ID!) {
  runOrError(runId: $runId) { ... on Run { startTime endTime } }
}
"""
RUN_STARTED = f"text={CHAIN_JOB_NAME} >> visible=true"
RUN_SUCCEEDED = f'text="{RUN_SUCCESS_TEXT}" >> visible=true'
LINEAGE_PATH = "/lineage/dataset/ducklake/ducklake.gold.hr_employee?depth=3"
DELIVERY_LINEAGE_PATH = "/lineage/job/srdp/uc3%2Fhr_csv_delivery?depth=1&isCompact=true"
UPLOAD_FOLDER = 'text="/upload/hr" >> visible=true'
PANEL_PATH = "/grafana/d/api-gateway?viewPanel=panel-{number}&from=now-15m&to=now&kiosk"
PANEL_GRAPH = '[data-testid="data-testid Panel header {title}"] canvas'


class ChainRun(NamedTuple):
    """The filmed chain run and the Unix time of its launch."""

    run_id: str
    launched_at: int


class _RunTimes(BaseModel):
    startTime: float  # noqa: N815  # field name of the Dagster GraphQL API
    endTime: float  # noqa: N815  # field name of the Dagster GraphQL API


class Session(NamedTuple):
    """The signed-in browser, the guard with every known secret, and the client and token of the gateway."""

    browser: Browser
    context: BrowserContext
    guard: SecretGuard
    http: httpx.Client
    token: SecretStr


class Cameras(NamedTuple):
    """The page for the web screens and the local pages, and the DuckDB page with its notebook."""

    main: Stage
    duckdb: Stage
    notebook: DuckDbScreen


class Platform(NamedTuple):
    """The ways into the stack: `docker` and Dagster, the recipes, the gateway call and the base domain."""

    stack: Stack
    just: Runner
    gateway: Gateway
    domain: str


class RetakeScreen(FilmScreen):
    """Films a segment again after a gap between two scans."""

    def film(
        self, name: str, texts: tuple[str, ...], check: str, during: Callable[[], None] | None = None
    ) -> FilmSegment:
        """Film one segment, with at most `MAX_RETAKES` retakes.

        Args:
            name: File name without extension.
            texts: Subtitle texts of the segment.
            check: What the segment shows, for the report.
            during: Action on the page while it is filmed. A retake repeats it.

        Returns:
            The segment with its filmed length.

        Raises:
            SubtitleError: A subtitle does not fit its lines or lasts too long.
            SecretLeakError: A subtitle, the check or a scan holds a secret or private data.
            ScanGapError: The last retake was not scanned in time either.
        """
        for retake in range(1, MAX_RETAKES + 1):
            try:
                return super().film(name, texts, check, during)
            except ScanGapError:
                logger.warning("Segment %s had a scan gap. This is retake %s.", name, retake)
        return super().film(name, texts, check, during)


def retry_check[T](clock: Clock, check: Callable[[], T]) -> T:
    """Repeat a check every `POLL_SECONDS` until it passes.

    Args:
        clock: Clock that waits between the tries.
        check: Reads the stack and checks what it read.

    Returns:
        The result of the check.

    Raises:
        RecordingCheckError: The check still failed after `WAIT_SECONDS`.
    """
    start = clock.monotonic()
    while True:
        try:
            return check()
        except RecordingCheckError:
            if clock.monotonic() - start >= WAIT_SECONDS:
                raise
        clock.sleep(POLL_SECONDS)


@contextmanager
def receiver_stopped(just: Runner) -> Generator[None]:
    """Stop the SFTP receiver for the block and start it afterwards, also when the stop fails.

    Args:
        just: Runner that calls `just`.
    """
    try:
        just(["uc3", "stop", RECEIVER], None)
        yield
    finally:
        just(["uc3", "start", RECEIVER], None)


def replay(just: Runner) -> str:
    """Replay the failed deliveries, and start `uc3-camel` when the recipe did not end well.

    Args:
        just: Runner that calls `just`.

    Returns:
        Output of the recipe.
    """
    try:
        return just(["uc3-replay"], None).decode()
    except BaseException:
        just(["uc3", "start", CAMEL], None)
        raise


def prepare_delivery(just: Runner, stack: Stack) -> str:
    """Set the starting position of VB-5, VB-6 and VB-9, up to the stop of the receiver.

    Args:
        just: Runner that calls `just`.
        stack: The runner, the chain, the run ids that are not foreign and the clock.

    Returns:
        The container time after the last preparing run, formatted for `changed_since`.

    Raises:
        RecordingCheckError: No preparing run delivered its file in time.
    """
    just(["uc3", "start", RECEIVER], None)
    replay(just)
    just(["uc3-reset"], None)
    before = frozenset(stack.known)
    t0 = prepare_start(stack)
    new_runs = stack.known - before
    delivered = retry_check(stack.clock, lambda: check_any_delivery(just(["uc3-files"], None).decode(), new_runs))
    logger.info("The starting position is ready. Run %s delivered its file.", delivered)
    return t0


def run_seconds(docker: Runner, run_id: str) -> float:
    """Return how long a finished run took according to Dagster.

    Args:
        docker: Runner that calls `docker`.
        run_id: Id of the run.

    Returns:
        Seconds between the start and the end.
    """
    answer = docker_graphql(docker)(RUN_TIMES, {"runId": run_id})
    times = _RunTimes.model_validate(answer["runOrError"])
    return times.endTime - times.startTime


def panel_answer(docker: Runner, panel: Panel, since: int) -> str:
    """Ask Prometheus for the line of a panel.

    Args:
        docker: Runner that calls `docker`.
        panel: The panel.
        since: Unix time of the first sample.

    Returns:
        The samples until now as JSON.
    """
    window = ["--start", str(since), "--end", str(int(time.time())), "--step", PANEL_STEP]
    query = ["promtool", "query", "range", "-o", "json", *window, PROMETHEUS_URL, panel.query]
    return docker(["exec", PROMETHEUS_CONTAINER, *query], None).decode()


class FullFilm:
    """Films each scene of `FULL_SCENES` and checks what it shows. All work on the stack happens off camera."""

    def __init__(self, cameras: Cameras, platform: Platform, meta: RecordingMeta) -> None:
        """Store the cameras, the ways into the stack and the origin for the title page."""
        self._cameras = cameras
        self._platform = platform
        self._meta = meta
        self._screens = Screens(platform.domain)

    def title(self) -> list[FilmSegment]:
        """Film the title page."""
        return self._local("title", title_page(self._meta))

    def start_position(self) -> list[FilmSegment]:
        """Film the contract with fte 0.6 in gold."""
        check = check_start(self._frame("Q1"))
        return self._shoot(self._cameras.duckdb, SCENES["DP-1"], [self._query("Q1")], check)

    def mutation(self) -> list[FilmSegment]:
        """Change the source and film the output of the command."""
        stack = self._platform.stack
        output = seed_published(stack.runner, stack.clock, "mutate-fte")
        return self._terminals("DP-2", [(MUTATION_COMMAND, output)], check_seed_output(output))

    def chain_run(self) -> tuple[ChainRun, list[FilmSegment]]:
        """Run the chain, and film the run after its start and after its end.

        Returns:
            The run and its segments.
        """
        stack = self._platform.stack
        page = self._cameras.main.page
        launched_at = int(time.time())
        run_id = stack.chain.launch()
        stack.known.add(run_id)
        url = self._screens.run(run_id)
        started = SCENES["DP-3"].model_copy(update={"key": "DP-3-start", "texts": SCENES["DP-3"].texts[:1]})
        segments = self._shoot(
            self._cameras.main, started, [lambda: show(page, url, RUN_STARTED)], f"DP-3: run {run_id} started"
        )
        stack.chain.await_run(run_id, frozenset(stack.known))
        seconds = run_seconds(stack.runner, run_id)
        ended = SCENES["DP-3"].model_copy(update={"key": "DP-3-end", "texts": SCENES["DP-3"].texts[1:]})

        def ring_success() -> None:
            show(page, url, RUN_SUCCEEDED)
            self._cameras.main.camera.highlight(RUN_SUCCEEDED)

        check = f"DP-3: run {run_id} ended in SUCCESS after {int(seconds)} s"
        segments += self._shoot(self._cameras.main, with_seconds(ended, seconds), [ring_success], check)
        return ChainRun(run_id, launched_at), segments

    def layers(self) -> list[FilmSegment]:
        """Film the versions of the contract in bronze, silver and gold."""
        check = check_layers(*(self._frame(name) for name in LAYER_QUERIES))
        shots = [self._query(name) for name in LAYER_QUERIES]
        return self._shoot(self._cameras.duckdb, SCENES["DP-4"], shots, check)

    def gateway(self) -> list[FilmSegment]:
        """Ask the gateway for the changed employees and film the answer."""
        items = gateway_items(self._platform.gateway)
        output = jq_output(employee_summary(items))
        return self._terminals("GW-3", [(GATEWAY_COMMAND, output)], check_gateway(items))

    def cdc(self) -> list[FilmSegment]:
        """Film the newest change events of the contract."""
        check = check_cdc(self._frame("Q7"))
        return self._shoot(self._cameras.duckdb, SCENES["SB-1"], [self._query("Q7")], check)

    def dead_letter(self, run: ChainRun) -> list[FilmSegment]:
        """Wait for the dead letter of the run and film its headers."""

        def read_topic() -> tuple[str, str]:
            output = self._platform.just(["uc3-dlt"], None).decode()
            return output, check_dead_letter(output, run.run_id)

        output, check = retry_check(self._platform.stack.clock, read_topic)
        scene = with_seconds(SCENES["SB-3"], dead_letter_seconds(output, run.run_id))
        main = self._cameras.main
        lines = dead_letter_lines(output, run.run_id)
        return self._shoot(main, scene, [lambda: main.camera.show_terminal(DEAD_LETTER_COMMAND, lines)], check)

    def recovery(self, run: ChainRun) -> list[FilmSegment]:
        """Replay the dead letter, and film the replay, the files and the row of the change."""
        just = self._platform.just
        replayed = replay_lines(replay(just), run.run_id)
        files = file_lines(just(["uc3-files"], None).decode(), run.run_id)
        delivery = just(["uc3-files", delivery_file(run.run_id)], None).decode()
        check = check_delivery(delivery, run.run_id)
        outputs = [
            (REPLAY_COMMAND, replayed),
            (FILES_COMMAND, files),
            (DELIVERY_COMMAND, delivery_lines(delivery)),
        ]
        return self._terminals("SB-4", outputs, check)

    def lineage(self) -> list[FilmSegment]:
        """Film the lineage of the employees, and then its last part up to the folder of the file."""
        page = self._cameras.main.page
        marquez = self._screens.host("marquez")
        shots: list[Shot] = [
            lambda: show(page, f"{marquez}{LINEAGE_PATH}", UPLOAD_FOLDER),
            lambda: show(page, f"{marquez}{DELIVERY_LINEAGE_PATH}", UPLOAD_FOLDER),
        ]
        return self._shoot(self._cameras.main, SCENES["ML-1"], shots, "ML-1: Marquez shows the way to /upload/hr")

    def monitoring(self, run: ChainRun) -> list[FilmSegment]:
        """Film the panels with the failed delivery of the run."""
        docker = self._platform.stack.runner
        checks = [check_panel(panel_answer(docker, panel, run.launched_at), panel.title) for panel in PANELS]
        shots = [self._panel(panel) for panel in PANELS]
        return self._shoot(self._cameras.main, SCENES["ML-2"], shots, f"ML-2: {', '.join(checks)}")

    def closing(self) -> list[FilmSegment]:
        """Film the closing page."""
        return self._local("closing", full_closing_page())

    def _frame(self, query: str) -> pl.DataFrame:
        return read_frame(self._platform.stack.runner, QUERIES[query], [])

    def _query(self, query: str) -> Shot:
        def run() -> None:
            self._cameras.notebook.run(query, query)

        return run

    def _panel(self, panel: Panel) -> Shot:
        url = f"https://{self._platform.domain}{PANEL_PATH.format(number=panel.number)}"
        return lambda: show(self._cameras.main.page, url, PANEL_GRAPH.format(title=panel.title))

    def _local(self, key: str, document: str) -> list[FilmSegment]:
        main = self._cameras.main
        return self._shoot(main, SCENES[key], [lambda: show_local(main.page, document)], f"{key}: local page")

    def _terminals(self, key: str, outputs: Sequence[tuple[str, str]], check: str) -> list[FilmSegment]:
        """Film one terminal page per command and output."""
        main = self._cameras.main

        def terminal(command: str, output: str) -> Shot:
            return lambda: main.camera.show_terminal(command, output)

        return self._shoot(main, SCENES[key], [terminal(*shown) for shown in outputs], check)

    @staticmethod
    def _shoot(stage: Stage, scene: PlatformScene, shots: Sequence[Shot], check: str) -> list[FilmSegment]:
        with masked_playwright(stage, scene.key):
            segments = shoot(stage, scene, shots, check)
        logger.info("Scene %s is filmed.", scene.key)
        return segments


def film_scenes(film: FullFilm, just: Runner, clock: Clock) -> list[FilmSegment]:
    """Film every scene in video order, with the receiver off until the recovery.

    Args:
        film: Films one scene per method.
        just: Runner that calls `just`.
        clock: Clock that waits for Prometheus.

    Returns:
        The segments in video order.
    """
    with receiver_stopped(just):
        segments = [*film.title(), *film.start_position(), *film.mutation()]
        run, run_segments = film.chain_run()
        segments += [*run_segments, *film.layers(), *film.gateway(), *film.cdc(), *film.dead_letter(run)]
        clock.sleep(SCRAPE_SECONDS)
    return [*segments, *film.recovery(run), *film.lineage(), *film.monitoring(run), *film.closing()]


@contextmanager
def signed_in(settings: RecordSettings, demo: DemoSettings) -> Generator[Session]:
    """Start a browser, sign the viewer in and open every screen once.

    Args:
        settings: Settings of the recording.
        demo: Domain and accounts of the stack.

    Yields:
        The session.
    """
    viewer = load_viewer(settings.viewer_file)
    with_role, _ = load_accounts(demo.clients_file)
    known = load_known_secrets(ENV_FILE_PATH, [demo.clients_file, settings.viewer_file])
    screens = Screens(demo.domain)
    with demo_http_client() as http, trusted_ca_home(settings.ca_file) as home, sync_playwright() as playwright:
        token = fetch_token(http, demo, with_role)
        guard = SecretGuard({**known, TOKEN_NAME: token.get_secret_value()})
        browser = playwright.chromium.launch(headless=True, env={**os.environ, "HOME": str(home)})
        try:
            context = browser.new_context(viewport=VIEWPORT)
            check_probe(context, guard)
            login(context, viewer, screens, demo.domain)
            warm_up(context, screens)
            open_grafana(context, demo.domain)
            yield Session(browser, context, guard.with_values(cookie_values(context)), http, token)
        finally:
            browser.close()


def open_grafana(context: BrowserContext, domain: str) -> None:
    """Open Grafana once without filming, so that the session cookie of the base domain exists."""
    page = context.new_page()
    try:
        page.goto(f"https://{domain}/grafana/", timeout=SCREEN_TIMEOUT_MS)
        page.wait_for_url(f"https://{domain}/grafana/**", timeout=SCREEN_TIMEOUT_MS)
    finally:
        page.close()


def open_cameras(session: Session, domain: str, scenes_dir: Path) -> Cameras:
    """Open the two filmed pages, whose watch checks every navigation, and a notebook in DuckDB."""
    main, duckdb = (open_screen(session.context, session.guard, domain, scenes_dir) for _ in range(2))
    notebook = DuckDbScreen(duckdb, Screens(domain).host("duckdb"))
    notebook.open()
    stages = [Stage(screen.page, RetakeScreen(screen.page, session.guard, scenes_dir)) for screen in (main, duckdb)]
    return Cameras(*stages, notebook)


def film_chain(session: Session, domain: str, output_dir: Path, meta: RecordingMeta) -> Path:
    """Prepare the stack, film the scenes and finish the video in the output folder.

    Args:
        session: The signed-in browser and the gateway access.
        domain: Base domain of the stack.
        output_dir: Folder of the recording, with its log.
        meta: Origin of the recording.

    Returns:
        The video.
    """
    scenes_dir = output_dir / SCENES_DIR_NAME
    scenes_dir.mkdir(mode=SCENES_DIR_MODE)
    label = scenes_dir / LABEL_NAME
    save_label(session.browser, label)
    docker, just, clock = docker_runner(), command_runner("just", JUST_TIMEOUT_SECONDS), SystemClock()
    chain = Chain(docker_graphql(docker), RunLimits(), clock)
    with stopped_schedule(chain) as snapshot:
        stack = Stack(docker, chain, set(snapshot), clock)
        t0 = prepare_delivery(just, stack)
        gateway = Gateway(session.http, Screens(domain).gateway(), session.token, t0)
        cameras = open_cameras(session, domain, scenes_dir)
        film = FullFilm(cameras, Platform(stack, just, gateway, domain), meta)
        segments = film_scenes(film, just, clock)
    guard = session.guard.with_values(cookie_values(session.context))
    film_meta = FilmMeta(**meta.model_dump(), name=VIDEO_STEM, limit_seconds=FILM_LIMIT_SECONDS, label=label)
    video = finish_film(output_dir, segments, film_meta, guard)
    check_log(output_dir, guard)
    shutil.rmtree(scenes_dir)
    return video


def record() -> Path:
    """Film the chain into a new output folder. An error leaves no folder.

    Returns:
        The video.
    """
    check_debug_env(os.environ)
    settings, demo = RecordSettings(), DemoSettings()
    check_tools()
    commit = run_tool(["git", "rev-parse", "--short", "HEAD"], TOOL_TIMEOUT_SECONDS).decode().strip()
    now = datetime.now().astimezone()
    meta = RecordingMeta(environment=settings.record_environment, commit=commit, recorded_on=now.date())
    # The log starts after the login, because the login logs the name of the viewer.
    with signed_in(settings, demo) as session:
        output_dir = output_dir_for(settings.output_root, now)
        with removed_on_error(output_dir), logged_output(output_dir):
            return film_chain(session, demo.domain, output_dir, meta)


def main() -> int:
    """Run the recording and log the result.

    Returns:
        The exit code.
    """
    exit_on_stop_signals()
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, stream=sys.stderr)
    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    try:
        video = record()
    except PlaywrightError as err:
        # The text of a Playwright error can hold a cookie or a login URL.
        logger.error("The recording failed with %s. No video was kept.", type(err).__name__)  # noqa: TRY400
        return 1
    except Exception:
        logger.exception("The recording failed. No video was kept.")
        return 1
    logger.info("The video is %s.", video)
    return 0


if __name__ == "__main__":
    sys.exit(main())
