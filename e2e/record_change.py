"""Film one change from pull request to running platform in stages. The recorder only reads."""

import sys
from pathlib import Path
from typing import NamedTuple

from change_plan import (
    APPLY_COMMAND,
    CHANGE_LIMIT_SECONDS,
    CHANGE_SCENES,
    COMMENTS,
    KUSTOMIZATION,
    NEW_RELEASE_INTERVAL,
    NEW_SYNC_INTERVAL,
    OLD_RELEASE_INTERVAL,
    OLD_SYNC_INTERVAL,
    PULL_REQUEST,
    RELEASE,
    RELEASE_FILE,
    SOURCE,
    STAGES,
    SYNC_FILE,
    Comment,
    FluxObject,
    PullRequest,
    apply_answer,
    apply_command,
    change_closing_page,
    change_title_page,
    cut_seconds,
    flux_table,
    merge_of,
    plan_answer,
    read_comments,
    read_pull_request,
    reconciled_at,
    scene_after_cut,
)
from film import FilmSegment
from platform_plan import PlatformCheckError
from pydantic import Field
from record import SCREEN_TIMEOUT_MS
from record_platform import Stage, browser_context, show
from stage_recorder import (
    Command,
    PreparedStage,
    StagedVideo,
    StageFilm,
    StageSettings,
    Studio,
    film_page,
    film_scene,
    film_terminal,
    open_stage,
    run_command,
    run_stages,
)

VIDEO_NAME = "video-3-pr-tot-platform"
SCENES = {scene.key: scene for scene in CHANGE_SCENES}
NUMBER_PATTERN = r"^([1-9][0-9]*)?$"
DIFF_FILE = "[data-tagsearch-path='{path}']"
ADDED_LINE = "tr:has(td.blob-code-addition):has-text('{text}')"
COMMENT = "#issuecomment-{id} .timeline-comment"
COMMENT_TEXT = ".comment-body :text('{text}')"
MERGED_LABEL = "[data-component=StateLabel][data-status=pullMerged]"
MERGED_HEADER = f"[data-component=PageHeader]:has({MERGED_LABEL})"
# GitHub sets its text in 12 and 14 pixels, which is too small in a video. The space at the top is for the AI label.
# The header of a file sticks to the top of the page, and then covers the first line of the diff.
ONLY_THIS_SCRIPT = """(element) => {
  document.body.replaceChildren(element);
  element.querySelectorAll('.sticky-file-header').forEach((header) => { header.style.position = 'static'; });
  Object.assign(document.body.style, { padding: '80px 32px 32px', zoom: '1.3' });
}"""
# The lines of a diff touch each other, so the next line hides a part of the ring.
IN_FRONT_SCRIPT = "(element) => { element.style.position = 'relative'; element.style.zIndex = 1; }"


class ChangeSettings(StageSettings):
    """Settings of the video of a change, read from the environment.

    Attributes:
        pr: Number of the pull request. The stage `before` and `finish` do not need it.
        kubeconfig: Kubeconfig of dev.
    """

    pr: str = Field(default="", pattern=NUMBER_PATTERN)
    kubeconfig: Path = Field(default_factory=lambda: Path.home() / ".config/platform/kubeconfig-padc-dev.yaml")


class WebPart(NamedTuple):
    """The part of a web page that a scene shows.

    Attributes:
        url: Address of the page.
        element: Selector of the part.
        line: Selector of the elements in the part that the subtitle is about. They get a ring.
        count: How many of those elements there are.
    """

    url: str
    element: str
    line: str
    count: int = 1


