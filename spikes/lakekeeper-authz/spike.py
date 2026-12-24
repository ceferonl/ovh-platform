# SPDX-License-Identifier: MPL-2.0
"""Entry point of the Lakekeeper authorization spike (#389), in the runner container.

``python spike.py project`` prints the id of the Zitadel project on stdout. All logging goes to stderr.
"""

import argparse
import logging
import sys

import lk_zitadel


def main(argv: list[str]) -> None:
    """Run one phase of the spike.

    Args:
        argv: The command line arguments, without the program name.
    """
    parser = argparse.ArgumentParser(description="Lakekeeper authorization spike")
    parser.add_argument("phase", choices=["project"])
    parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    sys.stdout.write(f"{lk_zitadel.ensure_project()}\n")


if __name__ == "__main__":
    main(sys.argv[1:])
