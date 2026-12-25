"""Offline tests for the settings and the checks before the film in `e2e/record_change.py`."""

import json
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import create_autospec

import pytest
from change_plan import STAGES
from film import FilmSegment
from film_screen import FilmScreen
from platform_plan import PlatformCheckError
from playwright.sync_api import Browser, Page
from record_change import ChangeFilm, ChangeSettings, WebPart, change_video
from record_platform import Stage
from recording_plan import RecordingMeta
from secret_guard import SecretGuard
from stage_recorder import PreparedStage, Studio

COMMIT = "0a1b2c3d4e5f60718293a4b5c6d7e8f901234567"
OTHER = "ffffffff4e5f60718293a4b5c6d7e8f901234567"
BOT = "platform-atlantis-nonprod[bot]"
DIR = "deploy/opentofu/ovhcloud/lakehouse/envs/dev"
PLAN = f"Ran Plan for dir: `{DIR}` workspace: `default`\n\n```diff\nPlan: 0 to add, 2 to change, 0 to destroy.\n```"
APPLY = f"Ran Apply for dir: `{DIR}` workspace: `default`\n\n```diff\napply of dev finished\n```"
NUMBERED_STAGES = ("plan", "apply", "merge", "after")
READY = [{"type": "Ready", "status": "True"}]


def _comment(number: int, login: str, moment: str, body: str) -> dict[str, object]:
    return {"id": number, "user": {"login": login}, "created_at": f"2027-01-15T{moment}Z", "body": body}


COMMENTS = [
    _comment(1, BOT, "08:05:00", PLAN),
    _comment(2, "somebody", "08:09:00", f"atlantis apply -d {DIR}"),
    _comment(3, BOT, "08:15:00", APPLY),
]


class FakeCamera(FilmScreen):
    """Lists the terminal pages and the parts of web pages, and returns a segment without filming."""

    def __init__(self) -> None:
        """Start without a page."""
        self.terminals: list[tuple[str, str]] = []
        self.parts: list[WebPart] = []

    def show_terminal(self, command: str, output: str) -> None:
        """List the command and its output."""
        self.terminals.append((command, output))

    def film(self, name: str, texts: tuple[str, ...], check: str, during: object = None) -> FilmSegment:  # noqa: ARG002
        """Return a segment with the given texts."""
        return FilmSegment(path=Path(f"{name}.webm"), seconds=1, texts=texts, check=check)


class FakePlatform:
    """Answers `gh` and `kubectl` like the platform after the merge, and lists the calls."""

    def __init__(self, **changes: str) -> None:
        """Store the values that differ from the platform after the merge."""
        self.calls: list[list[str]] = []
        self._sync = changes.get("sync", "1m")
        self._release = changes.get("release", "10m")
        self._applied = changes.get("applied", COMMIT)

    def __call__(self, argv: Sequence[str]) -> str:
        """List the call and return the answer."""
        self.calls.append(list(argv))
        if argv[0] == "gh":
            return json.dumps([COMMENTS] if argv[-1].endswith("/comments") else self._pull_request())
        name = argv[argv.index("get") + 2]
        status = {
            "flux2-sync": {"artifact": {"revision": f"main@sha1:{self._applied}"}},
            "apps": {"lastAppliedRevision": f"main@sha1:{self._applied}", "history": [self._history()]},
        }.get(name, {})
        interval = self._release if name == "external-dns-ingress" else self._sync
        return json.dumps(
            {"metadata": {"name": name}, "spec": {"interval": interval}, "status": {"conditions": READY, **status}}
        )

    def _pull_request(self) -> dict[str, object]:
        return {
            "html_url": "https://example.test/pull/7",
            "created_at": "2027-01-15T08:00:00Z",
            "merged_at": "2027-01-15T08:22:00Z",
            "merge_commit_sha": COMMIT,
        }

    def _history(self) -> dict[str, object]:
        return {
            "firstReconciled": "2027-01-15T08:22:50Z",
            "lastReconciledStatus": "ReconciliationSucceeded",
            "metadata": {"revision": f"main@sha1:{self._applied}"},
        }


