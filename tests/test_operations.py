import asyncio
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from test_api_profiles import api_env as api_env  # noqa: PLC0414
from test_api_profiles import seed_change

from riffle import store
from riffle.api import create_app
from riffle.models import ChangeUpdate
from riffle.plugins.rss_atom import RssAtomPlugin
from riffle.refresh import HourlyRefreshLoop


@pytest.fixture
def app(api_env, monkeypatch):
    # macOS limits the whole socket path to 103 bytes.
    with TemporaryDirectory(dir="/tmp") as folder:
        path = Path(folder) / "ops.sock"
        monkeypatch.setenv("RIFFLE_OPS_SOCKET", str(path))
        with TestClient(create_app()) as client:
            assert path.stat().st_mode & 0o777 == 0o600
            yield client.app


def command(*args, exit_code=0):
    result = subprocess.run(
        [sys.executable, "-m", "riffle.operations", *args],
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == exit_code, result
    assert result.stderr == ""
    return json.loads(result.stdout)


def test_export_keeps_all_owners_and_previous_copy_on_failure(
    app, tmp_path, monkeypatch
):
    first = seed_change("github:1")
    second = seed_change("github:2")
    store.update_change(
        first.id, ChangeUpdate(saved=True, note="private"), owner_id="github:1"
    )
    backup = tmp_path / "riffle.backup.duckdb"
    assert command("export") == {"ok": True, "file": str(backup)}
    assert store.get_change(first.id, backup, owner_id="github:1").note == "private"
    assert store.get_change(second.id, backup, owner_id="github:2") == second
    store.delete_source(first.source_id, owner_id="github:1")
    with monkeypatch.context() as patch:
        patch.setattr(store.shutil, "copyfile", Mock(side_effect=OSError("private")))
        assert command("export", exit_code=1) == {
            "ok": False,
            "error": "Operation failed",
        }
    assert store.get_change(first.id, backup, owner_id="github:1").saved
    assert command("export")["ok"]
    assert store.list_changes(db_path=backup, owner_id="github:1") == []


def test_refresh_uses_scheduler_and_reports_only_counts(app, monkeypatch):
    assert command("status") == {
        "ok": True,
        "running": False,
        "last_started_at": None,
        "last_finished_at": None,
        "source_errors": 0,
        "last_failed": False,
    }
    assert not command("refresh", "90d", exit_code=1)["ok"]
    assert command("refresh", "1d") == {"ok": True, "source_errors": 0}
    seed_change("github:1")
    started, finish = Event(), Event()

    def fetch(self, source, window):
        assert window.end - window.start == timedelta(days=7)
        started.set()
        assert finish.wait(10)
        raise ValueError("private feed")

    monkeypatch.setattr(RssAtomPlugin, "fetch", fetch)
    with ThreadPoolExecutor(max_workers=1) as executor:
        refresh = executor.submit(command, "refresh", "7d", exit_code=1)
        try:
            assert started.wait(5)
            assert command("status")["running"]
            assert (
                command("refresh", "30d", exit_code=1)["error"]
                == "Refresh already in progress"
            )
        finally:
            finish.set()
        assert refresh.result() == {"ok": False, "source_errors": 1}
    status = command("status")
    assert status["source_errors"] == 1 and status["last_failed"]
    assert not status["running"] and "private" not in str(status)
    assert app.state.refresh_loop.window == "30d"
    monkeypatch.setattr(
        "riffle.refresh.generate_changes",
        Mock(side_effect=RuntimeError("private error")),
    )
    assert command("refresh", "30d", exit_code=1) == {"ok": False, "source_errors": 0}
    status = command("status")
    assert status["last_failed"] and "private" not in str(status)


def test_hourly_refresh_waits_for_manual_pass_and_keeps_its_window(monkeypatch):
    started, finish = Event(), Event()
    windows = []

    def generate(window, *args, owner_id):
        assert owner_id is None
        windows.append(window.end - window.start)
        started.set()
        assert finish.wait(5)
        return Mock(changes=[], errors=[])

    monkeypatch.setattr("riffle.refresh.generate_changes", generate)

    async def overlap():
        loop = HourlyRefreshLoop(3600, "30d")
        manual = asyncio.create_task(loop.refresh_once("1d"))
        assert await asyncio.to_thread(started.wait, 5)
        scheduled = asyncio.create_task(loop.refresh_once())
        await asyncio.sleep(0)
        finish.set()
        assert await manual and await scheduled

    asyncio.run(overlap())
    assert windows == [timedelta(days=1), timedelta(days=30)]
