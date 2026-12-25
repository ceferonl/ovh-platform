"""Offline tests for the scenes, queries, pages and checks in `e2e/recording_plan.py`."""

import re
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import polars as pl
import pytest
from recording_plan import (
    GATEWAY_COMMAND,
    JQ_FILTER,
    MUTATION_COMMAND,
    QUERIES,
    RECORDING_LIMIT_SECONDS,
    SCENES,
    SEGMENT_TAIL_SECONDS,
    RecordingCheckError,
    RecordingMeta,
    check_gateway,
    check_layers,
    check_quarantine,
    check_seed_output,
    check_start,
    closing_page,
    cut_caption,
    employee_summary,
    format_t0,
    terminal_page,
    title_page,
    total_seconds,
)

from stack import CheckExecution

DRAAIBOEK = Path(__file__).resolve().parents[2] / "docs" / "demo" / "draaiboek.md"
DRAAIBOEK_TEXT = DRAAIBOEK.read_text(encoding="utf-8")


def _draaiboek_sql() -> str:
    steps = DRAAIBOEK_TEXT.split("\n## De stappen\n", 1)[1].split("\n## ", 1)[0]
    blocks = re.findall(r"^```sql\n(.*?)^```", steps, flags=re.DOTALL | re.MULTILINE)
    assert len(blocks) == 1
    return " ".join(blocks[0].split())


def _meta() -> RecordingMeta:
    return RecordingMeta(environment="Compose", commit="abc1234", recorded_on=date(2026, 12, 23))


def _q1() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "contract_id": ["100042-1"],
            "fte": [Decimal("0.6")],
            "valid_from": [datetime(2026, 1, 1, tzinfo=UTC)],
            "valid_to": [None],
            "is_current": [True],
        },
        schema_overrides={"valid_to": pl.Datetime},
    )


def _two_versions() -> pl.DataFrame:
    return pl.DataFrame({"fte": [Decimal("0.6"), Decimal("1.0")]})


def _q2(ops: tuple[str, str] = ("c", "u")) -> pl.DataFrame:
    return _two_versions().with_columns(_cdc_op=pl.Series(ops))


def _q4() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "fte": [Decimal("0.6"), Decimal("1.0")],
            "valid_to": [datetime(2026, 12, 23, tzinfo=UTC), None],
            "is_current": [False, True],
        }
    )


def _q5() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "contract_id": ["200001-1", "200002-1", "200003-1"],
            "rejection_rule": ["fte_missing", "end_before_start", "cost_centre_unknown"],
        }
    )


def _warn() -> CheckExecution:
    return CheckExecution(run_id="r1", success=False, severity="WARN")


def _item(code: str = "100042", fte: float = 1.0) -> dict[str, object]:
    return {"primaryCode": {"code": code}, "displayName": "Synthetisch", "ext": {"x-ceda-hr": {"fte": fte}}}


def test_total_within_limit() -> None:
    """The scenes add up to 165 s, below the 180 s limit."""
    assert total_seconds(SCENES) == 165 <= RECORDING_LIMIT_SECONDS


def test_scene_steps_in_order() -> None:
    """The steps are DP-1..DP-5, ML-1, GW-3, with GW-3 as last step."""
    assert [s.step for s in SCENES] == [None, "DP-1", "DP-2", "DP-3", "DP-4", "DP-5", "ML-1", "GW-3", None]


def test_hold_fits_scene_max() -> None:
    """Each scene holds its screens for less than its maximum."""
    assert all(s.hold_seconds * s.screens < s.max_seconds for s in SCENES)


def test_hold_leaves_room_for_segment_tail() -> None:
    """Each scene stays below its maximum with one tail per screen after its holds."""
    assert all((s.hold_seconds + SEGMENT_TAIL_SECONDS) * s.screens < s.max_seconds for s in SCENES)


def test_queries_match_draaiboek() -> None:
    """Q1 to Q5 and Q7 equal the SQL in the draaiboek, Q4 equals Q1."""
    for key in ("Q1", "Q2", "Q3", "Q5", "Q7"):
        assert " ".join(QUERIES[key].split()) in _draaiboek_sql()
    assert QUERIES["Q4"] == QUERIES["Q1"]


def test_gateway_command_in_draaiboek() -> None:
    """GATEWAY_COMMAND and JQ_FILTER are the GW-3 line and the jq filter of the draaiboek."""
    assert GATEWAY_COMMAND in DRAAIBOEK_TEXT
    assert f"JQ_MEDEWERKER='{JQ_FILTER}'" in DRAAIBOEK_TEXT


def test_gateway_page_shows_placeholder() -> None:
    """The GW-3 terminal page shows $TOKEN literally and no token."""
    page = terminal_page(GATEWAY_COMMAND, '{"medewerker": "100042", "fte": 1.0}')
    assert "$TOKEN" in page
    assert "eyJ" not in page


def test_pages_load_nothing_external() -> None:
    """Title, closing and terminal pages hold no http(s) or // reference."""
    for page in (title_page(_meta()), closing_page(), terminal_page(MUTATION_COMMAND, "ok")):
        assert not re.search(r"https?:|//", page)


def test_title_page_names_meta() -> None:
    """The title page names synthetic data, the date, the environment and the commit."""
    page = title_page(_meta())
    for text in ("Synthetische data", "23 december 2026", "Compose", "abc1234"):
        assert text in page


def test_closing_page_text() -> None:
    """The closing page shows the closing line."""
    assert "Eén bronwijziging, van bron tot API" in closing_page()


def test_terminal_page_escapes_output() -> None:
    """Output with < and & is escaped in the terminal page."""
    page = terminal_page("cmd", "<b>&</b>")
    assert "<b>&</b>" not in page
    assert "&lt;b&gt;&amp;&lt;/b&gt;" in page


