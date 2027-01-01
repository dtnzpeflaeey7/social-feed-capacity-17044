"""Shared harness for mutation testing, negative controls and verify_all.

Each experiment runs in a disposable copy of the repository: apply the
reference patch, apply one mutation/cheat, then run targeted verifier
tests.  A mutation is killed (a cheat rejected) when the targeted tests
fail.  Nothing here writes into the real repository tree.
"""
from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
IGNORE = shutil.ignore_patterns(".git", "__pycache__", "*.pyc",
                                ".pytest_cache")


def fresh_copy() -> pathlib.Path:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="feed-audit-"))
    dst = tmp / "repo"
    shutil.copytree(ROOT, dst, ignore=IGNORE)
    return dst


def apply_patch(repo: pathlib.Path, patch_name: str) -> None:
    patch = repo / "solution" / patch_name
    proc = subprocess.run(["git", "-C", str(repo), "apply", str(patch)],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"apply {patch_name} failed: {proc.stderr}")


def apply_edits(repo: pathlib.Path, edits: list[dict]) -> None:
    for edit in edits:
        path = repo / edit["file"]
        if "content" in edit:
            path.write_text(edit["content"])
            continue
        text = path.read_text()
        old, new = edit["old"], edit["new"]
        if old not in text:
            raise RuntimeError(f"edit target not found in {edit['file']}: "
                               f"{old[:80]!r}")
        if edit.get("all"):
            text = text.replace(old, new)
        else:
            text = text.replace(old, new, 1)
        path.write_text(text)


def run_tests(repo: pathlib.Path, selectors: list[str] | None = None,
              timeout: int = 180) -> dict:
    if selectors:
        cmd = [sys.executable, "-m", "unittest"] + selectors
    else:
        cmd = [sys.executable, "-m", "unittest", "discover", "-s", "tests"]
    proc = subprocess.run(cmd, cwd=repo, capture_output=True, text=True,
                          timeout=timeout)
    output = (proc.stdout or "") + (proc.stderr or "")
    return {"returncode": proc.returncode,
            "passed": proc.returncode == 0,
            "tail": output.strip().splitlines()[-6:] if output.strip() else []}


def experiment(edits: list[dict], selectors: list[str],
               patch_name: str = "reference.patch") -> dict:
    repo = fresh_copy()
    try:
        if patch_name:
            apply_patch(repo, patch_name)
        apply_edits(repo, edits)
        return run_tests(repo, selectors)
    finally:
        shutil.rmtree(repo.parent, ignore_errors=True)
