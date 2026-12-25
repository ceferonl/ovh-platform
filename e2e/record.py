"""Record the chain from source change to gateway answer with Playwright and ffmpeg."""

import html
import json
import logging
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote

import httpx
from playwright.sync_api import BrowserContext, Frame, Page, Route, ScreencastSize, ViewportSize, sync_playwright
from playwright.sync_api import Error as PlaywrightError
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from record_session import (
    LOG_FORMAT,
    LOG_NAME,
    REPORT_NAME,
    SCENES_DIR_NAME,
    SHEET_NAME,
    VIDEO_NAME,
    RecordingReport,
    ViewerLogin,
    check_scene_time,
    concat_argv,
    concat_list,
    contact_sheet_argv,
    exit_on_stop_signals,
    load_viewer,
    logged_output,
    masked_login,
    media_duration,
    output_dir_for,
    probe_argv,
    recording_guard,
    render_report,
    run_tool,
    seed_published,
)
from recording_plan import (
    GATEWAY_COMMAND,
    MUTATION_COMMAND,
    QUERIES,
    SCENES,
    RecordingMeta,
    Scene,
    check_gateway,
    check_layers,
    check_quarantine,
    check_seed_output,
    check_start,
    closing_page,
    cut_caption,
    employee_summary,
    format_t0,
    terminal_page,
    title_page,
)
from secret_guard import (
    Finding,
    MediaReport,
    SecretGuard,
    SecretLeakError,
    check_debug_env,
    check_media_metadata,
    check_navigation,
    labelled_uuid,
    load_known_secrets,
    probe_page,
    probe_value,
    raise_findings,
)

from oeapi import ENV_FILE_PATH, ROLE_ACCOUNT, DemoSettings, demo_http_client, fetch_token, load_accounts
from srdp.orchestration.chain import CHAIN_JOB_NAME
from srdp.quarantine import CHECK_NAME
from stack import (
    Chain,
    Clock,
    RunLimits,
    Runner,
    container_now,
    docker_graphql,
    docker_runner,
    read_frame,
    stopped_schedule,
)

logger = logging.getLogger(__name__)

SCREEN_TIMEOUT_MS = 20_000
SCAN_INTERVAL_MS = 500
TOOL_TIMEOUT_SECONDS = 300
MS_PER_SECOND = 1000
VIEWPORT: ViewportSize = {"width": 1280, "height": 720}
SCREENCAST_SIZE: ScreencastSize = {"width": 1280, "height": 720}
PROBE_ORIGIN = "https://probe.invalid/"
CA_NICKNAME = "srdp-demo"
LIST_NAME = "list.txt"
SCENES_DIR_MODE = 0o700
REQUIRED_TOOLS = ("ffmpeg", "ffprobe", "certutil", "git")
QUARANTINE_ASSET = ("quarantine", "hr_employment")
LINEAGE_NAMESPACE = "ducklake"
LINEAGE_DATASET = "ducklake.gold.hr_contract"
LINEAGE_TEXT = "hr_contract"
GATEWAY_PATH = "/v2/oeapi/persons"
QUERY_ROW = "100042-1"
# A query result shows when its grid holds a column of that query and the expected row.
QUERY_RESULT_TEXT = {
    "Q1": ("valid_from", QUERY_ROW),
    "Q2": ("mutatiedatum", QUERY_ROW),
    "Q3": ("employment_id", QUERY_ROW),
    "Q4": ("valid_from", QUERY_ROW),
    "Q5": ("rejection_rule", "cost_centre_unknown"),
    "Q7": ("_kafka_offset", QUERY_ROW),
}
LAYER_QUERIES = ("Q2", "Q3", "Q4")
DUCKDB_NEW_NOTEBOOK = "/notebooks/create"
DUCKDB_ADD_CELL = "Add Cell"
DUCKDB_EMPTY_NOTEBOOK = "Or give me an empty notebook"
DUCKDB_EXPLORER_TOGGLE = "toggle-object-explorer"
DUCKDB_COLLAPSE_INSPECTOR = "Collapse inspector"
DUCKDB_EDITOR = ".cm-content"
LOGIN_NAME_FIELD = "input[name=loginName]"
PASSWORD_FIELD = "input[name=password]"  # noqa: S105  # a CSS selector, not a password
RUN_SUCCESS_TEXT = "Success"
SCREEN_HOSTS = ("dagster", "duckdb", "marquez")
TOKEN_NAME = f"token:{ROLE_ACCOUNT}"
NOISY_LOGGERS = ("httpx", "httpcore")

