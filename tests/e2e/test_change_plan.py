"""Offline tests for the scenes and value checks in `e2e/change_plan.py`."""

import json
import traceback
from collections.abc import Callable
from datetime import UTC, date, datetime

import pytest
from change_plan import (
    CHANGE_SCENES,
    COMMENTS,
    KUSTOMIZATION,
    PULL_REQUEST,
    RELEASE,
    apply_answer,
    apply_command,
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
from platform_plan import PlatformCheckError
from recording_plan import SEGMENT_TAIL_SECONDS, RecordingMeta
from subtitles import MAX_CUE_SECONDS, MAX_LINE_CHARS, MAX_LINES, cue_seconds, hold_seconds, wrap_cue

CUT_SCENES = ("plan", "applied", "merged", "revision")
FILMED = [scene_after_cut(scene, 3 * 3600) if scene.key in CUT_SCENES else scene for scene in CHANGE_SCENES]
COMMIT = "0a1b2c3d4e5f60718293a4b5c6d7e8f901234567"
OTHER = "ffffffff4e5f60718293a4b5c6d7e8f901234567"
ADDRESS = "10.0.0.1"
BOT = "platform-atlantis-nonprod[bot]"
DIR = "deploy/opentofu/ovhcloud/lakehouse/envs/dev"
PLAN = f"Ran Plan for dir: `{DIR}` workspace: `default`\n\n```diff\nPlan: 0 to add, 2 to change, 0 to destroy.\n```\n"
APPLY = f"Ran Apply for dir: `{DIR}` workspace: `default`\n\n```diff\napply of dev finished\n\n```\n"
UNLOCKED = f"Locks and plans deleted for the projects:\n\n- dir: `{DIR}` workspace: `default`"
NOT_MERGEABLE = "Pull request must be mergeable before running plan (PR is in state blocked)."


def _history(revision: str, status: str = "ReconciliationSucceeded", minute: int = 5) -> dict[str, object]:
    return {
        "digest": "sha256:0a1b",
        "firstReconciled": f"2027-01-15T08:{minute:02}:00Z",
        "lastReconciledStatus": status,
        "metadata": {"revision": f"main@sha1:{revision}"},
    }


def _apps(commit: str = COMMIT, ready: str = "True", history: list[dict[str, object]] | None = None) -> str:
    return json.dumps(
        {
            "metadata": {"name": "apps", "namespace": "flux-system", "labels": {"host": ADDRESS}},
            "spec": {"interval": "1m", "path": "./deploy/gitops"},
            "status": {
                "conditions": [{"type": "Ready", "status": ready, "message": f"Applied revision on {ADDRESS}"}],
                "lastAppliedRevision": f"main@sha1:{commit}",
                "history": history or [_history(commit), _history(OTHER, minute=1)],
            },
        }
    )


def _release(interval: str = "10m") -> str:
    # The history of a HelmRelease has other fields than that of a Kustomization.
    return json.dumps(
        {
            "metadata": {"name": "external-dns-ingress"},
            "spec": {"interval": interval, "values": {"txtOwnerId": "geheim"}},
            "status": {"conditions": [{"type": "Ready", "status": "True"}], "history": [{"chartVersion": "1.24.0"}]},
        }
    )


def _comments(*items: tuple[str, str]) -> str:
    """Return the pages of `gh api --slurp`, with one comment per page and per minute."""
    return json.dumps(
        [
            [{"id": 100 + number, "user": {"login": login}, "created_at": f"2027-01-15T08:0{number}:00Z", "body": body}]
            for number, (login, body) in enumerate(items)
        ]
    )


def test_scene_keys_are_unique() -> None:
    """A key names the segment files of its scene."""
    keys = [scene.key for scene in CHANGE_SCENES]

    assert keys == [
        "title",
        "source",
        "release",
        "diff",
        "plan",
        "command",
        "applied",
        "faster",
        "merged",
        "revision",
        "updated",
        "closing",
    ]


@pytest.mark.parametrize("scene", FILMED, ids=lambda scene: scene.key)
def test_texts_fit_the_reading_limits(scene) -> None:
    assert scene.texts
    for text in scene.texts:
        assert len(wrap_cue(text).splitlines()) <= MAX_LINES
        assert all(len(line) <= MAX_LINE_CHARS for line in wrap_cue(text).splitlines())
        assert cue_seconds(text) <= MAX_CUE_SECONDS


def test_scenes_fit_in_150_seconds() -> None:
    """At most one segment per text, and each segment has a tail."""
    total = sum(hold_seconds(scene.texts) + SEGMENT_TAIL_SECONDS * len(scene.texts) for scene in FILMED)

    assert total <= 150


def test_title_page_states_the_origin() -> None:
    page = change_title_page(RecordingMeta(environment="OVHcloud dev", commit="abc1234", recorded_on=date(2027, 1, 14)))

    for text in ("pull request", "OVHcloud dev", "abc1234", "14 januari 2027", "Synthetische data"):
        assert text in page


def test_table_hides_the_rest() -> None:
    """The table holds only the name, the interval, the status and 8 characters of the revision."""
    assert flux_table(_apps(), "1m") == ("NAME   INTERVAL   STATUS   REVISION\napps   1m         Ready    0a1b2c3d")


def test_source_table_shows_its_revision() -> None:
    """A GitRepository keeps its revision in the artifact."""
    answer = {
        "metadata": {"name": "flux2-sync"},
        "spec": {"interval": "2m", "url": "https://example.test/repo.git"},
        "status": {
            "conditions": [{"type": "Ready", "status": "True"}],
            "artifact": {"revision": f"main@sha1:{COMMIT}", "url": f"http://{ADDRESS}/a.tar.gz"},
        },
    }

    assert flux_table(json.dumps(answer), "2m") == (
        "NAME         INTERVAL   STATUS   REVISION\nflux2-sync   2m         Ready    0a1b2c3d"
    )


def test_release_table_has_no_revision() -> None:
    assert flux_table(_release(), "10m") == (
        "NAME                   INTERVAL   STATUS\nexternal-dns-ingress   10m        Ready"
    )


def test_wrong_interval_is_refused() -> None:
    """The message names the interval on the cluster and the one that the stage needs."""
    with pytest.raises(PlatformCheckError, match="external-dns-ingress has interval 30m, this stage needs 10m"):
        flux_table(_release("30m"), "10m")


def test_unready_object_is_refused() -> None:
    with pytest.raises(PlatformCheckError, match="apps is not ready"):
        flux_table(_apps(ready="Unknown"), "1m")


def test_first_success_of_the_merge_counts() -> None:
    """A later success, a failed try of the same commit and an older commit do not count."""
    history = [
        _history(COMMIT, minute=9),
        _history(COMMIT, minute=7),
        _history(COMMIT, "HealthCheckFailed", minute=6),
        _history(OTHER),
    ]

    assert reconciled_at(_apps(history=history), COMMIT) == datetime(2027, 1, 15, 8, 7, tzinfo=UTC)


def test_other_revision_is_refused() -> None:
    """The cluster must be on the merge commit, also when an older revision was that commit."""
    behind = _apps(OTHER, history=[_history(OTHER), _history(COMMIT)])

    with pytest.raises(PlatformCheckError, match="apps is on ffffffff, the merge commit is 0a1b2c3d"):
        reconciled_at(behind, COMMIT)


def test_commit_without_success_is_refused() -> None:
    history = [_history(COMMIT, "HealthCheckFailed")]

    with pytest.raises(PlatformCheckError, match="no successful run"):
        reconciled_at(_apps(history=history), COMMIT)


def test_plan_answer_gives_comment_and_line() -> None:
    """The newest plan answer counts, also after a failed one and before the messages after the merge."""
    answer = plan_answer(
        read_comments(
            _comments(
                (BOT, f"Ran Plan for dir: `{DIR}` workspace: `default`\n\n**Plan Failed**: {NOT_MERGEABLE}"),
                ("github-actions[bot]", "atlantis plan"),
                (BOT, PLAN),
                (BOT, APPLY),
                (BOT, UNLOCKED),
            )
        )
    )

    assert (answer.comment.id, answer.line) == (102, "Plan: 0 to add, 2 to change, 0 to destroy.")
    assert answer.comment.created_at == datetime(2027, 1, 15, 8, 2, tzinfo=UTC)


@pytest.mark.parametrize(
    "body",
    [
        f"Ran Plan for dir: `{DIR}` workspace: `default`\n\n**Plan Failed**: {NOT_MERGEABLE}",
        '**Plan Error**\n```\ncannot run "plan": pull request 7 is currently locked\n```',
        "```\nError: User @github-actions[bot] does not have permissions to execute 'plan' command.\n```",
        "```\nError: something else\n```",
        PLAN.replace("2 to change", "3 to change"),
        PLAN.replace("0 to destroy", "1 to destroy"),
        PLAN.replace("envs/dev", "envs/stage"),
        "Ran Plan for 2 projects:\n\n1. dir: `a`\n\nPlan: 0 to add, 2 to change, 0 to destroy.",
    ],
    ids=["failed", "locked", "denied", "error", "changes", "destroys", "stage", "projects"],
)
def test_wrong_plan_is_refused(body: str) -> None:
    """A later answer that is not the expected plan counts more than an earlier good one."""
    with pytest.raises(PlatformCheckError, match="plan answer") as caught:
        plan_answer(read_comments(_comments((BOT, PLAN), (BOT, body))))

    assert "stage" not in str(caught.value)


def test_answer_of_a_person_does_not_count() -> None:
    with pytest.raises(PlatformCheckError, match="no plan answer"):
        plan_answer(read_comments(_comments(("somebody", PLAN))))


@pytest.mark.parametrize(
    ("body", "line"),
    [
        (APPLY, "apply of dev finished"),
        (
            APPLY.replace("apply of dev finished", "Apply complete! Resources: 0 added, 2 changed, 0 destroyed."),
            "Apply complete!",
        ),
    ],
    ids=["padc-run", "tofu"],
)
def test_apply_answer_gives_its_line(body: str, line: str) -> None:
    answer = apply_answer(read_comments(_comments((BOT, PLAN), (BOT, body), (BOT, UNLOCKED))))

    assert (answer.comment.id, answer.line) == (101, line)


@pytest.mark.parametrize(
    "body",
    [
        f"Ran Apply for dir: `{DIR}` workspace: `default`\n\n**Apply Error**\n```\nexit status 1\n```",
        "**Apply Failed**: Pull request must be mergeable before running apply.",
        f"Ran Apply for dir: `{DIR}` workspace: `default`\n\n```diff\n\n```",
        APPLY.replace("envs/dev", "envs/stage"),
    ],
    ids=["error", "failed", "empty", "stage"],
)
def test_wrong_apply_is_refused(body: str) -> None:
    with pytest.raises(PlatformCheckError, match="apply answer"):
        apply_answer(read_comments(_comments((BOT, PLAN), (BOT, body))))


def test_command_before_the_answer_counts() -> None:
    """The last apply command before the answer is the one that Atlantis answered."""
    command = f"atlantis apply -d {DIR}"
    comments = read_comments(
        _comments(("a", command), ("a", command), (BOT, APPLY), ("a", command), ("a", "Klaar voor atlantis apply"))
    )

    assert apply_command(comments, apply_answer(comments)).id == 101


@pytest.mark.parametrize(
    ("command", "found"),
    [
        ("atlantis apply", True),
        (f"atlantis apply -d {DIR}\r\n", True),
        ("atlantis apply -d deploy/opentofu/ovhcloud/lakehouse/envs/stage", False),
        (f"atlantis apply -d {DIR}-old", False),
        ("atlantis apply is de volgende stap", False),
    ],
    ids=["bare", "dev", "stage", "longer", "sentence"],
)
def test_command_is_for_dev(command: str, found: bool) -> None:  # noqa: FBT001
    """Only the bare command and the one for the directory of dev count."""
    comments = read_comments(_comments(("a", command), (BOT, APPLY)))

    if found:
        assert apply_command(comments, apply_answer(comments)).id == 100
    else:
        with pytest.raises(PlatformCheckError, match="no comment with only atlantis apply"):
            apply_command(comments, apply_answer(comments))


def test_answer_without_command_is_refused() -> None:
    comments = read_comments(_comments((BOT, APPLY)))

    with pytest.raises(PlatformCheckError, match="no comment with only atlantis apply"):
        apply_command(comments, apply_answer(comments))


def _pull_request(merged_at: str | None) -> str:
    return json.dumps(
        {
            "html_url": "https://example.test/pull/7",
            "created_at": "2027-01-15T08:00:00Z",
            "merged_at": merged_at,
            "merge_commit_sha": COMMIT,
        }
    )


def test_merge_has_commit_and_moment() -> None:
    merge = merge_of(read_pull_request(_pull_request("2027-01-15T08:04:00Z")))

    assert merge == (COMMIT, datetime(2027, 1, 15, 8, 4, tzinfo=UTC))


def test_open_pull_request_has_no_merge() -> None:
    """GitHub gives an open pull request the commit of a test merge."""
    with pytest.raises(PlatformCheckError, match="is not merged"):
        merge_of(read_pull_request(_pull_request(None)))


def test_cut_length_is_the_real_one() -> None:
    start = datetime(2027, 1, 15, 8, 0, tzinfo=UTC)

    assert cut_seconds(start, start.replace(minute=3, second=10)) == 190


@pytest.mark.parametrize("second", [0, 30])
def test_moments_out_of_order_are_refused(second: int) -> None:
    """Flux keeps the first moment of an unchanged set, which can be before the merge."""
    start = datetime(2027, 1, 15, 8, 0, 30, tzinfo=UTC)

    with pytest.raises(PlatformCheckError, match="order"):
        cut_seconds(start, start.replace(second=second))


@pytest.mark.parametrize("read", [read_comments, read_pull_request, lambda text: flux_table(text, "1m")])
def test_answer_stays_out_of_the_error(read: Callable[[str], object]) -> None:
    """The printed error does not quote the answer of the program."""
    with pytest.raises(PlatformCheckError, match="unexpected answer") as caught:
        read(json.dumps({"body": ADDRESS}))

    assert ADDRESS not in "".join(traceback.format_exception(caught.value))


def test_commands_name_the_object() -> None:
    """The command in the picture reads the object that the table shows."""
    assert KUSTOMIZATION.command == "kubectl get kustomization apps --namespace flux-system"
    assert RELEASE.command == "kubectl get helmrelease external-dns-ingress --namespace external-dns"


def test_github_paths_take_the_number() -> None:
    """The program `gh` fills in the owner and the name of the repository."""
    assert PULL_REQUEST.format(number="7") == "repos/{owner}/{repo}/pulls/7"
    assert COMMENTS.format(number="7") == "repos/{owner}/{repo}/issues/7/comments"
