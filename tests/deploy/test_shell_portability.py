# SPDX-License-Identifier: MPL-2.0
"""Check that the recipes and scripts work with GNU and BSD tools, and that a secrets file is edited without leftovers."""

import os
import re
import shlex
import shutil
import signal
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATTERNS = ("Justfile", "*.sh", "*.bash", "*.sh.tftpl", "*.sh.tpl", "*.yaml.tftpl")
SECRET_FILE_MODE = 0o600

# One shell word: quoted parts and plain characters, up to a space or a control operator.
WORD = r"""(?:'[^']*'|"(?:\\.|[^"\\])*"|[^\s|;&'"])+"""
SED_IN_PLACE = re.compile(rf"(?<![\w.-])sed(?:\s+{WORD})*?\s+(?:-[A-Za-z]*i|--in-place)(?=\s|$)")
STAT_FORMAT = re.compile(rf"(?<![\w.-])stat(?:\s+{WORD})*?\s+(?:-[A-Za-z]*c|--format|--printf)(?=[\s=%'\"]|$)")
REALPATH_OPTION = re.compile(r"(?<![\w.-])realpath\s+-(?!q\s)")
# BSD sed reads \| of a basic expression as plain text and matches nothing, without an error.
SED_ALTERNATION = re.compile(rf"(?<![\w.-])(?:sed|edit_secrets)(?!\s+-[A-Za-z]*[Er])(?:\s+{WORD})*?\s+'[^']*\\\|")
GNU_ONLY_FORMS = (SED_IN_PLACE, SED_ALTERNATION, STAT_FORMAT, REALPATH_OPTION)

# Both write the copy that sed makes for the suffix, and then stop before sed removes or replaces anything.
FAILING_SED = '#!/bin/sh\nfor f in "$@"; do :; done\ncp "$f" "$f.bak"\nexit 4\n'
KILLED_SED = '#!/bin/sh\nfor f in "$@"; do :; done\ncp "$f" "$f.bak"\nkill -TERM "$PPID"\n'
ICEBERG_ROOT = "deploy/opentofu/ovhcloud/iceberg-spike"


def gnu_only_lines(text: str) -> list[str]:
    """Return the lines with a sed, stat or realpath form that only the GNU tools accept."""
    joined = text.replace("\\\n", " ")
    return [line.strip() for line in joined.splitlines() if any(form.search(line) for form in GNU_ONLY_FORMS)]


