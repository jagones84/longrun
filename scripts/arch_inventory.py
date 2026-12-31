#!/usr/bin/env python3
"""arch_inventory — the complete file & function inventory of the codebase.

Spec points 4-5 (2026-12-19, operator): BOTH architecture documents must
contain EVERY project file, grouped by macro-area, neglecting nothing —
and in the HTML view every block must expand matrioska-style down to every
function, all of it searchable. This tool is the one generator for that
inventory; the documents are never edited by hand.

Outputs
  docs/diagrams/longrun-architecture-inventory.html
      Self-contained (no CDN): macro-area -> sub-area -> file -> symbols,
      nested <details>, expand/collapse-all, live search over paths+symbols.
  docs/ARCHITECTURE.md, inside `## Complete module inventory`, the block
      between <!-- arch-inventory:begin --> and <!-- arch-inventory:end -->:
      the same inventory in text form (one line per file, symbols inline),
      so an agent can grep it without opening the codebase.

Criteria (declared, one home — here):
  tracked + untracked-but-not-ignored files (`git ls-files --cached
  --others --exclude-standard`) with extensions .py .js .html .css .sh
  .yaml .yml; excluding vendor/node_modules/third-party/dist/__pycache__
  trees and tests/results/ run artefacts. Symbols: Python via AST
  (qualified Class.method / func names), JS and sh via regex (declared
  approximation for those two languages).

Usage:
  python3 scripts/arch_inventory.py [--stamp <sha>]   # regenerate; stamp HONESTLY
  python3 scripts/arch_inventory.py --check           # exit 1 if docs != tree

Stamps: the stamp of a document this script does not rewrite advances only
against a review entry for that commit (`config/docs.yaml` `doc_review`,
`longrun.core.docreview.stamp_set`) — an unreviewed document is refused BY
NAME, so its date keeps meaning "really revised then" (operator, 2026-12-31).
"""
import ast
import datetime
import html as htmlmod
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML_OUT = os.path.join("docs", "diagrams", "longrun-architecture-inventory.html")
MD_PATH = os.path.join("docs", "ARCHITECTURE.md")
BEGIN, END = "<!-- arch-inventory:begin -->", "<!-- arch-inventory:end -->"
EXTS = {".py", ".js", ".html", ".css", ".sh", ".yaml", ".yml"}
EXCLUDE = re.compile(r"(^|/)(vendor|node_modules|third[-_]?party|dist|__pycache__)/")


def collect_files(repo):
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=repo, capture_output=True, text=True).stdout.splitlines()
    return sorted(f for f in out
                  if os.path.splitext(f)[1].lower() in EXTS
                  and not EXCLUDE.search(f) and not f.startswith("tests/results/"))


def py_symbols(path):
    try:
        tree = ast.parse(open(path, encoding="utf-8", errors="replace").read())
    except (OSError, SyntaxError):
        return []
    out = []

    def walk(node, prefix=""):
        for ch in ast.iter_child_nodes(node):
            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                out.append(prefix + ch.name)
                walk(ch, prefix + ch.name + ".")
            else:
                walk(ch, prefix)
    walk(tree)
    return out


_JS = re.compile(r"(?:function\s+([A-Za-z_$][\w$]*)|(?:const|let|var)\s+([A-Za-z_$]"
                 r"[\w$]*)\s*=\s*(?:async\s*)?(?:function|\())")
_SH = re.compile(r"^(?:function\s+)?([A-Za-z_][\w-]*)\s*\(\s*\)\s*\{", re.M)
_JS_SKIP = {"if", "for", "while", "switch", "catch", "return"}


def text_symbols(path, rx, groups=(1,)):
    try:
        text = open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        return []
    out = []
    for m in rx.finditer(text):
        name = next((m.group(g) for g in groups if m.group(g)), None)
        if name and name not in _JS_SKIP and name not in out:
            out.append(name)
    return out


def symbols_for(repo, rel):
    ext = os.path.splitext(rel)[1].lower()
    path = os.path.join(repo, rel)
    if ext == ".py":
        return py_symbols(path)
    if ext == ".js":
        return text_symbols(path, _JS, groups=(1, 2))
    if ext == ".sh":
        return text_symbols(path, _SH)
    return []


def area_of(rel):
    parts = rel.split("/")
    if len(parts) >= 3 and parts[0] == "src":
        return "/".join(parts[:3])
    if len(parts) >= 2:
        return "/".join(parts[:2]) if parts[0] in ("webui",) else parts[0]
    return "(repo root)"