# Reads what the screen shows: the visible text and the value or placeholder of each field, also in open shadow roots.
SCAN_SCRIPT = """() => {
  const texts = [document.body ? document.body.innerText : ""];
  const inputs = [];
  const shown = (node) => node.nodeType === Node.TEXT_NODE ? node.textContent : node.innerText ?? node.textContent;
  const visit = (root) => {
    for (const field of root.querySelectorAll("input, textarea")) inputs.push(field.value || field.placeholder);
    for (const element of root.querySelectorAll("*")) {
      const shadow = element.shadowRoot;
      if (!shadow) continue;
      for (const node of shadow.childNodes) {
        if ([Node.ELEMENT_NODE, Node.TEXT_NODE].includes(node.nodeType) && !["STYLE", "SCRIPT"].includes(node.nodeName))
          texts.push(shown(node));
      }
      visit(shadow);
    }
  };
  visit(document);
  return { text: texts.join("\\n"), inputs };
}"""
TEXT_SCRIPT = "() => document.body ? document.body.innerText : ''"
# A result grid of the DuckDB UI that was there before a run gets a mark, so that only a new grid counts.
MARK_STALE_GRIDS = "() => document.querySelectorAll('[role=grid]').forEach((grid) => grid.dataset.stale = '1')"
FRESH_GRID_TEXT = (
    "() => Array.from(document.querySelectorAll('[role=grid]:not([data-stale])'), (grid) => grid.innerText).join('\\n')"
)

OVERLAY_STYLE = (
    "position:fixed;left:0;right:0;bottom:0;padding:14px 28px;"
    "background:#1F1B16;color:#FAF7F1;border-top:6px solid #F27A21;"
    "font:600 26px/1.3 system-ui,-apple-system,'Segoe UI',sans-serif"
)


class RecordSettings(BaseSettings):
    """Settings of the recording.

    Attributes:
        record_environment: Name of the environment on the title page.
        output_root: Folder that holds one folder per recording.
        viewer_file: File with the login of `demo-viewer`.
        ca_file: CA certificate of the stack, from `SSL_CERT_FILE`.
    """

    model_config = SettingsConfigDict(env_prefix="SRDP_", hide_input_in_errors=True)

    record_environment: str = "Compose"
    output_root: Path = Field(default_factory=lambda: Path.home() / ".local/share/srdp-hhs/opname")
    viewer_file: Path = Field(default_factory=lambda: Path.home() / ".config/platform/demo-viewer.secrets")
    ca_file: Path = Field(validation_alias="SSL_CERT_FILE")


class SystemClock:
    """Clock that reads and waits on the real time."""

    def sleep(self, seconds: float) -> None:
        """Wait for the given time."""
        time.sleep(seconds)

    def monotonic(self) -> float:
        """Return a monotonic time in seconds."""
        return time.monotonic()

    def now(self) -> datetime:
        """Return the current moment in UTC."""
        return datetime.now(tz=UTC)


class Segment(BaseModel):
    """One recorded file of a scene."""

    path: Path
    seconds: float
    scans: int


class SceneResult(BaseModel):
    """The recorded files of a scene and the value check it passed."""

    segments: list[Segment]
    check: str


class ScreenText(BaseModel):
    """What `SCAN_SCRIPT` returns for one frame: the visible text and the value of each field.

    A validation error holds no input, because the page text can hold a secret.
    """

    model_config = ConfigDict(hide_input_in_errors=True)

    text: str
    inputs: list[str]


class Screens:
    """The URLs of the screens of the recording."""

    def __init__(self, domain: str) -> None:
        """Store the base domain of the stack."""
        self._domain = domain

    def host(self, prefix: str) -> str:
        """Return `https://<prefix>.<domain>`."""
        return f"https://{prefix}.{self._domain}"

    def run(self, run_id: str) -> str:
        """Return the Dagster page of one run."""
        return f"{self.host('dagster')}/runs/{run_id}"

    def checks(self) -> str:
        """Return the Dagster page with the checks of the quarantine asset."""
        return f"{self.host('dagster')}/assets/{'/'.join(QUARANTINE_ASSET)}?view=checks"

    def lineage(self) -> str:
        """Return the Marquez lineage page of the gold contract table."""
        return f"{self.host('marquez')}/lineage/dataset/{LINEAGE_NAMESPACE}/{quote(LINEAGE_DATASET)}"

    def gateway(self) -> str:
        """Return the URL of the persons endpoint on the gateway."""
        return f"{self.host('gateway')}{GATEWAY_PATH}"


