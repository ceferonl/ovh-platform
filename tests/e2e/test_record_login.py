"""Offline tests for the browser login in `e2e/record.py`, with a fake page."""

from unittest.mock import MagicMock

import pytest
from pydantic import SecretStr
from record_session import ViewerLogin

pytest.importorskip("playwright", reason="the recording group is not installed")

import record


def test_login_waits_for_the_page() -> None:
    """The name is typed only after the login page has loaded its scripts."""
    page = MagicMock()
    context = MagicMock(**{"new_page.return_value": page})
    viewer = ViewerLogin(login_name="viewer", password=SecretStr("synthetic"))
    record.login(context, viewer, record.Screens("example.test"), "example.test")
    steps = [name for name, _, _ in page.mock_calls if name in {"goto", "wait_for_load_state", "locator().fill"}]
    assert steps == ["goto", "wait_for_load_state", "locator().fill", "locator().fill"]
    assert page.wait_for_load_state.call_args.args == ("networkidle",)
