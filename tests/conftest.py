"""Isolate app startup before test modules import it or read local config."""
import os

import pytest

# Even an unmocked app import must never load real invoices or advance counters.
os.environ['ERECHNUNG_TEST_MODE'] = '1'


def pytest_itemcollected(item):
    # Include browser cases in mixed API/UI modules in the WebKit CI job.
    if "browser" in getattr(item, "fixturenames", ()):
        item.add_marker("browser")


@pytest.fixture(autouse=True)
def allow_fixture_data_directories(monkeypatch):
    import app

    # Route fixtures supply their own tmp_path folders; migration tests must be
    # able to switch between them. The app's initial BASE is already temporary.
    monkeypatch.setattr(app, 'TEST_MODE', False)
    monkeypatch.setattr(app, "_protection", None)
    # The full validation page can query PyPI independently of the editor.
    # Tests that exercise the lookup install their own deterministic response.
    monkeypatch.setattr(app, "_fetch_drafthorse_version", lambda: {})
    monkeypatch.setattr(app, "_deps_cache", None)
