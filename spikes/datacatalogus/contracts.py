# SPDX-License-Identifier: MPL-2.0
"""Data contracts of hhs-hr as table and column descriptions on Dagster asset specs."""

from collections.abc import Mapping
from pathlib import Path

import dagster as dg
import yaml
from pydantic import BaseModel, Field

COLUMN_SCHEMA_KEY = "dagster/column_schema"
DEFAULT_COLUMN_TYPE = "string"


class ContractTable(BaseModel):
    """The first table of a data contract."""

    physical_name: str
    business_name: str
    description: str
    columns: dict[str, str]
    column_types: dict[str, str] = Field(default_factory=dict)


def load_contract(path: Path) -> ContractTable:
    """Read the first table of a data contract.

    Args:
        path: The contract YAML file.

    Returns:
        The table with its column descriptions and logical types.
    """
    contract = yaml.safe_load(path.read_text())
    table = contract["schema"][0]
    properties = table.get("properties", [])
    return ContractTable(
        physical_name=table["physicalName"],
        business_name=table["businessName"],
        description=contract["description"]["purpose"],
        columns={prop["name"]: prop.get("description", "") for prop in properties},
        column_types={prop["name"]: prop.get("logicalType", DEFAULT_COLUMN_TYPE) for prop in properties},
    )


def load_contracts(directory: Path) -> dict[str, ContractTable]:
    """Read every contract in a directory.

    Args:
        directory: The folder with the contract YAML files.

    Returns:
        The tables by physical name, such as ``gold.hr_employee``.

    Raises:
        FileNotFoundError: If the directory holds no contract.
    """
    tables = [load_contract(path) for path in sorted(directory.glob("*.yaml"))]
    if not tables:
        message = f"No contract YAML files in {directory}"
        raise FileNotFoundError(message)
    return {table.physical_name: table for table in tables}


def _existing_columns(spec: dg.AssetSpec) -> tuple[dg.TableColumn, ...] | None:
    value = spec.metadata.get(COLUMN_SCHEMA_KEY)
    if isinstance(value, dg.TableSchema):
        return tuple(value.columns)
    if isinstance(value, dg.MetadataValue):
        return tuple(value.value.columns)
    return None


def with_contract(spec: dg.AssetSpec, contracts: Mapping[str, ContractTable]) -> dg.AssetSpec:
    """Add the table and column descriptions of the contract of an asset.

    Args:
        spec: The asset spec. Its key path joined with a dot is the physical name.
        contracts: The contracts by physical name.

    Returns:
        The spec with the contract description and column schema, or the spec unchanged without a contract.
        An existing column that the contract names gets its description. A contract column that the
        spec lacks is dropped. A spec without a column schema gets one column per contract column.
    """
    table = contracts.get(".".join(spec.key.path))
    if table is None:
        return spec
    existing = _existing_columns(spec)
    if existing is None:
        columns = [
            dg.TableColumn(name, table.column_types.get(name, DEFAULT_COLUMN_TYPE), description=description)
            for name, description in table.columns.items()
        ]
    else:
        columns = [
            dg.TableColumn(
                column.name, column.type, description=table.columns.get(column.name, column.description or None)
            )
            for column in existing
        ]
    return spec.replace_attributes(
        description=table.description,
        metadata={**spec.metadata, COLUMN_SCHEMA_KEY: dg.TableSchema(columns=columns)},
    )
