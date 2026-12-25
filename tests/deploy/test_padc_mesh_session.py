# SPDX-License-Identifier: MPL-2.0
"""Tests for scripts/padc-mesh-session.sh, with stub binaries for the hub and the mesh client."""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts/padc-mesh-session.sh"
DOMAIN = "dev.example.test"
OPS_ADDRESS = "10.0.0.9"
HUB_ADDRESS = "192.0.2.10"
AUTH_KEY = "stub-auth-key"
COMMAND_EXIT = 3
USAGE_EXIT = 2
PORT_FREE = 7
WAIT_SECONDS = 30
DELETE_NODE = "nodes delete --identifier 21 --force"
DESTROY_USER = "users destroy --identifier 7 --force"

# The ssh stub refuses a call that reads the system config, as ssh does in the sandbox of a controller-run.
# The hub is a directory: user, key and node-<id> exist as files. A line in `fail` makes a matching
# call exit 255, before its effect or after it without output, and a line that ends in `once` works one time. A list without entries prints null. As in Headscale 0.29, a user with nodes cannot be destroyed.
FAKE_SSH = r"""#!/bin/sh
hub=@HUB@
case " $* " in *" -F none "*) ;; *) echo "Bad owner or permissions on the system config" >&2; exit 255 ;; esac
while [ "$1" != headscale ]; do shift; done
shift
echo "$*" >> "$hub/calls"
when=$(sed -nE "s/^(before|after) $1 $2( once)?\$/\1/p" "$hub/fail")
grep -v " $1 $2 once\$" "$hub/fail" > "$hub/fail.next"; mv "$hub/fail.next" "$hub/fail"
[ "$when" != before ] || exit 255
[ "$when" != after ] || exec >/dev/null
case "$*" in
  "users list -o json")
    if [ -e "$hub/user" ]; then echo '[{"id":1,"name":"operator"},{"id":7,"name":"probe"}]'
    else echo null; fi ;;
  "users create probe -o json") touch "$hub/user"; echo '{"id":7,"name":"probe"}' ;;
  "users destroy --identifier 7 --force")
    for node in "$hub"/node-*; do [ ! -e "$node" ] || { echo "user still has nodes" >&2; exit 1; }; done
    rm "$hub/user"; rm -f "$hub/key"; echo "User destroyed" ;;
  "preauthkeys create --user 7 --expiration 10m -o json")
    touch "$hub/key"; echo '{"id":5,"key":"@KEY@"}' ;;
  "preauthkeys list -o json") echo '[{"id":4,"user":{"id":1}},{"id":5,"user":{"id":7}}]' ;;
  "preauthkeys expire --id 5") rm "$hub/key" ;;
  "nodes list -o json")
    set -- "$hub"/node-*
    [ -e "$1" ] || { echo null; exit 0; }
    printf '[{"id":2,"name":"router-dev"}'
    for node in "$hub"/node-*; do [ ! -e "$node" ] || printf ',{"id":%s,"name":"probe-dev"}' "${node##*-}"; done
    echo ']' ;;
  "nodes delete --identifier "*" --force") rm "$hub/node-$4"; echo "Node deleted" ;;
  *) echo "unexpected call: $*" >&2; exit 64 ;;
esac
[ "$when" != after ] || exit 255
"""

FAKE_TOFU = r"""#!/bin/sh
case "$*" in
  init*) [ ! -e @HUB@/init_fails ] || exit 9 ;;
  "output -raw mesh_public_ip") printf '%s' @ADDRESS@ ;;
  "output -raw mesh_login_server") printf 'https://mesh.example.test' ;;
  *) exit 64 ;;
esac
"""

FAKE_TAILSCALED = r"""#!@PYTHON@ -I
import os, pathlib, socket, sys, time
hub = pathlib.Path("@HUB@")
(hub / "daemon.args").write_text(" ".join(sys.argv[1:]))
if (hub / "daemon_fails").exists():
    sys.exit("bind: address already in use")
path = next(a.split("=", 1)[1] for a in sys.argv if a.startswith("--socket="))
(hub / "daemon.pid").write_text(str(os.getpid()))
server = socket.socket(socket.AF_UNIX)
server.bind(path)
time.sleep(120)
"""

