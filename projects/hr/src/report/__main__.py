# SPDX-License-Identifier: MPL-2.0
"""Write the HR report as CSV to stdout: `python -m report`."""

import sys

from report.data import load_report, to_csv
from srdp.io.lake import LakeSettings, get_lake_catalog


def main() -> None:
    """Write the current report rows as CSV bytes to stdout."""
    catalog = get_lake_catalog(LakeSettings())
    sys.stdout.buffer.write(to_csv(load_report(catalog, catalog.connect()).rows))


if __name__ == "__main__":
    main()