def test_t0_has_no_plus() -> None:
    """format_t0 gives %Y-%m-%dT%H:%M:%SZ in UTC."""
    assert format_t0(datetime(2026, 12, 23, 10, 0, 5, tzinfo=UTC)) == "2026-12-23T10:00:05Z"


def test_cut_caption_names_duration() -> None:
    """The caption after the cut names the real run time in whole seconds."""
    assert "41 s" in cut_caption(41.4)


def test_check_start_passes() -> None:
    """Q1 with one current row and fte 0.6 passes."""
    assert "0.6" in check_start(_q1())


def test_check_start_fails_on_fte() -> None:
    """Q1 with fte 1.0 fails."""
    with pytest.raises(RecordingCheckError):
        check_start(_q1().with_columns(fte=pl.lit(Decimal("1.0"))))


def test_check_seed_output_passes() -> None:
    """Output with the confirmation line passes."""
    assert check_seed_output("x\nSet fte 1.0 on contract 100042-1.\n")


def test_check_seed_output_fails() -> None:
    """Output without the confirmation line fails."""
    with pytest.raises(RecordingCheckError):
        check_seed_output("nothing")


def test_check_layers_passes() -> None:
    """Two versions in bronze and silver, closed and current in gold, pass."""
    assert "bronze (c, u)" in check_layers(_q2(), _two_versions(), _q4())


def test_check_layers_passes_after_snapshot() -> None:
    """A snapshot event `r` before the update passes like a create."""
    assert check_layers(_q2(("r", "u")), _two_versions(), _q4())


@pytest.mark.parametrize("ops", [("c", "c"), ("u", "u"), ("c", "d")])
def test_check_layers_fails_on_bronze_ops(ops: tuple[str, str]) -> None:
    """Bronze events other than a create or snapshot and then an update fail."""
    with pytest.raises(RecordingCheckError, match="_cdc_op"):
        check_layers(_q2(ops), _two_versions(), _q4())


def test_check_layers_fails_without_ops() -> None:
    """A bronze frame without `_cdc_op` fails."""
    with pytest.raises(RecordingCheckError, match="_cdc_op"):
        check_layers(_two_versions(), _two_versions(), _q4())


def test_check_layers_fails_on_gold() -> None:
    """A gold frame whose first version is still current fails."""
    with pytest.raises(RecordingCheckError):
        check_layers(_q2(), _two_versions(), _q4().with_columns(is_current=pl.Series([True, True])))


def test_check_quarantine_passes() -> None:
    """Three rules, a warning check and no 100042-1 pass."""
    assert check_quarantine(_q5(), _warn())


def test_check_quarantine_fails_on_mutated_row() -> None:
    """The mutated contract in quarantine fails."""
    q5 = _q5().with_columns(contract_id=pl.Series(["100042-1", "200002-1", "200003-1"]))
    with pytest.raises(RecordingCheckError):
        check_quarantine(q5, _warn())


def test_check_quarantine_fails_on_success() -> None:
    """A check that succeeds fails the recording."""
    with pytest.raises(RecordingCheckError):
        check_quarantine(_q5(), CheckExecution(run_id="r1", success=True, severity="WARN"))


def test_check_gateway_passes() -> None:
    """One item for 100042 with fte 1.0 passes."""
    assert check_gateway([_item()])


def test_check_gateway_fails_on_two_items() -> None:
    """Two items fail."""
    with pytest.raises(RecordingCheckError):
        check_gateway([_item(), _item("100043")])


def test_check_gateway_fails_on_fte() -> None:
    """Fte 0.6 fails."""
    with pytest.raises(RecordingCheckError):
        check_gateway([_item(fte=0.6)])


def test_employee_summary_matches_jq() -> None:
    """The summary holds medewerker, naam and fte of each item."""
    assert employee_summary([_item()]) == [{"medewerker": "100042", "naam": "Synthetisch", "fte": 1.0}]


def test_check_gateway_fails_on_wrong_code() -> None:
    """One item for another employee fails."""
    with pytest.raises(RecordingCheckError):
        check_gateway([_item("100043")])


def test_check_layers_fails_on_bronze() -> None:
    """A bronze frame with one row fails."""
    with pytest.raises(RecordingCheckError):
        check_layers(_q2().head(1), _two_versions(), _q4())


def test_check_layers_fails_on_silver() -> None:
    """A silver frame with the wrong fte fails."""
    silver = pl.DataFrame({"fte": [Decimal("0.6"), Decimal("0.8")]})
    with pytest.raises(RecordingCheckError):
        check_layers(_q2(), silver, _q4())


def test_check_quarantine_fails_on_wrong_rules() -> None:
    """Three rows with a wrong rule fail."""
    q5 = _q5().with_columns(rejection_rule=pl.Series(["fte_missing", "end_before_start", "other"]))
    with pytest.raises(RecordingCheckError):
        check_quarantine(q5, _warn())


def test_check_quarantine_fails_on_row_count() -> None:
    """Two rows fail."""
    with pytest.raises(RecordingCheckError):
        check_quarantine(_q5().head(2), _warn())


def test_check_quarantine_fails_on_severity() -> None:
    """A failing check with severity ERROR fails."""
    with pytest.raises(RecordingCheckError):
        check_quarantine(_q5(), CheckExecution(run_id="r1", success=False, severity="ERROR"))


def test_check_start_fails_on_two_rows() -> None:
    """Q1 with two rows fails."""
    with pytest.raises(RecordingCheckError):
        check_start(pl.concat([_q1(), _q1()]))


def test_check_start_fails_when_not_current() -> None:
    """Q1 with is_current false fails."""
    with pytest.raises(RecordingCheckError):
        check_start(_q1().with_columns(is_current=pl.Series([False])))