def scan_frame(frame: Frame, find: Callable[[str, str], list[Finding]], place: str) -> bool:
    """Scan the visible text and the field values of one frame.

    Args:
        frame: The frame to read.
        find: Returns the findings of a text at a place.
        place: Where the scan happens, used in a finding.

    Returns:
        False when the frame navigated, so its text was not read.

    Raises:
        SecretLeakError: There is a finding.
    """
    try:
        raw = frame.evaluate(SCAN_SCRIPT)
    except PlaywrightError:
        return False
    shown = ScreenText.model_validate(raw)
    findings = find(shown.text, f"{place} text")
    for value in shown.inputs:
        findings.extend(find(value, f"{place} field"))
        if joined := labelled_uuid(value, shown.text):
            findings.extend(find(joined, f"{place} field"))
    raise_findings(findings)
    return True


class Watch:
    """Scans one page for secrets and for navigation outside the allowed screens."""

    def __init__(self, page: Page, guard: SecretGuard, domain: str) -> None:
        """Store the page, the guard and the base domain."""
        self._page = page
        self._guard = guard
        self._domain = domain

    def check_url(self, url: str, place: str) -> None:
        """Stop on a URL outside the allowed screens or with a secret.

        Raises:
            NavigationError: The URL is not allowed.
            SecretLeakError: The URL holds a secret.
        """
        check_navigation(url, self._domain)
        raise_findings(self._guard.scan_url(url, place))

    def on_navigation(self, frame: Frame) -> None:
        """Check the URL of a frame that navigated. Playwright raises the error in the running call."""
        self.check_url(frame.url, "navigation")

    def scan_text(self, text: str, place: str) -> None:
        """Stop when a text that the script is about to show holds a secret.

        Raises:
            SecretLeakError: The text holds a secret.
        """
        raise_findings(self._guard.scan(text, place))

    def scan(self, place: str) -> bool:
        """Scan the URL, the visible text and the field values of the page and its frames.

        Args:
            place: Where the scan happens, used in a finding.

        Returns:
            False when a frame navigated during the scan, so the text of that frame was not read.
            The other frames are still checked.

        Raises:
            NavigationError: A frame is outside the allowed screens.
            SecretLeakError: The scan found a secret.
        """
        complete = True
        for frame in self._page.frames:
            self.check_url(frame.url, f"{place} url")
            complete = scan_frame(frame, self._guard.scan, place) and complete
        return complete

    def hold(self, seconds: float, place: str) -> int:
        """Keep the screen for a time and scan it every `SCAN_INTERVAL_MS`.

        Returns:
            The number of complete scans.
        """
        deadline = time.monotonic() + seconds
        scans = 0
        while True:
            scans += self.scan(place)
            left_ms = (deadline - time.monotonic()) * MS_PER_SECOND
            if left_ms <= 0:
                return scans
            self._page.wait_for_timeout(min(SCAN_INTERVAL_MS, left_ms))

    def wait_for_text(self, text: str, place: str) -> int:
        """Wait until the page shows a text, and scan it every `SCAN_INTERVAL_MS`.

        Returns:
            The number of complete scans.

        Raises:
            TimeoutError: The text did not show within `SCREEN_TIMEOUT_MS`.
        """
        deadline = time.monotonic() + SCREEN_TIMEOUT_MS / MS_PER_SECOND
        scans = 0
        while True:
            scans += self.scan(place)
            try:
                if text in self._page.evaluate(TEXT_SCRIPT):
                    return scans
            except PlaywrightError:
                logger.info("%s: the page navigated during a scan.", place)
            if time.monotonic() >= deadline:
                msg = f"{place}: the text {text!r} did not show within {SCREEN_TIMEOUT_MS} ms"
                raise TimeoutError(msg)
            self._page.wait_for_timeout(SCAN_INTERVAL_MS)


@contextmanager
def trusted_ca_home(ca_file: Path) -> Generator[Path]:
    """Create a temporary home folder whose NSS database trusts the stack CA.

    Args:
        ca_file: The CA certificate in PEM.

    Yields:
        The home folder for the browser.
    """
    with tempfile.TemporaryDirectory(prefix="srdp-record-") as folder:
        nssdb = Path(folder) / ".pki" / "nssdb"
        nssdb.mkdir(parents=True)
        database = f"sql:{nssdb}"
        run_tool(["certutil", "-d", database, "-N", "--empty-password"], TOOL_TIMEOUT_SECONDS)
        add = ["certutil", "-d", database, "-A", "-t", "C,,", "-n", CA_NICKNAME, "-i", str(ca_file)]
        run_tool(add, TOOL_TIMEOUT_SECONDS)
        yield Path(folder)