@pytest.fixture
def camera(monkeypatch: pytest.MonkeyPatch) -> FakeCamera:
    """Give every stage a page without a browser and this camera. The parts of a web page always show."""
    camera = FakeCamera()
    stage = Stage(create_autospec(Page, instance=True), camera)
    monkeypatch.setattr("record_change.open_stage", lambda _studio, _context: stage)
    monkeypatch.setattr("record_change.show_part", lambda _stage, part: camera.parts.append(part))
    return camera


@pytest.fixture
def studio(tmp_path: Path) -> Studio:
    meta = RecordingMeta(environment="OVHcloud dev", commit="abc1234", recorded_on=date(2027, 1, 14))
    started = datetime(2027, 1, 15, 7, 30, tzinfo=UTC)
    return Studio(create_autospec(Browser, instance=True), SecretGuard({}), tmp_path, meta, started)


def _film(platform: FakePlatform, number: str = "7") -> ChangeFilm:
    return ChangeFilm(ChangeSettings(pr=number, kubeconfig=Path("/k/config")), platform)


@pytest.mark.parametrize("stage", NUMBERED_STAGES)
def test_stage_needs_pr_number(stage: str) -> None:
    """Without a number the stage stops before it asks GitHub or the cluster."""
    platform = FakePlatform()

    with pytest.raises(ValueError, match=f"stage {stage} needs the number of the pull request"):
        getattr(_film(platform, ""), stage)()

    assert platform.calls == []


@pytest.mark.parametrize("number", ["retake", "0", "-7", "7a", "7\n", "../1"])
def test_number_must_be_numeric(number: str) -> None:
    with pytest.raises(ValueError, match="pr"):
        ChangeSettings(pr=number)


