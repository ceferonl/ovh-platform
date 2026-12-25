"""Offline tests for the settings and the stages without a login in `e2e/record_install.py`."""

import json
import re
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import create_autospec

import pytest
from film import FilmSegment
from film_screen import FilmScreen
from install_plan import STAGES
from platform_plan import PlatformCheckError
from playwright.sync_api import Browser, Page
from recipe_log import RecipeRunError
from record_install import InstallFilm, InstallSettings, install_video, newest_run
from record_platform import Stage
from recording_plan import RecordingMeta
from secret_guard import SecretGuard
from stage_recorder import Studio

REPO_ROOT = Path(__file__).resolve().parents[2]
META = RecordingMeta(environment="OVHcloud, regio GRA11", commit="abc1234", recorded_on=date(2027, 1, 14))
STARTED = datetime(2027, 1, 15, 7, 30, tzinfo=UTC)
RUN_ID = "11111111-2222-3333-4444-555555555555"
APPLY_LOG = "Apply complete! Resources: 12 added, 0 changed, 0 destroyed.\n\nOutputs:\n\nducklake_bucket = 'geheim'\n"
ANSWERS = "no-token=401 no-role=403 with-role=200"
NODES = {
    "items": [
        {
            "status": {
                "addresses": [{"address": "10.0.0.1"}],
                "conditions": [{"type": "Ready", "status": "True"}],
                "nodeInfo": {"kubeletVersion": "v1.36.6"},
            }
        }
    ]
}


def _pod(name: str) -> dict[str, object]:
    owners = [{"kind": "ReplicaSet", "name": f"{name}-5f6d7c8b9"}]
    return {
        "metadata": {"name": f"{name}-5f6d7c8b9-x2x4z", "ownerReferences": owners},
        "status": {"phase": "Running", "containerStatuses": [{"ready": True}]},
    }


PODS = {"items": [_pod(name) for name in ("srdp-zitadel", "srdp-dagster-webserver", "api")]}


class FakeCamera(FilmScreen):
    """Lists the terminal pages, and returns a segment without filming."""

    def __init__(self) -> None:
        """Start without a page."""
        self.terminals: list[tuple[str, str]] = []

    def show_terminal(self, command: str, output: str) -> None:
        """List the command and its output."""
        self.terminals.append((command, output))

    def film(self, name: str, texts: tuple[str, ...], check: str, during: object = None) -> FilmSegment:  # noqa: ARG002
        """Return a segment with the given texts."""
        return FilmSegment(path=Path(f"{name}.webm"), seconds=1, texts=texts, check=check)


class FakePrograms:
    """Lists the calls, and prints the same answer for every program."""

    def __init__(self, answer: str) -> None:
        """Store the answer."""
        self.answer = answer
        self.calls: list[list[str]] = []

    def __call__(self, argv: Sequence[str]) -> str:
        """List the call and return the answer."""
        self.calls.append(list(argv))
        return self.answer


@pytest.fixture
def camera(monkeypatch: pytest.MonkeyPatch) -> FakeCamera:
    """Give every stage a page without a browser and this camera."""
    camera = FakeCamera()
    stage = Stage(create_autospec(Page, instance=True), camera)
    monkeypatch.setattr("record_install.open_stage", lambda _studio, _context: stage)
    return camera


@pytest.fixture
def studio(tmp_path: Path) -> Studio:
    return Studio(create_autospec(Browser, instance=True), SecretGuard({}), tmp_path, META, STARTED)


@pytest.fixture
def settings(tmp_path: Path) -> InstallSettings:
    return InstallSettings(kubeconfig=Path("/k/config"), install_logs=tmp_path)


def _keys(segments: Sequence[FilmSegment]) -> list[str]:
    return [segment.path.stem for segment in segments]


def _write_apply_run(folder: Path, exit_code: str) -> None:
    for suffix, text in {"log": APPLY_LOG, "start": "1800000000", "end": "1800000410", "rc": exit_code}.items():
        (folder / f"prod-apply.{suffix}").write_text(text, encoding="utf-8")


def test_empty_films_the_count(settings: InstallSettings, camera: FakeCamera, studio: Studio) -> None:
    """The empty list of the read-only recipe shows as a zero, after the title."""
    programs = FakePrograms("")

    segments = InstallFilm(settings, programs).empty(studio)

    assert programs.calls == [["just", "prod-state-list"]]
    assert camera.terminals == [("just prod-state-list | wc -l", "0")]
    assert _keys(segments) == ["title-1", "state-1"]


def test_cluster_films_summary_and_nodes(
    tmp_path: Path, settings: InstallSettings, camera: FakeCamera, studio: Studio
) -> None:
    """The summary shows without the outputs, and its subtitles name the real length."""
    _write_apply_run(tmp_path, "0")
    programs = FakePrograms(json.dumps(NODES))

    segments = InstallFilm(settings, programs).cluster(studio)

    assert programs.calls == [["kubectl", "--kubeconfig", "/k/config", "get", "nodes", "-o", "json"]]
    assert camera.terminals == [
        ("just prod-apply", "Apply complete! Resources: 12 added, 0 changed, 0 destroyed."),
        ("kubectl get nodes", "NODE   STATUS   VERSION\n1      Ready    v1.36.6"),
    ]
    assert _keys(segments) == ["apply-1", "nodes-1"]
    assert segments[0].texts[-1] == "Hier is ongeveer 7 minuten geknipt."