def check_probe(context: BrowserContext, guard: SecretGuard) -> None:
    """Show a fake secret on a page without recording and check that the guard finds it.

    Args:
        context: The browser context.
        guard: The guard of the recording.

    Raises:
        SecretLeakError: The guard missed the value in the text, the field or the URL.
    """
    value = probe_value()
    probe_guard = guard.with_values({"probe": value})
    page = context.new_page()

    def fulfil(route: Route) -> None:
        route.fulfill(status=200, content_type="text/html", body=probe_page(value))

    try:
        page.route(f"{PROBE_ORIGIN}**", fulfil)
        page.goto(f"{PROBE_ORIGIN}?p={value}", timeout=SCREEN_TIMEOUT_MS)
        shown = ScreenText.model_validate(page.evaluate(SCAN_SCRIPT))
        found = {
            "text": probe_guard.scan(shown.text, "probe text"),
            "field": [finding for field in shown.inputs for finding in probe_guard.scan(field, "probe field")],
            "url": probe_guard.scan_url(page.url, "probe url"),
        }
    finally:
        page.close()
    missed = [place for place, findings in found.items() if not any(f.name == "probe" for f in findings)]
    if missed:
        msg = f"the guard missed the probe value in: {', '.join(missed)}"
        raise SecretLeakError(msg)
    logger.info("The guard found the probe value in the text, the field and the URL.")


def login(context: BrowserContext, viewer: ViewerLogin, screens: Screens, domain: str) -> None:
    """Log in as the viewer on a separate page and close that page.

    Args:
        context: The browser context.
        viewer: The login of the viewer.
        screens: The URLs of the screens.
        domain: Base domain of the stack.

    Raises:
        LoginError: The login failed. The message holds no input.
    """
    page = context.new_page()
    dagster = screens.host("dagster")

    def steps() -> None:
        page.goto(dagster, timeout=SCREEN_TIMEOUT_MS)
        # The login page loses what is typed before its scripts are loaded.
        page.wait_for_load_state("networkidle", timeout=SCREEN_TIMEOUT_MS)
        name_field = page.locator(LOGIN_NAME_FIELD)
        name_field.fill(viewer.login_name)
        name_field.press("Enter")
        password_field = page.locator(PASSWORD_FIELD)
        password_field.fill(viewer.password.get_secret_value())
        password_field.press("Enter")
        page.wait_for_url(f"{dagster}/**", timeout=SCREEN_TIMEOUT_MS)

    try:
        masked_login(steps, domain)
    finally:
        page.close()
    logger.info("The viewer %s is logged in.", viewer.login_name)


def warm_up(context: BrowserContext, screens: Screens) -> None:
    """Open each screen host once without recording, so that the session cookie of every host exists."""
    page = context.new_page()
    try:
        for prefix in SCREEN_HOSTS:
            page.goto(screens.host(prefix), timeout=SCREEN_TIMEOUT_MS)
            page.wait_for_url(f"{screens.host(prefix)}/**", timeout=SCREEN_TIMEOUT_MS)
    finally:
        page.close()


def cookie_values(context: BrowserContext) -> dict[str, str]:
    """Return the cookie values of the context by `cookie:<name>@<domain>`."""
    return {f"cookie:{c.get('name')}@{c.get('domain')}": c.get("value", "") for c in context.cookies()}


class Recorder:
    """Records segments of one page into the scenes folder."""

    def __init__(self, page: Page, watch: Watch, scenes_dir: Path) -> None:
        """Store the recording page, its watch and the scenes folder."""
        self._page = page
        self._watch = watch
        self._scenes_dir = scenes_dir

    def segment(self, name: str, caption: str | None, body: Callable[[], int]) -> Segment:
        """Record one segment while `body` holds the screens.

        Args:
            name: File name without extension, such as `04a`.
            caption: Text of the caption bar, as `<step>: <caption>`, or None.
            body: Holds and scans the screens and returns the number of scans.

        Returns:
            The file, its duration according to `ffprobe` and the number of scans.

        Raises:
            SecretLeakError: The segment has no complete scan.
        """
        path = self._scenes_dir / f"{name}.webm"
        screencast = self._page.screencast
        overlay = nullcontext()
        if caption is not None:
            self._watch.scan_text(caption, f"segment {name} caption")
            overlay = screencast.show_overlay(f'<div style="{OVERLAY_STYLE}">{html.escape(caption)}</div>')
        self._page.bring_to_front()
        with overlay:
            screencast.start(path=str(path), size=SCREENCAST_SIZE)
            try:
                scans = int(self._watch.scan(f"segment {name} start")) + body()
            finally:
                screencast.stop()
        if scans == 0:
            msg = f"segment {name} has no complete scan"
            raise SecretLeakError(msg)
        seconds = media_duration(MediaReport.model_validate_json(run_tool(probe_argv(path), TOOL_TIMEOUT_SECONDS)))
        return Segment(path=path, seconds=seconds, scans=scans)


