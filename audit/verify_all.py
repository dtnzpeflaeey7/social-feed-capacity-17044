#!/usr/bin/env python3
"""Full verification for the social feed capacity environment.

Checks, in disposable copies where a patch is involved:
  * static stack shape (isolated Compose network, pinned images, no host
    ports, no grader files in the image, permissive dependencies only)
  * unpatched baseline (nop) fails the verifier
  * reference.patch and alt_impl.patch each pass 100% with 0 skipped
  * negative controls are all rejected; mutation kill rate >= 90%
  * milestone DAG is acyclic, checkpoints exist and are executable, and
    the trace covers every milestone
  * audit/SHA256SUMS matches the tree

Writes nothing into the repository; prints a JSON summary.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import shutil
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from harness import ROOT, apply_patch, fresh_copy, run_tests  # noqa: E402


def check_static() -> dict:
    compose = (ROOT / "docker-compose.yml").read_text()
    dockerfile = (ROOT / "Dockerfile").read_text()
    requirements = (ROOT / "requirements.txt").read_text()
    checks = {
        "compose_internal_network": "internal: true" in compose,
        "postgres_pinned": "postgres:16.4-alpine" in compose,
        "redis_pinned": "redis:7.2-alpine" in compose,
        "api_expose_only": "expose:" in compose and "\n    ports:" not in compose,
        "health_gated_depends": "service_healthy" in compose,
        "python_pinned": "python:3.12.7-slim-bookworm" in dockerfile,
        "no_grader_leakage": all(
            name not in dockerfile
            for name in ("tests/", "solution/", "checkpoints/",
                         "milestones/", "audit/")),
        "pg8000_pinned": "pg8000==1.31.2" in requirements,
        "redis_pinned_dep": "redis==5.2.1" in requirements,
        "no_banned_deps": all(
            name not in requirements
            for name in ("psycopg2", "certifi", "requests", "httpx",
                         "chardet")),
        "license_present": (ROOT / "LICENSE").is_file(),
        "provenance_present": (ROOT / "PROVENANCE.md").is_file(),
        "reference_patch_present":
            (ROOT / "solution/reference.patch").stat().st_size > 0,
        "alt_patch_present":
            (ROOT / "solution/alt_impl.patch").stat().st_size > 0,
    }
    return {"ok": all(checks.values()), "checks": checks}


def check_milestones() -> dict:
    dag = json.loads((ROOT / "milestones/DAG.json").read_text())
    milestones = dag["milestones"]
    ids = [m["id"] for m in milestones]
    known = set(ids)
    deps_ok = all(set(m.get("depends_on", [])) <= known for m in milestones)
    # Kahn topological check
    remaining = {m["id"]: set(m.get("depends_on", [])) for m in milestones}
    progressed = True
    while remaining and progressed:
        ready = [mid for mid, deps in remaining.items() if not deps]
        progressed = bool(ready)
        for mid in ready:
            del remaining[mid]
        for deps in remaining.values():
            deps.difference_update(ready)
    acyclic = not remaining
    checkpoints_ok = True
    for milestone in milestones:
        script = ROOT / milestone["checkpoint_dir"] / "verify.sh"
        if not script.is_file() or not (script.stat().st_mode & 0o111):
            checkpoints_ok = False
    traced = set()
    trace_path = ROOT / "milestones/trace.jsonl"
    if trace_path.is_file():
        for line in trace_path.read_text().splitlines():
            if line.strip():
                traced.add(json.loads(line)["milestone_id"])
    checks = {"ids": ids, "deps_known": deps_ok, "acyclic": acyclic,
              "checkpoints_executable": checkpoints_ok,
              "all_traced": known <= traced}
    return {"ok": deps_ok and acyclic and checkpoints_ok
            and known <= traced, "checks": checks}


def check_sha256sums() -> dict:
    manifest = ROOT / "audit/SHA256SUMS"
    if not manifest.is_file():
        return {"ok": False, "error": "audit/SHA256SUMS missing"}
    bad = []
    checked = 0
    for line in manifest.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        expected, rel = parts[0], parts[1].lstrip("*").strip()
        path = ROOT / rel
        if not path.is_file():
            bad.append(rel)
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        checked += 1
        if digest != expected:
            bad.append(rel)
    return {"ok": not bad and checked > 0, "checked": checked, "bad": bad[:10]}


def run_copy(patch_name: str | None) -> dict:
    repo = fresh_copy()
    try:
        if patch_name:
            apply_patch(repo, patch_name)
        return run_tests(repo)
    finally:
        shutil.rmtree(repo.parent, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true",
                        help="skip mutation/negative-control reruns")
    args = parser.parse_args()
    summary: dict = {}
    summary["static"] = check_static()
    summary["milestones"] = check_milestones()
    summary["sha256sums"] = check_sha256sums()
    nop = run_copy(None)
    summary["nop_baseline"] = {"fails_as_expected": not nop["passed"],
                               "tail": nop["tail"]}
    reference = run_copy("reference.patch")
    summary["reference"] = {"passed": reference["passed"],
                            "tail": reference["tail"]}
    alt = run_copy("alt_impl.patch")
    summary["alt_impl"] = {"passed": alt["passed"], "tail": alt["tail"]}
    stored_mutations = json.loads(
        (ROOT / "audit/mutation_report.json").read_text())
    stored_controls = json.loads(
        (ROOT / "audit/negative_controls.json").read_text())
    summary["stored_mutation_kill_rate"] = stored_mutations["kill_rate"]
    summary["stored_negative_controls_rejected"] = (
        stored_controls["rejected"], stored_controls["total"])
    if not args.quick:
        import run_mutations
        import run_negative_controls
        mutations = run_mutations.run_all()
        controls = run_negative_controls.run_all()
        summary["mutation_kill_rate"] = mutations["kill_rate"]
        summary["negative_controls_rejected"] = (
            controls["rejected"], controls["total"])
    ok = (summary["static"]["ok"] and summary["milestones"]["ok"]
          and summary["sha256sums"]["ok"]
          and summary["nop_baseline"]["fails_as_expected"]
          and summary["reference"]["passed"] and summary["alt_impl"]["passed"]
          and stored_mutations["kill_rate"] >= 0.90
          and stored_controls["rejected"] == stored_controls["total"])
    if not args.quick:
        ok = ok and summary["mutation_kill_rate"] >= 0.90 \
            and summary["negative_controls_rejected"][0] == \
            summary["negative_controls_rejected"][1]
    summary["ok"] = bool(ok)
    print(json.dumps(summary, indent=2, default=str))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
