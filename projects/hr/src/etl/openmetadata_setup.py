# SPDX-License-Identifier: MPL-2.0
"""Run ``etl.cli openmetadata-setup`` under the module name that ``srdp.setup.padc_openmetadata`` starts in the pod."""

import logging

from etl.cli import main

# TODO(#356): remove this module when pad C pins a chart whose image has etl.cli.
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main(["openmetadata-setup"])
