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
    missing = [k for k, v in secs.items()
               if v and v.strip() and not v.lstrip().startswith("#")]
    check("every rendered section opens with a #/## heading",
          not missing, "missing: %s" % missing)
    check("identity section has a heading",
          secs.get("identity", "").lstrip().startswith("#"))
    check("skills-policy section has a heading",
          "skills-policy" not in secs
          or not secs["skills-policy"].strip()
          or secs["skills-policy"].lstrip().startswith("#"))

    print()
    if _fails:
        print("2e930d6c11f2: %d FAILED - %s" % (len(_fails), ", ".join(_fails)))
        return 1
    print("2e930d6c11f2: all checks PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
