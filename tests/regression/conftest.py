"""Functional tests carried over from the original project (synthetic data only)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))


@pytest.fixture(autouse=True)
def optional_features(monkeypatch):
    monkeypatch.setenv("WALLET_ENABLE_SECURITY_QUESTIONS", "1")
    monkeypatch.setenv("WALLET_ENABLE_WEB_LOOKUP", "1")
