import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # no display needed to run the UI smoke test

import pytest

from shop.db.migrate import connect


@pytest.fixture(autouse=True)
def _no_real_website_or_bot(tmp_path_factory, monkeypatch):
    """No test may push the live site or reach the real Worker: a tmp
    config.json (empty bot settings) and a tmp site folder without .git
    (publish() stops before reading any database)."""
    root = tmp_path_factory.mktemp("isolated")
    monkeypatch.setattr("shop.paths.config_path", lambda: root / "config.json")
    monkeypatch.setattr("shop.tools.publish_site.site_repo_dir", lambda: root / "site")


@pytest.fixture
def conn():
    c = connect(":memory:")
    yield c
    c.close()


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app