class Screen(NamedTuple):
    """One browser page with its watch and its recorder."""

    page: Page
    watch: Watch
    recorder: Recorder


class DuckDbScreen:
    """Types and runs a query in one notebook cell of the DuckDB UI."""

    def __init__(self, screen: Screen, url: str) -> None:
        """Store the DuckDB page and the URL of the DuckDB UI."""
        self._screen = screen
        self._url = url

    def open(self) -> None:
        """Create a notebook with one cell and hide the object explorer.

        A DuckDB UI without any notebook shows its welcome page, and then the page creates the empty notebook.
        """
        page = self._screen.page
        page.goto(f"{self._url}{DUCKDB_NEW_NOTEBOOK}", timeout=SCREEN_TIMEOUT_MS)
        add_cell = page.get_by_text(DUCKDB_ADD_CELL).first
        empty_notebook = page.get_by_text(DUCKDB_EMPTY_NOTEBOOK).first
        add_cell.or_(empty_notebook).first.wait_for(timeout=SCREEN_TIMEOUT_MS)
        if empty_notebook.is_visible():
            empty_notebook.click(timeout=SCREEN_TIMEOUT_MS)
        add_cell.click(timeout=SCREEN_TIMEOUT_MS)
        page.get_by_test_id(DUCKDB_EXPLORER_TOGGLE).first.click(timeout=SCREEN_TIMEOUT_MS)
        page.locator(DUCKDB_EDITOR).first.wait_for(timeout=SCREEN_TIMEOUT_MS)

    def run(self, query: str, place: str) -> int:
        """Replace the cell text by a query of `QUERIES`, run it and wait for its result.

        Args:
            query: Key of the query, such as `Q1`.
            place: Where the run happens, used in a finding.

        Returns:
            The number of complete scans while waiting.

        Raises:
            TimeoutError: The result did not show the column and the row within `SCREEN_TIMEOUT_MS`.
        """
        page, watch = self._screen.page, self._screen.watch
        expected = QUERY_RESULT_TEXT[query]
        editor = page.locator(DUCKDB_EDITOR).first
        page.evaluate(MARK_STALE_GRIDS)
        editor.fill(QUERIES[query])
        editor.press("Control+Enter")
        deadline = time.monotonic() + SCREEN_TIMEOUT_MS / MS_PER_SECOND
        scans = 0
        while not all(text in page.evaluate(FRESH_GRID_TEXT) for text in expected):
            if time.monotonic() >= deadline:
                msg = f"{place}: the result of {query} did not show {expected} within {SCREEN_TIMEOUT_MS} ms"
                raise TimeoutError(msg)
            page.wait_for_timeout(SCAN_INTERVAL_MS)
            scans += watch.scan(place)
        inspector = page.get_by_role("button", name=DUCKDB_COLLAPSE_INSPECTOR)
        if inspector.count():
            inspector.first.click(timeout=SCREEN_TIMEOUT_MS)
        editor.press("Control+Home")
        return scans


class Stack(NamedTuple):
    """The `docker` runner, the chain control, the run ids that are not foreign and the clock."""

    runner: Runner
    chain: Chain
    known: set[str]
    clock: Clock


class Pages(NamedTuple):
    """The page for Dagster, Marquez and the local pages, and the DuckDB page with its notebook."""

    main: Screen
    duckdb: Screen
    notebook: DuckDbScreen


class Gateway(NamedTuple):
    """What GW-3 needs for its call."""

    http: httpx.Client
    url: str
    token: SecretStr
    t0: str


def jq_output(summary: Sequence[Mapping[str, object]]) -> str:
    """Format objects as `jq` prints them, one indented object after the other."""
    return "\n".join(json.dumps(item, indent=2, ensure_ascii=False) for item in summary)


def gateway_items(gateway: Gateway) -> list[Mapping[str, object]]:
    """Ask the gateway for the employees changed since `t0`, with the token in the header only.

    Raises:
        httpx.HTTPStatusError: The gateway did not answer with a success.
    """
    response = gateway.http.get(
        gateway.url,
        params={"affiliations": "employee", "changed_since": gateway.t0},
        headers={"Authorization": f"Bearer {gateway.token.get_secret_value()}"},
    )
    response.raise_for_status()
    return response.json()["items"]


