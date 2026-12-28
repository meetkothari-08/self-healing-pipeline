"""Every dashboard page must load, also on a database where nothing has happened yet."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

pytestmark = pytest.mark.integration
DASHBOARD = Path("dashboard").resolve()


@pytest.mark.parametrize("page", ["health", "incidents", "agent_runs", "evaluation"])
def test_page_loads(page, db, monkeypatch):
    monkeypatch.syspath_prepend(str(DASHBOARD))
    app = AppTest.from_file(str(DASHBOARD / "views" / f"{page}.py"), default_timeout=60).run()
    assert not app.exception and not app.error
    assert app.title