FAKE_TAILSCALE = r"""#!/bin/sh
hub=@HUB@
echo "$*" >> "$hub/client.args"
case "$*" in
  *" up "*)
    for arg in "$@"; do case "$arg" in --auth-key=file:*) key=$(cat "${arg#--auth-key=file:}") ;; esac; done
    [ "$key" = @KEY@ ] || exit 65
    touch "$hub/node-21"
    [ ! -e "$hub/up_fails" ] || exit 1
    if [ -e "$hub/up_hangs" ]; then echo $$ > "$hub/ready"; exec sleep 120; fi ;;
  *" dns query --json dagster.ops.@DOMAIN@ A")
    if [ -e "$hub/dns_first" ]; then cat "$hub/dns_first"; rm "$hub/dns_first"; else cat "$hub/dns"; fi ;;
  *) exit 64 ;;
esac
"""

FAKE_CURL = """#!/bin/sh
exit "$(cat @HUB@/port)"
"""

FAKE_JUST = """#!/bin/sh
echo "$*" > @HUB@/just.args
exit 3
"""

# Python keeps an ignored signal ignored, so the wrapper restores the default before the script starts.
DEFAULT_SIGNALS = (
    "import os, signal, sys\n"
    "for name in ('SIGINT', 'SIGTERM', 'SIGHUP'):\n"
    "    signal.signal(getattr(signal, name), signal.SIG_DFL)\n"
    "os.execvp(sys.argv[1], sys.argv[1:])\n"
)


class Session(NamedTuple):
    """The stub hub and the environment for one run of the script."""

    hub: Path
    tmp: Path
    env: dict[str, str]

    def calls(self) -> list[str]:
        """Return the headscale calls in order."""
        log = self.hub / "calls"
        return log.read_text().splitlines() if log.exists() else []

    def left_on_hub(self) -> set[str]:
        """Return the user, key and nodes that still exist."""
        return {p.name for p in self.hub.iterdir() if p.name in {"user", "key"} or p.name.startswith("node-")}

    def assert_clean(self) -> None:
        """Assert that the hub, the temporary folder and the daemon are gone."""
        assert self.left_on_hub() == set()
        assert list(self.tmp.iterdir()) == []
        pid = self.hub / "daemon.pid"
        assert not pid.exists() or not alive(int(pid.read_text()))


