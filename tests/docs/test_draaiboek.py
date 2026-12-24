"""Tests for the demo script (draaiboek) under docs/demo/."""

import importlib
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DRAAIBOEK = REPO_ROOT / "docs" / "demo" / "draaiboek.md"
JUSTFILE = REPO_ROOT / "Justfile"
BASH = shutil.which("bash")

STEP_IDS: tuple[str, ...] = (
    "TL-1",
    "TL-2",
    "DP-1",
    "DP-2",
    "DP-3",
    "DP-4",
    "DP-5",
    "DP-6",
    "DP-7",
    "GW-1",
    "GW-2",
    "GW-3",
    "GW-4",
    "SB-1",
    "SB-2",
    "SB-3",
    "SB-4",
    "ML-1",
    "ML-2",
)
SECTIONS: tuple[str, ...] = (
    "Invulpunten",
    "Indeling",
    "De bronwijziging per stap",
    "Voorbereiding",
    "De stappen",
    "Reset",
    "Bouwblokken per usecase",
    "Formulier voor de uitkomst",
)
BUILDING_BLOCKS: tuple[str, ...] = (
    "Dagster",
    "dlt",
    "DuckDB en DuckLake",
    "Polars",
    "PostgreSQL",
    "Debezium",
    "Apache Kafka",
    "Marquez en OpenLineage",
    "Streamlit (het HR-rapport)",
    "Cube Core",
    "Qlik Cloud Analytics",
    "FastAPI (de OEAPI-router)",
    "Gravitee APIM, Community Edition",
    "Prometheus",
    "Grafana",
    "Apache Camel",
    "Zitadel",
    "Traefik en oauth2-proxy",
    "Microsoft Entra ID",
    "Basisimages van `dhi.io`",
    "OVHcloud",
)
FORM_FIELDS: tuple[str, ...] = (
    "Soort:",
    "Datum en begintijd:",
    "Omgeving:",
    "Commit van de stack:",
    "Duur voorbereiding / duur demo:",
    "Uitkomst:",
    "Niet uitgevoerd (met issue):",
)
FORM_TABLE_HEADER = "| Stap | Gepland | Echt | Gezien | Terugval | Opmerking |"
PLACEHOLDERS: tuple[str, ...] = (
    "<datum>",
    "<domein>",
    "<start>",
    "<run>",
    "<events>",
    "<exclusief>",
    "<toegang>",
    "<qlik>",
)
FIELDS: tuple[str, ...] = (
    "Tijd",
    "Scherm of commando",
    "Wat de kijker ziet",
    "Wat de presentator zegt",
    "Terugval",
)
CLOSED_ISSUES: tuple[str, ...] = ("#98", "#193", "#199", "#203")
DEMO_TOTAL_SECONDS = 30 * 60
SECONDS_PER_MINUTE = 60
QUERIES: tuple[str, ...] = (
    (
        "SELECT contract_id, fte, valid_from, valid_to, is_current "
        "FROM ducklake.gold.hr_contract WHERE contract_id = '100042-1' "
        "AND valid_from >= (SELECT max(to_timestamp(_cdc_ts_ms / 1000)) FROM ducklake.bronze.hr_cdc_contract "
        "WHERE contract_id = '100042-1' AND _cdc_op IN ('c', 'r')) ORDER BY valid_from;"
    ),
    (
        "SELECT _cdc_op, contract_id, fte, mutatiedatum "
        "FROM ducklake.bronze.hr_cdc_contract WHERE contract_id = '100042-1' "
        "AND _kafka_offset >= (SELECT max(_kafka_offset) FROM ducklake.bronze.hr_cdc_contract "
        "WHERE contract_id = '100042-1' AND _cdc_op IN ('c', 'r')) ORDER BY _kafka_offset;"
    ),
    (
        "SELECT employment_id, fte, modified_at "
        "FROM ducklake.silver.hr_employment WHERE employment_id = '100042-1' "
        "AND modified_at >= (SELECT max(to_timestamp(_cdc_ts_ms / 1000)) FROM ducklake.bronze.hr_cdc_contract "
        "WHERE contract_id = '100042-1' AND _cdc_op IN ('c', 'r')) ORDER BY modified_at;"
    ),
    "SELECT contract_id, rejection_rule FROM ducklake.quarantine.hr_employment ORDER BY contract_id;",
    (
        "SELECT org_unit_id, org_unit_name, active_employees, total_fte "
        "FROM ducklake.platinum.fte_per_ou WHERE org_unit_id IN ('DH', 'TEC', 'TEC-ICT') "
        "ORDER BY hierarchy_level;"
    ),
    (
        "SELECT _cdc_op, contract_id, fte, _kafka_offset "
        "FROM ducklake.bronze.hr_cdc_contract WHERE contract_id = '100042-1' "
        "ORDER BY _kafka_offset DESC LIMIT 2;"
    ),
)
TABLE_HEADER_LINES = 2
RUN_RECIPE = re.compile(r"<run> (hhs-[a-z0-9-]+)")
NAME_PATTERN = re.compile(r"\b([a-z0-9_]+_(?:job|schedule))\b")