def build_inventory(repo):
    """{area: {subdir: {path: [symbols]}}} — everything, grouped."""
    inv = {}
    for rel in collect_files(repo):
        sub = os.path.dirname(rel) or "."
        inv.setdefault(area_of(rel), {}).setdefault(sub, {})[rel] = symbols_for(repo, rel)
    return inv


def totals(inv):
    files = sum(len(fs) for a in inv.values() for fs in a.values())
    syms = sum(len(s) for a in inv.values() for fs in a.values() for s in fs.values())
    return files, syms


# ---------------------------------------------------------------- HTML ----
_CSS = ("body{font-family:system-ui,sans-serif;margin:1rem 2rem;background:#0d1117;"
        "color:#e6edf3}details{margin-left:1.1rem;border-left:1px solid #30363d;"
        "padding-left:.6rem}summary{cursor:pointer;padding:.15rem 0}"
        ".file>summary{font-family:ui-monospace,monospace;color:#7ee787}"
        ".syms{font-family:ui-monospace,monospace;font-size:.85em;color:#a5d6ff}"
        "input{width:32rem;max-width:90%;padding:.4rem;font-size:1rem}"
        "button{padding:.4rem .8rem;margin-left:.4rem}.cnt{color:#8b949e}")
_JS_SEARCH = """
const q=document.getElementById('q'),n=document.getElementById('n');
function ancestors(d){let p=d.parentElement;while(p){if(p.tagName==='DETAILS')p.open=true;p=p.parentElement;}}
q.addEventListener('input',()=>{const s=q.value.trim().toLowerCase();let shown=0;
document.querySelectorAll('details.file').forEach(d=>{const hit=!s||d.dataset.search.includes(s);
d.style.display=hit?'':'none';if(hit){shown++;if(s)ancestors(d);}});
document.querySelectorAll('details.sub,details.area').forEach(d=>{if(!s){d.style.display='';return;}
let vis=0;d.querySelectorAll(':scope details.file').forEach(f=>{if(f.style.display!=='none')vis++;});
d.style.display=vis?'':'none';});
n.textContent=s?shown+' file trovati':'';});
document.getElementById('ea').onclick=()=>document.querySelectorAll('details').forEach(d=>d.open=true);
document.getElementById('ca').onclick=()=>document.querySelectorAll('details').forEach(d=>d.open=false);
"""


def render_html(inv, stamp, date):
    nf, ns = totals(inv)
    p = ["<!DOCTYPE html>",
         f"<!-- arch-stamp: commit={stamp} date={date} -->",
         '<html lang="it"><head><meta charset="utf-8">',
         "<title>Longrun — Inventario completo file &amp; funzioni (Archify)</title>",
         f"<style>{_CSS}</style></head><body>",
         "<h1>Longrun — inventario completo: file &amp; funzioni</h1>",
         f"<p>Generato da <code>scripts/arch_inventory.py</code> — non modificare a mano. "
         f"<b>{nf} file</b>, <b>{ns} simboli</b> (classi/funzioni), "
         f"stamp commit={stamp} date={date}. Struttura: macro-area &rarr; sotto-area "
         f"&rarr; file &rarr; simboli. Tutto espandibile e ricercabile.</p>",
         '<input id="q" type="search" placeholder="Cerca file o funzione...">'
         '<button id="ea">Espandi tutto</button><button id="ca">Comprimi tutto</button>'
         ' <span id="n" class="cnt"></span>']
    for area in sorted(inv):
        subs = inv[area]
        af = sum(len(fs) for fs in subs.values())
        asy = sum(len(s) for fs in subs.values() for s in fs.values())
        p.append(f'<details class="area" open><summary><b>{htmlmod.escape(area)}</b> '
                 f'<span class="cnt">{af} file · {asy} simboli</span></summary>')
        for sub in sorted(subs):
            files = subs[sub]
            sf = len(files)
            ssy = sum(len(s) for s in files.values())
            p.append(f'<details class="sub"><summary>{htmlmod.escape(sub)} '
                     f'<span class="cnt">{sf} file · {ssy} simboli</span></summary>')
            for rel in sorted(files):
                syms = files[rel]
                search = (rel + " " + " ".join(syms)).lower()
                p.append(f'<details class="file" data-path="{htmlmod.escape(rel)}" '
                         f'data-search="{htmlmod.escape(search)}"><summary>'
                         f'{htmlmod.escape(rel)} <span class="cnt">{len(syms)} simboli'
                         f'</span></summary>')
                if syms:
                    p.append('<ul class="syms">' + "".join(
                        f"<li>{htmlmod.escape(s)}</li>" for s in syms) + "</ul>")
                else:
                    p.append('<p class="cnt">nessun simbolo (file non codice o vuoto)</p>')
                p.append("</details>")
            p.append("</details>")
        p.append("</details>")
    p.append(f"<script>{_JS_SEARCH}</script></body></html>")
    return "\n".join(p) + "\n"


