# SPDX-License-Identifier: MPL-2.0
"""Tests for the lease logic of scripts/beelink_stack.py."""

import importlib.util
import json
import logging
import os
import shutil
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 22, 7, 10, tzinfo=UTC)
OVERLAY = "docker-compose.lake-compare.yml"


@pytest.fixture(scope="module")
def stack() -> ModuleType:
    """Load scripts/beelink_stack.py as a module."""
    spec = importlib.util.spec_from_file_location("beelink_stack", REPO_ROOT / "scripts" / "beelink_stack.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["beelink_stack"] = module
    spec.loader.exec_module(module)
    return module


def lease_of(stack, worktree, minutes=60, commit=None, since=NOW):
    """Build a lease for issue-25-x that expires `minutes` after `since`."""
    return stack.Lease(str(worktree), "issue-25-x", commit, since, since + timedelta(minutes=minutes))


def test_take_lease_on_free_stack(stack, tmp_path):
    """No current lease gives a fresh lease without a deployed commit."""
    lease = stack.take_lease(None, stack.Holder(str(tmp_path), "b"), 60, NOW)
    assert (lease.worktree, lease.deployed_commit, lease.since, lease.expires) == (
        str(tmp_path),
        None,
        NOW,
        NOW + timedelta(minutes=60),
    )


def test_take_lease_refuses_active_foreign(stack, tmp_path):
    """An active lease of another worktree raises StackBusyError."""
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(stack.StackBusyError) as err:
        stack.take_lease(lease_of(stack, other), stack.Holder(str(tmp_path), "b"), 60, NOW)
    assert err.value.lease.worktree == str(other)
    assert str(err.value) == stack.busy_message(err.value.lease)


def test_take_lease_after_expiry(stack, tmp_path):
    """An expired foreign lease gives a new lease without a commit."""
    other = tmp_path / "other"
    other.mkdir()
    current = lease_of(stack, other, minutes=5, commit="abc")
    later = NOW + timedelta(minutes=10)
    lease = stack.take_lease(current, stack.Holder(str(tmp_path), "b"), 60, later)
    assert (lease.worktree, lease.branch, lease.deployed_commit) == (
        str(tmp_path),
        "b",
        None,
    )
    assert (lease.since, lease.expires) == (later, later + timedelta(minutes=60))


def test_take_lease_of_vanished_worktree(stack, tmp_path):
    """A lease of a missing directory is taken over before it expires."""
    current = lease_of(stack, tmp_path / "gone", commit="abc")
    lease = stack.take_lease(current, stack.Holder(str(tmp_path), "b"), 60, NOW)
    assert (lease.worktree, lease.deployed_commit) == (str(tmp_path), None)


def test_extend_never_shortens_claim(stack, tmp_path):
    """A shorter take by the holder keeps the longer expiry."""
    started = NOW - timedelta(minutes=30)
    current = lease_of(stack, tmp_path, minutes=180, commit="abc", since=started)
    lease = stack.take_lease(current, stack.Holder(str(tmp_path), "b"), 60, NOW)
    assert (lease.expires, lease.deployed_commit, lease.since) == (
        current.expires,
        "abc",
        started,
    )


def test_extend_moves_expiry_forward(stack, tmp_path):
    """A later take by the holder moves the expiry to now plus minutes."""
    current = lease_of(stack, tmp_path, minutes=5)
    later = NOW + timedelta(minutes=10)
    lease = stack.take_lease(current, stack.Holder(str(tmp_path), "b"), 60, later)
    assert lease.expires == later + timedelta(minutes=60)


def test_old_holder_keeps_expired_lease(stack, tmp_path):
    """The same worktree keeps its deployed commit after expiry."""
    current = lease_of(stack, tmp_path, minutes=5, commit="abc")
    later = NOW + timedelta(minutes=30)
    lease = stack.take_lease(current, stack.Holder(str(tmp_path), "b"), 60, later)
    assert lease.deployed_commit == "abc"
    assert lease.expires == later + timedelta(minutes=60)


def test_active_lease_none_without_lease(stack):
    """No lease means no active lease."""
    assert stack.active_lease(None, NOW) is None


def test_active_lease_ends_at_expiry(stack, tmp_path):
    """A lease with expires equal to now is not active."""
    lease = lease_of(stack, tmp_path, minutes=0)
    assert stack.active_lease(lease, NOW) is None
    assert stack.active_lease(lease, NOW - timedelta(minutes=1)) == lease


def test_lease_json_round_trip(stack, tmp_path):
    """dump_lease and parse_lease are inverse and use the seven keys."""
    lease = replace(lease_of(stack, tmp_path, commit="abc"), extras=stack.Extras({"LAKE_FORMAT": "iceberg"}, OVERLAY))
    assert stack.parse_lease(stack.dump_lease(lease)) == lease
    assert set(json.loads(stack.dump_lease(lease))) == {
        "worktree",
        "branch",
        "deployed_commit",
        "since",
        "expires",
        "env",
        "compose_file",
    }


def test_old_lease_has_no_extras(stack, tmp_path):
    """A lease of an older version of the script has no keys for the extras."""
    data = json.loads(stack.dump_lease(lease_of(stack, tmp_path)))
    del data["env"], data["compose_file"]
    assert stack.parse_lease(json.dumps(data)).extras == stack.Extras()


def test_unknown_lease_key_is_ignored(stack, tmp_path):
    """A lease of a newer version of the script, with a key that this one does not know, stays readable."""
    lease = lease_of(stack, tmp_path)
    data = {**json.loads(stack.dump_lease(lease)), "later": 1}
    assert stack.parse_lease(json.dumps(data)) == lease


UNKNOWN_EXTRAS = [
    ("env", []),
    ("env", {"LAKE_FORMAT": 1}),
    ("env", {"SRDP_REGISTRY": "evil"}),
    ("env", {"LAKE_FORMAT": "delta"}),
    ("compose_file", 5),
    ("compose_file", "docker-compose.prod.yml"),
]


@pytest.mark.parametrize(("field", "value"), UNKNOWN_EXTRAS)
def test_unknown_extras_need_a_new_up(stack, tmp_path, caplog, field, value):
    """A lease with extras that up refuses counts as a lease without extras and without a successful up."""
    lease = replace(lease_of(stack, tmp_path, commit="abc"), extras=stack.Extras({"LAKE_FORMAT": "iceberg"}, OVERLAY))
    data = {**json.loads(stack.dump_lease(lease)), field: value}
    assert stack.parse_lease(json.dumps(data)) == replace(lease, deployed_commit=None, extras=stack.Extras())
    assert "extras of the lease ignored, run just beelink-up again" in caplog.text


@pytest.mark.parametrize("text", ["{", '{"worktree": "x"}'])
def test_parse_lease_refuses_garbage(stack, text):
    """Invalid JSON or a missing key raises StackRefusedError."""
    with pytest.raises(stack.StackRefusedError):
        stack.parse_lease(text)


@pytest.mark.parametrize("field", ["worktree", "branch", "deployed_commit"])
def test_parse_lease_refuses_wrong_types(stack, tmp_path, field):
    """A non-string value in a text field raises StackRefusedError."""
    data = json.loads(stack.dump_lease(lease_of(stack, tmp_path)))
    data[field] = 5
    with pytest.raises(stack.StackRefusedError):
        stack.parse_lease(json.dumps(data))


def test_busy_message_names_holder(stack, tmp_path):
    """The busy message names the holder, its times and the way to retry."""
    lines = stack.busy_message(lease_of(stack, tmp_path)).splitlines()
    assert lines[0] == "stack in use by issue-25-x"
    assert lines[1].split() == ["worktree", str(tmp_path)]
    assert lines[2].split()[0] == "since"
    assert lines[3].split()[0] == "expires"
    assert lines[-1] == "retry with: just beelink-up 9"


def test_foreign_containers_outside_owner(stack, tmp_path):
    """Only containers outside the owner directory are reported."""
    owner = tmp_path / "polder-stack"
    rows = f"srdp-postgres\t{owner}/deploy/docker\nsrdp-dagster-code-hr\t{tmp_path}/polder/deploy/docker\n\n"
    assert stack.foreign_containers(rows, owner) == ["srdp-dagster-code-hr"]


SCRIPT = REPO_ROOT / "scripts" / "beelink_stack.py"
# The fake just logs each call, and its environment as one JSON object per line.
FAKE_JUST = f"""#!/usr/bin/env bash
echo "$PWD $*" >> "$FAKE_LOG"
{sys.executable} -c 'import json, os; print(json.dumps(dict(os.environ)))' >> "$FAKE_LOG.env"
exit "${{FAKE_JUST_EXIT:-0}}"
"""
FAKE_DOCKER = '#!/usr/bin/env bash\n[ -f "$FAKE_DOCKER_PS" ] && cat "$FAKE_DOCKER_PS"\nexit 0\n'


def git(cwd, env, *args):
    """Run git in cwd and return its stripped output."""
    done = subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        cwd=cwd,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


@pytest.fixture
def stack_env(tmp_path):
    """Environment with fake just and docker first on PATH."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("just", FAKE_JUST), ("docker", FAKE_DOCKER)):
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    return {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "XDG_RUNTIME_DIR": str(tmp_path / "run"),
        "HOME": str(tmp_path / "home"),
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "FAKE_LOG": str(tmp_path / "fake.log"),
        "FAKE_DOCKER_PS": str(tmp_path / "docker-ps.txt"),
    }


@pytest.fixture
def repos(tmp_path, stack_env):
    """Source repo, owner clone with .env and worktrees wt_a and wt_b."""
    root = tmp_path.resolve()
    source = root / "source"
    source.mkdir()
    git(source, stack_env, "init", "-q", "-b", "main")
    (source / ".gitignore").write_text(".env\n")
    (source / "README.md").write_text("demo\n")
    git(source, stack_env, "add", ".")
    git(source, stack_env, "commit", "-q", "-m", "init")
    owner = root / "owner"
    git(root, stack_env, "clone", "-q", str(source), str(owner))
    (owner / ".env").write_text("X=1\n")
    result = {"owner": owner, "source": source}
    for name in ("a", "b"):
        path = root / f"wt_{name}"
        git(owner, stack_env, "worktree", "add", "-q", "-b", f"issue-{name}", str(path))
        result[name] = path
    return result


def run_stack(cwd, env, owner, *args):
    """Run the script in cwd with the owner option."""
    return subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPT), "--owner", str(owner), *args],
        cwd=cwd,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


def lease_path(env):
    """Return the lease file path for the test environment."""
    return Path(env["XDG_RUNTIME_DIR"]) / "srdp-stack" / "lease.json"


def read_lease(env):
    """Return the lease file content as a dict."""
    return json.loads(lease_path(env).read_text())


def test_second_worktree_gets_exit_75(repos, stack_env):
    """A second worktree gets exit 75 and the busy message."""
    assert run_stack(repos["a"], stack_env, repos["owner"], "claim").returncode == 0
    done = run_stack(repos["b"], stack_env, repos["owner"], "claim")
    assert done.returncode == 75
    assert "stack in use by issue-a" in done.stderr
    assert str(repos["a"]) in done.stderr


def test_expired_lease_can_be_taken(stack, repos, stack_env):
    """An expired lease of another worktree is taken over."""
    past = datetime.now(UTC) - timedelta(hours=2)
    lease = lease_of(stack, repos["a"], minutes=60, since=past)
    lease_path(stack_env).parent.mkdir(parents=True)
    lease_path(stack_env).write_text(stack.dump_lease(lease))
    assert run_stack(repos["b"], stack_env, repos["owner"], "claim").returncode == 0
    assert read_lease(stack_env)["worktree"] == str(repos["b"])


def test_vanished_worktree_lease_can_be_taken(stack, repos, stack_env, tmp_path):
    """A lease of a missing directory is taken over."""
    lease = lease_of(stack, tmp_path / "gone", since=datetime.now(UTC))
    lease_path(stack_env).parent.mkdir(parents=True)
    lease_path(stack_env).write_text(stack.dump_lease(lease))
    assert run_stack(repos["b"], stack_env, repos["owner"], "claim").returncode == 0
    assert read_lease(stack_env)["worktree"] == str(repos["b"])


def test_claim_never_shortens(repos, stack_env):
    """A default claim keeps the longer expiry of an earlier claim."""
    run_stack(repos["a"], stack_env, repos["owner"], "claim", "180")
    run_stack(repos["a"], stack_env, repos["owner"], "claim")
    expires = datetime.fromisoformat(read_lease(stack_env)["expires"])
    wanted = datetime.now(UTC) + timedelta(minutes=180)
    assert abs(expires - wanted) < timedelta(minutes=1)


def test_claim_above_480_is_rejected(repos, stack_env):
    """A claim of 481 minutes is a usage error and takes no lease."""
    done = run_stack(repos["a"], stack_env, repos["owner"], "claim", "481")
    assert done.returncode == 2
    assert not lease_path(stack_env).exists()


def test_release_frees_the_stack(repos, stack_env):
    """After release another worktree can claim."""
    run_stack(repos["a"], stack_env, repos["owner"], "claim")
    assert run_stack(repos["a"], stack_env, repos["owner"], "release").returncode == 0
    assert not lease_path(stack_env).exists()
    assert run_stack(repos["b"], stack_env, repos["owner"], "claim").returncode == 0


def test_release_by_other_is_refused(repos, stack_env):
    """Another worktree cannot release the lease."""
    run_stack(repos["a"], stack_env, repos["owner"], "claim")
    done = run_stack(repos["b"], stack_env, repos["owner"], "release")
    assert done.returncode == 1
    assert read_lease(stack_env)["worktree"] == str(repos["a"])


def test_corrupt_lease_is_refused(repos, stack_env):
    """A corrupt lease file gives exit 1, names the path and stays."""
    path = lease_path(stack_env)
    path.parent.mkdir(parents=True)
    path.write_text("{")
    done = run_stack(repos["a"], stack_env, repos["owner"], "claim")
    assert done.returncode == 1
    assert str(path) in done.stderr
    assert "Traceback" not in done.stderr
    assert path.read_text() == "{"


@pytest.mark.parametrize("kind", ["directory", "bytes"])
def test_unreadable_lease_is_refused(repos, stack_env, kind):
    """A lease path that is a directory or not UTF-8 gives exit 1 and the path."""
    path = lease_path(stack_env)
    path.parent.mkdir(parents=True)
    if kind == "directory":
        path.mkdir()
    else:
        path.write_bytes(b"\xff\xfe{")
    done = run_stack(repos["a"], stack_env, repos["owner"], "claim")
    assert done.returncode == 1
    assert str(path) in done.stderr
    assert "Traceback" not in done.stderr


def test_unusable_runtime_dir_is_refused(repos, stack_env, tmp_path):
    """A runtime dir that is a file gives exit 1 without a traceback."""
    runtime = tmp_path / "runtime-file"
    runtime.write_text("x\n")
    stack_env["XDG_RUNTIME_DIR"] = str(runtime)
    done = run_stack(repos["a"], stack_env, repos["owner"], "claim")
    assert done.returncode == 1
    assert str(runtime) in done.stderr
    assert "Traceback" not in done.stderr


def test_concurrent_claims_give_one_holder(repos, stack_env):
    """Two claims at the same time give one winner and exit 75."""
    procs = [
        subprocess.Popen(  # noqa: S603
            [sys.executable, str(SCRIPT), "--owner", str(repos["owner"]), "claim"],
            cwd=repos[name],
            env=stack_env,
            stderr=subprocess.DEVNULL,
        )
        for name in ("a", "b")
    ]
    codes = [proc.wait() for proc in procs]
    assert sorted(codes) == [0, 75]
    winner = "a" if codes[0] == 0 else "b"
    assert read_lease(stack_env)["worktree"] == str(repos[winner])


def test_status_shows_holder_and_foreign(repos, stack_env, tmp_path):
    """Status names the holder and each foreign container."""
    run_stack(repos["a"], stack_env, repos["owner"], "claim")
    Path(stack_env["FAKE_DOCKER_PS"]).write_text(f"srdp-stray\t{tmp_path}/elsewhere/deploy\n")
    done = run_stack(repos["b"], stack_env, repos["owner"], "status")
    assert done.returncode == 0
    for text in ("issue-a", str(repos["a"]), "srdp-stray"):
        assert text in done.stderr
    assert "(expired)" not in done.stderr


def test_status_marks_expired_lease(stack, repos, stack_env):
    """Status marks an expired lease and shows local minute times."""
    past = datetime.now(UTC) - timedelta(hours=2)
    lease = lease_of(stack, repos["a"], minutes=60, since=past)
    lease_path(stack_env).parent.mkdir(parents=True)
    lease_path(stack_env).write_text(stack.dump_lease(lease))
    done = run_stack(repos["b"], stack_env, repos["owner"], "status")
    assert done.returncode == 0
    assert "held by issue-25-x (expired)" in done.stderr
    for moment in (lease.since, lease.expires):
        assert moment.astimezone().strftime(stack.TIME_FORMAT) in done.stderr


def test_status_shows_docker_error(repos, stack_env, tmp_path):
    """A failing docker gives exit 1 with docker's stderr."""
    fake = tmp_path / "bin" / "docker"
    fake.write_text("#!/usr/bin/env bash\necho 'socket gone' >&2\nexit 1\n")
    done = run_stack(repos["a"], stack_env, repos["owner"], "status")
    assert done.returncode == 1
    assert "socket gone" in done.stderr


def test_status_on_free_stack(repos, stack_env):
    """Status on a free stack says so."""
    done = run_stack(repos["a"], stack_env, repos["owner"], "status")
    assert done.returncode == 0
    assert "stack is free" in done.stderr


def test_missing_runtime_dir_fails(repos, stack_env):
    """Without XDG_RUNTIME_DIR the script exits 1."""
    del stack_env["XDG_RUNTIME_DIR"]
    assert run_stack(repos["a"], stack_env, repos["owner"], "status").returncode == 1


def head(path, env):
    """Return the HEAD commit of a repository."""
    return git(path, env, "rev-parse", "HEAD")


def fake_log(env):
    """Return the lines the fake just logged."""
    path = Path(env["FAKE_LOG"])
    return path.read_text().splitlines() if path.exists() else []


def commit_in(path, env):
    """Commit a new file in a worktree and return the sha."""
    (path / "change.txt").write_text("change\n")
    git(path, env, "add", "change.txt")
    git(path, env, "commit", "-q", "-m", "change")
    return head(path, env)


def up_ok(repos, env, name="a"):
    """Run a successful up in a worktree."""
    done = run_stack(repos[name], env, repos["owner"], "up")
    assert done.returncode == 0, done.stderr
    return done


def test_up_moves_owner_to_worktree_commit(repos, stack_env):
    """Up checks out the worktree commit in the owner and keeps .env."""
    sha = commit_in(repos["a"], stack_env)
    done = up_ok(repos, stack_env)
    assert head(repos["owner"], stack_env) == sha
    assert (repos["owner"] / ".env").exists()
    lines = fake_log(stack_env)
    assert len(lines) == 2
    assert lines[0].endswith(f"--working-directory {repos['owner']} _beelink-up --force-recreate --remove-orphans")
    assert lines[1].endswith(f"--working-directory {repos['owner']} _beelink-fail-orphaned-runs")
    assert read_lease(stack_env)["deployed_commit"] == sha
    assert sha in done.stderr


def test_up_refuses_uncommitted_changes(repos, stack_env):
    """A changed tracked file blocks up before any lease."""
    (repos["a"] / "README.md").write_text("changed\n")
    done = run_stack(repos["a"], stack_env, repos["owner"], "up")
    assert done.returncode == 1
    assert not lease_path(stack_env).exists()
    assert fake_log(stack_env) == []


def test_up_ignores_untracked_files(repos, stack_env):
    """An untracked file does not block up."""
    (repos["a"] / "new.txt").write_text("x\n")
    up_ok(repos, stack_env)


def test_up_from_detached_head(repos, stack_env):
    """Up works from a detached HEAD and the lease branch is HEAD."""
    git(repos["a"], stack_env, "checkout", "-q", "--detach")
    up_ok(repos, stack_env)
    assert read_lease(stack_env)["branch"] == "HEAD"


def test_up_without_owner_takes_no_lease(repos, stack_env, tmp_path):
    """A missing owner gives exit 1 with path and runbook, and no lease."""
    missing = tmp_path / "no-owner"
    done = run_stack(repos["a"], stack_env, missing, "up")
    assert done.returncode == 1
    assert str(missing) in done.stderr
    assert "beelink-runbook" in done.stderr
    assert not lease_path(stack_env).exists()


def test_failed_up_leaves_commit_empty(repos, stack_env):
    """A failing recipe keeps the lease with no deployed commit."""
    stack_env["FAKE_JUST_EXIT"] = "3"
    done = run_stack(repos["a"], stack_env, repos["owner"], "up")
    assert done.returncode != 0
    lease = read_lease(stack_env)
    assert lease["worktree"] == str(repos["a"])
    assert lease["deployed_commit"] is None
    assert [line.split()[-1] for line in fake_log(stack_env)] == ["--remove-orphans"]


def test_up_git_failure_is_refused(repos, stack_env, tmp_path):
    """A failing git step in the owner gives exit 1 with git's message."""
    plain = tmp_path / "plain"
    plain.mkdir()
    done = run_stack(repos["a"], stack_env, plain, "up")
    assert done.returncode == 1
    assert "Traceback" not in done.stderr
    assert "not a git repository" in done.stderr
    assert fake_log(stack_env) == []


@pytest.fixture
def run_in_process(stack, repos, stack_env, monkeypatch, caplog):
    """Run main in wt_a with a fake clock, the test PATH and runtime dir."""
    clock = {"now": 0.0, "sleeps": 0}

    def fake_sleep(seconds):
        clock["now"] += seconds
        clock["sleeps"] += 1

    monkeypatch.setattr(stack.time, "sleep", fake_sleep)
    monkeypatch.setattr(stack.time, "monotonic", lambda: clock["now"])
    monkeypatch.setenv("PATH", stack_env["PATH"])
    monkeypatch.setenv("XDG_RUNTIME_DIR", stack_env["XDG_RUNTIME_DIR"])
    monkeypatch.chdir(repos["a"])
    caplog.set_level(logging.INFO)

    def run(*args):
        code = stack.main(["--owner", str(repos["owner"]), *args])
        return code, clock, caplog.text

    return run


def test_up_waits_then_gives_up(stack, repos, stack_env, run_in_process):
    """Up with --wait 1 retries every 15 seconds and then exits 75."""
    other = stack.Lease(str(repos["b"]), "issue-b", None, datetime.now(UTC), datetime.now(UTC) + timedelta(hours=1))
    lease_path(stack_env).parent.mkdir(parents=True)
    lease_path(stack_env).write_text(stack.dump_lease(other))
    code, clock, log = run_in_process("up", "--wait", "1")
    assert code == 75
    assert clock["sleeps"] == 4
    assert log.count("stack busy, retrying until") == 4


LOCK_HOLDER = """
import fcntl, os, sys, time
fd = os.open(sys.argv[1], os.O_CREAT | os.O_RDWR, 0o600)
fcntl.flock(fd, fcntl.LOCK_EX)
print("locked", flush=True)
time.sleep(5)
"""


@pytest.fixture
def held_lock(stack_env):
    """A separate process holds the stack lock."""
    lock = lease_path(stack_env).parent / "lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", LOCK_HOLDER, str(lock)],
        stdout=subprocess.PIPE,
        text=True,
    ) as proc:
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "locked"
        yield
        proc.kill()


