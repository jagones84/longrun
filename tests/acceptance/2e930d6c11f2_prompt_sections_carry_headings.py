# PIN-LANE: quarantine (text-freeze) — prompt structure: asserts the identity section opens with a heading; prompt restructures redden it (run 2027-01-01_030636Z)
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))
from longrun.model import prompt as pr  # noqa: E402

_fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" - " + detail) if detail else ""))
    if not ok:
        _fails.append(name)


def main():
    secs = pr.section_texts(None, None, None)
    rendered = [k for k, v in secs.items() if v and v.strip()]
    check("at least one section renders", len(rendered) > 0, str(len(rendered)))
    # 2027-01-01: since 2026-12-13 the chapter heading is added by `join_sections`
    # (prompt.py: `"# %s\n\n%s" % (sec["id"], text)`), NOT inside the per-section
    # text `section_texts` hands out — the Context panel consumes those raw texts
    # for its token breakdown. The pin kept asking the RAW text for a heading, so
    # it failed on every section the moment the renderer took that over.
    # The contract is about the RENDERED prompt: assert it THERE.
    rendered = pr.join_sections(secs)
    missing = [k for k, v in secs.items()
               if v and v.strip()
               and ("# %s\n\n%s" % (k, v)) not in rendered]
    check("every rendered section opens with a #/## heading",
          not missing, "missing: %s" % missing)
    check("identity section has a heading in the rendered prompt",
          ("# identity\n\n" + secs.get("identity", "")) in rendered)
    check("skills-policy section has a heading",
          "skills-policy" not in secs
          or not secs["skills-policy"].strip()
          or ("# skills-policy\n\n" + secs["skills-policy"]) in rendered)

    print()
    if _fails:
        print("2e930d6c11f2: %d FAILED - %s" % (len(_fails), ", ".join(_fails)))
        return 1
    print("2e930d6c11f2: all checks PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
