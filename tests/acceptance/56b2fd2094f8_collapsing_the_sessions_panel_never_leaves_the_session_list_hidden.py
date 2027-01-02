#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (collapsing the sessions panel must never leave the session list) — pins wording/structure/call-shape in webui/09-sessions.js, webui/15-feed.js, webui/23-layout-boot.js; drift reddens it with the behaviour intact
"""56b2fd2094f8 - collapsing the sessions panel must never leave the session list
hidden.  (operator, 2026-12-27: "the collapse of the sessions panel can cause the
list of sessions to totally disappear.")

Measured root cause: the stepped rail fold (`_railLevel` / `_applyRailLevel`,
09-sessions.js) paints `rail-lvl1/2/3` on #sessions, and
`#sessions.rail-lvl2 .sess, #sessions.rail-lvl3 .sgroup { display:none !important }`
(app.css L746-748) hides EVERY row.  The fold is NOT reset when the panel is hidden
and shown again, so the panel toggle - a different gesture - comes back to a rail
whose whole list is invisible.  Measured live on trunk: 29 rows rendered, 0 visible
after fold + panel collapse/reopen; 29 after the fix.

Section 3 pins the PRE-EXISTING render-failure contract, which this change does NOT
alter: `_loadSessionsOnce` clears #sessions before it rebuilds, so a throw there is
a load failure routed to _sessionsLoadFailed (error card + backoff retry) and the
coordinator promise still rejects.  Pins 97550aab010f and d5ef3a787d80 own it; this
test only asserts it is intact.

The door enumeration walks EVERY .js under webui/ recursively; every `collapsed-left`
site found must be an accounted door (a resetting door, a pure read, or the boot
restore), attributed with string/comment-aware brace scope tracking.
"""
import json, os, re, shutil, subprocess, sys
from pathlib import Path

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
R = []


def check(n, ok, d=''):
    R.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + n + ((' :: ' + str(d)) if d and not ok else ''))


def read(r):
    with open(os.path.join(REPO, r), encoding='utf-8') as f:
        return f.read()


def _strip_js(src):
    """Blank out JS strings, template literals and comments, preserving LENGTH so
    every index still points at the same character (a `}` inside a string is not a
    real brace)."""
    out = list(src)
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c in ('"', "'", '`'):
            q = c
            i += 1
            while i < n and src[i] != q:
                if src[i] == '\\':
                    out[i] = ' '
                    i += 1
                    if i < n:
                        out[i] = ' '
                        i += 1
                    continue
                out[i] = ' '
                i += 1
            i += 1
            continue
        if c == '/' and i + 1 < n and src[i + 1] == '/':
            while i < n and src[i] != '\n':
                out[i] = ' '
                i += 1
            continue
        if c == '/' and i + 1 < n and src[i + 1] == '*':
            while i < n and not (src[i] == '*' and i + 1 < n and src[i + 1] == '/'):
                out[i] = ' '
                i += 1
            i += 2
            continue
        i += 1
    return ''.join(out)


def fn(src, name):
    """The body of `function NAME(...) { ... }`, brace-counted on the source with
    strings/comments blanked (a brace inside a string is not a brace)."""
    m = re.search(r'(?:async\s+)?function\s*\*?\s+' + re.escape(name)
                  + r'\s*\([^)]*\)\s*\{', src)
    if not m:
        return ''
    clean = _strip_js(src)
    i = m.end() - 1
    dep = 0
    for j in range(i, len(clean)):
        dep += (clean[j] == '{') - (clean[j] == '}')
        if dep == 0 and j > i:
            return src[i:j + 1]
    return ''


SESS = read('webui/assets/app/09-sessions.js')
BOOT = read('webui/assets/app/23-layout-boot.js')
FEED = read('webui/assets/app/15-feed.js')
CSS = read('webui/assets/app.css')

# --- 1. the fold MUST be resettable (one helper, one state) --------------------
check('A1 one level var', SESS.count('let _railLevel = 0;') == 1)
reset = fn(SESS, '_railLevelReset')
check('A2 _railLevelReset exists', bool(reset))
check('A3 it zeroes the level and the direction',
      '_railLevel = 0;' in reset and '_railLevelDir = 1;' in reset, reset)
check('A4 it repaints the container and the toggle',
      '_applyRailLevel()' in reset and '_paintRailToggle()' in reset, reset)
