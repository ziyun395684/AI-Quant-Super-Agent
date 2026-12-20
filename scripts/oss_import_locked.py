#!/usr/bin/env python3
"""Import selected, pinned OSS blobs without executing them. Default: dry run.

Requires Git; uses standard-library Python 3.11+. No network, installs or
uploads. A human/DS must fetch the pinned source repository separately.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

ALLOWED_REPOS = {
    "agentquant": "https://github.com/OnePunchMonk/AgentQuant.git",
    "factorminer": "https://github.com/minihellboy/factorminer.git",
    "rdagent": "https://github.com/microsoft/RD-Agent.git",
}
NORMAL = {"copy_with_wrapper"}
OPTIONAL = {"optional_copy_with_wrapper", "optional_copy_isolated"}
HEX40 = re.compile(r"^[0-9a-f]{40}$")


def git_bytes(source: Path, *args: str) -> bytes:
    return subprocess.check_output(
        ["git", "-C", str(source), *args], timeout=30,
        stderr=subprocess.PIPE, shell=False,
    )


def safe_relative(path: str) -> PurePosixPath:
    if not isinstance(path, str) or not path or "\\" in path or ":" in path:
        raise ValueError(f"invalid relative path: {path!r}")
    p = PurePosixPath(path)
    if p.is_absolute() or any(x in {".", ".."} for x in path.split("/")):
        raise ValueError(f"invalid relative path: {path!r}")
    return p


def safe_target(root: Path, path: str) -> Path:
    rel = safe_relative(path)
    cur = root
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink() or (hasattr(cur, "is_junction") and cur.is_junction()):
            raise ValueError(f"symlink/junction target rejected: {cur}")
    cur.resolve().relative_to(root)
    return cur


def verify_blob(source: Path, commit: str, item: dict) -> bytes:
    path = str(safe_relative(item["path"]))
    want = item["git_blob_sha"]
    if not HEX40.fullmatch(want):
        raise ValueError(f"invalid Git blob identity: {path}")
    content = git_bytes(source, "show", f"{commit}:{path}")
    actual = hashlib.sha1(b"blob " + str(len(content)).encode("ascii") + b"\0" + content).hexdigest()
    if actual != want:
        raise ValueError(f"UPSTREAM_BLOB_MISMATCH {path}: {actual} != {want}")
    return content


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", type=Path, required=True)
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--repo", required=True, choices=sorted(ALLOWED_REPOS))
    parser.add_argument("--source", type=Path, required=True, help="separately fetched local git repository")
    parser.add_argument("--select", action="append", required=True, help="exact upstream path; repeat for multiple")
    parser.add_argument("--enable-optional", action="store_true")
    parser.add_argument("--apply", action="store_true", help="default dry run; no overwrite")
    args = parser.parse_args()

    root = args.project_root.resolve(strict=True)
    source = args.source.resolve(strict=True)
    if root == source or root in source.parents or source in root.parents:
        raise ValueError("source and project root must be separate")
    if not root.is_dir() or not source.is_dir():
        raise ValueError("project/source must be existing directories")
    lock = json.loads(args.lock.read_text(encoding="utf-8"))
    if lock.get("schema_version") != 1:
        raise ValueError("unrecognized lock schema")
    matches = [r for r in lock["repositories"] if r["key"] == args.repo]
    if len(matches) != 1:
        raise ValueError("not one repository in the lock")
    repo = matches[0]
    commit, url = repo["commit"], repo["git_url"]
    if not HEX40.fullmatch(commit) or url != ALLOWED_REPOS[args.repo] or repo["license"] != "MIT":
        raise ValueError("repository identity, commit or license mismatch")
    observed_url = git_bytes(source, "remote", "get-url", "origin").decode().strip()
    if observed_url.rstrip("/") != url.rstrip("/"):
        raise ValueError(f"origin mismatch: {observed_url!r}")
    if git_bytes(source, "cat-file", "-t", commit).strip() != b"commit":
        raise ValueError("not a commit object")

    files = {}
    for f in repo["files"]:
        path = str(safe_relative(f["path"]))
        if path in files:
            raise ValueError(f"duplicate lock path: {path}")
        files[path] = f
    allowed = NORMAL | (OPTIONAL if args.enable_optional else set())
    selected = []
    for path in dict.fromkeys(args.select):
        f = files.get(path)
        if not f or f["action"] not in allowed or "destination" not in f:
            raise ValueError(f"not permitted by lock/optional flag: {path}")
        selected.append(f)
    licenses = [f for f in files.values() if f["action"] == "license"]
    if len(licenses) != 1 or licenses[0]["path"] != "LICENSE":
        raise ValueError("expected one pinned root LICENSE")
    selected = licenses + selected

    pending = []
    seen = set()
    receipt = safe_target(root, "third_party/OSS_IMPORT_RECEIPTS.jsonl")
    if receipt.exists() and not receipt.is_file():
        raise ValueError("receipt path is not a regular file")
    now = datetime.now(timezone.utc).isoformat()
    for f in selected:
        dest = safe_target(root, f["destination"])
        # Scope gate: do not trust a lock mapping arbitrary locations.
        if f["action"] == "license":
            allowed_prefix = f"third_party/licenses/{args.repo}/"
        elif f["action"] == "optional_copy_isolated":
            allowed_prefix = "third_party/factorminer_worker/upstream/factorminer/"
        else:
            allowed_prefix = f"poc/_vendor/{args.repo}/"
        if not f["destination"].startswith(allowed_prefix):
            raise ValueError(f"destination outside approved prefix: {dest}")
        if dest in seen:
            raise ValueError(f"duplicate target: {dest}")
        seen.add(dest)
        content = verify_blob(source, commit, f)
        if dest.exists():
            if not dest.is_file() or dest.read_bytes() != content:
                raise ValueError(f"existing target differs, will not overwrite: {dest}")
            status = "ALREADY_IDENTICAL"
        else:
            status = "READY_TO_COPY"
        digest = hashlib.sha256(content).hexdigest()
        pending.append((dest, content, {
            "repository": repo["repository"], "commit": commit,
            "source_path": f["path"], "git_blob_sha": f["git_blob_sha"],
            "destination": f["destination"], "original_sha256": digest,
            "target_sha256": digest, "license_path": licenses[0]["destination"],
            "action": f["action"], "time_utc": now, "status": status,
        }))
    # Every requested source, license and target was checked before writing.
    results = []
    if args.apply:
        for dest, content, result in pending:
            dest = safe_target(root, result["destination"])
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.exists():
                with dest.open("xb") as fp:
                    fp.write(content)
                result["status"] = "COPIED"
            elif dest.read_bytes() != content:
                raise ValueError(f"target changed during run: {dest}")
            if hashlib.sha256(dest.read_bytes()).hexdigest() != result["target_sha256"]:
                raise ValueError(f"post-copy SHA256 mismatch: {dest}")
            results.append(result)
        receipt = safe_target(root, "third_party/OSS_IMPORT_RECEIPTS.jsonl")
        receipt.parent.mkdir(parents=True, exist_ok=True)
        with receipt.open("a", encoding="utf-8", newline="\n") as fp:
            for result in results:
                fp.write(json.dumps(result, ensure_ascii=False, sort_keys=True) + "\n")
    else:
        results = [result for _, _, result in pending]
    print(json.dumps({"mode": "APPLY" if args.apply else "DRY_RUN", "results": results},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(f"OSS import rejected: {exc}", file=sys.stderr)
        sys.exit(2)