# ------------------------------------------------------------------ MD ----
def render_md_block(inv):
    nf, ns = totals(inv)
    p = [BEGIN, "",
         f"*Generated by `scripts/arch_inventory.py` — do not edit by hand. "
         f"{nf} files, {ns} symbols (classes/functions; Python via AST, JS/sh via "
         f"regex). Every project file is listed, grouped by macro-area; symbols "
         f"follow the path after the colon. Regenerate/check: "
         f"`python3 scripts/arch_inventory.py [--check]`.*", ""]
    for area in sorted(inv):
        subs = inv[area]
        af = sum(len(fs) for fs in subs.values())
        asy = sum(len(s) for fs in subs.values() for s in fs.values())
        p.append(f"**{area}** ({af} files, {asy} symbols):")
        p.append("")
        for sub in sorted(subs):
            for rel in sorted(subs[sub]):
                syms = subs[sub][rel]
                p.append(f"- `{rel}`" + (": " + ", ".join(f"`{s}`" for s in syms)
                                         if syms else ""))
        p.append("")
    p.append(END)
    return "\n".join(p)


def update_md(repo, block):
    path = os.path.join(repo, MD_PATH)
    text = _collapse_conflicts(open(path, encoding="utf-8").read())
    if BEGIN in text and END in text:
        text = re.sub(re.escape(BEGIN) + r".*?" + re.escape(END), block, text, flags=re.S)
    else:
        marker = "## Complete module inventory"
        i = text.index(marker)
        j = text.find("\n## ", i + len(marker))
        if j == -1:
            j = len(text)
        text = text[:j].rstrip() + "\n\n" + block + "\n" + text[j:]
    open(path, "w", encoding="utf-8").write(text)


# --------------------------------------------------------------- check ----
def _html_map(text):
    out = {}
    for m in re.finditer(r'data-path="([^"]+)"[^>]*>.*?</details>', text, re.S):
        out[htmlmod.unescape(m.group(1))] = re.findall(r"<li>([^<]+)</li>", m.group(0))
    return {k: [htmlmod.unescape(s) for s in v] for k, v in out.items()}


def _md_map(text):
    if BEGIN not in text:
        return {}
    block = text.split(BEGIN, 1)[1].split(END, 1)[0]
    out = {}
    for line in block.splitlines():
        m = re.match(r"- `([^`]+)`(?::(.*))?$", line.strip())
        if m:
            rest = m.group(2) or ""
            out[m.group(1)] = re.findall(r"`([^`]+)`", rest)
    return out


def compare(inv, docmap, label, problems):
    flat = {rel: syms for a in inv.values() for fs in a.values()
            for rel, syms in fs.items()}
    for rel in sorted(set(flat) - set(docmap)):
        problems.append(f"{label}: file mancante: {rel}")
    for rel in sorted(set(docmap) - set(flat)):
        problems.append(f"{label}: file non piu' esistente: {rel}")
    for rel in sorted(set(flat) & set(docmap)):
        if flat[rel] != docmap[rel]:
            problems.append(f"{label}: simboli diversi per {rel}")
    return problems


def run_check(repo):
    inv = build_inventory(repo)
    problems = []
    hpath = os.path.join(repo, HTML_OUT)
    if not os.path.exists(hpath):
        problems.append("html: file inventario assente")
    else:
        compare(inv, _html_map(open(hpath, encoding="utf-8").read()), "html", problems)
    md = open(os.path.join(repo, MD_PATH), encoding="utf-8").read()
    compare(inv, _md_map(md), "md", problems)
    return problems



