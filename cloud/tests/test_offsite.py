"""Off-site copy: a fake receiver that enforces the same rules as backup-receiver/Code.gs."""
import base64
import hashlib
import hmac
import os
import time

import pytest

from aas import offsite

SECRET = "s" * 48


class FakeDrive:
    def __init__(self, corrupt_on_get=False):
        self.files, self.corrupt_on_get, self.calls = {}, corrupt_on_get, []

    def __call__(self, url, body):
        self.calls.append(body["action"])
        msg = "\n".join([body["action"], str(body["ts"]), body.get("name", ""), body.get("sha256", "")])
        if not hmac.compare_digest(body["sig"], hmac.new(SECRET.encode(), msg.encode(), hashlib.sha256).hexdigest()):
            return {"ok": False, "error": "Not allowed."}
        if abs(time.time() * 1000 - body["ts"]) > 600000:
            return {"ok": False, "error": "Not allowed."}
        a, n = body["action"], body.get("name")
        if a == "put":
            data = base64.b64decode(body["data"])
            sha = hashlib.sha256(data).hexdigest()
            if sha != body["sha256"]:
                return {"ok": False, "error": "Checksum mismatch on arrival."}
            if n in self.files and self.files[n] != data:
                return {"ok": False, "error": "A different file with this name already exists."}
            self.files[n] = data
            return {"ok": True, "id": "id-" + n, "name": n, "size": len(data), "sha256": sha}
        if a == "get":
            data = self.files[n]
            if self.corrupt_on_get:
                data = data[:-1] + bytes([data[-1] ^ 1])
            return {"ok": True, "name": n, "data": base64.b64encode(data).decode(),
                    "sha256": hashlib.sha256(self.files[n]).hexdigest()}
        if a == "list":
            return {"ok": True, "files": [{"name": k} for k in sorted(self.files)]}
        if a == "delete":
            self.files.pop(n, None)
            return {"ok": True}
        return {"ok": False, "error": "Unknown action."}


def client(drive):
    return offsite.Client(url="https://example.invalid/exec", secret=SECRET, post=drive)


def test_push_uploads_and_verifies_by_download(tmp_path):
    f = tmp_path / "aas-2026-12-17.sqlite3.gz"
    f.write_bytes(os.urandom(5000))
    drive = FakeDrive()
    rec = client(drive).push(str(f))
    assert rec["verified"] and rec["sha256"] == hashlib.sha256(f.read_bytes()).hexdigest()
    assert drive.calls == ["put", "get"]


def test_corrupted_download_is_an_error(tmp_path):
    f = tmp_path / "aas-2026-12-17.sqlite3.gz"
    f.write_bytes(b"x" * 100)
    with pytest.raises(RuntimeError, match="does not match"):
        client(FakeDrive(corrupt_on_get=True)).push(str(f))


def test_wrong_secret_is_refused(tmp_path):
    f = tmp_path / "a.gz"
    f.write_bytes(b"x")
    bad = offsite.Client(url="u", secret="t" * 48, post=FakeDrive())
    with pytest.raises(RuntimeError, match="Not allowed"):
        bad.push(str(f))


def test_enabled_needs_long_secret(monkeypatch):
    monkeypatch.setenv("BACKUP_RECEIVER_URL", "https://example.invalid/exec")
    monkeypatch.setenv("BACKUP_SECRET", "short")
    assert not offsite.enabled()
    monkeypatch.setenv("BACKUP_SECRET", SECRET)
    assert offsite.enabled()


def test_nightly_backup_copies_offsite_prunes_and_reports_health(env):
    from aas import backup
    drive = FakeDrive()
    out = backup.run_and_copy(env.dir, today="2026-12-17", client=client(drive))
    names = {d["name"] for d in out["offsite"]}
    assert "aas-2026-12-17.sqlite3.gz" in names and "sales-2026-12-16.csv" in names
    assert all(d["verified"] for d in out["offsite"])

    # Same night again (manual re-run): replaces the file instead of failing.
    out = backup.run_and_copy(env.dir, today="2026-12-17", client=client(drive))
    assert out["offsite"][0]["verified"]

    # Remote retention follows local retention (14 daily + 8 Sunday copies).
    for d in range(1, 31):
        backup.run_and_copy(env.dir, today=f"2026-11-{d:02d}", client=client(drive))
    local = {f for f in os.listdir(os.path.join(env.dir, "backups")) if f.endswith(".gz")}
    remote = {n for n in drive.files if n.endswith(".gz")}
    assert remote == local

    h = env.client.get("/health").json()["backup"]
    assert h["last"] and "verified" in h["lastOffsite"] and not h["offsiteError"]


def test_offsite_failure_is_reported_and_local_backup_kept(env):
    from aas import backup
    with pytest.raises(RuntimeError):
        backup.run_and_copy(env.dir, today="2026-12-18", client=client(FakeDrive(corrupt_on_get=True)))
    assert os.path.exists(os.path.join(env.dir, "backups", "aas-2026-12-18.sqlite3.gz"))
    h = env.client.get("/health").json()["backup"]
    assert "does not match" in h["offsiteError"]


def test_pair_saves_secret_privately_and_never_prints(tmp_path, capsys):
    target = tmp_path / "secret"
    offsite.pair("u", str(target), post=lambda url, body: {"ok": True, "secret": "k" * 96})
    assert target.read_text() == "k" * 96
    assert oct(target.stat().st_mode & 0o777) == "0o600"
    with pytest.raises(FileExistsError):
        offsite.pair("u", str(target), post=lambda url, body: {"ok": True, "secret": "k" * 96})
    with pytest.raises(RuntimeError, match="Pairing closed"):
        offsite.pair("u", str(tmp_path / "s2"), post=lambda url, body: {"ok": False, "error": "Pairing closed."})
    assert "k" * 10 not in capsys.readouterr().out