@pytest.mark.usefixtures("held_lock")
@pytest.mark.parametrize("stale", [False, True])
def test_held_lock_gives_75_in_bound(stack, repos, stack_env, run_in_process, stale):
    """A held lock without an active lease gives 75 after the bounded wait."""
    if stale:
        past = datetime.now(UTC) - timedelta(hours=2)
        lease_path(stack_env).write_text(stack.dump_lease(stack.Lease(str(repos["b"]), "issue-b", None, past, past)))
    code, clock, log = run_in_process("claim")
    assert code == 75
    assert clock["now"] >= stack.LOCK_WAIT_SECONDS
    assert "lock held by a running command" in log
    assert ("issue-b" in log) is stale
    assert lease_path(stack_env).exists() is stale


def test_run_refuses_without_lease(repos, stack_env):
    """Run without a lease is refused and calls no recipe."""
    done = run_stack(repos["a"], stack_env, repos["owner"], "run", "hr-seed", "reset")
    assert done.returncode == 1
    assert fake_log(stack_env) == []


def test_run_refuses_without_successful_up(repos, stack_env):
    """Run after claim but before a good up is refused."""
    run_stack(repos["a"], stack_env, repos["owner"], "claim")
    done = run_stack(repos["a"], stack_env, repos["owner"], "run", "hr-seed", "reset")
    assert done.returncode == 1
    assert fake_log(stack_env) == []


