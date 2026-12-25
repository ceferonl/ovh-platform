"""Guard that keeps the just recipes under test away from the tools of the host.

A wrapper around ``just`` puts a blocker in front of each tool that a recipe would take from the host.
A stub that a test puts on ``PATH`` stays in use. A blocked call fails the test, also when the recipe ignores the error.
"""

import os
import shlex
import shutil
from dataclasses import dataclass
from pathlib import Path

GUARDED_TOOLS = ("docker", "podman", "kubectl", "helm", "tofu", "systemctl", "systemd-run")
BLOCKED_EXIT_CODE = 97
MARKER = "host_tools"
WRAPPER_DIR = "just-guard"

WRAPPER = """#!/bin/sh
read -r allowed < {allowed}
for tool in {tools}; do
  case " $allowed " in *" $tool "*) continue ;; esac
  found=$(command -v "$tool") || found=
  case {host_path} in
    *":${{found%/*}}:"*) ;;
    *) [ -z "$found" ] || continue ;;
  esac
  PATH={blockers}/$tool:$PATH
done
export PATH
exec {just} "$@"
"""

BLOCKER = """#!/bin/sh
echo "{tool} $*" >> {log}
echo "{tool} of the host is blocked in a test, see tests/host_tools.py" >&2
exit {code}
"""


def _write_script(path: Path, text: str) -> None:
    """Write an executable script."""
    path.parent.mkdir(parents=True)
    path.write_text(text)
    path.chmod(0o755)


@dataclass(frozen=True)
class HostToolGuard:
    """The wrapper around ``just`` of one pytest process, with its log of blocked calls."""

    root: Path

    @property
    def _log(self) -> Path:
        return self.root / "blocked.log"

    @property
    def _allowed(self) -> Path:
        return self.root / "allowed"

    def install(self, path: str) -> str:
        """Write the wrapper and the blockers.

        Args:
            path: The ``PATH`` of the pytest process.

        Returns:
            The ``PATH`` with the wrapper in front, or without a wrapper when ``just`` is not installed.
        """
        # A pytest process that another one started inherits the wrapper of its parent.
        host_path = os.pathsep.join(entry for entry in path.split(os.pathsep) if Path(entry).name != WRAPPER_DIR)
        just = shutil.which("just", path=host_path)
        if just is None:
            return host_path
        self._log.touch()
        self.allow(())
        blockers = self.root / "blockers"
        for tool in GUARDED_TOOLS:
            text = BLOCKER.format(tool=tool, log=shlex.quote(str(self._log)), code=BLOCKED_EXIT_CODE)
            _write_script(blockers / tool / tool, text)
        wrapper = self.root / WRAPPER_DIR / "just"
        text = WRAPPER.format(
            allowed=shlex.quote(str(self._allowed)),
            tools=" ".join(GUARDED_TOOLS),
            host_path=shlex.quote(f":{host_path}:"),
            blockers=shlex.quote(str(blockers)),
            just=shlex.quote(just),
        )
        _write_script(wrapper, text)
        return f"{wrapper.parent}{os.pathsep}{host_path}"

    def allow(self, tools: tuple[str, ...]) -> None:
        """Let the recipes of the next test use these tools of the host, and no other."""
        self._allowed.write_text(f"{' '.join(tools)}\n")

    def take_blocked(self) -> list[str]:
        """Return the calls that were blocked since the last time, and empty the log."""
        if not self._log.exists():
            return []
        calls = self._log.read_text().splitlines()
        self._log.write_text("")
        return calls


def blocked_message(calls: list[str]) -> str:
    """Explain which calls were blocked, and what the test needs."""
    lines = "\n".join(f"  {call}" for call in calls)
    return (
        f"A just recipe called a tool of the host:\n{lines}\n"
        "Put a stub for the tool on PATH, as tests/deploy/test_justfile_record_kafka.py does.\n"
        f'A test that needs the real tool gets the marker @pytest.mark.{MARKER}("<tool>").'
    )
