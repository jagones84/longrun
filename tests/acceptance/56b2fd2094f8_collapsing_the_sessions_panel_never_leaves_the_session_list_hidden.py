#!/usr/bin/env python3
"""56b2fd2094f8 — collapsing the sessions panel must never leave the session list
hidden.  (operator, 2026-12-27: "the collapse of the sessions panel can cause the
list of sessions to totally disappear.")

Measured root cause: the stepped rail fold (`_railLevel` / `_applyRailLevel`,
09-sessions.js) paints `rail-lvl1/2/3` on #sessions, and
`#sessions.rail-lvl2 .sess, #sessions.rail-lvl3 .sgroup { display:none !important }`
(app.css L746-748) hides EVERY row.  The fold is NOT reset when the panel is hidden
and shown again, so the panel toggle — a different gesture — comes back to a rail
whose whole list is invisible.  A collapse of the panel must clear the fold.

Second hole of the same class: `_loadSessionsOnce` clears #sessions with
`box.innerHTML = ""` BEFORE it rebuilds the groups.  A throw mid-render therefore
left the rail permanently empty with no card and no retry; the render is now covered
by the same error-card + self-retry path as a failed fetch.
"""
import os, re, sys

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

# --- 2. EVERY door that hides or shows the sessions panel resets the fold ------
tog = fn(BOOT, 'toggleLeftPanel')
check('B1 toggleLeftPanel clears the fold', '_railLevelReset()' in tog, tog)
mob = fn(BOOT, '_toggleMobileDrawer')
check('B2 the left mobile drawer clears the fold',
      '_railLevelReset()' in mob and 'side === "left"' in mob, mob)
rev = fn(BOOT, 'revealActiveSession')
check('B3 revealActiveSession clears the fold', '_railLevelReset()' in rev, rev)
opentab = fn(FEED, 'openTab')
check('B4 the phone tab bar clears the fold on the left sheet',
      '_railLevelReset()' in opentab, opentab)
check('B5 15-feed imports the helper', '_railLevelReset' in FEED.split('export {')[0])

# --- 3. a throw MID-RENDER must not leave a silent blank rail ------------------
load = fn(SESS, 'loadSessions')
check('C1 loadSessions catches a render throw', bool(re.search(r'catch\s*\(', load)), load)
check('C2 it routes to the error card + self-retry',
      '_sessionsLoadFailed(' in load, load)
check('C3 the rebuild still clears before repainting',
      'box.innerHTML = "";' in SESS)

# --- 4. regression: the stepped fold itself is untouched ----------------------
step = fn(SESS, '_railLevelStep')
check('D1 step advances and ping-pongs',
      '_railLevel += _railLevelDir' in step and '_railLevelDir = -1' in step
      and '_railLevelDir = 1' in step, step)
lvl, dr, seq = 0, 1, [0]
for _ in range(7):
    lvl += dr
    if lvl >= 3:
        lvl, dr = 3, -1
    elif lvl <= 0:
        lvl, dr = 0, 1
    seq.append(lvl)
check('D2 sequence 0,1,2,3,2,1,0,1', seq == [0, 1, 2, 3, 2, 1, 0, 1], seq)
apply = fn(SESS, '_applyRailLevel')
check('D3 the three container classes are painted from one variable',
      all(c in apply for c in ('"rail-lvl1"', '"rail-lvl2"', '"rail-lvl3"')), apply)
check('D4 css lvl1 leaf / lvl2 rows / lvl3 groups',
      '#sessions.rail-lvl1 .sess:not(.boss)' in CSS
      and '#sessions.rail-lvl2 .sess' in CSS
      and '#sessions.rail-lvl3 .sgroup' in CSS)
check('D5 a re-render still reapplies the fold', '_applyRailLevel();' in SESS)
lab = fn(SESS, '_railLevelNextLabel')
check('D6 the labels still name every level',
      all(s in lab for s in ('collapse sessions', 'collapse bosses', 'collapse everything',
                             'expand sessions', 'expand bosses', 'expand teams')))
check('D7 the panel toggle itself is unchanged in the css',
      'body.collapsed-left [data-col="sessions"] { display: none; }' in CSS)

print(f"\n{sum(R)}/{len(R)} PASS")
sys.exit(0 if all(R) else 1)
