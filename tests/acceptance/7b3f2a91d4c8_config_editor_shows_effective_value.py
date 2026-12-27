#!/usr/bin/env python3
"""7b3f2a91d4c8 — the Config editor must report the value the runtime RESOLVES.

Measured 2026-12-12 (operator, live): Settings ▸ Compaction showed
`trigger 72 / target 55 / keep_recent 14`, while Settings ▸ Config opened
`config/compaction.yaml` and showed `70 / 30 / 4`. Both were 'correct':

  * the card writes the OVERLAY `config/compaction.local.yaml`;
  * the editor read the SHIPPED file only;
  * the runtime merges the overlay on top of the shipped file.

The operator read that as broken sync. `configfiles.effective_file` is the fix:
it reports, per dotted leaf, the shipped value, the overlay value and the one the
runtime resolves, with the source named.

Contract pinned here:
  A a recursive overlay merge reports all three columns per leaf and marks the
    source of each;
  B a file with NO overlay reports the shipped value as effective and says the
    overlay is absent — never an error, never a guess;
  C a partially-overridden file keeps every non-overridden leaf on 'shipped', so
    'effective' can never be read as 'the overlay replaced the file';
  D a file that reads no sibling overlay at all reports no overlay_name;
  E a raw-editor save of an overlay file writes the SIBLING overlay (the winning
    file), never the tracked base, so the edit is effective at runtime AND
    survives a `git pull`; the editor reads the same overlay back.

Deterministic and offline: a throwaway CONFIG_DIR, no service, no model, no
network. The real `config/` is never touched (CONFIG_DIR is redirected).
"""
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


TMP = tempfile.mkdtemp(prefix="sf-effective-")

