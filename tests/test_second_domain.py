# SPDX-License-Identifier: MPL-2.0
"""A made-up second domain, built from the platform factories without a project."""

import dagster as dg
import pytest
from tests.delivery.fakes import ROUTE, VALUE, FakeConsumer, delivery

from srdp.cdc import CdcSource, make_cdc_assets
from srdp.delivery.delivery_sensor import DeliveryCursor, make_delivery_sensor
from srdp.delivery.lineage_sensor import make_delivery_lineage_sensor
from srdp.delivery.model import DeliveryLineageSettings, make_delivery_assets
from srdp.events.model import GoldEventSettings
from srdp.events.sensor import make_gold_event_sensor
from srdp.io.dlt_ducklake import BRONZE_IO_MANAGER_KEY, DltBronzeIOManager
from srdp.io.io_manager import lake_io_manager
from srdp.io.lake import LakeSettings, get_lake_catalog
from srdp.lineage.sensor import LineageSettings, make_lineage_sensor
from srdp.openmetadata.client import OpenMetadataSettings
from srdp.openmetadata.sensor import make_openmetadata_sensor
from srdp.orchestration.chain import hr_run_failure_sensor, hr_run_success_sensor
from srdp.orchestration.freshness import make_freshness_checks, make_freshness_sensor
from srdp.quarantine import make_quarantine_asset

NAMESPACE = "edu-lake"
EDU_CDC = CdcSource(
    topic_prefix="edu.public",
    consumer_group="edu-bronze",
    pipeline_name="edu_cdc",
    table_prefix="edu_cdc",
    keys={"course": "course_id"},
)


def _unreachable_consumer() -> FakeConsumer:
    msg = "loading the definitions must not open a consumer"
    raise AssertionError(msg)


def _edu_sensors(freshness_checks: list[dg.AssetChecksDefinition]) -> list[dg.SensorDefinition]:
    """Build every sensor of the platform with the values of the domain edu."""
    gold_events = GoldEventSettings.model_validate(
        {"bootstrap_servers": "127.0.0.1:1", "username": "edu", "password": "synthetic"}
    )
    openmetadata = OpenMetadataSettings.model_validate(
        {"enabled": True, "url": "http://openmetadata.invalid:8585", "admin_password": "synthetic"}
    )
    return [
        hr_run_success_sensor,
        hr_run_failure_sensor,
        make_freshness_sensor(freshness_checks),
        make_lineage_sensor(LineageSettings(url="http://marquez.invalid:5000"), NAMESPACE),
        make_gold_event_sensor(gold_events, "/srdp/edu"),
        make_delivery_sensor(ROUTE, _unreachable_consumer),
        make_delivery_lineage_sensor(ROUTE, lambda _event: None, NAMESPACE),
        make_openmetadata_sensor(openmetadata, NAMESPACE),
    ]


@pytest.fixture
def edu_definitions(monkeypatch) -> dg.Definitions:
    """The definitions of the domain edu; no database or broker is reached."""
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "synthetic")
    route_settings = DeliveryLineageSettings(
        sftp_lineage_namespace="sftp://edu.invalid:22", oeapi_lineage_namespace="https://edu.invalid"
    )
    cdc_assets = make_cdc_assets(EDU_CDC, _unreachable_consumer, get_lake_catalog(LakeSettings()))
    freshness_checks = [*make_freshness_checks([dg.AssetKey(["silver", "edu_cdc_course"])])]
    return dg.Definitions(
        assets=[
            *cdc_assets,
            dg.AssetSpec(["silver", "edu_course_rejected"]),
            make_quarantine_asset("edu_course", ["edu_course_rejected"]),
            *make_delivery_assets(ROUTE, route_settings),
        ],
        asset_checks=freshness_checks,
        sensors=_edu_sensors(freshness_checks),
        resources={"io_manager": lake_io_manager, BRONZE_IO_MANAGER_KEY: DltBronzeIOManager()},
    )


def test_second_domain_has_no_hr_keys(edu_definitions):
    """The factories give the domain edu its own asset and check keys, and all eight sensors load."""
    repository = edu_definitions.get_repository_def()
    graph = repository.asset_graph

    asset_keys = {key.to_user_string() for key in graph.get_all_asset_keys()}
    assert [key for key in asset_keys if "hr_" in key] == []
    assert asset_keys == {
        "bronze/edu_cdc_course",
        "silver/edu_cdc_course",
        "silver/edu_course_rejected",
        "quarantine/edu_course",
        "roster_store",
        "roster_api/students",
        "edu/roster_delivery",
    }
    checked = {(key.asset_key.to_user_string(), key.name) for key in graph.asset_check_keys}
    assert checked == {
        ("silver/edu_cdc_course", "freshness_check"),
        ("quarantine/edu_course", "no_rejected_rows"),
    }
    assert {sensor.name for sensor in repository.sensor_defs} == {
        "edu_delivery_sensor",
        "edu_lineage_sensor",
        "hr_run_success_sensor",
        "hr_run_failure_sensor",
        "hr_freshness_sensor",
        "hr_openlineage_sensor",
        "hr_openmetadata_sensor",
        "hr_gold_event_sensor",
    }


def test_second_domain_reports_delivery(dagster_instance):
    """The sensor reads from the cursor, reports on the key of the route and stores the message offset plus 1."""
    value = VALUE.replace(b'["edu", "roster_delivery"]', b'["edu", "payload_delivery"]')
    consumer = FakeConsumer([delivery(offset=41, value=value)])
    sensor = make_delivery_sensor(ROUTE, lambda: consumer)

    result = sensor(dg.build_sensor_context(cursor="30", instance=dagster_instance))

    assert [(part.topic, part.partition, part.offset) for part in consumer.assigned] == [(ROUTE.topic, 0, 30)]
    assert [event.asset_key for event in result.asset_events] == [dg.AssetKey(["edu", "roster_delivery"])]
    assert DeliveryCursor.model_validate_json(result.cursor).next_offset == 42
