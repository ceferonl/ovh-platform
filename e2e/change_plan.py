"""Scenes, subtitle texts, local pages and value checks of the video of one change, from pull request to platform."""

import re
from collections.abc import Sequence
from datetime import datetime
from typing import NamedTuple

from install_plan import READY, Condition, parse_answer, text_table
from platform_plan import PlatformCheckError, PlatformScene
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, RootModel
from recording_plan import RecordingMeta, local_page, title_page
from stage_film import cut_text

STAGES = ("before", "plan", "apply", "merge", "after")
CHANGE_LIMIT_SECONDS = 180
OLD_SYNC_INTERVAL = "2m"
NEW_SYNC_INTERVAL = "1m"
OLD_RELEASE_INTERVAL = "30m"
NEW_RELEASE_INTERVAL = "10m"
# `gh api` fills in the owner and the name of the repository.
PULL_REQUEST = "repos/{{owner}}/{{repo}}/pulls/{number}"
COMMENTS = "repos/{{owner}}/{{repo}}/issues/{number}/comments"
PROJECT_DIR = "deploy/opentofu/ovhcloud/lakehouse/envs/dev"
SYNC_FILE = f"{PROJECT_DIR}/main.tf"
RELEASE_FILE = "deploy/gitops/clusters/ovhcloud/dev/apps/external-dns-values.yaml"
ATLANTIS_LOGIN = "platform-atlantis-nonprod[bot]"
APPLY_COMMAND = "atlantis apply"
DEV_APPLY_COMMANDS = (APPLY_COMMAND, f"{APPLY_COMMAND} -d {PROJECT_DIR}")
PLAN = "plan"
APPLY = "apply"
PLAN_LINE = "Plan: 0 to add, 2 to change, 0 to destroy."
# The Atlantis workflow hides the output of `tofu apply` and prints the first line after a success.
APPLY_LINES = ("apply of dev finished", "Apply complete!")
FAILURES = ("Failed**", "Error**", "Error:")
ANSWERED_COMMAND = re.compile(
    r"""^(?:Ran |\*\*)(plan|apply)\b|(?:execute '|cannot run ")(plan|apply)\b""", re.IGNORECASE
)
RECONCILED = "ReconciliationSucceeded"
REVISION_LENGTH = 8
MIN_CUT_SECONDS = 1

CHANGE_SCENES: tuple[PlatformScene, ...] = (
    PlatformScene(
        key="title",
        texts=(
            "Deze video volgt één wijziging, van voorstel tot draaiend platform.",
            "Dit is de ontwikkelomgeving, en alle gegevens zijn verzonnen.",
        ),
    ),
    PlatformScene(
        key="source",
        texts=(
            "De instellingen van het platform staan als code op GitHub.",
            "Het programma Flux haalt die code nu elke 2 minuten op.",
        ),
    ),
    PlatformScene(
        key="release",
        texts=(
            "Flux controleert ook elk onderdeel van het platform.",
            "Dit onderdeel voor webadressen krijgt elke 30 minuten een controle.",
        ),
    ),
    PlatformScene(
        key="diff",
        texts=(
            "Dit voorstel op GitHub laat Flux de code elke minuut ophalen.",
            "Twee onderdelen krijgen voortaan elke 10 minuten een controle.",
        ),
    ),
    PlatformScene(
        key="plan",
        texts=(
            "Het programma Atlantis rekent uit wat er in de cloud verandert.",
            "Dat zijn twee aanpassingen aan Flux: niets komt erbij of gaat weg.",
        ),
    ),
    PlatformScene(
        key="command",
        texts=("Met deze reactie krijgt Atlantis de opdracht om het plan uit te voeren.",),
    ),
    PlatformScene(
        key="applied",
        texts=("Atlantis meldt dat de uitvoering klaar is.",),
    ),
    PlatformScene(
        key="faster",
        texts=("Flux haalt de code nu elke minuut op.",),
    ),
    PlatformScene(
        key="merged",
        texts=("Merged betekent dat het voorstel nu in de hoofdversie van de code staat.",),
    ),
    PlatformScene(
        key="revision",
        texts=(
            "Flux heeft de nieuwe code opgehaald en toegepast.",
            "Onder REVISION staat het kenmerk van de samengevoegde wijziging.",
        ),
    ),
    PlatformScene(
        key="updated",
        texts=("Het onderdeel voor webadressen krijgt nu elke 10 minuten een controle.",),
    ),
    PlatformScene(
        key="closing",
        texts=("Het voorstel, het plan en de uitvoering blijven op GitHub te lezen.",),
    ),
)


class FluxObject(NamedTuple):
    """An object of Flux on the cluster."""

    kind: str
    name: str
    namespace: str

    @property
    def command(self) -> str:
        """Return the command that reads the object, for the terminal page."""
        return f"kubectl get {self.kind} {self.name} --namespace {self.namespace}"


