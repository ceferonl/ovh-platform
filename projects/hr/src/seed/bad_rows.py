# SPDX-License-Identifier: MPL-2.0
"""The three invalid contracts that ``inject-bad`` adds and ``fix-bad`` repairs."""

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from seed.generate import cost_centre_of


class ContractRow(BaseModel):
    """One ``contract`` row without ``mutatiedatum``, in the column order of the table."""

    model_config = ConfigDict(frozen=True)

    contract_id: str
    employee_id: str
    org_unit_id: str
    kostenplaats: str
    contracttype: str
    fte: Decimal | None
    startdatum: date
    einddatum: date | None


class BadContract(BaseModel):
    """A contract as ``inject-bad`` writes it and as ``fix-bad`` leaves it."""

    model_config = ConfigDict(frozen=True)

    injected: ContractRow
    fixed: ContractRow


_START = date(2026, 9, 1)
_FIXED_END = date(2027, 8, 31)
_UNKNOWN_COST_CENTRE = "9999"

_MISSING_FTE = ContractRow(
    contract_id="100017-9",
    employee_id="100017",
    org_unit_id="ZOR-VPK",
    kostenplaats=cost_centre_of("ZOR-VPK"),
    contracttype="T",
    fte=None,
    startdatum=_START,
    einddatum=_FIXED_END,
)
_END_BEFORE_START = ContractRow(
    contract_id="100063-9",
    employee_id="100063",
    org_unit_id="BEC-BKO",
    kostenplaats=cost_centre_of("BEC-BKO"),
    contracttype="T",
    fte=Decimal("0.2"),
    startdatum=_START,
    einddatum=date(2026, 3, 1),
)
_WRONG_COST_CENTRE = ContractRow(
    contract_id="100121-9",
    employee_id="100121",
    org_unit_id="ONW-PAB",
    kostenplaats=_UNKNOWN_COST_CENTRE,
    contracttype="V",
    fte=Decimal("0.2"),
    startdatum=_START,
    einddatum=None,
)

BAD_CONTRACTS = (
    BadContract(injected=_MISSING_FTE, fixed=_MISSING_FTE.model_copy(update={"fte": Decimal("0.4")})),
    BadContract(injected=_END_BEFORE_START, fixed=_END_BEFORE_START.model_copy(update={"einddatum": _FIXED_END})),
    BadContract(
        injected=_WRONG_COST_CENTRE,
        fixed=_WRONG_COST_CENTRE.model_copy(update={"kostenplaats": cost_centre_of("ONW-PAB")}),
    ),
)
