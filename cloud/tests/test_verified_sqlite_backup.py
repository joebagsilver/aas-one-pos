"""Independent checks of scripts/verified_sqlite_backup.py against the real schema in WAL mode."""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from aas import db

CLOUD = Path(__file__).resolve().parents[1]
SCRIPT = CLOUD / "scripts" / "verified_sqlite_backup.py"


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True)


@pytest.fixture
def live(tmp_path):
    path = tmp_path / "live" / "aas.sqlite3"
    c = db.connect(str(path))
    db.init(c)
    with db.write(c):
        for i in range(300):
            db.set_setting(c, f"seed{i}", "v" * 40)
    c.close()
    return path


def test_backup_is_consistent_under_concurrent_writes(live, tmp_path):
    stop, n = threading.Event(), [0]

    def writer():
        w = db.connect(str(live))
        while not stop.is_set():
            with db.write(w):
                db.set_setting(w, f"live{n[0]}", "x" * 200)
            n[0] += 1
        w.close()

    t = threading.Thread(target=writer)
    t.start()
    time.sleep(0.3)
    dst = tmp_path / "bk" / "aas.sqlite3"
    r = run("backup", live, dst)
    stop.set()
    t.join()
    assert r.returncode == 0, r.stderr
    assert n[0] > 0
    report = json.loads(r.stdout)
    assert report["integrity_check"] == "ok"
    assert set(report["row_counts"]) >= {"events", "settings", "audit_log", "voids"}
    # Snapshot holds the seed rows plus some, never more than were written.
    assert 300 <= report["row_counts"]["settings"] <= 300 + n[0]
    manifest = Path(str(dst) + ".manifest.json")
    assert json.loads(manifest.read_text()) == report

    # Off-host copy: only the .sqlite3 file travels, it must still verify.
    dl = tmp_path / "download" / "aas.sqlite3"
    dl.parent.mkdir()
    dl.write_bytes(dst.read_bytes())
    assert run("verify", dl, manifest).returncode == 0

    restored = tmp_path / "restore" / "aas.sqlite3"
    r = run("restore-test", dl, restored, manifest)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == report


def test_tampered_backup_fails_verify(live, tmp_path):
    dst = tmp_path / "bk" / "aas.sqlite3"
    assert run("backup", live, dst).returncode == 0
    data = bytearray(dst.read_bytes())
    data[len(data) // 2] ^= 0xFF
    bad = tmp_path / "bad.sqlite3"
    bad.write_bytes(bytes(data))
    r = run("verify", bad, str(dst) + ".manifest.json")
    assert r.returncode != 0


def test_refuses_to_overwrite(live, tmp_path):
    dst = tmp_path / "bk" / "aas.sqlite3"
    assert run("backup", live, dst).returncode == 0
    assert run("backup", live, dst).returncode != 0
    target = tmp_path / "r.sqlite3"
    target.write_bytes(b"")
    assert run("restore-test", dst, target, str(dst) + ".manifest.json").returncode != 0