def test_run_refuses_foreign_container(repos, stack_env, tmp_path):
    """Run is refused while a container runs outside the owner."""
    up_ok(repos, stack_env)
    Path(stack_env["FAKE_DOCKER_PS"]).write_text(f"srdp-stray\t{tmp_path}/elsewhere\n")
    done = run_stack(repos["a"], stack_env, repos["owner"], "run", "hr-seed", "reset")
    assert done.returncode == 1
    assert "srdp-stray" in done.stderr


@pytest.mark.parametrize("recipe", ["platform-up", "platform-down", "demo-accounts", "docker-up", "docker-lakekeeper"])
def test_run_refuses_recipe(repos, stack_env, recipe):
    """Run refuses recipes that start or stop the stack."""
    done = run_stack(repos["a"], stack_env, repos["owner"], "run", recipe)
    assert done.returncode == 2
    assert fake_log(stack_env) == []
    assert not lease_path(stack_env).exists()


def test_run_calls_recipe_in_owner(repos, stack_env):
    """Run calls the recipe in the owner and names the stack commit."""
    up_ok(repos, stack_env)
    done = run_stack(repos["a"], stack_env, repos["owner"], "run", "hr-seed", "reset")
    assert done.returncode == 0
    assert fake_log(stack_env)[-1].endswith("hr-seed reset")
    assert head(repos["owner"], stack_env) in done.stderr


