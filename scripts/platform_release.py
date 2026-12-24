# SPDX-License-Identifier: MPL-2.0
"""Version and registry of a platform release, derived from its git tag.

The platform-release workflow appends the output of `outputs <tag>` to $GITHUB_OUTPUT.
"""

import argparse
import logging
import re
import sys
import tomllib
from pathlib import Path

RELEASE_TAG = re.compile(r"^platform-v([0-9]+)\.([0-9]+)\.([0-9]+)(-rc\.[0-9]+)?$")
TAG_PREFIX = "platform-v"
RC_MARKER = "-rc."
PINNED_TAG = re.compile(r'tag: "[^"]+" # platform-release-tag')
REGISTRY_KEY = "project_registry"
SRDP_TOML = Path(__file__).resolve().parents[1] / "srdp.toml"
EXIT_INVALID_TAG = 1

logger = logging.getLogger(__name__)


def release_version(tag: str) -> str:
    """Return the version of a release tag.

    Args:
        tag: The git tag, such as `platform-v0.1.0` or `platform-v0.1.0-rc.1`.

    Returns:
        The tag without the `platform-v` prefix.

    Raises:
        ValueError: The tag is not `platform-vX.Y.Z` or `platform-vX.Y.Z-rc.N`.
    """
    if not RELEASE_TAG.fullmatch(tag):
        msg = f"release tag {tag!r} is not platform-vX.Y.Z or platform-vX.Y.Z-rc.N"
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


def project_registry(srdp_toml: Path) -> str:
    """Return the registry of the project images and chart.

    Args:
        srdp_toml: Path to srdp.toml.

    Returns:
        The value of `[deploy] project_registry`.

    Raises:
        KeyError: srdp.toml has no `[deploy] project_registry`.
    """
    deploy = tomllib.loads(srdp_toml.read_text()).get("deploy", {})
    if REGISTRY_KEY not in deploy:
        msg = f"[deploy] {REGISTRY_KEY} is missing in {srdp_toml}"
        raise KeyError(msg)
    return deploy[REGISTRY_KEY]


def pin_chart_tags(values_path: Path, version: str) -> int:
    """Set the version on every tag line that carries the `platform-release-tag` marker.

    Args:
        values_path: Path to the values file, such as values-hr.yaml.
        version: The release version to write.

    Returns:
        The number of replaced lines.

    Raises:
        ValueError: The file has no marked tag line.
    """
    text, count = PINNED_TAG.subn(f'tag: "{version}" # platform-release-tag', values_path.read_text())
    if count == 0:
        msg = f"{values_path} has no tag line with the platform-release-tag marker"
        raise ValueError(msg)
    values_path.write_text(text)
    return count


def build_parser() -> argparse.ArgumentParser:
    """Return the parser of the command line.

    Returns:
        A parser with the subcommands `outputs <tag>` and `pin-chart <values-file> <version>`.
    """
    parser = argparse.ArgumentParser(prog="platform_release")
    commands = parser.add_subparsers(dest="command", required=True)
    outputs_parser = commands.add_parser("outputs", help="write the release outputs for $GITHUB_OUTPUT")
    outputs_parser.add_argument("tag", help="the release tag, such as platform-v0.1.0")
    pin_parser = commands.add_parser("pin-chart", help="set the release version on the marked tags of a values file")
    pin_parser.add_argument("values_file", type=Path, help="the values file, such as values-hr.yaml")
    pin_parser.add_argument("version", help="the release version, such as 0.1.0")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Write the release outputs to stdout or pin the tags of a values file.

    Args:
        argv: Command line arguments. None means `sys.argv`.

    Returns:
        The exit code. It is 0 on success and 1 for an invalid tag or an unmarked values file.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    args = build_parser().parse_args(argv)
    if args.command == "pin-chart":
        try:
            pin_chart_tags(args.values_file, args.version)
        except ValueError as err:
            logger.error("%s", err)  # noqa: TRY400
            return EXIT_INVALID_TAG
        return 0
    try:
        version = release_version(args.tag)
    except ValueError as err:
        logger.error("%s", err)  # noqa: TRY400
        return EXIT_INVALID_TAG
    stable = "true" if is_stable(version) else "false"
    sys.stdout.write(f"version={version}\nstable={stable}\nregistry={project_registry(SRDP_TOML)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
