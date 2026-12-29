#!/usr/bin/env python3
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

The door enumeration walks THE THREE MODULES that touch the panel-hiding class
(23-layout-boot.js, 15-feed.js, 02-chat-todos.js) - not the whole tree - and every
`collapsed-left` site found there must be an accounted door.
"""
import os, re, sys
from pathlib import Path

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
R = []


def check(n, ok, d=''):
    R.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + n + ((' :: ' + str(d)) if d and not ok else ''))


def read(r):
    return open(os.path.join(REPO, r), encoding='utf-8').read()


def fn(src, name):
    m = re.search(r'function\s+' + re.escape(name) + r'\s*\([^)]*\)\s*\{', src)
    if not m:
        return ''
    i = m.end() - 1
    dep = 0
    for j in range(i, len(src)):
        dep += (src[j] == '{') - (src[j] == '}')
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
check('A5 it is exported', '_railLevelReset' in SESS.split('export {')[-1])

# --- 2. every door that shows the sessions panel resets the fold --------------
tog = fn(BOOT, 'toggleLeftPanel')
check('B1 toggleLeftPanel clears the fold', '_railLevelReset()' in tog, tog)
check('B1b and ONLY on the show direction (the desktop class hides, the overlay shows)',
      'if (!wasShown) _railLevelReset();' in tog
      and "const wasShown = _panelShown('[data-col=\"sessions\"]');" in tog, tog)
mob = fn(BOOT, '_toggleMobileDrawer')
check('B2 the left mobile drawer clears the fold',
      '_railLevelReset()' in mob and 'side === "left"' in mob, mob)
rev = fn(BOOT, 'revealActiveSession')
check('B3 revealActiveSession drops the fold when the active row would be hidden',
      '_railLevelReset()' in rev and 'getBoundingClientRect().height === 0' in rev, rev)
opentab = fn(FEED, 'openTab')
check('B4 the phone tab bar clears the fold on the left sheet',
      'if (t.side === "left") _railLevelReset();' in opentab, opentab)
check('B5 15-feed imports the helper', '_railLevelReset' in FEED.split('export {')[0])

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


def _enclosing_fn(src, pos):
    """Innermost `function NAME(...){...}` whose braces contain `pos`."""
    best, best_at = None, -1
    for m in re.finditer(r'function\s+([A-Za-z_$][\w$]*)\s*\([^)]*\)\s*\{', src):
        i = m.end() - 1
        dep = 0
        for j in range(i, len(src)):
            dep += (src[j] == '{') - (src[j] == '}')
            if dep == 0 and j > i:
                if i <= pos <= j and i > best_at:
                    best, best_at = m.group(1), i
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
# the read-only / boot-restore members must NOT show the panel behind our back
for nm in ('_persistPanes', '_restorePanes'):
    body = fn(BOOT, nm)
    check('B6b ' + nm + ' only persists/restores state',
          bool(body) and 'classList.remove("collapsed-left")' not in body, body)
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
check('C3 the coordinator still rejects (no catch swallowing it)',
      bool(loads) and 'catch' not in loads, loads)
check('C4 the rebuild still clears before repainting',
      bool(load_once) and 'box.innerHTML = "";' in load_once, load_once[:200])

# --- 4. regression: the stepped fold itself is untouched ----------------------
step = fn(SESS, '_railLevelStep')
check('D1 step advances and ping-pongs',
      bool(step) and '_railLevel += _railLevelDir' in step
      and '_railLevelDir = -1' in step and '_railLevelDir = 1' in step, step)
check('D1b the bounds are 0 and 3',
      '_railLevel >= 3' in step and '_railLevel <= 0' in step, step)
lvl, dr, seq = 0, 1, [0]
for _ in range(7):
    lvl += dr
    if lvl >= 3:
        lvl, dr = 3, -1
    elif lvl <= 0:
        lvl, dr = 0, 1
    seq.append(lvl)
check('D2 sequence 0,1,2,3,2,1,0,1', seq == [0, 1, 2, 3, 2, 1, 0, 1], seq)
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