class ChangeFilm:
    """Checks what each stage of the change shows, and films it."""

    def __init__(self, settings: ChangeSettings, command: Command) -> None:
        """Store the settings and the function that runs a program."""
        self._settings = settings
        self._command = command

    def before(self) -> StageFilm:
        """Check the old intervals, and return the film of the title page and both intervals."""
        source = flux_table(self._kubectl(SOURCE), OLD_SYNC_INTERVAL)
        release = flux_table(self._kubectl(RELEASE), OLD_RELEASE_INTERVAL)

        def film(studio: Studio) -> list[FilmSegment]:
            stage = _guest(studio)
            return [
                *film_page(stage, SCENES["title"], change_title_page(studio.meta)),
                *film_terminal(stage, SCENES["source"], (SOURCE.command, source), f"source: every {OLD_SYNC_INTERVAL}"),
                *film_terminal(
                    stage, SCENES["release"], (RELEASE.command, release), f"release: every {OLD_RELEASE_INTERVAL}"
                ),
            ]

        return film

    def plan(self) -> StageFilm:
        """Check the plan of Atlantis, and return the film of both changed files and the plan."""
        number = self._number("plan")
        pull = self._pull_request(number)
        answer = plan_answer(self._comments(number))
        scene = scene_after_cut(SCENES["plan"], cut_seconds(pull.created_at, answer.comment.created_at))
        files = f"{pull.html_url}/files"
        sync = ADDED_LINE.format(text=f'sync_interval = "{NEW_SYNC_INTERVAL}"')
        release = ADDED_LINE.format(text=f"interval: {NEW_RELEASE_INTERVAL}")
        parts = [
            WebPart(files, DIFF_FILE.format(path=SYNC_FILE), sync),
            WebPart(files, DIFF_FILE.format(path=RELEASE_FILE), release, count=2),
        ]

        def film(studio: Studio) -> list[FilmSegment]:
            stage = _guest(studio)
            shots = [lambda part=part: show_part(stage, part) for part in parts]
            comment = comment_part(pull, answer.comment, answer.line)
            return [
                *film_scene(stage, SCENES["diff"], shots, "diff: the new intervals are added lines"),
                *film_scene(stage, scene, [lambda: show_part(stage, comment)], f"plan: {answer.line}"),
            ]

        return film

    def apply(self) -> StageFilm:
        """Check the apply and the new interval, and return the film of the command, the answer and the interval."""
        number = self._number("apply")
        pull = self._pull_request(number)
        comments = self._comments(number)
        answer = apply_answer(comments)
        command = apply_command(comments, answer)
        seconds = cut_seconds(plan_answer(comments).comment.created_at, answer.comment.created_at)
        source = flux_table(self._kubectl(SOURCE), NEW_SYNC_INTERVAL)

        def film(studio: Studio) -> list[FilmSegment]:
            stage = _guest(studio)
            asked = comment_part(pull, command, APPLY_COMMAND)
            answered = comment_part(pull, answer.comment, answer.line)
            return [
                *film_scene(stage, SCENES["command"], [lambda: show_part(stage, asked)], f"command: {APPLY_COMMAND}"),
                *film_scene(
                    stage,
                    scene_after_cut(SCENES["applied"], seconds),
                    [lambda: show_part(stage, answered)],
                    f"applied: {answer.line}",
                ),
                *film_terminal(stage, SCENES["faster"], (SOURCE.command, source), f"faster: every {NEW_SYNC_INTERVAL}"),
            ]

        return film

    def merge(self) -> StageFilm:
        """Check the merge, and return the film of the state of the pull request."""
        number = self._number("merge")
        pull = self._pull_request(number)
        merge = merge_of(pull)
        applied = apply_answer(self._comments(number)).comment.created_at
        scene = scene_after_cut(SCENES["merged"], cut_seconds(applied, merge.at))

        def film(studio: Studio) -> list[FilmSegment]:
            stage = _guest(studio)
            part = WebPart(pull.html_url, MERGED_HEADER, MERGED_LABEL)
            return film_scene(stage, scene, [lambda: show_part(stage, part)], "merged: GitHub shows the state Merged")

        return film

    def after(self) -> StageFilm:
        """Check that dev runs the merge commit, and return the film of it, the new interval and the closing page."""
        merge = merge_of(self._pull_request(self._number("after")))
        kustomization = self._kubectl(KUSTOMIZATION)
        scene = scene_after_cut(SCENES["revision"], cut_seconds(merge.at, reconciled_at(kustomization, merge.commit)))
        applied = flux_table(kustomization, NEW_SYNC_INTERVAL)
        release = flux_table(self._kubectl(RELEASE), NEW_RELEASE_INTERVAL)

        def film(studio: Studio) -> list[FilmSegment]:
            stage = _guest(studio)
            return [
                *film_terminal(stage, scene, (KUSTOMIZATION.command, applied), "revision: the merge commit"),
                *film_terminal(
                    stage, SCENES["updated"], (RELEASE.command, release), f"updated: every {NEW_RELEASE_INTERVAL}"
                ),
                *film_page(stage, SCENES["closing"], change_closing_page()),
            ]

        return film

    def _number(self, stage: str) -> str:
        if not self._settings.pr:
            msg = f"stage {stage} needs the number of the pull request, run `just demo-record-change {stage} <pr>`"
            raise ValueError(msg)
        return self._settings.pr

    def _pull_request(self, number: str) -> PullRequest:
        return read_pull_request(self._command(["gh", "api", PULL_REQUEST.format(number=number)]))

    def _comments(self, number: str) -> list[Comment]:
        return read_comments(self._command(["gh", "api", "--paginate", "--slurp", COMMENTS.format(number=number)]))

    def _kubectl(self, target: FluxObject) -> str:
        kubectl = ["kubectl", "--kubeconfig", str(self._settings.kubeconfig), "get", target.kind, target.name]
        return self._command([*kubectl, "--namespace", target.namespace, "-o", "json"])


