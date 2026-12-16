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

def content_digest(path):
    """SHA-256 of schema and rows, independent of the SQLite version that wrote the file."""
    h = hashlib.sha256()
    c = sqlite3.connect(f"file:{Path(path).resolve()}?mode=ro", uri=True)
    try:
        for line in sorted(c.iterdump()):
            h.update(line.encode("utf-8"))
            h.update(b"\n")
    finally:
        c.close()
    return h.hexdigest()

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
    # The restored file's SHA-256 can differ from the backup's only because the header records the
    # SQLite version that wrote it. Require identical integrity, row counts and content instead.
    if actual["integrity_check"] != "ok" or actual["row_counts"] != expected["row_counts"]:
        raise RuntimeError(f"Restore mismatch: {actual} != {expected}")
    source_content, restored_content = content_digest(src), content_digest(target)
    if source_content != restored_content:
        raise RuntimeError(f"Restore content mismatch: {restored_content} != {source_content}")
    actual = {**actual, "backup_sha256": expected["sha256"], "content_sha256": restored_content,
              "content_match": True, "file_sha256_match": actual["sha256"] == expected["sha256"]}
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