def _text() -> str:
    """Return the draaiboek as UTF-8 text."""
    return DRAAIBOEK.read_text(encoding="utf-8")


def _section(title: str) -> str:
    """Return the text between `## <title>` and the next H2 heading.

    Raises:
        KeyError: When the heading is missing.
    """
    lines = _text().splitlines()
    heading = f"## {title}"
    if heading not in lines:
        raise KeyError(title)
    body: list[str] = []
    for line in lines[lines.index(heading) + 1 :]:
        if line.startswith("## "):
            break
        body.append(line)
    return "\n".join(body)


def _subsection(section: str, title: str) -> str:
    """Return the text between `### <title>` and the next H3 or H2 heading in a section.

    Raises:
        KeyError: When the heading is missing.
    """
    lines = _section(section).splitlines()
    heading = f"### {title}"
    if heading not in lines:
        raise KeyError(title)
    body: list[str] = []
    for line in lines[lines.index(heading) + 1 :]:
        if line.startswith(("### ", "## ")):
            break
        body.append(line)
    return "\n".join(body)


def _table_blocks(text: str) -> list[list[str]]:
    """Return each table in text as its lines, skipping fenced code blocks."""
    blocks: list[list[str]] = []
    current: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            current = []
        elif not in_fence and line.startswith("|"):
            current.append(line)
            if len(current) == 1:
                blocks.append(current)
        else:
            current = []
    return blocks


def _cells(line: str) -> list[str]:
    """Split a table line on pipes and return the stripped cells."""
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _table_rows(text: str) -> list[list[str]]:
    """Return all table rows in text without header and separator rows.

    Cells are stripped and lose a leading and trailing `*`.
    Lines inside fenced code blocks are skipped.
    """
    return [
        [cell.strip("*").strip() for cell in _cells(line)]
        for block in _table_blocks(text)
        for line in block[TABLE_HEADER_LINES:]
    ]


def _seconds(clock: str) -> int:
    """Convert a clock value such as `12:30` to seconds.

    Raises:
        ValueError: When the value is not `minutes:seconds`.
    """
    minutes, separator, seconds = clock.partition(":")
    if not (separator and minutes.isdigit() and seconds.isdigit()):
        raise ValueError(clock)
    return int(minutes) * SECONDS_PER_MINUTE + int(seconds)


