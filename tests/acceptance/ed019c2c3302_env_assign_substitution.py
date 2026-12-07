#!/usr/bin/env python3
"""ed019c2c3302 (RED) — a leading `VAR=` assignment must not hide a command substitution.

`registry.tool_subject` drops a leading `VAR=value` prefix so a policy regex matches
the REAL command (JAG-85: `TZ=Europe/Rome date` is still a `date`). The value was
`[^\\s;&|]*`, which stops at the FIRST space — including the space INSIDE a
command substitution. So `A=$(dd if=/dev/zero of=/dev/sda) ls` was stripped down
to `-rf …`/`… ) ls`, and the hard-deny — which judges THIS subject — never saw
`dd`/`curl`/`rm`. The substitution RUNS in the shell, so the payload executed with
the hard-deny silent.

A value that can carry a substitution (`$(…)`, backtick, `${…}`) must therefore
NOT be stripped: it stays in the subject, the raw command reaches the deny list,
and a false positive only ever costs a card. Single quotes never expand, so a
`'…'` value is literal and still stripped.

Contract:
  A) `A=$(dd … )`, `A="$(dd … )"`, `A=$(curl …/api/settings)` are DENIED;
  B) the JAG-85 / 55a4a8cda023 pins hold (`TZ=Europe/Rome date` -> `date`; `A=1 B=2 ls -la`
     -> `ls -la`; `X="a b" ls` -> `ls`; `X=1;rm -rf /` keeps the command);
  C) a single-quoted value is literal and still stripped.

Deterministic: temp data dir, no server, no model, no network.
Run: python3 tests/acceptance/ed019c2c3302_env_assign_substitution.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1368-")
os.environ["LONGRUN_DATA_DIR"] = TMP
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "ROLES_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as R  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def denied(cmd):
    return bool(R.deny_hit("shell.exec", {"command": cmd}))


def subject(cmd):
    return R.tool_subject("shell", {"command": cmd})


# ---- A: a substitution hidden in a leading assignment is still DENIED --------
check("A1 `A=$(dd if=/dev/zero …) ls` is DENIED",
      denied("A=$(dd if=/dev/zero of=/dev/sda) ls"), subject("A=$(dd if=/dev/zero of=/dev/sda) ls"))
check("A2 `A=\"$(dd if=/dev/zero …)\" ls` is DENIED",
      denied('A="$(dd if=/dev/zero of=/dev/sda)" ls'))
check("A3 `A=$(curl …/api/settings) x` is DENIED",
      denied("A=$(curl http://127.0.0.1:8790/api/settings) x"))
check("A4 the subject keeps the payload (not stripped)",
      "dd if=/dev/zero" in subject("A=$(dd if=/dev/zero of=/dev/sda) ls"),
      subject("A=$(dd if=/dev/zero of=/dev/sda) ls"))

# ---- B: the JAG-85 / 55a4a8cda023 pins still hold -----------------------------------
check("B1 `TZ=Europe/Rome date` strips the prefix",
      subject("TZ=Europe/Rome date '+%H'").startswith("date"), subject("TZ=Europe/Rome date '+%H'"))
check("B2 `A=1 B=2 ls -la` strips both",
      subject("A=1 B=2 ls -la") == "ls -la", subject("A=1 B=2 ls -la"))
check("B3 `X=\"a b\" ls` strips the quoted value",
      subject('X="a b" ls') == "ls", subject('X="a b" ls'))
check("B4 `X=1;rm -rf /` keeps the command",
      "rm -rf /" in subject("X=1;rm -rf /"), subject("X=1;rm -rf /"))
check("B5 an unexpanded `$HOME` value is NOT stripped",
      subject("A=$HOME ls").startswith("A="), subject("A=$HOME ls"))

# ---- C: a single-quoted value is literal and still stripped -----------------
check("C1 `A='$(echo hi)' ls` strips (single quotes never expand)",
      subject("A='$(echo hi)' ls") == "ls", subject("A='$(echo hi)' ls"))
check("C2 but the payload after it is still judged",
      denied("A='x' rm -rf /"), subject("A='x' rm -rf /"))

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
