"""Off-site backup copy to the owner's private Google Drive, via backup-receiver/Code.gs.

Each file is uploaded, then downloaded back and its SHA-256 compared before it counts as copied.
Off until BACKUP_RECEIVER_URL and BACKUP_SECRET are set. The secret never leaves this process:
requests carry an HMAC signature over action, timestamp, file name and checksum.

Pairing (once, right after deploying the receiver): python -m aas.offsite pair URL SECRET_FILE
  saves the receiver's one-time secret to SECRET_FILE (mode 600) without printing it.

Manual use (any machine with the two variables set):
    python -m aas.offsite push FILE [FILE ...]   upload + download-back check
    python -m aas.offsite list
"""
import base64
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.request

TIMEOUT = 120


def enabled() -> bool:
    return bool(os.environ.get("BACKUP_RECEIVER_URL") and len(os.environ.get("BACKUP_SECRET", "")) >= 32)


def _sign(secret: str, action: str, ts: int, name: str = "", sha256: str = "") -> str:
    msg = "\n".join([action, str(ts), name, sha256]).encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def _http_post(url: str, payload: dict) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:  # Apps Script answers via a redirect
        return json.loads(resp.read().decode())


class Client:
    def __init__(self, url=None, secret=None, post=None):
        self.url = url or os.environ["BACKUP_RECEIVER_URL"]
        self.secret = secret or os.environ["BACKUP_SECRET"]
        self.post = post or _http_post

    def call(self, action, name="", sha256="", **extra):
        ts = int(time.time() * 1000)
        body = {"action": action, "ts": ts, "sig": _sign(self.secret, action, ts, name, sha256), **extra}
        if name:
            body["name"] = name
        if sha256:
            body["sha256"] = sha256
        out = self.post(self.url, body)
        if not out.get("ok"):
            raise RuntimeError(f"receiver {action} {name}: {out.get('error')}")
        return out

    def push(self, path: str, replace: bool = False) -> dict:
        """Upload, download back, compare SHA-256. Returns the verified record.
        replace=True swaps out an older file of the same name (a re-run of the same night)."""
        data = open(path, "rb").read()
        sha = hashlib.sha256(data).hexdigest()
        name = os.path.basename(path)
        payload = base64.b64encode(data).decode()
        try:
            put = self.call("put", name, sha, data=payload)
        except RuntimeError as e:
            if not (replace and "different file" in str(e)):
                raise
            self.delete(name)
            put = self.call("put", name, sha, data=payload)
        if put["sha256"] != sha:
            raise RuntimeError(f"{name}: Drive stored {put['sha256']}, expected {sha}")
        back = self.call("get", name)
        got = hashlib.sha256(base64.b64decode(back["data"])).hexdigest()
        if got != sha or back["sha256"] != sha:
            raise RuntimeError(f"{name}: downloaded copy {got} does not match {sha}")
        return {"name": name, "id": put["id"], "bytes": len(data), "sha256": sha, "verified": True}

    def list(self):
        return self.call("list")["files"]

    def delete(self, name):
        return self.call("delete", name)


def push_backup(folder: str, backup_path: str, client=None) -> list:
    """Copy tonight's backup and its sales CSV, then mirror local retention in Drive."""
    client = client or Client()
    day = os.path.basename(backup_path)[4:14]
    done = [client.push(backup_path, replace=True)]
    remote = {r["name"] for r in client.list()}
    for f in sorted(os.listdir(folder)):
        if f.startswith("sales-") and f.endswith(".csv") and f[6:16] < day and f not in remote:
            done.append(client.push(os.path.join(folder, f)))
    keep = set(os.listdir(folder))
    for remote in client.list():
        n = remote["name"]
        if (n.startswith("aas-") and n.endswith(".sqlite3.gz")) or (n.startswith("sales-") and n.endswith(".csv")):
            if n not in keep:
                client.delete(n)
    return done


def pair(url: str, secret_file: str, post=None) -> None:
    out = (post or _http_post)(url, {"action": "pair"})
    if not out.get("ok") or len(out.get("secret", "")) < 32:
        raise RuntimeError(f"pairing failed: {out.get('error')}")
    fd = os.open(secret_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(out["secret"])


def main(argv):
    if argv[:1] == ["pair"] and len(argv) == 3:
        pair(argv[1], argv[2])
        print(f"paired; secret saved to {argv[2]}")
        return 0
    if not enabled():
        print("Set BACKUP_RECEIVER_URL and BACKUP_SECRET first.", file=sys.stderr)
        return 2
    c = Client()
    if argv[:1] == ["push"] and argv[1:]:
        for p in argv[1:]:
            print(json.dumps(c.push(p)))
        return 0
    if argv[:1] == ["list"]:
        print(json.dumps(c.list(), indent=2))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