check('A4b the toggle repaint is TDZ-safe (typeof on a TDZ import THROWS)',
      'try { _paintRailToggle(); } catch (e) {' in reset
      and 'e.name !== "ReferenceError"' in reset, reset)
def _exported(src, name):
    m = re.search(r'export\s*\{([^}]*)\}', src)
    return bool(m) and any(p.strip().split(' as ')[-1] == name for p in m.group(1).split(','))


def _imported(src, local, frm):
    pat = r'import\s*\{([^}]*)\}\s*from\s*[\'\"]' + re.escape(frm) + r'[\'\"]'
    for m in re.finditer(pat, src):
        if any(p.strip().split(' as ')[-1] == local for p in m.group(1).split(',')):
            return True
    return False


check('A5 it is exported', _exported(SESS, '_railLevelReset'))

# --- 2. every door that shows the sessions panel resets the fold --------------
tog = fn(BOOT, 'toggleLeftPanel')
check('B1 toggleLeftPanel clears the fold', '_railLevelReset()' in tog, tog)
check('B1b and ONLY on the show direction (the desktop class hides, the overlay shows)',
      'if (!wasShown) _railLevelReset();' in tog
      and "const wasShown = _panelShown('[data-col=\"sessions\"]');" in tog, tog)
mob = fn(BOOT, '_toggleMobileDrawer')
check('B2 the left mobile drawer clears the fold ONLY on the opening branch',
      'if (side === "left") _railLevelReset();' in mob
      and mob.find('if (opening)') != -1
      and mob.find('if (opening)') < mob.find('_railLevelReset()')
      and mob.find('} else {') > mob.find('_railLevelReset()'), mob)
rev = fn(BOOT, 'revealActiveSession')
check('B3 revealActiveSession drops the fold only for a SHOWN panel with an EXISTING row measuring 0',
      'ar && _panelShown(\'[data-col="sessions"]\')' in rev
      and 'ar.getBoundingClientRect().height === 0) _railLevelReset();' in rev, rev)
opentab = fn(FEED, 'openTab')
check('B4 the phone tab bar clears the fold on the hidden->shown transition only',
      'if (t.side === "left" && !leftWasShown) _railLevelReset();' in opentab
      and 'const leftWasShown = document.body.classList.contains("show-left");' in opentab
      and opentab.find('leftWasShown =') < opentab.find('_closeDrawers();')
      < opentab.find('_railLevelReset()'), opentab)
check('B5 15-feed imports the helper', _imported(FEED, '_railLevelReset', './09-sessions.js'))
check('B5b the rail layout imports the helper too', _imported(BOOT, '_railLevelReset', './09-sessions.js'))
check('B5c the reset can repaint the toggle (imported, not a bare global)',
      _imported(SESS, '_paintRailToggle', './23-layout-boot.js'))

# --- 2b. the door list is exhaustive over the WHOLE webui tree -----------------
# Every JS file under webui/ that mentions `collapsed-left` is walked, and the
# enclosing function is resolved with BRACE-AWARE scope tracking — not "the last
# function name before the hit", which misattributes arrow callbacks and nested
# helpers.  Each site must be an accounted door: one of the resetting doors asserted
# above, a pure READ of the class, or the persisted-state restore at boot.
allowed = {
    'webui/assets/app/23-layout-boot.js': {
        '_persistPanes', '_restorePanes', 'toggleLeftPanel',
        '_toggleMobileDrawer', 'revealActiveSession'},
    'webui/assets/app/15-feed.js': {'openTab'},
}


_DEF_PAT = re.compile(
    r'(?:function\s+([A-Za-z_$][\w$]*)\s*\([^)]*\)'
    r'|(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?'
    r'(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>)\s*\{')


def _enclosing_fn(src, pos):
    """Innermost named definition whose braces contain `pos`, counted on source
    with strings/comments blanked.  Covers `function NAME(...) {` AND
    `const NAME = (...) => {` (an arrow CONST door used to be invisible).  A hit
    inside an arrow CALLBACK nested in a named function is attributed to that named
    function: the callback is not a door of its own."""
    clean = _strip_js(src)
    best, best_at = None, -1
    for m in _DEF_PAT.finditer(clean):
        name = m.group(1) or m.group(2)
        i = m.end() - 1
        dep = 0
        for j in range(i, len(clean)):
            dep += (clean[j] == '{') - (clean[j] == '}')
            if dep == 0 and j > i:
                if i <= pos <= j and i > best_at:
                    best, best_at = name, i
                break
    return best or '?'


