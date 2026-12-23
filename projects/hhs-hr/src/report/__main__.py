# SPDX-License-Identifier: MPL-2.0
"""Write the HR report as CSV to stdout: `python -m report`."""

import sys

from report.data import load_report, to_csv
from srdp.io.ducklake import setup_ducklake


def main() -> None:
    """Write the current report rows as CSV bytes to stdout."""
    sys.stdout.buffer.write(to_csv(load_report(setup_ducklake()).rows))


if __name__ == "__main__":
    main()
