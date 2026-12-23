# SPDX-License-Identifier: MPL-2.0
"""HR report dashboard over `platinum.fte_per_ou`. Colours live in `.streamlit/config.toml`."""

import duckdb
import polars as pl
import streamlit as st

from report.data import CURRENT_SQL, ReportTotals, load_report, to_csv, to_parquet
from srdp.io.ducklake import setup_ducklake

COLUMN_LABELS = {
    "org_unit_name": "Organisatieonderdeel",
    "active_employees": "Actieve medewerkers",
    "previous_total_fte": "Vorige FTE",
    "total_fte": "FTE",
    "total_fte_change": "Verschil FTE",
}
TABLE_COLUMNS = list(COLUMN_LABELS)

st.set_page_config(page_title="HR-rapport", page_icon=":material/groups:", layout="wide")


@st.cache_resource
def get_connection() -> duckdb.DuckDBPyConnection:
    """Return the cached DuckLake connection, created once per Streamlit session."""
    return setup_ducklake()


@st.cache_data(ttl="30s")
def load_cached_report() -> tuple[pl.DataFrame, ReportTotals]:
    """Load the report for 30 seconds. The rows and totals are cached apart, as the `Report` model is not picklable."""
    report = load_report(get_connection())
    return report.rows, report.totals


def _forwarded_identity() -> str | None:
    """Read the display-hint identity oauth2-proxy forwards via Traefik.

    Per ADR-0002/ADR-0008 these X-Auth-Request-* headers are display hints only,
    not something to authorize against. Fine for "signed in as", not for
    access decisions.
    """
    headers = {k.lower(): v for k, v in st.context.headers.items()}
    return headers.get("x-auth-request-email") or headers.get("x-auth-request-user")


rows, totals = load_cached_report()

st.title("HR-rapport")
st.caption(f"Peildatum {totals.reference_date:%d-%m-%Y}")

if identity := _forwarded_identity():
    st.sidebar.caption(f"Ingelogd als {identity}")

previous = totals.previous_version
fte_delta = None if totals.previous_total_fte is None else f"{totals.total_fte - totals.previous_total_fte:+.2f}"

col1, col2, col3 = st.columns(3)
col1.metric("Actieve medewerkers", f"{totals.active_employees:,}")
col2.metric("Totaal FTE", f"{totals.total_fte:,.2f}", fte_delta)
col3.metric("Vorige stand", "geen" if previous is None else f"{previous.snapshot_time:%d-%m-%Y %H:%M}")

st.subheader("FTE per afdeling")
st.bar_chart(rows, x="org_unit_name", y="total_fte")

st.subheader("Per organisatieonderdeel")
st.dataframe(rows.select(TABLE_COLUMNS).rename(COLUMN_LABELS), width="stretch", hide_index=True)

csv_col, parquet_col = st.columns(2)
csv_col.download_button("Download CSV", to_csv(rows), file_name="hr-rapport.csv", mime="text/csv")
parquet_col.download_button(
    "Download Parquet", to_parquet(rows), file_name="hr-rapport.parquet", mime="application/vnd.apache.parquet"
)

with st.expander("SQL"):
    st.code(CURRENT_SQL, language="sql")
    st.caption("Dezelfde query werkt in de SQL-console.")
