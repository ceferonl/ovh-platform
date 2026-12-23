# SPDX-License-Identifier: MPL-2.0
"""A Dagster sensor that reports the commits of Flink on an external asset."""

import dagster as dg
from lake import S3Settings, connect, snapshots

TABLE = "contract_version"
ASSET_KEY = dg.AssetKey(["hr_flink", TABLE])
contract_version = dg.AssetSpec(ASSET_KEY, kinds={"flink", "iceberg"})


@dg.sensor(name="flink_contract_version", minimum_interval_seconds=30)
def flink_contract_version(context: dg.SensorEvaluationContext) -> dg.SensorResult | dg.SkipReason:
    """Emit one materialization when Flink has committed files since the cursor.

    Flink also commits empty snapshots, so the sensor skips a snapshot without files.
    """
    last_seen = int(context.cursor or 0)
    found = snapshots(TABLE)
    new = [item for item in found if item.sequence_number > last_seen and not item.is_empty]
    cursor = str(max((item.sequence_number for item in found), default=last_seen))
    if not new:
        context.update_cursor(cursor)
        return dg.SkipReason("no snapshot with files")
    rows = connect(S3Settings()).execute("SELECT count(*) FROM lake.hr_flink.contract_version").fetchone()[0]
    metadata = {"snapshot_id": str(new[-1].snapshot_id), "dagster/row_count": rows, "commits": len(new)}
    return dg.SensorResult(asset_events=[dg.AssetMaterialization(ASSET_KEY, metadata=metadata)], cursor=cursor)


defs = dg.Definitions(assets=[contract_version], sensors=[flink_contract_version])
