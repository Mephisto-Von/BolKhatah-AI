import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Tests must not start the daily backup loop on the developer's real database.
# The backup functions are tested directly instead.
os.environ.setdefault("BOLKHATA_BACKUP_ENABLED", "0")

import pytest


@pytest.fixture(autouse=True)
def _reset_login_rate_limit():
    """Keep the in-memory login rate limiter from leaking between tests."""
    from app.main import reset_login_rate_limit

    reset_login_rate_limit()
    yield
    reset_login_rate_limit()
