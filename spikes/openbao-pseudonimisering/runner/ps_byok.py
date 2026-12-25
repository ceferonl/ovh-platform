# SPDX-License-Identifier: MPL-2.0
"""Check what the vault with the HMAC key does when the customer closes or revokes the unseal key."""

import base64
import logging
import time
from collections.abc import Callable, Iterator
from http import HTTPStatus
from typing import Protocol

import httpx
from ps_bao import KEY_NAME, BaoHmac
from ps_ingest import ReadPages, TreatPage, postgres_pages
from ps_load import RunLoader, treatment_of
from ps_results import record
from ps_settings import SpikeSettings
from ps_treatment import ColumnRule, HmacBatch, HmacError, TreatmentError
from ps_vault import SEAL_KEY, Reply, call, vault_client, wait_until_open
from pydantic import BaseModel, ConfigDict

logger = logging.getLogger(__name__)

_PHASE = "byok"
_RUN = "storing"
_KEY_PATH = f"transit/keys/{KEY_NAME}"
_CLOSED_SECONDS = 15
_POLL_SECONDS = 0.5
_UNREACHABLE = "unreachable"
_CLOSED_STATES = {"sealed", _UNREACHABLE}


class Loader(Protocol):
    """Loads a run and lists its bronze tables."""

    def reset_run(self, run: str) -> None:
        """Empty the storage of a run."""

    def load_run(self, run: str, read: ReadPages, treat: TreatPage) -> object:
        """Load a run."""

    def bronze_names(self, run: str) -> list[str]:
        """Return the names of the source tables in bronze."""


class _KeyData(BaseModel):
    exportable: bool


