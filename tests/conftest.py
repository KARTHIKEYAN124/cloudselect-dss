import pytest

from app import app


@pytest.fixture(autouse=True)
def disable_live_pricing_for_tests(monkeypatch):
    monkeypatch.setitem(app.config, "LIVE_PRICING", False)