def _hold(screen: Screen, seconds: float, place: str) -> Callable[[], int]:
    return lambda: screen.watch.hold(seconds, place)


class SceneRecorder:
    """Records each scene of `SCENES` and checks the value it shows."""

    def __init__(self, pages: Pages, screens: Screens, stack: Stack, gateway: Gateway) -> None:
        """Store the pages, the screen URLs, the stack and the gateway call."""
        self._pages = pages
        self._screens = screens
        self._stack = stack
        self._gateway = gateway

    def record(self, scene: Scene, meta: RecordingMeta) -> SceneResult:
        """Record one scene.

        Args:
            scene: The scene.
            meta: What the title page shows.

        Returns:
            The recorded files and the check.
        """
        key = scene.step or scene.screen
        if key == "title":
            return self._local(scene, title_page(meta), "title: the page was scanned before it showed.")
        if key == "closing":
            return self._local(scene, closing_page(), "closing: the page was scanned before it showed.")
        scenes: dict[str, Callable[[Scene], SceneResult]] = {
            "DP-1": self._start_position,
            "DP-2": self._mutation,
            "DP-3": self._chain_run,
            "DP-4": self._layers,
            "DP-5": self._quarantine,
            "ML-1": self._lineage,
            "GW-3": self._gateway_answer,
        }
        return scenes[key](scene)

    @staticmethod
    def _name(scene: Scene, suffix: str = "") -> str:
        return f"{scene.number:02d}{suffix}"

    @staticmethod
    def _caption(scene: Scene, text: str | None = None) -> str | None:
        if scene.step is None:
            return None
        return f"{scene.step}: {text or scene.caption}"

    def _local(self, scene: Scene, document: str, check: str) -> SceneResult:
        main, place = self._pages.main, self._name(scene)
        main.watch.scan_text(document, place)
        main.page.goto("about:blank", timeout=SCREEN_TIMEOUT_MS)
        main.page.set_content(document, timeout=SCREEN_TIMEOUT_MS)
        segment = main.recorder.segment(place, self._caption(scene), _hold(main, scene.hold_seconds, place))
        return SceneResult(segments=[segment], check=check)

    def _start_position(self, scene: Scene) -> SceneResult:
        check = check_start(read_frame(self._stack.runner, QUERIES["Q1"], []))
        duckdb, place = self._pages.duckdb, self._name(scene)
        self._pages.notebook.run("Q1", place)
        segment = duckdb.recorder.segment(place, self._caption(scene), _hold(duckdb, scene.hold_seconds, place))
        return SceneResult(segments=[segment], check=check)

    def _mutation(self, scene: Scene) -> SceneResult:
        output = seed_published(self._stack.runner, self._stack.clock, "mutate-fte")
        check = check_seed_output(output)
        return self._local(scene, terminal_page(MUTATION_COMMAND, output), check)

    def _chain_run(self, scene: Scene) -> SceneResult:
        chain, known, main = self._stack.chain, self._stack.known, self._pages.main
        first, second = self._name(scene, "a"), self._name(scene, "b")
        started = time.monotonic()
        run_id = chain.launch()
        known.add(run_id)
        main.page.goto(self._screens.run(run_id), timeout=SCREEN_TIMEOUT_MS)
        main.watch.wait_for_text(CHAIN_JOB_NAME, first)
        before = main.recorder.segment(first, self._caption(scene), _hold(main, scene.hold_seconds, first))
        chain.await_run(run_id, frozenset(known))
        run_seconds = time.monotonic() - started
        main.page.reload(timeout=SCREEN_TIMEOUT_MS)
        main.watch.wait_for_text(RUN_SUCCESS_TEXT, second)
        caption = self._caption(scene, cut_caption(run_seconds))
        after = main.recorder.segment(second, caption, _hold(main, scene.hold_seconds, second))
        check = f"DP-3: run {run_id} ended in SUCCESS after {round(run_seconds)} s."
        return SceneResult(segments=[before, after], check=check)

    def _layers(self, scene: Scene) -> SceneResult:
        runner = self._stack.runner
        check = check_layers(*(read_frame(runner, QUERIES[name], []) for name in LAYER_QUERIES))
        duckdb, notebook, place = self._pages.duckdb, self._pages.notebook, self._name(scene)
        first, *rest = LAYER_QUERIES
        notebook.run(first, place)

        def body() -> int:
            scans = duckdb.watch.hold(scene.hold_seconds, place)
            for name in rest:
                scans += notebook.run(name, place)
                scans += duckdb.watch.hold(scene.hold_seconds, place)
            return scans

        segment = duckdb.recorder.segment(place, self._caption(scene), body)
        return SceneResult(segments=[segment], check=check)

    def _quarantine(self, scene: Scene) -> SceneResult:
        q5 = read_frame(self._stack.runner, QUERIES["Q5"], [])
        check = check_quarantine(q5, self._stack.chain.latest_check(list(QUARANTINE_ASSET), CHECK_NAME))
        main, duckdb = self._pages.main, self._pages.duckdb
        first, second = self._name(scene, "a"), self._name(scene, "b")
        main.page.goto(self._screens.checks(), timeout=SCREEN_TIMEOUT_MS)
        main.watch.wait_for_text(CHECK_NAME, first)
        checks = main.recorder.segment(first, self._caption(scene), _hold(main, scene.hold_seconds, first))
        self._pages.notebook.run("Q5", second)
        rows = duckdb.recorder.segment(second, self._caption(scene), _hold(duckdb, scene.hold_seconds, second))
        return SceneResult(segments=[checks, rows], check=check)

    def _lineage(self, scene: Scene) -> SceneResult:
        main, place = self._pages.main, self._name(scene)
        main.page.goto(self._screens.lineage(), timeout=SCREEN_TIMEOUT_MS)
        main.watch.wait_for_text(LINEAGE_TEXT, place)
        segment = main.recorder.segment(place, self._caption(scene), _hold(main, scene.hold_seconds, place))
        return SceneResult(segments=[segment], check=f"ML-1: Marquez shows the lineage of {LINEAGE_DATASET}.")

    def _gateway_answer(self, scene: Scene) -> SceneResult:
        items = gateway_items(self._gateway)
        check = check_gateway(items)
        document = terminal_page(GATEWAY_COMMAND, jq_output(employee_summary(items)))
        return self._local(scene, document, check)