def test_every_stage_checks_before_the_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every stage has a preparation, and the video has the fixed order, name and limit."""
    monkeypatch.delenv("SRDP_PR", raising=False)

    video = change_video()

    assert tuple(video.stages) == STAGES
    assert all(isinstance(stage, PreparedStage) for stage in video.stages.values())
    assert video.name == "video-3-pr-tot-platform"
    assert video.limit_seconds == 180


def test_number_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SRDP_PR", "42")

    assert ChangeSettings().pr == "42"


def test_before_films_the_old_intervals(camera: FakeCamera, studio: Studio) -> None:
    """This stage needs no number and asks only the cluster."""
    platform = FakePlatform(sync="2m", release="30m")

    segments = _film(platform, "").before()(studio)

    kubectl = ["kubectl", "--kubeconfig", "/k/config", "get"]
    assert platform.calls == [
        [*kubectl, "gitrepository", "flux2-sync", "--namespace", "flux-system", "-o", "json"],
        [*kubectl, "helmrelease", "external-dns-ingress", "--namespace", "external-dns", "-o", "json"],
    ]
    assert [output.splitlines()[1].split() for _, output in camera.terminals] == [
        ["flux2-sync", "2m", "Ready", "0a1b2c3d"],
        ["external-dns-ingress", "30m", "Ready"],
    ]
    assert [segment.path.stem for segment in segments] == ["title-1", "source-1", "release-1"]


def test_before_refuses_a_changed_cluster() -> None:
    """A cluster that already has the change is no starting point."""
    with pytest.raises(PlatformCheckError, match="flux2-sync has interval 1m, this stage needs 2m"):
        _film(FakePlatform(), "").before()


@pytest.mark.parametrize(
    ("stage", "segment", "cut"),
    [
        ("plan", "plan-1", "Hier is ongeveer 5 minuten geknipt."),
        ("apply", "applied-1", "Hier is ongeveer 10 minuten geknipt."),
        ("merge", "merged-1", "Hier is ongeveer 7 minuten geknipt."),
        ("after", "revision-1", "Hier is 50 seconden geknipt."),
    ],
)
def test_cut_uses_the_clock_of_the_platform(
    camera: FakeCamera, studio: Studio, stage: str, segment: str, cut: str
) -> None:
    """The first subtitle after the cut gives the time since the previous step, by the times of GitHub and Flux."""
    segments = getattr(_film(FakePlatform()), stage)()(studio)

    texts = {filmed.path.stem: filmed.texts for filmed in segments}
    assert texts[segment][0] == cut
    assert sum("geknipt" in text for filmed in segments for text in filmed.texts) == 1


@pytest.mark.parametrize(
    ("stage", "parts"),
    [
        (
            "plan",
            [
                WebPart(
                    "https://example.test/pull/7/files",
                    "[data-tagsearch-path='deploy/opentofu/ovhcloud/lakehouse/envs/dev/main.tf']",
                    "tr:has(td.blob-code-addition):has-text('sync_interval = \"1m\"')",
                    1,
                ),
                WebPart(
                    "https://example.test/pull/7/files",
                    "[data-tagsearch-path='deploy/gitops/clusters/ovhcloud/dev/apps/external-dns-values.yaml']",
                    "tr:has(td.blob-code-addition):has-text('interval: 10m')",
                    2,
                ),
                WebPart(
                    "https://example.test/pull/7",
                    "#issuecomment-1 .timeline-comment",
                    ".comment-body :text('Plan: 0 to add, 2 to change, 0 to destroy.')",
                    1,
                ),
            ],
        ),
        (
            "apply",
            [
                WebPart(
                    "https://example.test/pull/7",
                    "#issuecomment-2 .timeline-comment",
                    ".comment-body :text('atlantis apply')",
                    1,
                ),
                WebPart(
                    "https://example.test/pull/7",
                    "#issuecomment-3 .timeline-comment",
                    ".comment-body :text('apply of dev finished')",
                    1,
                ),
            ],
        ),
        (
            "merge",
            [
                WebPart(
                    "https://example.test/pull/7",
                    "[data-component=PageHeader]:has([data-component=StateLabel][data-status=pullMerged])",
                    "[data-component=StateLabel][data-status=pullMerged]",
                    1,
                ),
            ],
        ),
        ("after", []),
    ],
    ids=["plan", "apply", "merge", "after"],
)
def test_stage_films_the_named_parts(camera: FakeCamera, studio: Studio, stage: str, parts: list[WebPart]) -> None:
    """Each stage shows the files, comments and label that its subtitles name, in that order."""
    getattr(_film(FakePlatform()), stage)()(studio)

    assert camera.parts == parts


def test_apply_films_the_new_interval(camera: FakeCamera, studio: Studio) -> None:
    segments = _film(FakePlatform()).apply()(studio)

    [(command, output)] = camera.terminals
    assert command == "kubectl get gitrepository flux2-sync --namespace flux-system"
    assert output.splitlines()[1].split() == ["flux2-sync", "1m", "Ready", "0a1b2c3d"]
    assert [segment.path.stem for segment in segments] == ["command-1", "applied-1", "faster-1"]


def test_apply_waits_for_the_new_interval() -> None:
    with pytest.raises(PlatformCheckError, match="flux2-sync has interval 2m, this stage needs 1m"):
        _film(FakePlatform(sync="2m")).apply()


def test_after_films_merge_commit_and_release(camera: FakeCamera, studio: Studio) -> None:
    segments = _film(FakePlatform()).after()(studio)

    assert [output.splitlines()[1].split() for _, output in camera.terminals] == [
        ["apps", "1m", "Ready", "0a1b2c3d"],
        ["external-dns-ingress", "10m", "Ready"],
    ]
    assert [segment.path.stem for segment in segments] == ["revision-1", "updated-1", "closing-1"]


def test_after_needs_the_merge_commit() -> None:
    """A cluster on another commit is refused, also when the intervals are right."""
    with pytest.raises(PlatformCheckError, match="apps is on ffffffff"):
        _film(FakePlatform(applied=OTHER)).after()