def _guest(studio: Studio) -> Stage:
    return open_stage(studio, browser_context(studio.browser))


def comment_part(pull: PullRequest, comment: Comment, text: str) -> WebPart:
    """Describe one comment of a pull request, with a ring around a text in it.

    Args:
        pull: The pull request.
        comment: The comment.
        text: The text, without a single quote.

    Returns:
        The part of the page of the pull request.
    """
    return WebPart(pull.html_url, COMMENT.format(id=comment.id), COMMENT_TEXT.format(text=text))


def show_part(stage: Stage, part: WebPart) -> None:
    """Open a web page, remove everything around the part, and put a ring around its lines.

    Args:
        stage: The page and its camera.
        part: The part to show.

    Raises:
        PlatformCheckError: The part has another number of lines than the subtitle says.
    """
    page, camera = stage
    show(page, part.url, f"{part.element} >> {part.line}")
    page.locator(part.element).first.evaluate(ONLY_THIS_SCRIPT, timeout=SCREEN_TIMEOUT_MS)
    lines = page.locator(part.line)
    if lines.count() != part.count:
        msg = f"the page shows {lines.count()} lines for this scene, expected {part.count}"
        raise PlatformCheckError(msg)
    for number in range(part.count):
        camera.highlight(f"{part.line} >> nth={number}")
        lines.nth(number).evaluate(IN_FRONT_SCRIPT, timeout=SCREEN_TIMEOUT_MS)
    lines.last.scroll_into_view_if_needed(timeout=SCREEN_TIMEOUT_MS)


def change_video() -> StagedVideo:
    """Read the settings and describe the video.

    Returns:
        The video with one prepared function per stage.

    Raises:
        ValidationError: A setting has a wrong value.
    """
    settings = ChangeSettings()
    film = ChangeFilm(settings, run_command)
    return StagedVideo(
        name=VIDEO_NAME,
        environment="OVHcloud dev",
        limit_seconds=CHANGE_LIMIT_SECONDS,
        output_root=settings.output_root,
        known={},
        stages={stage: PreparedStage(getattr(film, stage)) for stage in STAGES},
    )


if __name__ == "__main__":
    sys.exit(run_stages(sys.argv[1:], change_video))
