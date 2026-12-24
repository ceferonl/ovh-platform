# SPDX-License-Identifier: MPL-2.0
"""Runner of the catalog spike: ``zitadel``, ``bootstrap`` and ``run`` for one catalog."""

import argparse
import logging
import os
import sys
import time
from collections.abc import Sequence
from typing import TYPE_CHECKING

from datahub_probe import DataHubProbe
from openmetadata_probe import OpenMetadataProbe
from probe import EXIT_FAILED, CatalogProbe, ChainRun, OidcApp, Step, run_phase
from pydantic import SecretStr
from results import Recorder
from zitadel import LOGIN_CLIENT_PAT, read_credentials, setup_zitadel

if TYPE_CHECKING:
    from probe import Phase

logger = logging.getLogger(__name__)

CATALOGS = ("openmetadata", "datahub")
PHASES = ("chain", "edit", "compare")
DAGSTER_HOST = "dagster"
DAGSTER_PORT = 3000
JOB_NAME = "hhs_hr_chain_job"
CHAIN_TIMEOUT_S = 1800.0
CHAIN_POLL_S = 5.0
BOOTSTRAP_QUESTION = 2


class DagsterChainRunner:
    """Run the chain job through the GraphQL API of Dagster."""

    def run_chain(self) -> ChainRun:
        """Submit the job, wait for a final status and return the run id and the status name.

        Raises:
            TimeoutError: If the run does not finish in ``CHAIN_TIMEOUT_S`` seconds.
        """
        from dagster import DagsterRunStatus  # noqa: PLC0415
        from dagster_graphql import DagsterGraphQLClient  # noqa: PLC0415

        client = DagsterGraphQLClient(DAGSTER_HOST, port_number=DAGSTER_PORT)
        run_id = client.submit_job_execution(JOB_NAME)
        final = {DagsterRunStatus.SUCCESS, DagsterRunStatus.FAILURE, DagsterRunStatus.CANCELED}
        deadline = time.monotonic() + CHAIN_TIMEOUT_S
        while time.monotonic() < deadline:
            status = client.get_run_status(run_id)
            if status in final:
                return ChainRun(run_id=run_id, status=status.value)
            time.sleep(CHAIN_POLL_S)
        msg = f"run {run_id} of {JOB_NAME} not finished after {CHAIN_TIMEOUT_S:.0f} s"
        raise TimeoutError(msg)


def make_probe(catalog: str) -> CatalogProbe:
    """Build the probe of a catalog from the environment of the runner."""
    app = OidcApp(
        client_id=os.environ["CATALOG_SPIKE_OIDC_CLIENT_ID"],
        client_secret=SecretStr(os.environ["CATALOG_SPIKE_OIDC_CLIENT_SECRET"]),
    )
    login_token = SecretStr(LOGIN_CLIENT_PAT.read_text().strip())
    if catalog == "openmetadata":
        return OpenMetadataProbe(app, login_token)
    return DataHubProbe(app, login_token, read_credentials("DATAHUB_ROOT"))


def bootstrap(catalog: str) -> str:
    """Sign in as the bootstrap user and return the ingestion token. Exit 1 if the login fails."""
    record = Recorder(catalog)
    probe = make_probe(catalog)
    with Step(record, BOOTSTRAP_QUESTION, "login bootstrap") as step:
        session = probe.bootstrap_login()
        record(BOOTSTRAP_QUESTION, "login bootstrap", "werkt", "root or admin session ready")
    if step.failed:
        raise SystemExit(EXIT_FAILED)
    return probe.bootstrap(session)


def parse(argv: Sequence[str]) -> argparse.Namespace:
    """Parse the command line."""
    parser = argparse.ArgumentParser(description="Catalog spike runner")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("zitadel", help="set up Zitadel and print '<client_id> <client_secret>'").add_argument(
        "catalog", choices=CATALOGS
    )
    commands.add_parser("bootstrap", help="print the ingestion token").add_argument("catalog", choices=CATALOGS)
    run = commands.add_parser("run", help="run one phase")
    run.add_argument("catalog", choices=CATALOGS)
    run.add_argument("phase", choices=PHASES)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Run a command. Only ``zitadel`` and ``bootstrap`` print a secret, on their last stdout line."""
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(message)s")
    # httpx logs each URL at INFO, and a callback URL holds the authorization code.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    args = parse(sys.argv[1:] if argv is None else argv)
    if args.command == "zitadel":
        client_id, client_secret = setup_zitadel(args.catalog)
        sys.stdout.write(f"{client_id} {client_secret}\n")
    elif args.command == "bootstrap":
        sys.stdout.write(f"{bootstrap(args.catalog)}\n")
    else:
        phase: Phase = args.phase
        run_phase(phase, make_probe(args.catalog), Recorder(args.catalog), DagsterChainRunner())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
