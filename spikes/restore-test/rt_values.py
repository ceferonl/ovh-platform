# SPDX-License-Identifier: MPL-2.0
"""Render the Helm values and the Helm arguments of the recovery test."""

import tomllib
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, JsonValue

Layer = Literal["traefik", "database", "auth", "full"]
LAKE_PREFIX = "restore-test"
OFFSITE_SCHEDULE = "*/15 * * * *"
PLACEHOLDER_DOMAIN = "LOAD_BALANCER_IP.nip.io"
ACME_EMAIL_FLAG = "--certificatesresolvers.le.acme.email"
FULL_VALUES = ("values-platform.yaml", "values-hr.yaml", "values-ovhcloud-hr.yaml")

APPS = ("dagster", "marimo", "quarto", "streamlit", "api", "duckdbUi", "marquez", "offsiteBackup", "lakekeeper")
TRAEFIK_OFF = ("zitadel", "zitadel-db", "oauth2-proxy", "setup", "hub", *APPS)
LAYER_SWITCHES: dict[Layer, dict[str, bool]] = {
    "traefik": dict.fromkeys(TRAEFIK_OFF, False),
    "database": {name: False for name in TRAEFIK_OFF if name != "zitadel-db"},
    "auth": {"zitadel": True, "oauth2-proxy": True} | dict.fromkeys(APPS, False),
    "full": {},
}
# Without Lakekeeper the chart refuses the Iceberg format.
LAKEKEEPER_OFF_ARGS = ("--set", "lake.format=ducklake")


class ValuesParams(BaseModel):
    """Settings of one run that go into the values file."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    domain: str = Field(min_length=1)
    version: str = Field(min_length=1)
    bucket: str = Field(min_length=1)
    s3_host: str = Field(min_length=1)
    s3_region: str = Field(min_length=1)
    backup_bucket: str = Field(min_length=1)
    backup_s3_host: str = Field(min_length=1)
    backup_s3_region: str = Field(min_length=1)


class _Deploy(BaseModel):
    registry: str = Field(min_length=1)
    project_registry: str = Field(min_length=1)


class _Platform(BaseModel):
    deploy: _Deploy


def render_values(example: str, params: ValuesParams) -> str:
    """Return the values file of a run, made from the production example.

    Args:
        example: The content of `values-prod.example.yaml`.
        params: The settings of the run.

    Returns:
        The values as YAML.
    """
    lines = [line for line in example.splitlines() if ACME_EMAIL_FLAG not in line]
    text = "\n".join(lines).replace(PLACEHOLDER_DOMAIN, params.domain)
    s3: dict[str, JsonValue] = {
        "bucket": params.bucket,
        "endpoint": params.s3_host,
        "region": params.s3_region,
        "prefix": LAKE_PREFIX,
    }
    backup_s3: dict[str, JsonValue] = {
        "bucket": params.backup_bucket,
        "endpoint": params.backup_s3_host,
        "region": params.backup_s3_region,
    }
    overlay: dict[str, JsonValue] = {
        "ducklakeStorage": {"s3": s3},
        "offsiteBackup": {"enabled": True, "schedule": OFFSITE_SCHEDULE, "s3": backup_s3},
        "setup": {"image": {"tag": params.version}},
    }
    return yaml.safe_dump(_merge(yaml.safe_load(text), overlay), sort_keys=False)


def _merge(base: dict[str, JsonValue], overlay: dict[str, JsonValue]) -> dict[str, JsonValue]:
    """Return the base with the overlay on top, merged per mapping."""
    result = dict(base)
    for key, value in overlay.items():
        current = result.get(key)
        both = isinstance(current, dict) and isinstance(value, dict)
        result[key] = _merge(current, value) if both else value
    return result


def has_offsite_backup(chart_values: str) -> bool:
    """Tell whether a chart has the settings of the nightly backup.

    Args:
        chart_values: The content of the `values.yaml` of the chart.
    """
    return "offsiteBackup" in yaml.safe_load(chart_values)


def layer_args(layer: Layer, chart_dir: Path) -> list[str]:
    """Return the Helm arguments of a layer, without the values file of the run.

    Args:
        layer: The stage of the rollout.
        chart_dir: The directory of the pulled chart.

    Returns:
        The `-f` arguments of the chart's own values files and the `--set` arguments.
    """
    files = FULL_VALUES if layer == "full" else ()
    args = [arg for name in files for arg in ("-f", str(chart_dir / name))]
    for name, enabled in LAYER_SWITCHES[layer].items():
        args += ["--set", f"{name}.enabled={str(enabled).lower()}"]
    if layer != "full":
        args += LAKEKEEPER_OFF_ARGS
    return args


def chart_ref(srdp_toml: str) -> str:
    """Return the OCI reference of the published chart.

    Args:
        srdp_toml: The content of `srdp.toml`.
    """
    return f"oci://{_Platform.model_validate(tomllib.loads(srdp_toml)).deploy.project_registry}/charts/srdp-chart"


def registry_args(srdp_toml: str) -> list[str]:
    """Return the Helm arguments that set the image registry.

    Args:
        srdp_toml: The content of `srdp.toml`.

    Returns:
        The `--set-string` arguments.
    """
    registry = _Platform.model_validate(tomllib.loads(srdp_toml)).deploy.registry
    return [
        "--set-string",
        f"global.srdpRegistry={registry}",
        "--set-string",
        f"dagster.dagster-user-deployments.deployments[0].image.repository={registry}/cbs-example",
    ]