def test_run_by_other_gets_75(repos, stack_env):
    """Another worktree cannot run on the stack of the holder."""
    up_ok(repos, stack_env)
    done = run_stack(repos["b"], stack_env, repos["owner"], "run", "hr-seed", "reset")
    assert done.returncode == 75


def test_oidc_runs_private_recipe(repos, stack_env):
    """Oidc runs the private oidc recipe."""
    up_ok(repos, stack_env)
    assert run_stack(repos["a"], stack_env, repos["owner"], "oidc").returncode == 0
    assert fake_log(stack_env)[-1].endswith("_beelink-oidc")


def test_lakekeeper_runs_private_recipe(repos, stack_env):
    """Lakekeeper runs the private lakekeeper recipe."""
    up_ok(repos, stack_env)
    assert run_stack(repos["a"], stack_env, repos["owner"], "lakekeeper").returncode == 0
    assert fake_log(stack_env)[-1].endswith("_beelink-lakekeeper")


def test_zitadel_runs_private_recipe(repos, stack_env):
    """Zitadel runs the private zitadel recipe with its arguments."""
    up_ok(repos, stack_env)
    assert run_stack(repos["a"], stack_env, repos["owner"], "zitadel", "/secrets").returncode == 0
    assert fake_log(stack_env)[-1].endswith("_beelink-zitadel /secrets")