unaccounted = []
scanned = []
for _p in sorted(Path(REPO, 'webui').rglob('*.js')):
    rel = str(_p.relative_to(REPO)).replace(os.sep, '/')
    src = _p.read_text(encoding='utf-8')
    if 'collapsed-left' not in src:
        continue
    scanned.append(rel)
    for m in re.finditer('collapsed-left', src):
        encl = _enclosing_fn(src, m.start())
        if encl not in allowed.get(rel, set()):
            unaccounted.append((rel, encl, src[max(0, m.start() - 70):m.start() + 40]))
check('B6 every collapsed-left site in webui/** is an accounted door',
      not unaccounted, unaccounted)
check('B6a the walk really reached the module that owns the class',
      'webui/assets/app/23-layout-boot.js' in scanned, scanned)
check('B6d the walk covered the whole tree, not a hand-picked file',
      len(list(Path(REPO, 'webui').rglob('*.js'))) > 40,
      len(list(Path(REPO, 'webui').rglob('*.js'))))
# a DIRECT mutation grep, independent of the scope walk: every site that actually
# toggles/adds/removes the class must belong to a resetting door.
MUTATORS = {'webui/assets/app/23-layout-boot.js':
            {'_restorePanes', 'toggleLeftPanel', 'revealActiveSession', '_toggleMobileDrawer'},
            'webui/assets/app/15-feed.js': {'openTab'}}
_mut_hits, _mut_bad = 0, []
for _p in sorted(Path(REPO, 'webui').rglob('*.js')):
    rel = str(_p.relative_to(REPO)).replace(os.sep, '/')
    src = _p.read_text(encoding='utf-8')
    for m in re.finditer('collapsed-left', src):
        # the statement around the hit, not just the literal first argument: the
        # overlay toggle passes the class through a ternary, and `contains(` is a read.
        _head = src[max(0, m.start() - 400):m.start()]
        _stmt = _head[max(_head.rfind(';'), _head.rfind('{')) + 1:]
        if not re.search(r'classList\s*\.\s*(?:toggle|add|remove)\s*\(', _stmt):
            continue
        _mut_hits += 1
        encl = _enclosing_fn(src, m.start())
        if encl not in MUTATORS.get(rel, set()):
            _mut_bad.append((rel, encl))
check('B6e every classList mutation of the class is an accountable door',
      _mut_hits >= 3 and not _mut_bad, (_mut_hits, _mut_bad))
# the read-only / boot-restore members must NOT show the panel behind our back
_bp = fn(BOOT, '_persistPanes')
check('B6b _persistPanes mutates NO class (pure read + persist)',
      bool(_bp) and not re.search(r'classList\s*\.\s*(?:toggle|add|remove)\s*\(', _bp), _bp)
_br = fn(BOOT, '_restorePanes')
check('B6b2 _restorePanes only re-applies the two persisted classes',
      bool(_br)
      and 'classList.toggle("collapsed-left", !!v.l)' in _br
      and 'classList.toggle("collapsed-right", !!v.r)' in _br
      and not re.search(r'classList\s*\.\s*(?:add|remove)\s*\(', _br)
      and len(re.findall(r'classList\s*\.\s*toggle\s*\(', _br)) == 2, _br)
# the tracker itself must be honest on a nested callback (anti-vacuity)
_probe = ('function outer(){ xs.forEach(() => { '
          'document.body.classList.toggle("collapsed-left"); }); }')
check('B6c the scope tracker blames the enclosing function, not the callback',
      _enclosing_fn(_probe, _probe.index('collapsed-left')) == 'outer',
      _enclosing_fn(_probe, _probe.index('collapsed-left')))

# `#sessions` is emptied in exactly ONE place: the render in _loadSessionsOnce.
clears = re.findall(r'box\.innerHTML\s*=\s*""', SESS)
check('B7 one place rebuilds #sessions', len(clears) == 1, len(clears))
load_once = fn(SESS, '_loadSessionsOnce')
check('B8 that clear lives in _loadSessionsOnce',
      bool(load_once) and 'box.innerHTML = "";' in load_once)