SOURCE = FluxObject("gitrepository", "flux2-sync", "flux-system")
KUSTOMIZATION = FluxObject("kustomization", "apps", "flux-system")
RELEASE = FluxObject("helmrelease", "external-dns-ingress", "external-dns")


class _Metadata(BaseModel):
    name: str


class _Spec(BaseModel):
    interval: str


class _Artifact(BaseModel):
    revision: str


class _FluxStatus(BaseModel):
    conditions: list[Condition]
    artifact: _Artifact | None = None
    lastAppliedRevision: str | None = None  # noqa: N815  # field name of the Flux API


class _FluxAnswer(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    metadata: _Metadata
    spec: _Spec
    status: _FluxStatus


class _Applied(BaseModel):
    firstReconciled: AwareDatetime  # noqa: N815  # field name of the Flux API
    lastReconciledStatus: str  # noqa: N815  # field name of the Flux API
    metadata: dict[str, str] = Field(default_factory=dict)


class _KustomizationStatus(BaseModel):
    lastAppliedRevision: str  # noqa: N815  # field name of the Flux API
    history: list[_Applied]


class _Kustomization(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    metadata: _Metadata
    status: _KustomizationStatus


class PullRequest(BaseModel, frozen=True):
    """The address, the moments and the merge commit of a pull request."""

    model_config = ConfigDict(hide_input_in_errors=True)

    html_url: str
    created_at: AwareDatetime
    merged_at: AwareDatetime | None
    merge_commit_sha: str | None


class _User(BaseModel, frozen=True):
    login: str


class Comment(BaseModel, frozen=True):
    """One comment on a pull request."""

    id: int
    user: _User
    created_at: AwareDatetime
    body: str


class _CommentPages(RootModel[list[list[Comment]]]):
    model_config = ConfigDict(hide_input_in_errors=True)


class Answer(NamedTuple):
    """An answer of Atlantis and the text in it that the subtitle is about."""

    comment: Comment
    line: str


class Merge(NamedTuple):
    """The commit of a merge and its moment."""

    commit: str
    at: datetime


def change_title_page(meta: RecordingMeta) -> str:
    """Build the title page.

    Args:
        meta: Environment, commit and date of the recording.

    Returns:
        A complete HTML document.
    """
    return title_page(meta, "Van pull request tot draaiend platform")


def change_closing_page() -> str:
    """Build the closing page."""
    return local_page("<h1>Eén wijziging, van pull request tot draaiend platform</h1>")


def _short(revision: str) -> str:
    """Return the first characters of the commit in a Flux revision, such as `main@sha1:<commit>`."""
    return revision.rpartition(":")[2][:REVISION_LENGTH]


def flux_table(kubectl_json: str, interval: str) -> str:
    """Format one Flux object without its other fields.

    Args:
        kubectl_json: Output of `kubectl get <kind> <name> -o json`.
        interval: The interval that the subtitle names.

    Returns:
        A table with the name, the interval, the status and, if there is one, the start of the revision.

    Raises:
        PlatformCheckError: The object is not ready or has another interval.
    """
    answer = parse_answer(kubectl_json, _FluxAnswer)
    name = answer.metadata.name
    if Condition(type=READY, status="True") not in answer.status.conditions:
        msg = f"{name} is not ready"
        raise PlatformCheckError(msg)
    if answer.spec.interval != interval:
        msg = f"{name} has interval {answer.spec.interval}, this stage needs {interval}"
        raise PlatformCheckError(msg)
    header, row = ["NAME", "INTERVAL", "STATUS"], [name, interval, READY]
    artifact = answer.status.artifact
    revision = artifact.revision if artifact else answer.status.lastAppliedRevision
    if revision:
        header.append("REVISION")
        row.append(_short(revision))
    return text_table([header, row])


def reconciled_at(kubectl_json: str, commit: str) -> datetime:
    """Return the moment on which Flux first applied a commit.

    Args:
        kubectl_json: Output of `kubectl get kustomization <name> -o json`.
        commit: Full hash of the merge commit.

    Returns:
        The start of the first successful run in the history of the Kustomization with this commit.

    Raises:
        PlatformCheckError: The Kustomization is on another commit, or its history has no successful run of this one.
    """
    answer = parse_answer(kubectl_json, _Kustomization)
    name, status = answer.metadata.name, answer.status
    if not status.lastAppliedRevision.endswith(f":{commit}"):
        msg = f"{name} is on {_short(status.lastAppliedRevision)}, the merge commit is {_short(commit)}"
        raise PlatformCheckError(msg)
    moments = [
        run.firstReconciled
        for run in status.history
        if run.metadata.get("revision") == status.lastAppliedRevision and run.lastReconciledStatus == RECONCILED
    ]
    if not moments:
        msg = f"the history of {name} has no successful run of {_short(commit)}"
        raise PlatformCheckError(msg)
    return min(moments)


def read_pull_request(answer: str) -> PullRequest:
    """Read the answer of GitHub for one pull request.

    Raises:
        PlatformCheckError: The answer has another shape.
    """
    return parse_answer(answer, PullRequest, "gh")


def read_comments(answer: str) -> list[Comment]:
    """Read the pages of `gh api --paginate --slurp` for the comments, oldest comment first.

    Raises:
        PlatformCheckError: The answer has another shape.
    """
    pages = parse_answer(answer, _CommentPages, "gh").root
    return sorted((comment for page in pages for comment in page), key=lambda comment: comment.created_at)


def merge_of(pull_request: PullRequest) -> Merge:
    """Return the merge of a pull request.

    Raises:
        PlatformCheckError: The pull request is not merged.
    """
    if pull_request.merged_at is None or pull_request.merge_commit_sha is None:
        msg = "the pull request is not merged"
        raise PlatformCheckError(msg)
    return Merge(pull_request.merge_commit_sha, pull_request.merged_at)


def _answers(comment: Comment, command: str) -> bool:
    """Tell whether Atlantis answers this command. An error that names no command counts for every command."""
    if comment.user.login != ATLANTIS_LOGIN:
        return False
    found = ANSWERED_COMMAND.search(comment.body)
    if found is None:
        return any(failure in comment.body for failure in FAILURES)
    return command == (found[1] or found[2]).lower()


def _newest_answer(comments: Sequence[Comment], command: str, lines: Sequence[str]) -> Answer:
    """Return the newest answer to a command and the first of the lines that it holds."""
    answers = [comment for comment in comments if _answers(comment, command)]
    if not answers:
        msg = f"the pull request has no {command} answer of Atlantis"
        raise PlatformCheckError(msg)
    comment = answers[-1]
    if any(failure in comment.body for failure in FAILURES):
        msg = f"the newest {command} answer of Atlantis is an error"
        raise PlatformCheckError(msg)
    if not comment.body.startswith(f"Ran {command.capitalize()} for dir: `{PROJECT_DIR}` "):
        msg = f"the newest {command} answer of Atlantis is not for {PROJECT_DIR} only"
        raise PlatformCheckError(msg)
    for line in lines:
        if line in comment.body:
            return Answer(comment, line)
    msg = f"the newest {command} answer of Atlantis does not say: {' or '.join(lines)}"
    raise PlatformCheckError(msg)


def plan_answer(comments: Sequence[Comment]) -> Answer:
    """Return the newest plan of Atlantis.

    Args:
        comments: Comments of the pull request, oldest first.

    Returns:
        The comment and its line with the counts.

    Raises:
        PlatformCheckError: There is no plan, or the newest one failed, is for another directory or has other counts.
    """
    return _newest_answer(comments, PLAN, [PLAN_LINE])


def apply_answer(comments: Sequence[Comment]) -> Answer:
    """Return the newest apply of Atlantis.

    Args:
        comments: Comments of the pull request, oldest first.

    Returns:
        The comment and its text that reports the success.

    Raises:
        PlatformCheckError: There is no apply, or the newest one failed, is for another directory or reports no success.
    """
    return _newest_answer(comments, APPLY, APPLY_LINES)


def apply_command(comments: Sequence[Comment], answer: Answer) -> Comment:
    """Return the comment that gave the command for an apply.

    Args:
        comments: Comments of the pull request, oldest first.
        answer: The answer of Atlantis.

    Returns:
        The last comment before the answer that holds only the command, for dev or without a directory.

    Raises:
        PlatformCheckError: There is no such comment.
    """
    for comment in reversed(comments):
        if comment.created_at <= answer.comment.created_at and comment.body.strip() in DEV_APPLY_COMMANDS:
            return comment
    msg = f"the pull request has no comment with only {APPLY_COMMAND} for dev before the answer"
    raise PlatformCheckError(msg)


def scene_after_cut(scene: PlatformScene, seconds: float) -> PlatformScene:
    """Return the scene with a first subtitle that names the length of the cut before it."""
    return scene.model_copy(update={"texts": (cut_text(seconds), *scene.texts)})


def cut_seconds(start: datetime, end: datetime) -> float:
    """Return the length of the part between two steps.

    Args:
        start: Moment of the previous step.
        end: Moment of this step.

    Returns:
        The seconds between them.

    Raises:
        PlatformCheckError: The end is not after the start.
    """
    seconds = (end - start).total_seconds()
    if seconds < MIN_CUT_SECONDS:
        msg = "the steps of GitHub and Flux are not in the order of the video"
        raise PlatformCheckError(msg)
    return seconds
