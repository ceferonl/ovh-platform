# SPDX-License-Identifier: MPL-2.0
"""HR report dashboard over `platinum.fte_per_ou`. Colours live in `.streamlit/config.toml`."""

import duckdb
import polars as pl
import streamlit as st

from report.data import CURRENT_SQL, ReportTotals, load_report, to_csv, to_parquet
from report.view import department_chart_rows, fte_delta_label, previous_version_label, table_rows
from srdp.io.lake import LakeCatalog, LakeSettings, get_lake_catalog

st.set_page_config(page_title="HR-rapport", page_icon=":material/groups:", layout="wide")


@st.cache_resource
def get_lake() -> tuple[LakeCatalog, duckdb.DuckDBPyConnection]:
    """Return the cached lake catalog and its connection, shared by all sessions of the process."""
    catalog = get_lake_catalog(LakeSettings())
    return catalog, catalog.connect()


@st.cache_data(ttl="30s")
def load_cached_report() -> tuple[pl.DataFrame, ReportTotals]:
    """Load the report, cached for 30 seconds.

    Returns:
        The report rows and the report totals.
    """
    report = load_report(*get_lake())
    return report.rows, report.totals


def _forwarded_identity() -> str | None:
    """Read the display-hint identity oauth2-proxy forwards via Traefik.

    Per ADR-0002/ADR-0008 these X-Auth-Request-* headers are display hints only,
    not something to authorize against. Fine for "signed in as", not for
    access decisions.
    """
    headers = {k.lower(): v for k, v in st.context.headers.items()}
    return headers.get("x-auth-request-email") or headers.get("x-auth-request-user")


try:
    rows, totals = load_cached_report()
except (duckdb.CatalogException, ValueError):
    st.info("Nog geen platinumstand; wacht op de eerste run van de keten.")
    st.stop()

st.title("HR-rapport")
st.caption(f"Peildatum {totals.reference_date:%d-%m-%Y}")

if identity := _forwarded_identity():
    st.sidebar.caption(f"Ingelogd als {identity}")

col1, col2, col3 = st.columns(3)
col1.metric("Actieve medewerkers", f"{totals.active_employees:,}")
col2.metric("Totaal FTE", f"{totals.total_fte:,.2f}", fte_delta_label(totals))
col3.metric("Vorige stand", previous_version_label(totals))

st.subheader("FTE per afdeling")
st.bar_chart(department_chart_rows(rows), x="org_unit_name", y="total_fte")

st.subheader("Per organisatieonderdeel")
st.dataframe(table_rows(rows), width="stretch", hide_index=True)

csv_col, parquet_col = st.columns(2)
csv_col.download_button("Download CSV", to_csv(rows), file_name="hr-rapport.csv", mime="text/csv")
parquet_col.download_button(
    "Download Parquet", to_parquet(rows), file_name="hr-rapport.parquet", mime="application/vnd.apache.parquet"
)

with st.expander("SQL"):
    st.code(CURRENT_SQL, language="sql")
    st.caption("Dezelfde query werkt in de SQL-console.")