# --- 3. the render-failure contract stays as 97550aab010f pins it --------------
failfn = fn(SESS, '_sessionsLoadFailed')
check('C1 the error card and the retry stay in _sessionsLoadFailed',
      bool(failfn) and 'sessionErrorCard(error)' in failfn and 'setTimeout' in failfn, failfn)
check('C2 the auth rejection still skips the retry',
      bool(failfn)
      and failfn.find('/unauthorized|401|forbidden/i') != -1
      and failfn.find('_sessRetryN += 1') != -1
      and failfn.find('/unauthorized|401|forbidden/i') < failfn.find('_sessRetryN += 1'),
      failfn)
loads = fn(SESS, 'loadSessions')
check('C3 the coordinator still rejects (no catch clause swallowing it)',
      bool(loads)
      and not re.search(r'\bcatch\s*\(', _strip_js(loads))
      and '.catch(' not in _strip_js(loads), loads)
check('C4 the rebuild still clears before repainting',
      bool(load_once) and 'box.innerHTML = "";' in load_once, load_once[:200])

# --- 4. regression: the stepped fold itself is untouched ----------------------
step = fn(SESS, '_railLevelStep')
check('D1 step advances and ping-pongs',
      bool(step) and '_railLevel += _railLevelDir' in step
      and '_railLevelDir = -1' in step and '_railLevelDir = 1' in step, step)
check('D1b the bounds are 0 and 3',
      '_railLevel >= 3' in step and '_railLevel <= 0' in step, step)
# D2 drives the REAL JS: the function text is lifted out of the module and run by
# node against the two variables it owns, so a wrong body fails the pin (a Python
# re-implementation would pass on its own).
_node = shutil.which('node')
_seq = None
if _node and step:
    _js = ('let _railLevel = 0, _railLevelDir = 1;\n'
           'function _applyRailLevel() {}\n'
           'function _paintRailToggle() {}\n'
           'function _railLevelStep() ' + step +
           '\nconst seq = [_railLevel];\n'
           'for (let i = 0; i < 7; i++) seq.push(_railLevelStep());\n'
           'console.log(JSON.stringify(seq));\n')
    try:
        _r = subprocess.run([_node, '-e', _js], capture_output=True, text=True, timeout=30)
        if _r.returncode == 0 and _r.stdout.strip():
            _seq = json.loads(_r.stdout.strip().splitlines()[-1])
    except Exception as _e:
        _seq = None
if not _node:
    print('SKIP D2 (node not installed) — the JS sequence cannot be driven here')
else:
    check('D2 the REAL _railLevelStep ping-pongs 0,1,2,3,2,1,0,1 (run by node)',
          _seq == [0, 1, 2, 3, 2, 1, 0, 1], _seq)
apply_ = fn(SESS, '_applyRailLevel')
check('D3 the three container classes are painted from one variable',
      bool(apply_) and all(c in apply_ for c in ('"rail-lvl1"', '"rail-lvl2"', '"rail-lvl3"')), apply_)
check('D4 css lvl1 leaf / lvl2 rows / lvl3 groups',
      '#sessions.rail-lvl1 .sess:not(.boss)' in CSS
      and '#sessions.rail-lvl2 .sess' in CSS
      and '#sessions.rail-lvl3 .sgroup' in CSS)
check('D5 a re-render still reapplies the fold', '_applyRailLevel();' in SESS)
lab = fn(SESS, '_railLevelNextLabel')
check('D6 the labels still name every level',
      bool(lab) and all(s in lab for s in ('collapse sessions', 'collapse bosses',
                                           'collapse everything', 'expand sessions',
                                           'expand bosses', 'expand teams')))
# finding 5: _railLevelReset repaints the toggle, so that helper must survive a
# missing node (it runs before the rail exists on an early boot path).
pt = fn(BOOT, '_paintRailToggle')
check('D8 _paintRailToggle null-guards its target',
      bool(pt) and 'if (!b) return;' in pt, pt)
check('D7 the panel toggle css is unchanged',
      'body.collapsed-left [data-col="sessions"] { display: none; }' in CSS)

# --- 5. scope guard: A45 org-fold code is NOT part of this change -------------
for nm in ('_orgCollapsed', '_orgSetCollapsed', '_toggleOrgBoss', '_orgInfo'):
    check('E ' + nm + ' still present, not renamed', 'function ' + nm + '(' in SESS)

print(f"\n{sum(R)}/{len(R)} PASS")
sys.exit(0 if all(R) else 1)