def tracked_scripts() -> list[Path]:
    """Return the Justfile and every shell script and script template of the repo."""
    git = shutil.which("git")
    assert git is not None
    # Fixed argv, no shell: every argument comes from this test module.
    result = subprocess.run(  # noqa: S603
        [git, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *SCRIPT_PATTERNS],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    paths = {REPO_ROOT / name for name in result.stdout.split("\0") if name}
    return sorted(path for path in paths if path.is_file())


@pytest.mark.parametrize(
    "line",
    [
        "sed -i '/^A=/d' \"$f\"",
        'put() { touch "$s"; sed -i "/^$1=/d" "$s"; }',
        "sed -i -E 's/a/b/' f",
        "sed -Ei 's/a/b/' f",
        "sed -e 's|a|b|' -i f",
        "sed --in-place 's/a/b/' f",
        "sed \\\n  -i 's/a/b/' f",
        r"sed -n '/^\(A\|B\)=/p' f",
        r"edit_secrets -e '/^A=/d' -e '/^\(B\|C\)=/d'",
        '[ "$(stat -c %u -- "$dir")" = 0 ]',
        "stat -Lc '%a' f",
        "stat -c%u f",
        "/usr/bin/stat --format=%u f",
        'p=$(realpath --relative-to="$dir" deploy)',
        "realpath -m f",
    ],
)
def test_gnu_only_form_is_found(line: str) -> None:
    """A sed -i without a suffix, a sed alternation, a stat -c and a realpath option are found, also behind other options."""
    assert gnu_only_lines(line)


@pytest.mark.parametrize(
    "line",
    [
        "sed -i.bak -E 's/a/b/' f",
        "sed --in-place=.bak 's/a/b/' f",
        "sed -n 's/a/b/p' f | grep -i a",
        "sed 's/ -i /x/' f",
        "sed -E 's/(a|b)/c/' f",
        r"sed -E 's/a\|b/c/' f",
        "edit_secrets -n -e '/^A=/p' -e '/^B=/p'",
        "tofu state -c x",
        '[ -O "$dir" ]',
        'realpath "$dir"',
        "python -c 'os.path.realpath(p)' -x",
    ],
)
def test_portable_form_passes(line: str) -> None:
    """A suffix, a read-only sed and other commands are not reported."""
    assert gnu_only_lines(line) == []


def test_scripts_use_portable_forms() -> None:
    """The Justfile and the scripts of the repo hold no GNU-only sed, stat or realpath form."""
    scripts = tracked_scripts()
    names = {path.relative_to(REPO_ROOT).as_posix() for path in scripts}
    assert {
        "Justfile",
        "scripts/release.sh",
        "deploy/opentofu/ovhcloud/lakehouse/hub/scripts/padc-upload-dir.sh",
    } <= names
    found = {path.relative_to(REPO_ROOT).as_posix(): gnu_only_lines(path.read_text()) for path in scripts}
    assert {name: lines for name, lines in found.items() if lines} == {}


def test_justfile_runs_without_timeout() -> None:
    """The Justfile limits a command with _limit, because macOS has no timeout. A container or a VM does have it."""
    assert re.findall(r"(?<![\w.-])timeout\s+\d.*", (REPO_ROOT / "Justfile").read_text()) == []


@pytest.mark.parametrize(
    ("command", "expected"), [("exit 3", 3), ("exec sleep 5", -signal.SIGALRM)], ids=["done", "late"]
)
def test_limit_stops_a_late_command(command: str, expected: int) -> None:
    """_limit keeps the exit code of a command, and stops a command that takes too long."""
    # Fixed argv, no shell string: the prefix comes from the Justfile.
    prefix = subprocess.run(  # noqa: S603
        [require("just"), "--evaluate", "_limit"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout
    result = subprocess.run([*shlex.split(prefix), "1", "sh", "-c", command], check=False)  # noqa: S603
    assert result.returncode == expected


def require(name: str) -> str:
    """Return the path of a command, or skip when it is not installed."""
    path = shutil.which(name)
    if path is None:
        pytest.skip(f"needs {name}")
    return path


def write_command(directory: Path, name: str, script: str) -> None:
    """Write an executable stub command."""
    directory.mkdir(exist_ok=True)
    path = directory / name
    path.write_text(script)
    path.chmod(0o755)


def run_put(secrets: Path, bin_dir: Path) -> subprocess.CompletedProcess[str]:
    """Run `put KEY new` of the Justfile on a secrets file, with the commands of bin_dir first on PATH."""
    # Fixed argv, no shell string: the only values are paths of the test.
    functions = subprocess.run(  # noqa: S603
        [require("just"), "--evaluate", "_secrets_edit"], cwd=REPO_ROOT, capture_output=True, text=True, check=False
    )
    assert functions.returncode == 0, functions.stderr
    env = {**os.environ, "secrets": str(secrets), "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    return subprocess.run(  # noqa: S603
        [require("bash"), "-c", f"set -euo pipefail\n{functions.stdout}\nput KEY new"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


@pytest.fixture
def secrets(tmp_path: Path) -> Path:
    """Return a secrets file with mode 600, alone in its directory."""
    path = tmp_path / "cfg" / "demo.secrets"
    path.parent.mkdir()
    path.write_text("KEY=old\nOTHER=kept\n")
    path.chmod(SECRET_FILE_MODE)
    return path


def test_put_leaves_no_copy(secrets: Path, tmp_path: Path) -> None:
    """Put replaces one line, keeps the mode 600 and leaves only the secrets file."""
    result = run_put(secrets, tmp_path / "bin")
    assert result.returncode == 0, result.stderr
    assert secrets.read_text() == "OTHER=kept\nKEY=new\n"
    assert secrets.stat().st_mode & 0o777 == SECRET_FILE_MODE
    assert list(secrets.parent.iterdir()) == [secrets]


@pytest.mark.parametrize("sed", [FAILING_SED, KILLED_SED], ids=["error", "signal"])
def test_failed_edit_leaves_no_copy(secrets: Path, tmp_path: Path, sed: str) -> None:
    """A failed or killed edit stops put, keeps the file and its mode, and leaves no copy."""
    write_command(tmp_path / "bin", "sed", sed)
    result = run_put(secrets, tmp_path / "bin")
    assert result.returncode != 0
    assert secrets.read_text() == "KEY=old\nOTHER=kept\n"
    assert secrets.stat().st_mode & 0o777 == SECRET_FILE_MODE
    assert list(secrets.parent.iterdir()) == [secrets]


def test_iceberg_bucket_writes_keys(tmp_path: Path) -> None:
    """iceberg-spike-bucket replaces its own lines, prints no key and leaves no copy of the secrets file."""
    for name in ("Justfile", "srdp.toml"):
        shutil.copy(REPO_ROOT / name, tmp_path / name)
    (tmp_path / ICEBERG_ROOT).mkdir(parents=True)
    (tmp_path / ICEBERG_ROOT).parent.joinpath("secrets.sh").write_text("export OVH_ENDPOINT=ovh-eu\n")
    cfg = tmp_path / ".config" / "platform"
    cfg.mkdir(parents=True)
    secrets = cfg / "iceberg-spike.secrets"
    secrets.write_text("ICEBERG_SPIKE_PG_USER=kept\nICEBERG_SPIKE_S3_BUCKET=old\n")
    bin_dir = tmp_path / "bin"
    write_command(bin_dir, "tofu", '#!/bin/sh\n[ "$1" != output ] || printf "fake-%s" "$3"\n')
    env = {**os.environ, "HOME": str(tmp_path), "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    # Fixed argv, no shell: every argument comes from this test module.
    result = subprocess.run(  # noqa: S603
        [require("just"), "iceberg-spike-bucket"], cwd=tmp_path, capture_output=True, text=True, check=False, env=env
    )
    assert result.returncode == 0, result.stderr
    assert secrets.read_text().splitlines() == [
        "ICEBERG_SPIKE_PG_USER=kept",
        "ICEBERG_SPIKE_S3_BUCKET=fake-bucket",
        "ICEBERG_SPIKE_S3_ENDPOINT=fake-s3_endpoint",
        "ICEBERG_SPIKE_S3_REGION=fake-s3_region",
        "ICEBERG_SPIKE_S3_ACCESS_KEY_ID=fake-access_key_id",
        "ICEBERG_SPIKE_S3_SECRET_ACCESS_KEY=fake-secret_access_key",
    ]
    assert secrets.stat().st_mode & 0o777 == SECRET_FILE_MODE
    assert "fake-" not in result.stdout + result.stderr
    assert list(cfg.iterdir()) == [secrets]
