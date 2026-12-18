import os
import tempfile
import time
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="jobhunter-test-"))
os.environ["JOBHUNTER_TESTING"] = "true"
os.environ["JOBHUNTER_DATA_DIR"] = str(_TMP)
os.environ["JOBHUNTER_TASK_POLL_INTERVAL_S"] = "0.05"
os.environ["JOBHUNTER_GRACEFUL_STOP_TIMEOUT_S"] = "3"
# keep tests hermetic: no real model providers
os.environ["JOBHUNTER_MODEL_FALLBACKS"] = "[]"
os.environ["JOBHUNTER_MODEL_EXTRACTION"] = "gemini:none"
# no scheduled network work during tests
os.environ["JOBHUNTER_DISCOVERY_INTERVAL_HOURS"] = "0"
os.environ["JOBHUNTER_FRESHNESS_INTERVAL_HOURS"] = "0"
# browser automation tests run your installed Edge invisibly
os.environ["JOBHUNTER_BROWSER_HEADLESS"] = "true"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(scope="session")
def client():
    from app.main import app

    with TestClient(app, base_url="http://127.0.0.1") as c:
        yield c


@pytest.fixture
def engine_stopped(client):
    """Ensure each test starts with the engine stopped and leaves it stopped."""
    client.post("/api/system/stop", json={"reason": "test"})
    yield
    client.post("/api/system/stop", json={"reason": "test"})


def wait_for(pred, timeout=10.0, interval=0.05):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = pred()
        if v:
            return v
        time.sleep(interval)
    raise AssertionError("condition not met in time")
