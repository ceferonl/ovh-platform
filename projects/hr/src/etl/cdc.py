# SPDX-License-Identifier: MPL-2.0
"""CDC values of the HR source: topics, consumer group, tables, key columns and settings."""

import os

from seed.lakehouse import CDC_PIPELINE_NAME
from srdp.cdc import CdcSettings, CdcSource

CDC_KEYS = {"organisation_unit": "org_unit_id", "employee": "employee_id", "contract": "contract_id"}
HR_CDC = CdcSource(
    topic_prefix="hr-cdc.public",
    consumer_group="hr-cdc-bronze",
    pipeline_name=CDC_PIPELINE_NAME,
    table_prefix="hr_cdc",
    keys=CDC_KEYS,
)


def cdc_enabled() -> bool:
    """Return whether bronze comes from the CDC topics, which ``HR_CDC_BOOTSTRAP_SERVERS`` turns on."""
    return bool(os.environ.get("HR_CDC_BOOTSTRAP_SERVERS"))


def cdc_settings() -> CdcSettings:
    """Read the broker and the credentials of the CDC reader from the ``HR_CDC_*`` variables."""
    return CdcSettings(_env_prefix="HR_CDC_")
