# SPDX-License-Identifier: MPL-2.0
"""Version and registry of an HHs release, derived from its git tag.

The hhs-release workflow appends the output of `outputs <tag>` to $GITHUB_OUTPUT.
"""

import argparse
import logging
import re
import sys
import tomllib
from pathlib import Path

RELEASE_TAG = re.compile(r"^hhs-v([0-9]+)\.([0-9]+)\.([0-9]+)(-rc\.[0-9]+)?$")
TAG_PREFIX = "hhs-v"
RC_MARKER = "-rc."
REGISTRY_KEY = "hhs_registry"
SRDP_TOML = Path(__file__).resolve().parents[1] / "srdp.toml"
EXIT_INVALID_TAG = 1

logger = logging.getLogger(__name__)


def release_version(tag: str) -> str:
    """Return the version of a release tag.

    Args:
        tag: The git tag, such as `hhs-v0.1.0` or `hhs-v0.1.0-rc.1`.

    Returns:
        The tag without the `hhs-v` prefix.

    Raises:
        ValueError: The tag is not `hhs-vX.Y.Z` or `hhs-vX.Y.Z-rc.N`.
    """
    if not RELEASE_TAG.fullmatch(tag):
        msg = f"release tag {tag!r} is not hhs-vX.Y.Z or hhs-vX.Y.Z-rc.N"
        raise ValueError(msg)
    return tag.removeprefix(TAG_PREFIX)


def is_stable(version: str) -> bool:
    """Return whether a version is a stable release.

    Args:
        version: A release version, such as `0.1.0` or `0.1.0-rc.1`.

    Returns:
        False for a release candidate, True otherwise.
    """
    return RC_MARKER not in version


def hhs_registry(srdp_toml: Path) -> str:
    """Return the registry of the HHs images and chart.

    Args:
        srdp_toml: Path to srdp.toml.

    Returns:
        The value of `[deploy] hhs_registry`.

    Raises:
        KeyError: srdp.toml has no `[deploy] hhs_registry`.
    """
    deploy = tomllib.loads(srdp_toml.read_text()).get("deploy", {})
    if REGISTRY_KEY not in deploy:
        msg = f"[deploy] {REGISTRY_KEY} is missing in {srdp_toml}"
        raise KeyError(msg)
    return deploy[REGISTRY_KEY]


def build_parser() -> argparse.ArgumentParser:
    """Return the parser of the command line.

    Returns:
        A parser with the subcommand `outputs <tag>`.
    """
    parser = argparse.ArgumentParser(prog="hhs_release")
    commands = parser.add_subparsers(dest="command", required=True)
    outputs_parser = commands.add_parser("outputs", help="write the release outputs for $GITHUB_OUTPUT")
    outputs_parser.add_argument("tag", help="the release tag, such as hhs-v0.1.0")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Write version, stable and registry of a release tag to stdout.

    Args:
        argv: Command line arguments. None means `sys.argv`.

    Returns:
        The exit code. It is 0 on success and 1 for an invalid tag.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    args = build_parser().parse_args(argv)
    try:
        version = release_version(args.tag)
    except ValueError as err:
        logger.error("%s", err)  # noqa: TRY400
        return EXIT_INVALID_TAG
    stable = "true" if is_stable(version) else "false"
    sys.stdout.write(f"version={version}\nstable={stable}\nregistry={hhs_registry(SRDP_TOML)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
