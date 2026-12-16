"""Offline maintenance backup/restore verification. No HTTP endpoint or secrets."""
import argparse
import hashlib
import json
import os
import sqlite3
from pathlib import Path

def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()

def inspect(path):
    # Read-only: do not modify the backed-up file.
    with sqlite3.connect(f"file:{Path(path).resolve()}?mode=ro", uri=True) as c:
        checks = [r[0] for r in c.execute("PRAGMA integrity_check")]
        if checks != ["ok"]:
            raise RuntimeError(f"integrity_check failed: {checks}")
        names = [r[0] for r in c.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        counts = {name: c.execute('SELECT count(*) FROM "' + name.replace('"', '""') + '"').fetchone()[0] for name in names}
    return {"integrity_check": "ok", "row_counts": counts, "sha256": digest(path)}

def backup(src, dst):
    src, dst = Path(src), Path(dst)
    if not src.is_file() or dst.exists():
        raise RuntimeError("Source missing or destination already exists")
    dst.parent.mkdir(parents=True, exist_ok=True)
    # Stop writes externally first; SQLite backup API is snapshot-safe even in WAL mode.
    with sqlite3.connect(f"file:{src.resolve()}?mode=ro", uri=True) as source:
        with sqlite3.connect(str(dst)) as target:
            source.backup(target)
    report = inspect(dst)
    manifest = dst.with_suffix(dst.suffix + ".manifest.json")
    with open(manifest, "x") as f:
        json.dump(report, f, indent=2, sort_keys=True)
    return report

def restore_test(src, target, manifest):
    src, target = Path(src), Path(target)
    if target.exists():
        raise RuntimeError("Throwaway target already exists")
    expected = json.loads(Path(manifest).read_text())
    if inspect(src) != expected:
        raise RuntimeError("Source backup does not match manifest")
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(f"file:{src.resolve()}?mode=ro", uri=True) as source:
        with sqlite3.connect(str(target)) as destination:
            source.backup(destination)
    actual = inspect(target)
    # SQLite backup may produce a byte-different but logically equivalent database;
    # exact checksum matching is required here, so report failure rather than hiding it.
    if actual != expected:
        raise RuntimeError(f"Restore mismatch: {actual} != {expected}")
    return actual

def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="action", required=True)
    b = sub.add_parser("backup")
    b.add_argument("source"); b.add_argument("destination")
    v = sub.add_parser("verify")
    v.add_argument("source"); v.add_argument("manifest")
    r = sub.add_parser("restore-test")
    r.add_argument("source"); r.add_argument("target"); r.add_argument("manifest")
    a = p.parse_args()
    if a.action == "backup": result = backup(a.source, a.destination)
    elif a.action == "verify":
        result = inspect(a.source)
        if result != json.loads(Path(a.manifest).read_text()): raise RuntimeError("Manifest mismatch")
    else: result = restore_test(a.source, a.target, a.manifest)
    print(json.dumps(result, indent=2, sort_keys=True))

if __name__ == "__main__":
    main()
