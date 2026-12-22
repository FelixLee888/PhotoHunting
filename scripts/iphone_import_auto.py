#!/usr/bin/env python3
"""Run the iPhone importer when a settled inbox snapshot changes."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.iphone_import import MEDIA_EXTENSIONS


def snapshot(inbox: Path) -> dict[str, list[int]]:
    files = {}
    for path in inbox.rglob("*"):
        if path.is_symlink() or not path.is_file() or path.suffix.lower() not in MEDIA_EXTENSIONS:
            continue
        try:
            stat = path.stat()
        except FileNotFoundError:
            continue
        files[str(path.relative_to(inbox))] = [stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]
    return files


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inbox", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--plan-dir", type=Path, required=True)
    parser.add_argument("--settle-seconds", type=int, default=90)
    args = parser.parse_args()
    inbox = args.inbox.expanduser().resolve()
    plan_dir = args.plan_dir.expanduser().resolve()
    if not inbox.is_dir():
        parser.error(f"Inbox does not exist: {inbox}")
    plan_dir.mkdir(parents=True, exist_ok=True)
    before = snapshot(inbox)
    if not before:
        return 0
    state_path = plan_dir / "auto-state.json"
    try:
        previous = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previous = None
    if previous == before:
        return 0

    repo = Path(__file__).resolve().parents[1]
    plan = plan_dir / f"auto-{datetime.now():%Y%m%d-%H%M%S}-{os.getpid()}.json"
    result = subprocess.run(
        [sys.executable, str(repo / "scripts/iphone_import.py"),
         "--inbox", str(inbox), "--destination", str(args.destination),
         "--plan", str(plan), "--settle-seconds", str(args.settle_seconds), "--apply"],
        cwd=repo, capture_output=True, text=True,
    )
    if result.stdout:
        print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, end="", file=sys.stderr)
    if result.returncode:
        return result.returncode
    try:
        summary = json.loads(result.stdout.splitlines()[0])
    except (IndexError, ValueError):
        return 1
    if summary.get("unsettled"):
        return 0
    after = snapshot(inbox)
    if any(before.get(name) != metadata for name, metadata in after.items()):
        return 0
    temporary = state_path.with_name(f".{state_path.name}.{os.getpid()}.tmp")
    try:
        with temporary.open("x", encoding="utf-8") as handle:
            json.dump(after, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(state_path)
    finally:
        temporary.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