def _collapse_conflicts(text):
    """Collapse git conflict hunks to their first (HEAD/ours) side.

    Generated stamped docs conflict on every merge that touches the
    arch-stamp line (autodebug 20261229-2050): the only differing line is
    the stamp, and the freshly generated body overwrites everything else
    anyway, so keeping the first side deterministically is correct. A
    diff3 base section (|||||||) is dropped with the second side. Malformed
    hunks are still marker-free: a >>>>>>> in any state ends the hunk, a
    nested <<<<<<< marker line is dropped, an unterminated hunk keeps its
    first side. (A literal ======= line inside a git hunk IS the
    separator by construction, so it is honoured as one.)
    """
    lines = text.splitlines(keepends=True)
    out = []
    state = None  # None | "ours" | "base" | "theirs"
    for i, line in enumerate(lines):
        if state is None and line.startswith("<<<<<<<"):
            state = "ours"
            continue
        if state is not None and line.startswith("<<<<<<<"):
            continue  # nested start marker: drop the marker line itself
        if state == "ours" and line.startswith("|||||||"):
            state = "base"
            continue
        if state in ("ours", "base") and line.startswith(">>>>>>>"):
            state = None
            continue
        if state in ("ours", "base") and line.rstrip("\r\n").rstrip() == "=======":
            state = "theirs"
            continue
        if state == "theirs" and line.startswith(">>>>>>>"):
            state = None
            continue
        if state in ("base", "theirs"):
            continue
        out.append(line)
    return "".join(out)


def _write_atomic(path, text):
    tmp = path + ".tmp-heal"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def _stamped_files(repo):
    import yaml
    cfg = (yaml.safe_load(open(os.path.join(repo, "config", "docs.yaml"),
                               encoding="utf-8")) or {}).get("arch_staleness") or {}
    return list(cfg.get("files") or [])


def heal_conflicts(repo):
    """Collapse conflict markers in every stamped generated file.

    Returns the list of healed relative paths. Idempotent: a clean tree
    is untouched.
    """
    healed = []
    for rel in _stamped_files(repo):
        path = os.path.join(repo, rel)
        if not os.path.exists(path):
            continue
        text = open(path, encoding="utf-8", errors="replace").read()
        new = _collapse_conflicts(text)
        if new != text:
            _write_atomic(path, new)
            healed.append(rel)
    return healed


def restamp_set(repo, stamp, date):
    """Advance the stamps HONESTLY — the rule lives in ONE place.

    `longrun.core.docreview.stamp_set` decides it: THIS script's own output (a
    file rewritten from the tree) advances freely, and every other document
    advances only against a review entry covering `stamp` — otherwise it is
    refused BY NAME. Until 2026-12-31 this function rewrote the whole set with
    today's date on a run where the content was neither regenerated nor re-read:
    a freshness claim nobody had checked (operator order, 2026-12-31).

    Fail-closed: when the package is not importable (a bare copied tree) NO
    stamp advances and the reason is printed — never a silent blind restamp.
    """
    sys.path.insert(0, os.path.join(repo, "src"))
    try:
        from longrun.core import docreview
    except Exception as e:  # noqa: BLE001 — a missing package is not a licence to fake a date
        print("arch_inventory: honest-stamp gate unavailable (%s) — no stamp advanced" % e)
        return {"stamped": [], "refused": [{"path": "*", "reason": str(e)}]}
    res = docreview.stamp_set(repo, stamp, date)
    for r in res["refused"]:
        print("arch_inventory: stamp REFUSED for %s — %s" % (r["path"], r["reason"]))
    return res


def main(argv):
    check_only = "--check" in argv
    if check_only:
        problems = run_check(REPO)
        if problems:
            print(f"arch_inventory: {len(problems)} problemi")
            for p in problems[:20]:
                print(" -", p)
            return 1
        nf, ns = totals(build_inventory(REPO))
        print(f"arch_inventory: OK — {nf} file, {ns} simboli, entrambi i documenti completi")
        return 0
    stamp = "unknown"
    r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO,
                       capture_output=True, text=True)
    if r.returncode == 0:
        stamp = r.stdout.strip()
    if "--stamp" in argv:
        stamp = argv[argv.index("--stamp") + 1]
    date = datetime.date.today().isoformat()
    # Self-heal a conflicted tree before generating: stamped docs that
    # conflicted on merge (stamp line only) collapse to one side here, so
    # a single run yields a marker-free, correctly stamped tree.
    _healed = heal_conflicts(REPO)
    if _healed:
        print(f"arch_inventory: healed conflict markers in "
              f"{len(_healed)} file(s): {', '.join(_healed)}")
    # The inventory lists itself: create the placeholder first so the file
    # exists when the tree is collected (it is untracked until committed).
    out_pre = os.path.join(REPO, HTML_OUT)
    if not os.path.exists(out_pre):
        open(out_pre, "w", encoding="utf-8").close()
    inv = build_inventory(REPO)
    out = os.path.join(REPO, HTML_OUT)
    open(out, "w", encoding="utf-8").write(render_html(inv, stamp, date))
    update_md(REPO, render_md_block(inv))
    restamp_set(REPO, stamp, date)
    nf, ns = totals(inv)
    print(f"arch_inventory: generati {nf} file, {ns} simboli (stamp {stamp} {date})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