def test_old_apply_is_not_filmed(tmp_path: Path, settings: InstallSettings, camera: FakeCamera, studio: Studio) -> None:
    """A result that an earlier installation left behind stops the stage."""
    _write_apply_run(tmp_path, "0")
    later = studio._replace(started_at=STARTED + timedelta(hours=1))

    with pytest.raises(PlatformCheckError, match="before this recording"):
        InstallFilm(settings, FakePrograms(json.dumps(NODES))).cluster(later)

    assert camera.terminals == []


def test_failed_apply_is_not_filmed(
    tmp_path: Path, settings: InstallSettings, camera: FakeCamera, studio: Studio
) -> None:
    _write_apply_run(tmp_path, "1")

    with pytest.raises(RecipeRunError, match="exit code 1"):
        InstallFilm(settings, FakePrograms("")).cluster(studio)

    assert camera.terminals == []


def test_platform_films_the_pods(settings: InstallSettings, camera: FakeCamera, studio: Studio) -> None:
    programs = FakePrograms(json.dumps(PODS))

    segments = InstallFilm(settings, programs).platform(studio)

    assert programs.calls == [
        ["kubectl", "--kubeconfig", "/k/config", "get", "pods", "--namespace", "srdp", "-o", "json"]
    ]
    [(command, output)] = camera.terminals
    assert command == "kubectl get pods --namespace srdp"
    assert output.endswith("3 van de 3 pods in beeld")
    assert _keys(segments) == ["pods-1"]


def test_answers_film_codes_and_closing(settings: InstallSettings, camera: FakeCamera, studio: Studio) -> None:
    """The check runs against the cluster of the setting, and the closing page comes last."""
    programs = FakePrograms(f"{ANSWERS}\n")

    segments = InstallFilm(settings, programs).answers(studio)

    assert programs.calls == [["just", "--set", "kubeconfig", "/k/config", "prod-oeapi-check"]]
    assert camera.terminals == [("just prod-oeapi-check", ANSWERS)]
    assert _keys(segments) == ["answers-1", "closing-1"]


@pytest.mark.parametrize("stage", ["login", "chain"])
def test_stage_needs_a_domain(settings: InstallSettings, camera: FakeCamera, studio: Studio, stage: str) -> None:
    """A stage on the platform says how to run it when the domain is missing."""
    with pytest.raises(ValueError, match="SRDP_DOMAIN"):
        getattr(InstallFilm(settings, FakePrograms("")), stage)(studio)


@pytest.mark.parametrize(("status", "minutes"), [("SUCCESS", 5), ("FAILURE", 5), ("SUCCESS", 40)])
def test_newest_run_is_recent_success(status: str, minutes: int) -> None:
    """Only a run that ended with success a short time ago is filmed."""
    page = create_autospec(Page, instance=True)
    ended = (datetime.now(tz=UTC) - timedelta(minutes=minutes)).timestamp()
    run = {"runId": RUN_ID, "status": status, "endTime": ended}
    page.request.post.return_value.json.return_value = {"data": {"runsOrError": {"results": [run]}}}

    if (status, minutes) == ("SUCCESS", 5):
        assert newest_run(page, "https://dagster.example.test") == RUN_ID
        assert page.request.post.call_args.args == ("https://dagster.example.test/graphql",)
    else:
        with pytest.raises(PlatformCheckError, match="hr_chain_job"):
            newest_run(page, "https://dagster.example.test")


def test_video_hides_domain_and_viewer(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The domain and the login of this platform are known values, and the stages have the fixed order."""
    viewer = tmp_path / ".config/platform/ovhcloud/demo-viewer.secrets"
    viewer.parent.mkdir(parents=True)
    viewer.write_text("VIEWER_LOGIN_NAME=demo-viewer\nVIEWER_PASSWORD=synthetic\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("SRDP_DOMAIN", "10.0.0.1.nip.io")
    monkeypatch.delenv("SRDP_VIEWER_FILE", raising=False)

    video = install_video()

    assert set(video.known.values()) == {"10.0.0.1.nip.io", "demo-viewer", "synthetic"}
    assert tuple(video.stages) == STAGES
    assert video.environment == "OVHcloud, regio GRA11"


def test_region_matches_opentofu() -> None:
    """The title page names the region where OpenTofu makes the cluster."""
    variables = (REPO_ROOT / "deploy/opentofu/ovhcloud/variables.tf").read_text(encoding="utf-8")
    default = re.search(r'variable "kube_region" \{[^}]*default\s*=\s*"(\w+)"', variables)

    assert default is not None
    assert InstallSettings().kube_region == default[1]