def _bare_ampersands(script: str) -> list[str]:
    """Return the `&` tokens in a script outside quotes and comments.

    A token `&&`, `>&` or `&>` does not count.
    """
    lexer = shlex.shlex(script, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    return [word for word in lexer if word == "&"]


def _bash_blocks() -> list[str]:
    """Return the content of every bash code block in the draaiboek."""
    return re.findall(r"^```bash\n(.*?)^```", _text(), flags=re.DOTALL | re.MULTILINE)


def test_sections_in_order() -> None:
    """The H2 headings of the draaiboek follow spec §10 exactly."""
    headings = [line[3:] for line in _text().splitlines() if line.startswith("## ")]
    assert headings == list(SECTIONS)


def test_placeholders_listed() -> None:
    """The first table lists every placeholder with a Beelink value."""
    rows = _table_rows(_section("Invulpunten"))
    assert [row[0].strip("`") for row in rows] == list(PLACEHOLDERS)
    assert all(row[1] for row in rows)


def test_layout_has_every_step() -> None:
    """The layout table lists all step ids in order."""
    ids = [r[0] for r in _table_rows(_section("Indeling")) if "-" in r[0]]
    assert ids == list(STEP_IDS)


def test_layout_times_chain() -> None:
    """Each step starts where the last ended, from 0:00 to 30:00."""
    rows = _table_rows(_section("Indeling"))
    steps = [r for r in rows if "-" in r[0]]
    clock = 0
    for row in steps:
        assert _seconds(row[1]) == clock, row[0]
        clock += _seconds(row[2])
    assert clock == DEMO_TOTAL_SECONDS
    blocks = [r for r in rows if "-" not in r[0]]
    assert len(blocks) == len({r[0].split("-")[0] for r in steps})
    for block in blocks:
        members = [r for r in steps if r[0].startswith(f"{block[0]}-")]
        assert _seconds(block[1]) == _seconds(members[0][1]), block[0]
        assert _seconds(block[2]) == sum(_seconds(m[2]) for m in members), block[0]


def test_tables_have_even_columns() -> None:
    """Every table row has as many cells as its header row."""
    blocks = _table_blocks(_text())
    assert blocks
    for block in blocks:
        width = len(_cells(block[0]))
        for line in block[1:]:
            assert len(_cells(line)) == width, line


def test_source_change_row_per_step() -> None:
    """The source-change table has one filled row per step id."""
    rows = _table_rows(_section("De bronwijziging per stap"))
    assert [r[0] for r in rows] == list(STEP_IDS)
    assert all(r[1] for r in rows)


def test_prep_and_reset_steps() -> None:
    """Preparation lists VB-1 to VB-9 and reset lists RS-1 to RS-4."""
    prep = [r[0] for r in _table_rows(_section("Voorbereiding"))]
    assert prep[:9] == [f"VB-{n}" for n in range(1, 10)]
    assert [r[0] for r in _table_rows(_section("Reset"))] == ["RS-1", "RS-2", "RS-3", "RS-4"]


def test_no_secrets_or_hosts() -> None:
    """The draaiboek holds no IPv4 address, local host name or secret value."""
    text = _text()
    assert not re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b", text)
    assert "srdp.localhost" not in text
    assert not re.search(r"CLIENT_(ID|SECRET)_\w+=\S", text)
    assert "/token" not in text.replace("/oauth/v2/token", "")


def test_no_line_references() -> None:
    """The draaiboek cites no file:line references (choice P1)."""
    assert not re.search(r"(\.(md|py|ya?ml|json|toml)|Justfile):\d+", _text())


def test_bash_blocks_parse() -> None:
    """Every bash block passes `bash -n` and holds no bare placeholder."""
    if BASH is None:
        pytest.skip("needs bash")
    blocks = _bash_blocks()
    assert blocks
    bare = re.compile(r"(?<![\"'])<(datum|domein|start|run|events|exclusief|toegang|qlik)>")
    for block in blocks:
        subprocess.run([BASH, "-n"], input=block, text=True, check=True)  # noqa: S603
        assert not bare.search(block), block


def test_no_blocking_recipes() -> None:
    """No step runs hhs-events through beelink-run or follows SOAP events."""
    text = _text()
    assert "beelink-run hhs-events" not in text
    assert "<run> hhs-events" not in text
    assert not re.search(r"hhs-soap-events(?! dump)", text.replace("hhs-soap-events` zonder `dump", ""))


def _step(step_id: str) -> dict[str, str]:
    """Return the field table under `#### <step_id> ` as a field-to-content map.

    Raises:
        KeyError: When the heading is missing.
    """
    lines = _section("De stappen").splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith(f"#### {step_id} ")]
    if not starts:
        raise KeyError(step_id)
    body: list[str] = []
    for line in lines[starts[0] + 1 :]:
        if line.startswith("#"):
            break
        body.append(line)
    first_table = "\n".join(_table_blocks("\n".join(body))[0])
    return {row[0]: row[1] for row in _table_rows(first_table)}


