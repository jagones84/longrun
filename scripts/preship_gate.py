#!/usr/bin/env python3
"""preship_gate — run the deterministic pre-ship sequence, write evidence.

The ORCHESTRATOR half of the pre-ship gate (the verdict half is the pure
checker `longrun.harness.checks.preship_gate.evaluate`). It does NOT
re-implement any check: the guardrail step CALLS `scripts/check.sh`, the
health step CALLS the configured health command, targeted tests are the
repo's own test files. This script only sequences them over the DIFF,
collects structured evidence and enforces the verdict's exit code:

  exit 0 = ship allowed · exit 2 = BLOCKED (a required step is red/missing,
  the review is absent/not independent/stale, or the retry cap is spent)

Config (JSON, or YAML when PyYAML is present — see config/preship.yaml):
  base, author, max_attempts, runtime_prefixes[], secret_patterns[],
  secret_allow_paths[], steps.guardrail{command,required},
  steps.targeted_tests{files[],patterns[],required},
  steps.health{command,required_when_runtime}
  Dotted leaves (config audit): base, max_attempts, runtime_prefixes,
  secret_patterns, secret_allow_paths, steps.guardrail.command,
  steps.guardrail.required, steps.targeted_tests.files,
  steps.targeted_tests.required, steps.health.command,
  steps.health.required_when_runtime

Usage:
  python3 scripts/preship_gate.py [--repo .] [--config config/preship.yaml]
      [--base REF] [--review review.json] [--attempt N]
      [--evidence-out PATH] [--author NAME]

Review evidence JSON: {"reviewer": "...", "verdict": "pass", "head": "<sha>"}
— produced by a DIFFERENT session/agent than the author (see the preship
skill). The gate never reviews its own diff.
"""
import argparse
import fnmatch
import glob
import json
import os
import re
import subprocess
import sys
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "src"))


def _run(argv, cwd, timeout=600):
    t0 = time.time()
    try:
        p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True,
                           timeout=timeout)
        return {"command": list(argv), "exit_code": p.returncode,
                "duration_s": round(time.time() - t0, 3),
                "tail": (p.stdout + p.stderr).strip()[-800:]}
    except Exception as e:  # noqa: BLE001 — a step that cannot run is a FAIL
        return {"command": list(argv), "exit_code": 1,
                "duration_s": round(time.time() - t0, 3),
                "tail": "step could not run: %s" % e}


def _git(repo, *argv):
    p = subprocess.run(["git", "-C", repo] + list(argv), capture_output=True,
                       text=True, timeout=60)
    return p.stdout.strip(), p.returncode


def _load_config(path):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if path.endswith(".json"):
        return json.loads(text)
    try:
        import yaml  # longrun already depends on PyYAML for config/*
        return yaml.safe_load(text) or {}
    except ImportError:
        # 2026-12-19 (evolve.review finding, verified): the old fallback fed
        # YAML to json.loads and died with a misleading JSON error. Name the
        # real requirement instead.
        raise SystemExit("preship_gate: PyYAML is required to read the YAML "
                         "config %s — install PyYAML or pass a JSON config"
                         % path)


def _changed_files(repo, base):
    out, rc = _git(repo, "diff", "--name-only", base)
    files = [ln.strip() for ln in out.splitlines() if ln.strip()] if rc == 0 else []
    out, _ = _git(repo, "ls-files", "--others", "--exclude-standard")
    files += [ln.strip() for ln in out.splitlines() if ln.strip()]
    out, _ = _git(repo, "diff", "--name-only", "--cached")
    files += [ln.strip() for ln in out.splitlines() if ln.strip()]
    return sorted(set(files)), rc == 0