def test_down_without_owner_takes_no_lease(repos, stack_env, tmp_path):
    """Down with a missing owner gives exit 1 and takes no lease."""
    missing = tmp_path / "no-owner"
    done = run_stack(repos["a"], stack_env, missing, "down")
    assert done.returncode == 1
    assert "beelink-runbook" in done.stderr
    assert not lease_path(stack_env).exists()
    assert fake_log(stack_env) == []


def test_down_clears_deployed_commit(repos, stack_env):
    """Down runs the private down recipe, clears the commit and keeps the holder."""
    up_ok(repos, stack_env)
    assert run_stack(repos["a"], stack_env, repos["owner"], "down").returncode == 0
    assert fake_log(stack_env)[-1].endswith("_beelink-down")
    lease = read_lease(stack_env)
    assert lease["deployed_commit"] is None
    assert lease["worktree"] == str(repos["a"])


ICEBERG = {
    "LAKE_FORMAT": "iceberg",
    "COMPOSE_PROFILES": "openmetadata,iceberg,s3",
    "SETUP_GARAGE_ENABLED": "true",
    "LAKEKEEPER_AUTHZ_BACKEND": "allowall",
}
ICEBERG_ARGS = [arg for key, value in ICEBERG.items() for arg in ("--env", f"{key}={value}")]
EXTRA_KEYS = {*ICEBERG, "SRDP_EXTRA_COMPOSE_FILE"}


def recipe_extras(env):
    """Return the extras in the environment of each just call."""
    lines = Path(env["FAKE_LOG"] + ".env").read_text().splitlines()
    return [{key: value for key, value in json.loads(line).items() if key in EXTRA_KEYS} for line in lines]