def prepare_start(stack: Stack) -> str:
    """Set the starting position of VB-5 and VB-6 and return `$T0`.

    Each seed command waits until Debezium published its changes, before the next step.

    Args:
        stack: The runner, the chain, the run ids that are not foreign and the clock.

    Returns:
        The container time after the last preparing run, formatted for `changed_since`.
    """
    for command in ("reset", "init"):
        seed_published(stack.runner, stack.clock, command)
    stack.known.add(stack.chain.materialize(frozenset(stack.known)))
    seed_published(stack.runner, stack.clock, "inject-bad")
    stack.known.add(stack.chain.materialize(frozenset(stack.known)))
    return format_t0(container_now(stack.runner))


def media_tags(report: MediaReport) -> dict[str, str]:
    """Return the tags of the video by `format.<tag>` and `stream <n>.<tag>`."""
    tags = {f"format.{tag}": value for tag, value in report.format.tags.items()}
    for index, stream in enumerate(report.streams):
        tags.update({f"stream {index}.{tag}": value for tag, value in stream.tags.items()})
    return tags


def join_scenes(output_dir: Path, files: Sequence[Path], guard: SecretGuard) -> MediaReport:
    """Join the scene files into the video and check its bytes and metadata.

    Args:
        output_dir: Folder of the recording.
        files: Scene files in order.
        guard: The guard of the recording.

    Returns:
        The `ffprobe` report of the video.

    Raises:
        SecretLeakError: The video bytes or its metadata hold a secret or an unknown tag.
        RecordingTooLongError: The video is longer than the limit.
    """
    scenes_dir = output_dir / SCENES_DIR_NAME
    list_file = scenes_dir / LIST_NAME
    list_file.write_text(concat_list(files), encoding="utf-8")
    video = output_dir / VIDEO_NAME
    run_tool(concat_argv(list_file, video), TOOL_TIMEOUT_SECONDS)
    probe_output = run_tool(probe_argv(video), TOOL_TIMEOUT_SECONDS)
    report = MediaReport.model_validate_json(probe_output)
    media_duration(report)
    findings = [
        *check_media_metadata(report, guard),
        *guard.scan_bytes(probe_output, "ffprobe output"),
        *guard.scan_bytes(video.read_bytes(), VIDEO_NAME),
    ]
    raise_findings(findings)
    return report


def check_tools() -> None:
    """Stop when a program that the recording calls is missing.

    Raises:
        FileNotFoundError: A program is not on the path.
    """
    missing = [tool for tool in REQUIRED_TOOLS if shutil.which(tool) is None]
    if missing:
        msg = f"missing programs: {', '.join(missing)}"
        raise FileNotFoundError(msg)


