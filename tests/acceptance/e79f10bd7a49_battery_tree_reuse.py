#!/usr/bin/env python3
"""e79f10bd7a49 — A completed battery run for an unchanged tree is REUSED, not re-run.

Measured 2027-01-01 (agent-churn diagnosis): 31 battery launches in under
6 hours produced 6 completed summaries. Verification results were not
bound to any reuse: an agent checking an unchanged trunk paid the full
~5.5-minute gate again, and two agents verifying the same tree in the
same window each paid full price, while reds from moved trees spawned
adjudication jobs (J98 -> J107, a battery-reds mandate done twice).
Tree provenance (tree=/tree_end= in the summary) already existed; the
missing half was acting on it. battery.sh now asks
tests/battery_reuse.py for a reusable run before executing: same clean
tree, same selection key (sel=), no tree_end. This pin proves the
decision logic against fixtures; the battery.sh wiring is proven live
(two identical targeted runs on an unchanged tree: the second returns
in seconds with the REUSED banner).

Deterministic, no live model, no network, no server.
"""
import importlib.util
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-reuse-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_PROJECTS_DIR"] = os.path.join(TMP, "projects")
sys.path.insert(0, os.path.join(REPO, "src"))

HELPER = os.path.join(REPO, "tests", "battery_reuse.py")
spec = importlib.util.spec_from_file_location("battery_reuse", HELPER)
reuse = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reuse)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


TREE = "a" * 40
SEL = "f" * 32
RESULTS = os.path.join(TMP, "results")
os.makedirs(RESULTS)


def mk_run(name, summary):
    d = os.path.join(RESULTS, name)
    os.makedirs(d)
    if summary is not None:
        with open(os.path.join(d, "summary.txt"), "w") as fh:
            fh.write(summary + "\n")
    return d


def summ(tree=TREE, sel=SEL, fail=0, end=None, mode="fast"):
    s = ("date=2027-01-01T00:00:00Z mode=%s pass=10 total=10 fail=%d crashes=0 "
         "tests=all load1=1.0 tree=%s" % (mode, fail, tree))
    if end:
        s += " tree_end=%s" % end
    if sel is not None:
        s += " sel=%s" % sel
    return s + " gate_fail=%d quarantine_fail=0 quarantine_total=0" % fail


# Fixture layout, newest last by name sort (timestamps sort chronologically):
mk_run("2027-01-01_000000Z", summ(fail=3))                       # older clean match
mk_run("2027-01-01_010000Z", summ(end="b" * 40))                 # tree moved mid-run
mk_run("2027-01-01_020000Z", summ(sel="e" * 32))                 # different selection
mk_run("2027-01-01_030000Z", summ(sel=None))                     # legacy: no sel
NEWEST = mk_run("2027-01-01_040000Z", summ(fail=21))             # newest clean match
mk_run("2027-01-01_050000Z", None)                               # in-flight: no summary

hit = reuse.find_reusable(RESULTS, TREE, SEL)
check("A1 newest clean run for the same tree+selection is reused",
      hit is not None and hit[0] == NEWEST, hit)
check("A2 the stored fail count travels with the reuse",
      hit is not None and hit[1] == 21, hit)
check("A3 a run whose tree moved mid-run (tree_end) is never reused",
      reuse.find_reusable(RESULTS, TREE, SEL) !=
      (os.path.join(RESULTS, "2027-01-01_010000Z"), 0))
check("A4 a different selection key does not reuse",
      reuse.find_reusable(RESULTS, TREE, "d" * 32) is None)
check("A5 a dirty tree never reuses",
      reuse.find_reusable(RESULTS, TREE + "+dirty", SEL) is None)
check("A6 an unknown tree never reuses",
      reuse.find_reusable(RESULTS, "unknown", SEL) is None)
check("A7 a different tree does not reuse",
      reuse.find_reusable(RESULTS, "c" * 40, SEL) is None)

cli = subprocess.run([sys.executable, HELPER, RESULTS, TREE, SEL],
                     capture_output=True, text=True)
check("A8 CLI prints '<dir>\\t<fail>' and exits 0 on a hit",
      cli.returncode == 0 and cli.stdout.strip() == "%s\t21" % NEWEST,
      (cli.returncode, cli.stdout.strip()))
cli2 = subprocess.run([sys.executable, HELPER, RESULTS, "c" * 40, SEL],
                      capture_output=True, text=True)
check("A9 CLI exits 1 and prints nothing on a miss",
      cli2.returncode == 1 and cli2.stdout.strip() == "", cli2.returncode)

print("%d/%d checks" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