def commit_overlay(repos, env, name="a"):
    """Commit the overlay in a worktree."""
    overlay = repos[name] / "deploy" / "docker" / OVERLAY
    overlay.parent.mkdir(parents=True)
    overlay.write_text("services: {}\n")
    git(repos[name], env, "add", ".")
    git(repos[name], env, "commit", "-q", "-m", "overlay")


def test_up_passes_the_extras(repos, stack_env):
    """Up gives the extras to both owner recipes, and keeps them in the lease next to the commit."""
    commit_overlay(repos, stack_env)
    done = run_stack(repos["a"], stack_env, repos["owner"], "up", *ICEBERG_ARGS, "--compose-file", OVERLAY)
    assert done.returncode == 0, done.stderr
    assert recipe_extras(stack_env) == [{**ICEBERG, "SRDP_EXTRA_COMPOSE_FILE": OVERLAY}] * 2
    lease = read_lease(stack_env)
    assert (lease["env"], lease["compose_file"]) == (ICEBERG, OVERLAY)
    assert lease["deployed_commit"] == head(repos["owner"], stack_env)


@pytest.mark.parametrize("command", [["run", "hr-seed", "reset"], ["oidc"], ["zitadel"], ["lakekeeper"], ["down"]])
def test_later_recipes_get_the_extras(repos, stack_env, command):
    """Each owner recipe after an up with extras gets the same extras, also after a claim."""
    commit_overlay(repos, stack_env)
    run_stack(repos["a"], stack_env, repos["owner"], "up", *ICEBERG_ARGS, "--compose-file", OVERLAY)
    run_stack(repos["a"], stack_env, repos["owner"], "claim")
    done = run_stack(repos["a"], stack_env, repos["owner"], *command)
    assert done.returncode == 0, done.stderr
    assert recipe_extras(stack_env)[2:] == [{**ICEBERG, "SRDP_EXTRA_COMPOSE_FILE": OVERLAY}]


def test_run_adds_the_overlay_last(repos, stack_env):
    """Run adds the overlay to the list of files that beelink-run gives."""
    commit_overlay(repos, stack_env)
    run_stack(repos["a"], stack_env, repos["owner"], "up", "--compose-file", OVERLAY)
    stack_env["COMPOSE_FILE"] = "a.yml:b.yml"
    run_stack(repos["a"], stack_env, repos["owner"], "run", "hr-seed", "reset")
    last = json.loads(Path(stack_env["FAKE_LOG"] + ".env").read_text().splitlines()[-1])
    assert last["COMPOSE_FILE"] == f"a.yml:b.yml:{OVERLAY}"


def test_up_without_extras_wipes_them(repos, stack_env):
    """A second up without extras starts the default stack, and the next run too."""
    run_stack(repos["a"], stack_env, repos["owner"], "up", *ICEBERG_ARGS)
    up_ok(repos, stack_env)
    run_stack(repos["a"], stack_env, repos["owner"], "run", "hr-seed", "reset")
    assert recipe_extras(stack_env)[2:] == [{}] * 3
    assert (read_lease(stack_env)["env"], read_lease(stack_env)["compose_file"]) == ({}, None)


def test_next_holder_gets_no_extras(repos, stack_env):
    """The up of the next holder does not take over the extras of an expired lease."""
    run_stack(repos["a"], stack_env, repos["owner"], "up", *ICEBERG_ARGS)
    lease = {**read_lease(stack_env), "expires": (datetime.now(UTC) - timedelta(hours=1)).isoformat()}
    lease_path(stack_env).write_text(json.dumps(lease))
    up_ok(repos, stack_env, "b")
    assert recipe_extras(stack_env)[2:] == [{}] * 2
    assert read_lease(stack_env)["env"] == {}


def test_shell_gives_no_extras(repos, stack_env):
    """A variable of the caller does not change the stack, because the lease would not show it."""
    up_ok(repos, {**stack_env, **ICEBERG, "SRDP_EXTRA_COMPOSE_FILE": OVERLAY})
    assert recipe_extras(stack_env) == [{}] * 2


@pytest.mark.parametrize(("field", "value"), UNKNOWN_EXTRAS)
def test_unknown_extras_never_block_the_lease(repos, stack_env, field, value):
    """Run refuses a lease with unknown extras, and status and release still work."""
    up_ok(repos, stack_env)
    lease_path(stack_env).write_text(json.dumps({**read_lease(stack_env), field: value}))
    assert run_stack(repos["a"], stack_env, repos["owner"], "status").returncode == 0
    refused = run_stack(repos["a"], stack_env, repos["owner"], "run", "hr-seed", "reset")
    assert refused.returncode == 1
    assert "no successful beelink-up in this lease" in refused.stderr
    assert len(recipe_extras(stack_env)) == 2
    assert run_stack(repos["a"], stack_env, repos["owner"], "release").returncode == 0
    assert not lease_path(stack_env).exists()


def test_failed_up_keeps_the_extras(repos, stack_env):
    """After a failed start, down still gets the extras of the containers that did start."""
    run_stack(repos["a"], {**stack_env, "FAKE_JUST_EXIT": "3"}, repos["owner"], "up", *ICEBERG_ARGS)
    run_stack(repos["a"], stack_env, repos["owner"], "down")
    assert recipe_extras(stack_env)[-1] == ICEBERG


@pytest.mark.parametrize(
    "args",
    [
        ["--env", "SRDP_REGISTRY=evil"],
        ["--env", "COMPOSE_FILE=other.yml"],
        ["--env", "LAKE_FORMAT"],
        ["--env", "LAKE_FORMAT="],
        ["--env", "LAKE_FORMAT=Iceberg"],
        ["--env", "LAKE_FORMAT=iceberg\n"],
        ["--env", "COMPOSE_PROFILES=iceberg,$(id)"],
        ["--env", "COMPOSE_PROFILES=iceberg, s3"],
        ["--env", "COMPOSE_PROFILES=iceberg\ns3"],
        ["--env", "COMPOSE_PROFILES=*"],
        ["--env", "SETUP_GARAGE_ENABLED=yes"],
        ["--env", "LAKEKEEPER_AUTHZ_BACKEND=none"],
        ["--compose-file", "docker-compose.prod.yml"],
        ["--compose-file", f"../{OVERLAY}"],
    ],
)
def test_up_refuses_other_extras(repos, stack_env, args):
    """An unknown key, a value of another form or another file is a usage error, before any lease."""
    done = run_stack(repos["a"], stack_env, repos["owner"], "up", *args)
    assert done.returncode == 2
    assert args[0] in done.stderr
    assert not lease_path(stack_env).exists()
    assert fake_log(stack_env) == []