def _clock(seconds: int) -> str:
    """Format seconds as `m:ss`."""
    minutes, rest = divmod(seconds, SECONDS_PER_MINUTE)
    return f"{minutes}:{rest:02d}"


@pytest.mark.parametrize("step_id", STEP_IDS)
def test_step_has_all_fields(step_id: str) -> None:
    """Each step has a filled table with the five fields of spec §6."""
    fields = _step(step_id)
    assert all(fields.get(name) for name in FIELDS), step_id


@pytest.mark.parametrize("step_id", STEP_IDS)
def test_step_time_matches_layout(step_id: str) -> None:
    """The Tijd field reads '<begin> tot <end>' from the layout table."""
    row = next(r for r in _table_rows(_section("Indeling")) if r[0] == step_id)
    end = _seconds(row[1]) + _seconds(row[2])
    assert _step(step_id)["Tijd"] == f"{row[1]} tot {_clock(end)}"


def test_no_step_waits_on_issue() -> None:
    """No step and no layout column waits on an issue."""
    assert "Wacht op" not in _section("Indeling")
    assert not [s for s in STEP_IDS if "Wacht op" in _step(s)]


def test_no_substitute_step() -> None:
    """The draaiboek has no step SB-V."""
    assert "SB-V" not in _text()


def test_uc3_recipes_exist() -> None:
    """Every <run> recipe in the draaiboek is a Justfile recipe."""
    recipes = set(re.findall(r"^([a-z0-9-]+)[ :]", JUSTFILE.read_text(encoding="utf-8"), re.MULTILINE))
    named = set(RUN_RECIPE.findall(_text()))
    assert {"hhs-uc3", "hhs-uc3-dlt", "hhs-uc3-replay", "hhs-uc3-files", "hhs-uc3-reset", "hhs-check-uc3"} <= named
    assert named <= recipes, sorted(named - recipes)


def test_smoke_test_count() -> None:
    """VB-3 expects twice 7 passed from hhs-demo."""
    row = next(r for r in _table_rows(_section("Voorbereiding")) if r[0] == "VB-3")
    assert row[3] == "Twee keer `7 passed`"


def test_form_points_to_211() -> None:
    """The outcome form goes as a comment on #211."""
    section = _section("Formulier voor de uitkomst")
    assert "comment op #211" in section
    assert "#148" not in section


def test_monitoring_shows_uc3_panels() -> None:
    """ML-2 shows the UC3 panels of the dashboard."""
    seen = _step("ML-2")["Wat de kijker ziet"]
    assert "`UC3 deliveries`" in seen
    assert "`UC3 dead letters`" in seen


def test_replay_output_in_sb4() -> None:
    """SB-4 names the outcome lines that hhs-uc3-replay prints."""
    seen = _step("SB-4")["Wat de kijker ziet"]
    assert "`INFO uc3-deliver - wrote hhs-hr-medewerkers-<run_id>.csv with <n> rows`" in seen
    assert "`INFO uc3-report - reported hhs-hr-medewerkers-<run_id>.csv" in seen
    assert "exit code 0" in seen


def _agent_lines() -> list[str]:
    """Return the lines of the SB block that state a rule for a run by an agent."""
    section = _subsection("De stappen", "Servicebus (SB)")
    return [line for line in section.splitlines() if line.startswith("Bij een doorloop door een agent")]


def test_agent_waits_for_dead_letter() -> None:
    """An agent starts SB-3 only after the dead letter with the DP-3 run id."""
    assert any(
        "SB-3 pas" in line and "dead-letter-topic" in line and "run-id van DP-3" in line for line in _agent_lines()
    )


