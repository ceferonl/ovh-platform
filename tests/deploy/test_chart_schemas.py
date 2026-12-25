"""Check the helpers that render a chart without network."""

import shutil
import subprocess
import traceback
from pathlib import Path

import pytest
from tests.deploy.chart_schemas import helm_template


@pytest.mark.skipif(shutil.which("helm") is None, reason="needs helm")
def test_failed_render_shows_helms_error(tmp_path: Path) -> None:
    """The traceback of a failed render holds Helm's own message, so the log of CI shows the cause."""
    (tmp_path / "templates").mkdir()
    (tmp_path / "Chart.yaml").write_text("{apiVersion: v2, name: broken, version: 0.0.0}")
    (tmp_path / "templates" / "broken.yaml").write_text('{{ fail "the value is wrong" }}')
    with pytest.raises(subprocess.CalledProcessError) as error:
        helm_template(str(tmp_path))
    assert "the value is wrong" in "".join(traceback.format_exception(error.value))
