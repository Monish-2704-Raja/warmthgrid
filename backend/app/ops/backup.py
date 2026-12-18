"""Back up and restore WarmthGrid data, and prove the restore.

    python -m app.ops.backup backup  --out backups/            # whatever WG_STORAGE points at
    python -m app.ops.backup verify  backups/<id>
    python -m app.ops.backup restore backups/<id> --table warmthgrid-restore   (DynamoDB: into an EMPTY table)
    python -m app.ops.backup restore backups/<id> --state-dir .data-restored    (local JSON files)

A backup is a folder holding the data plus manifest.json (counts and SHA-256 of every file). ``restore`` writes
the data, reads it back and compares it item by item with the backup; it reports failure if anything differs.
It never writes into a non-empty table or over existing files.

Backups contain password hashes, TOTP secrets and session hashes: folders are created 0700 and files 0600.
Keep them out of Git (``backups/`` is ignored) and store them encrypted. In AWS the table also has
point-in-time recovery (template.yaml), which this tool does not replace.

Sign-in rate-limit counters (``RATE#``) are short-lived and are not backed up.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SKIP_PREFIXES = ("RATE#",)
FORMAT = "warmthgrid-backup/1"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _canon(item: dict) -> str:
    return json.dumps(item, sort_keys=True, separators=(",", ":"))


def _digest(items: Iterable[dict]) -> str:
    """Order-independent digest of a set of DynamoDB items."""
    h = hashlib.sha256()
    for line in sorted(_canon(i) for i in items):
        h.update(line.encode())
        h.update(b"\n")
    return h.hexdigest()


def _private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=False, mode=0o700)
    os.chmod(path, 0o700)
    return path


def _private_write(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


# --------------------------------------------------------------------------------------------- DynamoDB
def scan_table(ddb, table: str) -> list[dict]:
    items, kwargs = [], {"TableName": table, "ConsistentRead": True}
    while True:
        page = ddb.scan(**kwargs)
        items += [i for i in page.get("Items", []) if not i["PK"]["S"].startswith(SKIP_PREFIXES)]
        if "LastEvaluatedKey" not in page:
            return items
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def _kind(item: dict) -> str:
    return item["PK"]["S"].split("#", 1)[0]


def backup_dynamodb(ddb, table: str, out: Path) -> dict:
    items = scan_table(ddb, table)
    data = gzip.compress("\n".join(_canon(i) for i in items).encode() + b"\n", mtime=0)
    _private_write(out / "items.jsonl.gz", data)
    counts: dict[str, int] = {}
    for i in items:
        counts[_kind(i)] = counts.get(_kind(i), 0) + 1
    return {"storage": "dynamodb", "table": table, "items": len(items), "counts_by_kind": counts,
            "items_digest": _digest(items), "files": {"items.jsonl.gz": _sha256(out / "items.jsonl.gz")}}


def read_items(folder: Path) -> list[dict]:
    raw = gzip.decompress((folder / "items.jsonl.gz").read_bytes()).decode()
    return [json.loads(line) for line in raw.splitlines() if line]


def restore_dynamodb(ddb, folder: Path, manifest: dict, table: str) -> dict:
    existing = scan_table(ddb, table)
    if existing:
        raise SystemExit(f"refusing to restore: table {table} already holds {len(existing)} items")
    items = read_items(folder)
    for start in range(0, len(items), 25):
        batch = {table: [{"PutRequest": {"Item": i}} for i in items[start:start + 25]]}
        for attempt in range(8):
            unprocessed = ddb.batch_write_item(RequestItems=batch).get("UnprocessedItems") or {}
            if not unprocessed:
                break
            batch = unprocessed
            time.sleep(min(2.0, 0.05 * 2 ** attempt))
        else:
            raise SystemExit("restore failed: DynamoDB kept returning unprocessed items")
    back = scan_table(ddb, table)
    ok = len(back) == manifest["items"] and _digest(back) == manifest["items_digest"]
    return {"restored_items": len(back), "expected_items": manifest["items"], "read_back_matches": ok}


# --------------------------------------------------------------------------------------------- local JSON
def _state_files(s) -> dict[str, str | None]:
    return {"state.json": s.state_file, "auth.json": s.auth_state_file, "messages.json": s.message_state_file}


def backup_files(s, out: Path) -> dict:
    files, missing = {}, []
    for name, src in _state_files(s).items():
        if not src or not Path(src).exists():
            missing.append(name)
            continue
        data = Path(src).read_bytes()
        json.loads(data)  # never back up a file that is not valid JSON
        _private_write(out / name, data)
        files[name] = _sha256(out / name)
    if not files:
        raise SystemExit("nothing to back up: no local state files are configured (WG_STATE_FILE etc.)")
    return {"storage": "memory", "files": files, "missing": missing}


def restore_files(folder: Path, manifest: dict, target: Path) -> dict:
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    clash = [n for n in manifest["files"] if (target / n).exists()]
    if clash:
        raise SystemExit(f"refusing to overwrite existing files in {target}: {', '.join(clash)}")
    for name in manifest["files"]:
        tmp = target / f".{name}.restoring"
        shutil.copyfile(folder / name, tmp)
        os.chmod(tmp, 0o600)
        os.replace(tmp, target / name)
    ok = all(_sha256(target / n) == h for n, h in manifest["files"].items())
    return {"restored_files": sorted(manifest["files"]), "read_back_matches": ok}


# --------------------------------------------------------------------------------------------- common
def verify(folder: Path) -> dict:
    m = json.loads((folder / "manifest.json").read_text())
    if m.get("format") != FORMAT:
        raise SystemExit(f"unknown backup format: {m.get('format')}")
    bad = [n for n, h in m["files"].items() if _sha256(folder / n) != h]
    result: dict[str, Any] = {"id": m["id"], "storage": m["storage"], "files_ok": not bad, "bad_files": bad}
    if m["storage"] == "dynamodb" and not bad:
        items = read_items(folder)
        result["items_ok"] = len(items) == m["items"] and _digest(items) == m["items_digest"]
    return result


def make_backup(s, out_root: Path, ddb=None) -> Path:
    bid = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    out = _private_dir(out_root / f"{s.storage}-{bid}")
    body = backup_dynamodb(ddb, s.table_name, out) if s.storage == "dynamodb" else backup_files(s, out)
    manifest = {"format": FORMAT, "id": out.name, "created_at": datetime.now(timezone.utc).isoformat(), **body}
    _private_write(out / "manifest.json", json.dumps(manifest, indent=2).encode())
    return out


def main(argv: list[str] | None = None) -> int:
    from app.config import Settings
    from app.main import dynamodb_client

    ap = argparse.ArgumentParser(prog="python -m app.ops.backup")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backup")
    b.add_argument("--out", default="backups")
    v = sub.add_parser("verify")
    v.add_argument("folder")
    r = sub.add_parser("restore")
    r.add_argument("folder")
    r.add_argument("--table", help="DynamoDB backup: an EXISTING, EMPTY table to restore into")
    r.add_argument("--state-dir", help="local backup: a folder without state files to restore into")
    a = ap.parse_args(argv)

    s = Settings()
    if a.cmd == "backup":
        out = make_backup(s, Path(a.out), dynamodb_client(s) if s.storage == "dynamodb" else None)
        print(json.dumps({"backup": str(out), **verify(out)}, indent=2))
        return 0
    folder = Path(a.folder)
    check = verify(folder)
    if a.cmd == "verify":
        print(json.dumps(check, indent=2))
        return 0 if check["files_ok"] and check.get("items_ok", True) else 1
    if not check["files_ok"] or not check.get("items_ok", True):
        print(json.dumps(check, indent=2))
        raise SystemExit("backup is damaged; not restoring")
    m = json.loads((folder / "manifest.json").read_text())
    if m["storage"] == "dynamodb":
        if not a.table:
            raise SystemExit("--table is required for a DynamoDB backup")
        result = restore_dynamodb(dynamodb_client(s), folder, m, a.table)
    else:
        if not a.state_dir:
            raise SystemExit("--state-dir is required for a local backup")
        result = restore_files(folder, m, Path(a.state_dir))
    print(json.dumps(result, indent=2))
    return 0 if result["read_back_matches"] else 1


if __name__ == "__main__":
    sys.exit(main())