def _diff_text(repo, base, files):
    # Pathspec-limited: the allowlist must really exclude a file's content —
    # an unscoped `git diff base` scans allowlisted fixtures too (found live
    # 2026-12-19: the gate blocked its own ship on its allowlisted pin).
    # 2026-12-19 (evolve.review finding, verified): filenames go as LITERAL
    # pathspecs — raw, a committed filename carrying pathspec magic
    # (`:(exclude)victim.py`) made git drop the victim's content from the
    # scanned text entirely.
    lit = [":(literal)" + f for f in files]
    out, _ = _git(repo, "diff", base, "--", *lit) if files else ("", 0)
    chunks = [out]
    tracked = set(_git(repo, "ls-files")[0].splitlines())
    for path in files:
        if path not in tracked:  # untracked: git diff never shows it
            try:
                with open(os.path.join(repo, path), encoding="utf-8",
                          errors="replace") as f:
                    chunks.append(f.read())
            except OSError:
                pass
    return "\n".join(chunks)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=REPO_ROOT)
    ap.add_argument("--config", default=None)
    ap.add_argument("--base", default=None)
    ap.add_argument("--review", default=None)
    ap.add_argument("--attempt", type=int, default=1)
    ap.add_argument("--evidence-out", default=None)
    ap.add_argument("--author", default=None)
    a = ap.parse_args(argv)
    repo = os.path.abspath(a.repo)
    cfg = _load_config(a.config or os.path.join(repo, "config", "preship.yaml"))
    steps_cfg = cfg.get("steps") or {}
    base = a.base or cfg.get("base") or "HEAD"
    head, _ = _git(repo, "rev-parse", "HEAD")
    author = a.author or cfg.get("author") or ""
    if not author:
        author, _ = _git(repo, "log", "-1", "--format=%an", "HEAD")
    files, base_ok = _changed_files(repo, base)
    prefixes = tuple(cfg.get("runtime_prefixes") or [])
    runtime_changed = any(f.startswith(prefixes) for f in files) if prefixes else False
    steps, not_exercised = [], []

    steps.append({"name": "scope", "required": True,
                  "status": "pass" if base_ok else "fail",
                  "base": base, "head": head, "changed_files": files,
                  "runtime_changed": runtime_changed})

    g = steps_cfg.get("guardrail") or {}
    if g.get("command"):
        r = _run(list(g["command"]), repo)
        steps.append({"name": "guardrail", "required": bool(g.get("required", True)),
                      "status": "pass" if r["exit_code"] == 0 else "fail", **r})
    elif g.get("required"):
        steps.append({"name": "guardrail", "required": True, "status": "fail",
                      "tail": "required but no command configured"})

    t = steps_cfg.get("targeted_tests") or {}
    targets = list(t.get("files") or [])
    for pat in t.get("patterns") or []:
        targets += [os.path.relpath(p, repo)
                    for p in glob.glob(os.path.join(repo, pat), recursive=True)]
    targets = sorted(set(targets))
    if targets:
        runs = [_run([sys.executable, os.path.join(repo, x)], repo) for x in targets]
        ok = all(r["exit_code"] == 0 for r in runs)
        steps.append({"name": "targeted_tests",
                      "required": bool(t.get("required", True)),
                      "status": "pass" if ok else "fail",
                      "files": targets, "runs": runs})
    elif t.get("required"):
        steps.append({"name": "targeted_tests", "required": True, "status": "fail",
                      "tail": "required but no test files/patterns configured "
                              "(no oracle is not a pass)"})

    patterns = cfg.get("secret_patterns") or []
    allow = set(cfg.get("secret_allow_paths") or [])
    scan_files = [f for f in files if f not in allow]
    text = _diff_text(repo, base, scan_files) if patterns else ""
    hits = []
    for pat in patterns:
        try:
            if re.search(pat, text):
                hits.append(pat)
        except re.error:
            hits.append("unparsable pattern: %s" % pat)
    steps.append({"name": "secret_scan", "required": True,
                  "status": "fail" if hits else "pass",
                  "matched_patterns": hits, "scanned_files": scan_files,
                  "allowlisted_files": sorted(allow & set(files))})

    h = steps_cfg.get("health") or {}
    if runtime_changed and h.get("command"):
        r = _run(list(h["command"]), repo)
        steps.append({"name": "health",
                      "required": bool(h.get("required_when_runtime", True)),
                      "status": "pass" if r["exit_code"] == 0 else "fail", **r})
    else:
        steps.append({"name": "health", "required": False, "status": "skip",
                      "tail": "not run: " + ("no health command configured"
                       if runtime_changed else "no runtime file changed")})
        not_exercised.append("health")

    review = None
    if a.review:
        try:
            with open(a.review, encoding="utf-8") as f:
                review = json.load(f)
        except (OSError, ValueError) as e:
            review = {"verdict": "fail", "error": "unreadable review: %s" % e}
    else:
        not_exercised.append("independent review")

    from longrun.harness.checks import preship_gate as gate
    record = {"format": gate.FORMAT, "author": author, "attempt": a.attempt,
              "max_attempts": int(cfg.get("max_attempts") or 3),
              "head": head, "base": base, "runtime_changed": runtime_changed,
              "steps": steps, "review": review,
              "required_steps": [s["name"] for s in steps if s["required"]],
              "not_exercised": not_exercised}
    verdict = gate.evaluate(record)
    evidence = dict(record)
    evidence.update(verdict)
    out_path = a.evidence_out or os.path.join(
        repo, ".longrun", "preship-evidence.json")
    # 2026-12-19 (evolve.review finding, verified): a bare `--evidence-out
    # name.json` has dirname "" and makedirs("") crashed AFTER every step ran.
    _out_dir = os.path.dirname(out_path)
    if _out_dir:
        os.makedirs(_out_dir, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(evidence, f, indent=2, ensure_ascii=False)
    print("preship: %s (evidence: %s)" % (verdict["verdict"].upper(), out_path))
    for reason in verdict["reasons"]:
        print("  BLOCK: " + reason)
    if verdict["not_exercised"]:
        print("  not exercised: " + ", ".join(verdict["not_exercised"]))
    return 0 if verdict["verdict"] == "pass" else 2


if __name__ == "__main__":
    sys.exit(main())