def open_screen(context: BrowserContext, guard: SecretGuard, domain: str, scenes_dir: Path) -> Screen:
    """Open a recording page whose watch checks every navigation."""
    page = context.new_page()
    watch = Watch(page, guard, domain)
    page.on("framenavigated", watch.on_navigation)
    return Screen(page, watch, Recorder(page, watch, scenes_dir))


def record_scenes(recorder: SceneRecorder, meta: RecordingMeta) -> tuple[list[Path], dict[int, int], dict[int, str]]:
    """Record every scene and stop when a scene is longer than its maximum.

    Returns:
        The scene files in order, the scans per scene and the check per scene.
    """
    files: list[Path] = []
    measurements: dict[int, int] = {}
    checks: dict[int, str] = {}
    for scene in SCENES:
        result = recorder.record(scene, meta)
        check_scene_time(scene, [segment.seconds for segment in result.segments])
        files.extend(segment.path for segment in result.segments)
        measurements[scene.number] = sum(segment.scans for segment in result.segments)
        checks[scene.number] = result.check
        logger.info("Scene %s recorded: %s", scene.number, result.check)
    return files, measurements, checks


def record() -> Path:
    """Record the chain and write the video, the report and the contact sheet.

    Returns:
        The output folder.
    """
    check_debug_env(os.environ)
    demo = DemoSettings()
    settings = RecordSettings()
    viewer = load_viewer(settings.viewer_file)
    with_role, _ = load_accounts(demo.clients_file)
    check_tools()
    screens = Screens(demo.domain)
    with demo_http_client() as http:
        token = fetch_token(http, demo, with_role)
        known_secrets = load_known_secrets(ENV_FILE_PATH, [demo.clients_file, settings.viewer_file])
        guard = SecretGuard({**known_secrets, TOKEN_NAME: token.get_secret_value()})
        with trusted_ca_home(settings.ca_file) as home, sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, env={**os.environ, "HOME": str(home)})
            context = browser.new_context(viewport=VIEWPORT)
            check_probe(context, guard)
            login(context, viewer, screens, demo.domain)
            warm_up(context, screens)
            guard = guard.with_values(cookie_values(context))
            commit = run_tool(["git", "rev-parse", "--short", "HEAD"], TOOL_TIMEOUT_SECONDS).decode().strip()
            now = datetime.now().astimezone()
            meta = RecordingMeta(environment=settings.record_environment, commit=commit, recorded_on=now.date())
            output_dir = output_dir_for(settings.output_root, now)
            scenes_dir = output_dir / SCENES_DIR_NAME
            with logged_output(output_dir):
                runner = docker_runner()
                clock = SystemClock()
                chain = Chain(docker_graphql(runner), RunLimits(), clock)
                with recording_guard(stopped_schedule(chain), output_dir) as snapshot:
                    scenes_dir.mkdir(mode=SCENES_DIR_MODE)
                    stack = Stack(runner, chain, set(snapshot), clock)
                    t0 = prepare_start(stack)
                    logger.info("The starting position is ready, T0 is %s.", t0)
                    duckdb = open_screen(context, guard, demo.domain, scenes_dir)
                    notebook = DuckDbScreen(duckdb, screens.host("duckdb"))
                    notebook.open()
                    pages = Pages(open_screen(context, guard, demo.domain, scenes_dir), duckdb, notebook)
                    gateway = Gateway(http, screens.gateway(), token, t0)
                    files, measurements, checks = record_scenes(SceneRecorder(pages, screens, stack, gateway), meta)
                    browser.close()
                    media = join_scenes(output_dir, files, guard)
                    report = RecordingReport(
                        meta=meta,
                        probe_ok=True,
                        measurements=measurements,
                        checks=checks,
                        duration_seconds=media_duration(media),
                        metadata=media_tags(media),
                        ignored_names=guard.ignored_names,
                    )
                    logger.info("The video lasts %.1f s.", report.duration_seconds)
                    raise_findings(guard.scan((output_dir / LOG_NAME).read_text(encoding="utf-8"), LOG_NAME))
                    video = output_dir / VIDEO_NAME
                    run_tool(contact_sheet_argv(video, output_dir / SHEET_NAME), TOOL_TIMEOUT_SECONDS)
                    shutil.rmtree(scenes_dir)
                    text = render_report(report)
                    raise_findings(guard.scan(text, REPORT_NAME))
                    (output_dir / REPORT_NAME).write_text(text, encoding="utf-8")
    return output_dir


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
        output_dir = record()
    except Exception:
        logger.exception("The recording failed. No video was kept.")
        return 1
    logger.info("The recording is in %s.", output_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