try:
    from longrun.core import configfiles

    # ---- A/B/C. a recursive merge (compaction.yaml) --------------------------
    # CONFIG_DIR is redirected, so the operator's real overlay is never read,
    # written or restored by this test.
    configfiles.CONFIG_DIR = TMP
    with open(os.path.join(TMP, "compaction.yaml"), "w", encoding="utf-8") as f:
        f.write("compaction:\n"
                "  trigger_pct: 70\n"
                "  target_pct: 30\n"
                "  keep_recent: 4\n"
                "  summarizer:\n"
                "    max_parts: 24\n"
                "    input_max_chars: 40000\n")

    # B: no overlay yet -> shipped wins, overlay reported absent.
    r = configfiles.effective_file("compaction.yaml")
    check("A0 the overlay file is named for a file that HAS one",
          r["overlay_name"] == "compaction.local.yaml", r.get("overlay_name"))
    check("A1 the merge mode is reported (recursive)",
          r["overlay_mode"] == "recursive", r.get("overlay_mode"))
    check("B1 with NO overlay the shipped value is effective",
          r["effective"]["trigger_pct"]["effective"] == 70
          and r["effective"]["trigger_pct"]["source"] == "shipped",
          r["effective"].get("trigger_pct"))
    check("B2 the absence is stated, not hidden", r["overlay_present"] is False,
          r.get("overlay_present"))

    # A/C: write an overlay that overrides SOME leaves only.
    with open(os.path.join(TMP, "compaction.local.yaml"), "w", encoding="utf-8") as f:
        f.write("compaction:\n"
                "  trigger_pct: 72\n"
                "  summarizer:\n"
                "    max_parts: 30\n")
    r = configfiles.effective_file("compaction.yaml")
    eff = r["effective"]
    check("A2 the overlay is detected once it exists", r["overlay_present"] is True)
    check("A3 an overridden leaf reports shipped, overlay AND effective",
          eff["trigger_pct"] == {"shipped": 70, "overlay": 72,
                                 "effective": 72, "source": "overlay"},
          eff.get("trigger_pct"))
    check("A4 a NESTED leaf is overridden independently",
          eff["summarizer.max_parts"]["effective"] == 30
          and eff["summarizer.max_parts"]["source"] == "overlay",
          eff.get("summarizer.max_parts"))
    check("C1 a leaf the overlay does NOT set stays on the shipped value",
          eff["target_pct"]["effective"] == 30
          and eff["target_pct"]["source"] == "shipped",
          eff.get("target_pct"))
    check("C2 its sibling nested leaf stays shipped too",
          eff["summarizer.input_max_chars"]["effective"] == 40000
          and eff["summarizer.input_max_chars"]["source"] == "shipped",
          eff.get("summarizer.input_max_chars"))
    check("C3 EVERY leaf carries all four columns (no half-filled row)",
          all(set(v) == {"shipped", "overlay", "effective", "source"}
              for v in eff.values()) and bool(eff),
          list(eff)[:3])

    # D: a file with no sibling overlay convention.
    with open(os.path.join(TMP, "tools.yaml"), "w", encoding="utf-8") as f:
        f.write("runtime:\n  keepgoing_max: 16\n")
    r = configfiles.effective_file("tools.yaml")
    check("D1 a file with no overlay reports NO overlay name",
          r["overlay_name"] is None and r["effective"] == {}, r)

    # A corrupt overlay must not raise: reading is always safe.
    with open(os.path.join(TMP, "compaction.local.yaml"), "w", encoding="utf-8") as f:
        f.write("compaction: [unclosed\n")
    r = configfiles.effective_file("compaction.yaml")
    check("D2 a CORRUPT overlay degrades to the shipped truth, never raises",
          r["overlay_present"] is True
          and r["effective"]["trigger_pct"]["effective"] == 70,
          r["effective"].get("trigger_pct"))

    # E: a raw-editor save of an OVERLAY_RULES file writes the SIBLING overlay
    # (it wins at runtime AND survives a `git pull`); the tracked base is never
    # touched, and read_file shows the same overlay back.
    with open(os.path.join(TMP, "compaction.yaml"), "w", encoding="utf-8") as f:
        f.write("compaction:\n  trigger_pct: 70\n  target_pct: 30\n")
    base_before = open(os.path.join(TMP, "compaction.yaml"), encoding="utf-8").read()
    r = configfiles.write_file("compaction.yaml",
                               "compaction:\n  trigger_pct: 71\n")
    check("E1 the save targets the overlay, never the tracked base",
          r.get("overlay") is True and r.get("target") == "compaction.local.yaml", r)
    check("E2 the tracked base file is byte-identical after the save",
          open(os.path.join(TMP, "compaction.yaml"), encoding="utf-8").read() == base_before,
          "the tracked base was rewritten")
    check("E3 the sibling overlay carries the new value",
          "trigger_pct: 71" in open(os.path.join(TMP, "compaction.local.yaml"),
                                    encoding="utf-8").read())
    check("E4 read_file shows the overlay it just wrote",
          configfiles.read_file("compaction.yaml").get("source") == "overlay")
    r = configfiles.effective_file("compaction.yaml")
    check("E5 and the next read resolves the OVERLAY (71)",
          r["effective"]["trigger_pct"]["effective"] == 71,
          r["effective"].get("trigger_pct"))
    # ---- F. by_identity wrappers are NOT single-key roots (live, 2026-12-15) --
    # providers.yaml carries FOUR root keys and its providers wrapper is a LIST;
    # mcp_clients.yaml carries TWO root keys. _unwrap_root used to demand
    # len(data)==1 and a dict wrapper, so effective_file reported providers
    # as {} and invented a fictitious clients identity for mcp_clients.
    with open(os.path.join(TMP, "providers.yaml"), "w", encoding="utf-8") as f:
        f.write("version: '1'\n"
                "env_files: [.env]\n"
                "default: null\n"
                "providers:\n"
                "  - id: alpha\n"
                "    kind: openai\n"
                "  - id: beta\n"
                "    kind: openai\n")
    with open(os.path.join(TMP, "providers.local.yaml"), "w", encoding="utf-8") as f:
        f.write("providers:\n"
                "  - id: beta\n"
                "    kind: local\n"
                "  - id: gamma\n"
                "    kind: local\n")
    r = configfiles.effective_file("providers.yaml")
    eff = r["effective"]
    check("F1 a by_identity file reports its mode",
          r["overlay_mode"] == "by_identity", r.get("overlay_mode"))
    check("F2 provider identities come from the LIST under the wrapper",
          set(eff) == {"alpha", "beta", "gamma"}, list(eff))
    check("F3 an identity in both files is marked overlay-sourced",
          eff.get("beta", {}).get("in_shipped") is True
          and eff.get("beta", {}).get("in_overlay") is True
          and eff.get("beta", {}).get("source") == "overlay", eff.get("beta"))
    check("F4 an overlay-only identity is reported, not dropped",
          eff.get("gamma", {}).get("in_shipped") is False
          and eff.get("gamma", {}).get("source") == "overlay", eff.get("gamma"))
    with open(os.path.join(TMP, "mcp_clients.yaml"), "w", encoding="utf-8") as f:
        f.write("env_files: [.env]\n"
                "clients:\n"
                "  alpha:\n"
                "    enabled: true\n")
    with open(os.path.join(TMP, "mcp_clients.local.yaml"), "w", encoding="utf-8") as f:
        f.write("clients:\n"
                "  beta:\n"
                "    enabled: false\n")
    r = configfiles.effective_file("mcp_clients.yaml")
    eff = r["effective"]
    check("F5 mcp identities are the client NAMES, never a fictitious clients row",
          set(eff) == {"alpha", "beta"}, list(eff))
    check("F6 an overlay-only client is reported as overlay-sourced",
          eff.get("beta", {}).get("in_overlay") is True
          and eff.get("beta", {}).get("source") == "overlay", eff.get("beta"))
    # ---- G. mcp_clients: the canonical local document is JSON (live, 2026-12-15) --
    # mcp_client.save_local_doc writes mcp_clients.local.json and load_local_doc
    # merges it OVER the legacy YAML sibling. effective_file used to read only
    # the YAML (here: one legacy client), so the panel reported almost nothing
    # while the runtime resolved every server in the JSON.
    with open(os.path.join(TMP, "mcp_clients.local.json"), "w", encoding="utf-8") as f:
        f.write("{\"mcpServers\": {\"gamma\": {\"command\": \"run-g\"}, "
                "\"alpha\": {\"command\": \"run-a\"}}}")
    r = configfiles.effective_file("mcp_clients.yaml")
    eff = r["effective"]
    check("G1 the JSON sibling identities are reported alongside the YAML ones",
          set(eff) == {"alpha", "beta", "gamma"}, list(eff))
    check("G2 a JSON-only identity is overlay-sourced",
          eff.get("gamma", {}).get("in_overlay") is True
          and eff.get("gamma", {}).get("in_shipped") is False
          and eff.get("gamma", {}).get("source") == "overlay", eff.get("gamma"))
    check("G3 both contributing overlay files are named",
          set(r.get("overlay_files") or []) ==
          {"mcp_clients.local.yaml", "mcp_clients.local.json"},
          r.get("overlay_files"))
    # The JSON alone (legacy YAML removed) must still surface its identities.
    os.remove(os.path.join(TMP, "mcp_clients.local.yaml"))
    r = configfiles.effective_file("mcp_clients.yaml")
    check("G4 with NO legacy YAML the JSON identities still resolve",
          r["overlay_present"] is True
          and set(r["effective"]) == {"alpha", "gamma"},
          list(r["effective"]))
finally:
    shutil.rmtree(TMP, ignore_errors=True)

failed = [i for i, ok in enumerate(RESULTS) if not ok]
print("\n%d/%d checks passed" % (len(RESULTS) - len(failed), len(RESULTS)))
sys.exit(1 if failed else 0)
