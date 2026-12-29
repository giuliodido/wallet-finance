"""Binds the whole session to a disposable database before the application is imported."""

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

_TEST_DIR = Path(tempfile.mkdtemp(prefix="wallet-pytest-"))
atexit.register(shutil.rmtree, _TEST_DIR, ignore_errors=True)
os.environ["WALLET_DATABASE_URL"] = f"sqlite:///{_TEST_DIR / 'wallet-test.sqlite3'}"
os.environ["WALLET_PYTEST_ACTIVE"] = "1"
os.environ["WALLET_ALLOWED_HOSTS"] = "testserver"
for flag in ("WALLET_COOKIE_SECURE", "WALLET_ENABLE_SECURITY_QUESTIONS", "WALLET_ENABLE_WEB_LOOKUP"):
    os.environ.pop(flag, None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