class _KeyReply(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    data: _KeyData


def stopped_by_hmac(error: BaseException | None) -> bool:
    """Return whether ``error`` holds a ``TreatmentError`` with an ``HmacError`` below it."""
    treatments = [found for found in _causes(error) if isinstance(found, TreatmentError)]
    return any(isinstance(cause, HmacError) for found in treatments for cause in _causes(found))


def load_with_closed_vault(loader: Loader, read: ReadPages, treat: TreatPage) -> bool:
    """Load into empty storage while the vault gives no HMAC, and check that no row reaches bronze.

    Args:
        loader: Loads the run.
        read: Yields the pages of rows newer than the cursor.
        treat: Pseudonymises a page with the closed vault.

    Returns:
        False if the load ends in another way than with a failed HMAC, or if bronze has a source table.
    """
    loader.reset_run(_RUN)
    error: Exception | None = None
    try:
        loader.load_run(_RUN, read, treat)
    except Exception as err:
        logger.exception("The load stopped")
        error = err
    tables = loader.bronze_names(_RUN)
    passed = stopped_by_hmac(error) and not tables
    detail = {"error": type(error).__name__, "stopped_by_hmac": stopped_by_hmac(error), "bronze_tables": len(tables)}
    return record(_PHASE, "klant-uit", "ok" if passed else "fails", detail)


def stays_closed(http: httpx.Client, hmac: HmacBatch, customer: httpx.Client, seal_token: str) -> bool:
    """Check that the vault gives no HMAC for ``_CLOSED_SECONDS``, because the customer revoked the token.

    Args:
        http: Client of ``kluis``.
        hmac: Computes HMACs with ``kluis``.
        customer: Client of ``klantkluis``.
        seal_token: The revoked token that unseals ``kluis``.

    Returns:
        False if an HMAC works or ``kluis`` is open. Also False if the revoke is not the cause:
        ``klantkluis`` is not open, or it does not refuse the token.
    """
    states: set[str] = set()
    worked = False
    deadline = time.monotonic() + _CLOSED_SECONDS
    while time.monotonic() < deadline:
        worked |= _hmac_works(hmac)
        states.add(_state(http))
        time.sleep(_POLL_SECONDS)
    health, encrypt = _health(customer), _seal_encrypt(customer, seal_token)
    revoked = (health, encrypt) == (HTTPStatus.OK, HTTPStatus.FORBIDDEN)
    passed = not worked and states <= _CLOSED_STATES and revoked
    detail = {
        "hmac_works": worked,
        "states": sorted(states),
        "seconds": _CLOSED_SECONDS,
        "klantkluis": health,
        "seal_encrypt": encrypt,
    }
    return record(_PHASE, "na-intrekken", "ok" if passed else "fails", detail)


def run_case(settings: SpikeSettings, case: str) -> bool:
    """Run one of ``CASES``.

    Args:
        settings: Settings with all tokens of both vaults.
        case: Name of the case. The recipe brings the vaults into the state that it needs.

    Returns:
        False if a check of the case fails.
    """
    return CASES[case](settings, case)


def _check_opens(settings: SpikeSettings, case: str) -> bool:
    """Check that the vault unseals itself and gives an HMAC."""
    http = vault_client("kluis")
    start = time.monotonic()
    opened = wait_until_open(http)
    seconds = round(time.monotonic() - start, 1)
    works = _hmac_works(_pipeline_hmac(settings, http))
    detail = {"open": opened, "hmac_works": works, "seconds": seconds}
    return record(_PHASE, case, "ok" if opened and works else "fails", detail)


def _check_closed_customer(settings: SpikeSettings, _case: str) -> bool:
    read = postgres_pages(settings.source_dsn())
    return load_with_closed_vault(RunLoader(settings), read, treatment_of(_RUN, settings))


def _measure_export(settings: SpikeSettings, case: str) -> bool:
    """Measure whether the admin can make the key exportable, export it, and undo that."""
    http, token = vault_client("kluis"), settings.required("kluis_token")
    detail: dict[str, object] = {"exportable_before": _exportable(http, token)}
    detail["config"] = call(http, "POST", f"{_KEY_PATH}/config", token, {"exportable": True}).status
    detail["export"] = call(http, "GET", f"transit/export/hmac-key/{KEY_NAME}", token).status
    detail["undo"] = call(http, "POST", f"{_KEY_PATH}/config", token, {"exportable": False}).status
    detail["exportable_after"] = _exportable(http, token)
    return record(_PHASE, case, "measured", detail)


def _check_revoke(settings: SpikeSettings, case: str) -> bool:
    """Revoke the working unseal token of the running vault, and measure whether it still gives an HMAC."""
    customer = vault_client("klantkluis")
    before = _seal_encrypt(customer, settings.required("seal_token"))
    payload = {"accessor": settings.required("seal_accessor")}
    path = "auth/token/revoke-accessor"
    status = call(customer, "POST", path, settings.required("klant_token"), payload).status
    works = _hmac_works(_pipeline_hmac(settings, vault_client("kluis")))
    record(_PHASE, "hmac-na-intrekken", "measured", {"hmac_works": works})
    passed = (before, status) == (HTTPStatus.OK, HTTPStatus.NO_CONTENT)
    return record(_PHASE, case, "ok" if passed else "fails", {"seal_encrypt_before": before, "revoke": status})


def _check_stays_closed(settings: SpikeSettings, _case: str) -> bool:
    http = vault_client("kluis")
    return stays_closed(
        http, _pipeline_hmac(settings, http), vault_client("klantkluis"), settings.required("seal_token")
    )


CASES: dict[str, Callable[[SpikeSettings, str], bool]] = {
    "klant-aan": _check_opens,
    "klant-uit": _check_closed_customer,
    "hersteld": _check_opens,
    "exporteerbaar": _measure_export,
    "ingetrokken": _check_revoke,
    "na-intrekken": _check_stays_closed,
}


def _causes(error: BaseException | None) -> Iterator[BaseException]:
    """Yield ``error`` and every error below it, through ``__cause__`` and ``__context__``."""
    waiting, seen = [error], set()
    while waiting:
        current = waiting.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        waiting += [current.__cause__, current.__context__]


def _pipeline_hmac(settings: SpikeSettings, http: httpx.Client) -> BaoHmac:
    return BaoHmac(http, settings.required("pipeline_token"))


def _hmac_works(hmac: HmacBatch) -> bool:
    try:
        hmac([f"{ColumnRule.PERSNR}:0"])
    except HmacError:
        return False
    return True


def _status(send: Callable[[], Reply]) -> int | str:
    """Return the status of a call, or ``unreachable`` if no reply arrives."""
    try:
        return send().status
    except httpx.TransportError:
        return _UNREACHABLE


def _health(http: httpx.Client) -> int | str:
    return _status(lambda: call(http, "GET", "sys/health", None))


def _seal_encrypt(customer: httpx.Client, seal_token: str) -> int | str:
    """Let the seal token encrypt a test value, as ``kluis`` does when it unseals."""
    payload = {"plaintext": base64.b64encode(b"test").decode()}
    return _status(lambda: call(customer, "POST", f"transit/encrypt/{SEAL_KEY}", seal_token, payload))


def _state(http: httpx.Client) -> str:
    """Return ``open``, ``sealed``, ``unreachable`` or the unexpected status of the vault."""
    status = _health(http)
    names = {HTTPStatus.OK: "open", HTTPStatus.SERVICE_UNAVAILABLE: "sealed", _UNREACHABLE: _UNREACHABLE}
    return names.get(status, f"HTTP {status}")


def _exportable(http: httpx.Client, token: str) -> bool:
    return _KeyReply.model_validate_json(call(http, "GET", _KEY_PATH, token).body).data.exportable