def test_agent_waits_between_sb3_and_sb4() -> None:
    """An agent leaves at least two minutes between SB-3 and SB-4."""
    assert any("tussen SB-3 en SB-4 minstens twee minuten" in line for line in _agent_lines())


def test_presentation_is_main_screen() -> None:
    """TL-1 and TL-2 name the presentation as screen and the tables as fallback."""
    for step in ("TL-1", "TL-2"):
        assert "opname.md" in _step(step)["Scherm of commando"]
    assert "Wacht op #144" not in _text()
    assert "Zolang #144 open is" not in _text()


def test_required_spoken_lines() -> None:
    """The spoken text keeps the remarks the steps need."""
    assert "langs deze weg" in _step("ML-1")["Wat de presentator zegt"]
    assert "brons tot goud" in _step("SB-1")["Wat de presentator zegt"]
    assert "zilver" not in _step("SB-1")["Wat de presentator zegt"]
    assert "dead-letter-topic" in _step("SB-3")["Wat de presentator zegt"]
    assert "CSV" in _step("SB-4")["Wat de presentator zegt"]


def test_queries_present() -> None:
    """The query block holds Q1 to Q7 with the exact SQL of spec §6.3."""
    blocks = re.findall(r"^```sql\n(.*?)^```", _section("De stappen"), flags=re.DOTALL | re.MULTILINE)
    assert len(blocks) == 1
    block = " ".join(blocks[0].split())
    for query in QUERIES:
        assert query in block, query
    for number in range(1, 8):
        assert re.search(rf"^-- .*\bQ{number}\b", blocks[0], re.MULTILINE), number


def test_bare_ampersand_found() -> None:
    """The ampersand helper finds a bare & and ignores quoted ones and &&."""
    assert _bare_ampersands('call "a?b&c" & wait') == ["&"]
    assert _bare_ampersands("call 'a&b' && echo '#&' # x & y") == []
    assert _bare_ampersands("cmd >out 2>&1 &> log") == []


def test_urls_with_ampersand_quoted() -> None:
    """No bash block has an & outside quotes."""
    for block in _bash_blocks():
        assert not _bare_ampersands(block), block


def test_one_sentence_per_line() -> None:
    """No prose line outside tables and code holds two sentences."""
    in_fence = False
    for line in _text().splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or line.startswith(("|", "#")):
            continue
        rest = re.sub(r"^(?:- |\d+\. )", "", line)
        assert not re.search(r"[.?!] [A-Z`#]", rest), line


def test_two_moments_cover_all_steps() -> None:
    """Both moments run all steps, on the Beelink."""
    rows = {r[0]: r[1:] for r in _table_rows(_subsection("Formulier voor de uitkomst", "Twee momenten"))}
    assert all(cell.startswith("Alle stappen") for cell in rows["Inhoud"])
    assert rows["Omgeving"] == ["Beelink", "Beelink"]


def test_outcome_rules() -> None:
    """The outcome table has three outcomes with a 32-minute limit."""
    rows = _table_rows(_subsection("Formulier voor de uitkomst", "Uitkomst bepalen"))
    assert [r[0] for r in rows] == ["geslaagd", "geslaagd met terugval", "niet geslaagd"]
    assert all("32 minuten" in r[1] for r in rows)


def test_first_run_checks() -> None:
    """The first-run list checks SB-4 and names no SB-V."""
    section = _subsection("Formulier voor de uitkomst", "Controleer in de eerste doorloop")
    items = [line for line in section.splitlines() if line.startswith("- ")]
    assert items
    assert any("SB-4" in item for item in items)
    assert not [item for item in items if "SB-V" in item]


def test_building_blocks_table() -> None:
    """The building-block table lists every block of spec §9 with usecase and licence."""
    rows = _table_rows(_section("Bouwblokken per usecase"))
    assert [r[0] for r in rows] == list(BUILDING_BLOCKS)
    assert all(r[1] and r[2] for r in rows)