def test_up_refuses_a_missing_overlay(repos, stack_env):
    """An overlay that the commit does not hold gives exit 1 with its path, also when it exists untracked."""
    overlay = repos["a"] / "deploy" / "docker" / OVERLAY
    overlay.parent.mkdir(parents=True)
    overlay.write_text("services: {}\n")
    done = run_stack(repos["a"], stack_env, repos["owner"], "up", "--compose-file", OVERLAY)
    assert done.returncode == 1
    assert f"deploy/docker/{OVERLAY} is not in the commit" in done.stderr
    assert not lease_path(stack_env).exists()


def test_status_names_what_differs(repos, stack_env):
    """Status names the extras of the stack, and nothing about them on a default stack."""
    up_ok(repos, stack_env)
    assert "extras" not in run_stack(repos["b"], stack_env, repos["owner"], "status").stderr
    run_stack(repos["a"], stack_env, repos["owner"], "up", *ICEBERG_ARGS)
    shown = run_stack(repos["b"], stack_env, repos["owner"], "status").stderr
    assert "extras    LAKE_FORMAT=iceberg COMPOSE_PROFILES=openmetadata,iceberg,s3" in shown


JUST = shutil.which("just")
UV = shutil.which("uv")
JUSTFILE = REPO_ROOT / "Justfile"
needs_just = pytest.mark.skipif(JUST is None, reason="needs just")


def run_just(env, *args):
    """Run just against the repo Justfile with exactly the given environment."""
    cmd = [str(JUST), "--justfile", str(JUSTFILE), *args]
    return subprocess.run(cmd, capture_output=True, text=True, env=env, check=False)  # noqa: S603


def just_env(**extra):
    """Return the process environment without SRDP_STACK_OWNER, plus `extra`."""
    return {**{k: v for k, v in os.environ.items() if k != "SRDP_STACK_OWNER"}, **extra}


@needs_just
def test_stack_owner_defaults_to_home(tmp_path):
    """Without SRDP_STACK_OWNER the owner is a clone under HOME."""
    result = run_just(just_env(HOME=str(tmp_path)), "--evaluate", "stack_owner")
    assert result.stdout.strip() == f"{tmp_path}/repositories/polder-stack"


@needs_just
@pytest.mark.parametrize(
    ("args", "sub"),
    [
        (["beelink-up"], "up --wait '0'"),
        (["beelink-up", "9"], "up --wait '9'"),
        (["beelink-run", "hr-seed", "reset"], "run 'hr-seed' reset"),
        (["beelink-oidc"], "oidc"),
        (["beelink-lakekeeper"], "lakekeeper"),
        (["beelink-zitadel", "/secrets"], "zitadel /secrets"),
        (["beelink-down"], "down"),
        (["beelink-claim", "180"], "claim '180'"),
        (["beelink-release"], "release"),
        (["beelink-status"], "status"),
    ],
)
def test_public_recipe_calls_the_script(args, sub, tmp_path):
    """Each public recipe passes the owner and its subcommand to the script."""
    result = run_just(just_env(SRDP_STACK_OWNER=str(tmp_path)), "--dry-run", *args)
    assert f"scripts/beelink_stack.py --owner '{tmp_path}' {sub}" in result.stderr


# just itself runs uv to read srdp.toml, so only the call of the lease script is a stub.
STUB_UV = """#!/usr/bin/env bash
case "$*" in *beelink_stack.py*) printf '<%s>' "$@" > "$STUB_LOG" ;; *) exec "$REAL_UV" "$@" ;; esac
"""


@needs_just
def test_beelink_up_passes_extras_literally(tmp_path):
    """The recipe gives each option to the script as one argument, and no shell reads it."""
    stub = tmp_path / "uv"
    stub.write_text(STUB_UV)
    stub.chmod(0o755)
    env = just_env(PATH=f"{tmp_path}:{os.environ['PATH']}", REAL_UV=str(UV), STUB_LOG=str(tmp_path / "log"))
    value = f"LAKE_FORMAT=$(touch {tmp_path}/ran) x"
    result = run_just(env, "beelink-up", "9", "--env", value, "--compose-file", OVERLAY)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "log").read_text().endswith(f"<up><--wait><9><--env><{value}><--compose-file><{OVERLAY}>")
    assert not (tmp_path / "ran").exists()


@needs_just
@pytest.mark.parametrize(
    ("extra", "last"), [({}, "docker-compose.beelink.yml"), ({"SRDP_EXTRA_COMPOSE_FILE": OVERLAY}, OVERLAY)]
)
def test_overlay_loads_last(extra, last):
    """The extra file comes after the Beelink override, and the default list has none."""
    files = run_just(just_env(**extra), "--evaluate", "beelink_compose_files").stdout.strip().split(":")
    assert files[-1] == last
    assert files.count("docker-compose.beelink.yml") == 1


PUBLIC_RECIPES = [
    ["beelink-up", "9"],
    ["beelink-run", "hr-seed", "reset"],
    ["beelink-oidc"],
    ["beelink-lakekeeper"],
    ["beelink-zitadel"],
    ["beelink-down"],
    ["beelink-claim"],
    ["beelink-release"],
    ["beelink-status"],
]


@needs_just
@pytest.mark.parametrize("args", PUBLIC_RECIPES, ids=lambda args: args[0])
def test_public_recipe_ignores_the_shell(args):
    """No recipe that runs in the shell of the caller takes an extra Compose file from that shell."""
    result = run_just(just_env(SRDP_EXTRA_COMPOSE_FILE="docker-compose.prod.yml"), "--dry-run", *args)
    assert result.returncode == 0, result.stderr
    assert "docker-compose.prod.yml" not in result.stderr