def alive(pid: int) -> bool:
    """Tell whether a process exists."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def wait_for(path: Path) -> None:
    """Wait until a stub or a command wrote a non-empty file."""
    deadline = time.monotonic() + WAIT_SECONDS
    while not (path.exists() and path.read_text().strip()):
        assert time.monotonic() < deadline, f"{path.name} did not appear"
        time.sleep(0.05)


def dns_answer(code: str, *addresses: str) -> str:
    """Return the JSON of `tailscale dns query --json`."""
    answers = [{"Name": "x.", "TTL": 1, "Class": "ClassINET", "Type": "TypeA", "Body": a} for a in addresses]
    return json.dumps({"ResponseCode": code, "Answers": answers})


@pytest.fixture
def session(tmp_path: Path) -> Iterator[Session]:
    """Build the stub binaries, an empty hub and a home with the operator files."""
    hub = tmp_path / "hub"
    bin_dir = tmp_path / "bin"
    config = tmp_path / "home/.config/platform"
    for directory in (hub, bin_dir, config):
        directory.mkdir(parents=True)
    (config / "ovhcloud-hub.secrets").write_text("")
    (hub / "fail").write_text("")
    (hub / "port").write_text(str(PORT_FREE))
    (hub / "dns").write_text(dns_answer("RCodeSuccess", OPS_ADDRESS))
    stubs = {
        "ssh": FAKE_SSH,
        "tofu": FAKE_TOFU,
        "tailscaled": FAKE_TAILSCALED,
        "tailscale": FAKE_TAILSCALE,
        "curl": FAKE_CURL,
        "just": FAKE_JUST,
    }
    values = {"HUB": str(hub), "KEY": AUTH_KEY, "ADDRESS": HUB_ADDRESS, "DOMAIN": DOMAIN, "PYTHON": sys.executable}
    for name, text in stubs.items():
        content = text
        for key, value in values.items():
            content = content.replace(f"@{key}@", value)
        (bin_dir / name).write_text(content)
        (bin_dir / name).chmod(0o755)
    # A Unix socket path has a limit of about 100 characters, so the folder of the session is short.
    with tempfile.TemporaryDirectory(prefix="mesh-") as short:
        env = os.environ | {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "HOME": str(tmp_path / "home"),
            "TMPDIR": short,
            "SRDP_DOMAIN": DOMAIN,
        }
        yield Session(hub=hub, tmp=Path(short), env=env)


def start(session: Session, *args: str) -> subprocess.Popen[str]:
    """Start the script with default signal handling."""
    # Fixed argv, no shell string: all values are test constants.
    return subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", DEFAULT_SIGNALS, "bash", str(SCRIPT), *args],
        env=session.env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def run(session: Session, *args: str) -> subprocess.CompletedProcess[str]:
    """Run the script to its end."""
    process = start(session, *args)
    stdout, stderr = process.communicate(timeout=WAIT_SECONDS)
    return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)


def test_cleanup_after_failure(session: Session) -> None:
    """A command with exit 3 gives exit 3, and the node goes before the user."""
    result = run(session, "dev", "sh", "-c", f"exit {COMMAND_EXIT}")
    assert result.returncode == COMMAND_EXIT, result.stderr
    calls = session.calls()
    assert calls.index(DELETE_NODE) < calls.index(DESTROY_USER)
    assert result.stderr == ""
    session.assert_clean()


def test_command_gets_session_env(session: Session) -> None:
    """The command reads the proxy, the addresses, the socket and a work folder, and owns stdout."""
    script = (
        'test -S "$MESH_SOCKET" && test -d "$MESH_WORK_DIR" && test -z "$(find "$TMPDIR" -name auth.key)" &&'
        ' echo "$MESH_PROXY $MESH_OPS_ADDRESS $MESH_HUB_ADDRESS $1"'
    )
    result = run(session, "dev", "sh", "-c", script, "sh", "two words")
    assert result.returncode == 0, result.stderr
    assert result.stdout == f"localhost:1055 {OPS_ADDRESS} {HUB_ADDRESS} two words\n"
    session.assert_clean()


def test_session_uses_private_daemon(session: Session) -> None:
    """Daemon and client share a private socket, and the key stays out of every argument."""
    assert run(session, "dev", "true").returncode == 0
    daemon = (session.hub / "daemon.args").read_text().split()
    client = (session.hub / "client.args").read_text()
    assert "--tun=userspace-networking" in daemon
    assert "--socks5-server=localhost:1055" in daemon
    socket = next(arg for arg in daemon if arg.startswith("--socket="))
    assert all(line.startswith(f"{socket} ") for line in client.splitlines())
    assert "--login-server=https://mesh.example.test" in client
    assert "--hostname=probe-dev" in client
    assert AUTH_KEY not in client


def test_missing_ops_record_gives_empty(session: Session) -> None:
    """An environment without the record runs the command with an empty address and no warning."""
    (session.hub / "dns").write_text(dns_answer("RCodeNameError"))
    result = run(session, "dev", "sh", "-c", 'echo "[$MESH_OPS_ADDRESS]"')
    assert (result.returncode, result.stdout, result.stderr) == (0, "[]\n", "")


def test_late_ops_record_is_found(session: Session) -> None:
    """A name error just after the join is asked again, so a record that arrives late still counts."""
    (session.hub / "dns_first").write_text(dns_answer("RCodeNameError"))
    result = run(session, "dev", "sh", "-c", 'echo "$MESH_OPS_ADDRESS"')
    assert (result.returncode, result.stdout, result.stderr) == (0, f"{OPS_ADDRESS}\n", "")


def test_failed_ops_query_warns(session: Session) -> None:
    """A resolver that cannot answer gives an empty address and a warning."""
    (session.hub / "dns").write_text(dns_answer("RCodeServerFailure"))
    result = run(session, "dev", "sh", "-c", 'echo "[$MESH_OPS_ADDRESS]"')
    assert (result.returncode, result.stdout) == (0, "[]\n")
    assert f"could not look up dagster.ops.{DOMAIN}" in result.stderr


@pytest.mark.parametrize(
    "fault", ["after users create", "after preauthkeys create", "before preauthkeys create", "daemon_fails", "up_fails"]
)
def test_failed_setup_cleans_up(session: Session, fault: str) -> None:
    """A setup step that fails, also after its effect on the hub, leaves nothing and skips the command."""
    if " " in fault:
        (session.hub / "fail").write_text(f"{fault}\n")
    else:
        (session.hub / fault).touch()
    result = run(session, "dev", "touch", str(session.hub / "ran"))
    assert result.returncode == 1
    assert "padc-mesh-session: " in result.stderr
    assert DESTROY_USER in session.calls()
    assert not (session.hub / "ran").exists()
    session.assert_clean()


def test_failed_tofu_init_stops_first(session: Session) -> None:
    """A failed `tofu init` stops the script, although `tofu output` would still print an address."""
    (session.hub / "init_fails").touch()
    result = run(session, "dev", "true")
    assert result.returncode == 1
    assert "could not read mesh_public_ip" in result.stderr
    assert session.calls() == []
    session.assert_clean()


def test_unreachable_hub_changes_nothing(session: Session) -> None:
    """When the first hub call fails, the script made nothing and gives no cleanup warning."""
    (session.hub / "fail").write_text("before users list\n")
    result = run(session, "dev", "true")
    assert result.returncode == 1
    assert session.calls() == ["users list -o json"]
    assert "WARNING" not in result.stderr
    session.assert_clean()


@pytest.mark.parametrize("name", ["SIGINT", "SIGTERM", "SIGHUP"])
def test_signal_stops_the_command(session: Session, name: str) -> None:
    """A signal to the script reaches the command and its children, and then the cleanup runs."""
    number = signal.Signals[name]
    got = session.hub / "got"
    child = session.hub / "child"
    script = f'trap "echo {name} > {got}; exit 0" {name[3:]}; sleep 120 & echo $! > {child}; wait'
    process = start(session, "dev", "sh", "-c", script)
    wait_for(child)
    process.send_signal(number)
    _, stderr = process.communicate(timeout=WAIT_SECONDS)
    assert process.returncode == 128 + number, stderr
    assert got.read_text() == f"{name}\n"
    assert not alive(int(child.read_text()))
    session.assert_clean()


def test_signal_during_setup(session: Session) -> None:
    """A signal while the client joins stops the client and removes the node it made."""
    (session.hub / "up_hangs").touch()
    process = start(session, "dev", "true")
    ready = session.hub / "ready"
    wait_for(ready)
    process.send_signal(signal.SIGTERM)
    _, stderr = process.communicate(timeout=WAIT_SECONDS)
    assert process.returncode == 128 + signal.SIGTERM, stderr
    assert not alive(int(ready.read_text()))
    session.assert_clean()


def test_second_signal_keeps_cleanup(session: Session) -> None:
    """A second signal during the cleanup does not stop it."""
    ready = session.hub / "ready"
    stopping = session.hub / "stopping"
    script = f'trap "echo x > {stopping}; sleep 1; exit 0" INT; echo x > {ready}; while :; do sleep 0.1; done'
    process = start(session, "dev", "sh", "-c", script)
    wait_for(ready)
    process.send_signal(signal.SIGINT)
    wait_for(stopping)
    process.send_signal(signal.SIGINT)
    process.send_signal(signal.SIGTERM)
    _, stderr = process.communicate(timeout=WAIT_SECONDS)
    assert process.returncode == 128 + signal.SIGINT, stderr
    session.assert_clean()


def test_deaf_command_is_killed(session: Session) -> None:
    """A command that ignores the signal is killed after the grace period."""
    ready = session.hub / "ready"
    process = start(session, "dev", "sh", "-c", f'trap "" TERM; echo $$ > {ready}; while :; do sleep 0.1; done')
    wait_for(ready)
    process.send_signal(signal.SIGTERM)
    process.communicate(timeout=WAIT_SECONDS)
    assert process.returncode == 128 + signal.SIGTERM
    assert not alive(int(ready.read_text()))
    session.assert_clean()


def test_leftovers_of_a_run_go_too(session: Session) -> None:
    """The user and the node of a killed run are reused and removed."""
    (session.hub / "user").touch()
    (session.hub / "node-20").touch()
    assert run(session, "dev", "true").returncode == 0
    assert "users create probe -o json" not in session.calls()
    session.assert_clean()


def test_failed_node_delete_warns(session: Session) -> None:
    """A failed cleanup call names the manual command, expires the key and keeps the exit code."""
    (session.hub / "fail").write_text("before nodes delete\n")
    result = run(session, "dev", "sh", "-c", f"exit {COMMAND_EXIT}")
    assert result.returncode == COMMAND_EXIT
    assert f"sudo headscale {DELETE_NODE}" in result.stderr
    assert f"sudo headscale {DESTROY_USER}" in result.stderr
    assert session.left_on_hub() == {"user", "node-21"}
    assert "preauthkeys expire --id 4" not in session.calls()


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("call", ["nodes list", "nodes delete", "users list", "users destroy"])
def test_dropped_cleanup_call_is_retried(session: Session, call: str, when: str) -> None:
    """One dropped connection in the cleanup, before or after the effect of the call, leaves nothing."""
    script = f'echo "{when} {call} once" > {session.hub}/fail; exit {COMMAND_EXIT}'
    result = run(session, "dev", "sh", "-c", script)
    assert result.returncode == COMMAND_EXIT
    assert "WARNING" not in result.stderr
    session.assert_clean()


def test_failed_node_lookup_warns(session: Session) -> None:
    """A node lookup that keeps failing is a warning, never an empty hub."""
    script = f'echo "before nodes list" > {session.hub}/fail; exit {COMMAND_EXIT}'
    result = run(session, "dev", "sh", "-c", script)
    assert result.returncode == COMMAND_EXIT
    assert "could not list the nodes" in result.stderr
    assert "key" not in session.left_on_hub()


def test_failed_user_lookup_warns(session: Session) -> None:
    """A user that may exist and cannot be looked up is a warning."""
    ssh = session.hub.parent / "bin/ssh"
    ssh.write_text(
        ssh.read_text().replace('touch "$hub/user";', 'touch "$hub/user"; echo "before users list" > "$hub/fail";')
    )
    (session.hub / "fail").write_text("after users create\n")
    result = run(session, "dev", "true")
    assert result.returncode == 1
    assert "could not list the users" in result.stderr


def test_other_env_node_is_named(session: Session) -> None:
    """A node of another environment blocks the destroy, and the warning says so."""
    ssh = session.hub.parent / "bin/ssh"
    ssh.write_text(
        ssh.read_text().replace('for node in "$hub"/node-*; do [ ! -e "$node" ] || { echo', "for node in x; do { echo")
    )
    result = run(session, "dev", "true")
    assert result.returncode == 0
    assert "nodes of other environments" in result.stderr
    assert session.left_on_hub() == {"user"}


def test_busy_port_stops_first(session: Session) -> None:
    """A SOCKS port in use stops the script before it changes the hub."""
    (session.hub / "port").write_text("28")
    result = run(session, "dev", "true")
    assert result.returncode == 1
    assert "localhost:1055" in result.stderr
    assert session.calls() == []
    session.assert_clean()


@pytest.mark.parametrize(
    ("args", "domain"),
    [((), DOMAIN), (("dev",), DOMAIN), (("qa", "true"), DOMAIN), (("prod", "true"), DOMAIN), (("dev", "true"), "")],
)
def test_bad_input_exits_2(session: Session, args: tuple[str, ...], domain: str) -> None:
    """A missing command, an unknown environment or a domain of another environment exits 2."""
    session.env["SRDP_DOMAIN"] = domain
    result = run(session, *args)
    assert result.returncode == USAGE_EXIT
    assert "padc-mesh-session: " in result.stderr
    assert session.calls() == []


def test_probe_recipe_uses_session(session: Session) -> None:
    """The recipe padc-mesh-probe runs its checks in a session and returns their exit code."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    session.env.pop("SRDP_DOMAIN")
    # The zone of the recipe is not the zone of the stub, so the client gets no record.
    (session.hub.parent / "bin/tailscale").write_text(
        (session.hub.parent / "bin/tailscale")
        .read_text()
        .replace(f"dagster.ops.{DOMAIN} A", "dagster.ops.dev.platform.* A")
    )
    # Fixed argv, no shell string: all values are test constants.
    result = subprocess.run(  # noqa: S603
        [just, "padc-mesh-probe", "dev"], cwd=REPO_ROOT, env=session.env, capture_output=True, text=True, check=False
    )
    assert result.returncode == COMMAND_EXIT, result.stderr
    assert (session.hub / "just.args").read_text() == "_padc-mesh-probe-checks dev\n"
    session.assert_clean()