def test_not_covered_per_usecase() -> None:
    """The not-covered list has an item for usecase 1, 2, 3 and all usecases."""
    section = _section("Bouwblokken per usecase")
    for label in ("Usecase 1", "Usecase 2", "Usecase 3", "Alle usecases"):
        assert f"- **{label}:**" in section


def test_outcome_form() -> None:
    """The form block holds the fields and table header of spec §8.4."""
    blocks = re.findall(r"^```text\n(.*?)^```", _section("Formulier voor de uitkomst"), flags=re.DOTALL | re.MULTILINE)
    assert any(all(field in block for field in FORM_FIELDS) and FORM_TABLE_HEADER in block for block in blocks)


@pytest.fixture
def pad_d_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Environment of the pad D overlay, so the code location loads without a database or broker."""
    monkeypatch.setenv("HR_SOURCE_DSN", "postgresql://u:p@127.0.0.1:1/none")
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    monkeypatch.setenv("ODS_PG_USER", "ods_writer")
    monkeypatch.setenv("ODS_PG_PASSWORD", "pw")
    monkeypatch.setenv("HR_CDC_BOOTSTRAP_SERVERS", "127.0.0.1:1")
    monkeypatch.setenv("HR_CDC_USERNAME", "cdc-reader")
    monkeypatch.setenv("HR_CDC_PASSWORD", "synthetic")
    monkeypatch.setenv("MARQUEZ_URL", "http://marquez.invalid:5000")


def test_job_and_schedule_names_exist(pad_d_env: None) -> None:
    """Every job and schedule name in the runbook exists in the hhs-hr definitions."""
    defs = importlib.reload(importlib.import_module("etl.definitions")).defs
    known = {job.name for job in defs.jobs} | {schedule.name for schedule in defs.schedules}
    named = set(NAME_PATTERN.findall(_text()))
    assert {"hhs_hr_chain_job", "hhs_hr_chain_schedule"} <= named
    assert named <= known, sorted(named - known)


def test_qlik_step_expected_figures() -> None:
    """DP-7 compares BEC and tells that Qlik shows the last load."""
    fields = _step("DP-7")
    assert "`cubetest`" in fields["Scherm of commando"]
    assert "36 medewerkers en 30,7 FTE" in fields["Wat de kijker ziet"]
    assert "laatste laadactie" in fields["Wat de presentator zegt"]


def test_qlik_tenant_and_end_date() -> None:
    """The draaiboek names the tenant, its end date and the choice not to load live."""
    section = _subsection("De stappen", "Dataplatform (DP)")
    assert "proeftenant" in section
    assert "2027-01-23" in section
    assert "laadt niet live" in section


def test_qlik_address_stays_outside_repo() -> None:
    """The draaiboek points to the address file and holds no Qlik host name."""
    assert "QLIK_TENANT_URL" in _section("Invulpunten")
    assert not re.search(r"\w+\.\w+\.qlikcloud\.com", _text())


def test_qlik_cleanup_in_reset() -> None:
    """RS-4 removes every part in the Qlik tenant and reports on #414."""
    row = next(r for r in _table_rows(_section("Reset")) if r[0] == "RS-4")
    assert "#414" in row[2]
    for part in ("`cubetest`", "`cubedirect`", "`cube_gateway`", "`beelink`", "`spike317`"):
        assert part in _section("Reset"), part


def test_no_pending_closed_issue() -> None:
    """The draaiboek names #98, #193, #199 and #203 nowhere, and #149 only as torn down."""
    text = _text()
    assert not [i for i in CLOSED_ISSUES if re.search(rf"{i}\b", text)]
    assert all("afgebroken" in line for line in text.splitlines() if re.search(r"#149\b", line))


def test_ovhcloud_column_current() -> None:
    """The OVHcloud column and text wait only on #105, with no running cluster."""
    section = _section("Invulpunten")
    assert "na #149" not in section
    assert "#105" in section
    assert "geen cluster" in section