@needs_just
@pytest.mark.parametrize("overlay", [None, OVERLAY])
@pytest.mark.parametrize("shell", ["docker-compose.prod.yml", OVERLAY])
def test_beelink_run_takes_the_file_of_the_lease(stack, stack_env, tmp_path, overlay, shell):
    """The real recipe with the real script gives the default files and the file of the lease once, whatever the shell says."""
    files = run_just(just_env(), "--evaluate", "beelink_compose_files").stdout.strip()
    lease = lease_of(stack, REPO_ROOT, commit="abc", since=datetime.now(UTC))
    path = lease_path(stack_env)
    path.parent.mkdir(parents=True)
    path.write_text(stack.dump_lease(replace(lease, extras=stack.Extras({}, overlay))))
    env = {**stack_env, "SRDP_STACK_OWNER": str(tmp_path), "SRDP_EXTRA_COMPOSE_FILE": shell}
    result = run_just(env, "beelink-run", "hr-seed", "reset")
    assert result.returncode == 0, result.stderr
    given = json.loads(Path(stack_env["FAKE_LOG"] + ".env").read_text().splitlines()[-1])
    assert given["COMPOSE_FILE"] == (f"{files}:{overlay}" if overlay else files)


# The stub answers with the services of the active profiles. A --profile option replaces COMPOSE_PROFILES, as in Compose.
STUB_DOCKER = """#!/usr/bin/env bash
echo "$* [$COMPOSE_FILE]" >> "$STUB_LOG"
profiles="${COMPOSE_PROFILES:-}"
case "$*" in *--profile*) profiles="iceberg,s3" ;; esac
case "$*" in
  *"config --services")
    echo postgres
    case ",$profiles," in *,iceberg,*) printf 'openfga\nlakekeeper\n' ;; esac
    case ",$profiles," in *,s3,*) echo garage ;; esac ;;
esac
"""


@needs_just
@pytest.mark.parametrize(
    ("profiles", "removed"),
    [("", "garage lakekeeper openfga"), ("monitoring,s3", "lakekeeper openfga"), ("iceberg,s3", "")],
)
def test_inactive_lake_services_are_removed(tmp_path, profiles, removed):
    """Only services of the profiles iceberg and s3 go, and only when their profile is off. Volumes stay."""
    stub = tmp_path / "docker"
    stub.write_text(STUB_DOCKER)
    stub.chmod(0o755)
    log = tmp_path / "log"
    env = just_env(PATH=f"{tmp_path}:{os.environ['PATH']}", STUB_LOG=str(log), COMPOSE_PROFILES=profiles)
    result = run_just(env, "_beelink-remove-inactive")
    assert result.returncode == 0, result.stderr
    calls = [line for line in log.read_text().splitlines() if " rm " in line]
    files = run_just(just_env(), "--evaluate", "beelink_compose_files").stdout.strip()
    wanted = f"compose --profile iceberg --profile s3 rm --stop --force {removed} [{files}]"
    assert calls == ([wanted] if removed else [])


@needs_just
def test_up_and_down_remove_inactive_services():
    """Up removes them after the start, and down before it, because they keep the networks in use."""
    recipes = json.loads(run_just(just_env(), "--dump", "--dump-format", "json").stdout)["recipes"]
    for recipe, before in (("_beelink-up", 0), ("_beelink-down", 1)):
        assert [entry["recipe"] for entry in recipes[recipe]["dependencies"]] == ["_beelink-remove-inactive"]
        assert recipes[recipe]["priors"] == before


@needs_just
def test_demo_ca_reaches_pytest_only():
    """platform-demo sets the local CA for pytest, so uv itself still trusts PyPI."""
    command = run_just(just_env(), "--dry-run", "platform-demo").stderr
    assert command.index("uv run ") < command.index(" env SSL_CERT_FILE=") < command.index(" pytest e2e/test_demo.py ")
    assert command.count("SSL_CERT_FILE=") == 1


@needs_just
@pytest.mark.parametrize("recipe", ["platform-up", "platform-down"])
def test_platform_recipes_depend_on_the_guard(recipe):
    """The guard is the first dependency of platform-up and platform-down."""
    result = run_just(just_env(), "--dump", "--dump-format", "json")
    dependencies = json.loads(result.stdout)["recipes"][recipe]["dependencies"]
    assert dependencies[0]["recipe"] == "_refuse-stack-owner"


def test_full_recording_is_allowed(stack):
    """The recording of the whole chain runs on the shared stack through beelink-run."""
    assert "demo-record-full" in stack.ALLOWED_RECIPES


@needs_just
def test_allowed_recipes_exist_in_justfile(stack):
    """Every recipe that beelink-run accepts is a recipe of the Justfile."""
    result = run_just(just_env(), "--dump", "--dump-format", "json")
    assert len(stack.ALLOWED_RECIPES) > 1
    assert set(json.loads(result.stdout)["recipes"]) >= stack.ALLOWED_RECIPES


@needs_just
@pytest.mark.parametrize("name", ["owner", "it's owner"])
def test_guard_refuses_when_owner_exists(tmp_path, name):
    """The guard fails and names beelink-up when the owner clone exists."""
    owner = tmp_path / name
    owner.mkdir()
    result = run_just(just_env(SRDP_STACK_OWNER=str(owner)), "_refuse-stack-owner")
    assert result.returncode != 0
    assert "beelink-up" in result.stderr
    assert str(owner) in result.stderr


@needs_just
@pytest.mark.parametrize("name", ["absent", "it's absent"])
def test_guard_passes_without_owner(tmp_path, name):
    """The guard passes when the owner clone does not exist."""
    result = run_just(just_env(SRDP_STACK_OWNER=str(tmp_path / name)), "_refuse-stack-owner")
    assert result.returncode == 0
