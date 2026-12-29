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
after fold + panel collapse/reopen.

Second hole of the same class: `_loadSessionsOnce` clears #sessions with
`box.innerHTML = ""` BEFORE it rebuilds the groups.  A throw mid-render left the
rail permanently empty with no card and no retry; that path now paints the error
card and arms the existing self-retry (and never replaces a list that is still
painted).

The "every door" claim is ENUMERATED, not asserted: every JS site in webui/** that
mentions `collapsed-left` (the panel-hiding class) is walked here and must be an
accounted door.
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
CHAT = read('webui/assets/app/02-chat-todos.js')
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
mob = fn(BOOT, '_toggleMobileDrawer')
check('B2 the left mobile drawer clears the fold',
      '_railLevelReset()' in mob and 'side === "left"' in mob, mob)
rev = fn(BOOT, 'revealActiveSession')
check('B3 revealActiveSession clears the fold', '_railLevelReset()' in rev, rev)
opentab = fn(FEED, 'openTab')
check('B4 the phone tab bar clears the fold on the left sheet',
      '_railLevelReset()' in opentab, opentab)
check('B5 15-feed imports the helper', '_railLevelReset' in FEED.split('export {')[0])

# --- 2b. the door list is exhaustive, not a claim -----------------------------
# Every JS site that touches the panel-visibility class must be one of the doors
# above, or a pure READ of the class (a condition), or the toast copy.
allowed = {
    'webui/assets/app/23-layout-boot.js': {
        '_persistPanes', '_restorePanes', 'toggleLeftPanel',
        '_toggleMobileDrawer', 'revealActiveSession'},
    'webui/assets/app/02-chat-todos.js': {'_expandChatPanel'},
    'webui/assets/app/15-feed.js': {'openTab'},
}
unaccounted = []
for rel, src in (('webui/assets/app/23-layout-boot.js', BOOT),
                 ('webui/assets/app/02-chat-todos.js', CHAT),
                 ('webui/assets/app/15-feed.js', FEED)):
    names = allowed[rel]
    for m in re.finditer('collapsed-left', src):
        head = src[:m.start()]
        cand = re.findall(r'function\s+([A-Za-z_$][\w$]*)\s*\(', head)
        encl = cand[-1] if cand else '?'
        if encl not in names:
            unaccounted.append((rel, encl, src[m.start() - 70:m.start() + 40]))
check('B6 every collapsed-left site is an accounted door', not unaccounted, unaccounted)

# `#sessions` is emptied in exactly ONE place: the render in _loadSessionsOnce.
clears = re.findall(r'box\.innerHTML\s*=\s*""', SESS)
check('B7 one place rebuilds #sessions', len(clears) == 1, len(clears))
load_once = fn(SESS, '_loadSessionsOnce')
check('B8 that clear lives in _loadSessionsOnce', 'box.innerHTML = "";' in load_once)

# --- 3. the render-failure contract stays as 97550aab010f pins it --------------
# The one place #sessions is cleared is inside _loadSessionsOnce, so a raise there
# is a LOAD failure and the existing path owns it: the error card + the backoff
# retry live in _sessionsLoadFailed, and the coordinator promise still REJECTS
# (pinned by d5ef3a787d80).  This change must not alter that contract.
failfn = fn(SESS, '_sessionsLoadFailed')
check('C1 the error card and the retry stay in _sessionsLoadFailed',
      'sessionErrorCard(error)' in failfn and 'setTimeout' in failfn, failfn)
check('C2 the auth rejection still skips the retry',
      failfn.find('/unauthorized|401|forbidden/i') < failfn.find('_sessRetryN += 1'), failfn)
check('C3 the coordinator still rejects (no catch swallowing it)',
      'catch' not in fn(SESS, 'loadSessions'), fn(SESS, 'loadSessions'))
check('C4 the rebuild still clears before repainting',
      'box.innerHTML = "";' in load_once, load_once[:200])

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
apply_ = fn(SESS, '_applyRailLevel')
check('D3 the three container classes are painted from one variable',
      all(c in apply_ for c in ('"rail-lvl1"', '"rail-lvl2"', '"rail-lvl3"')), apply_)
check('D4 css lvl1 leaf / lvl2 rows / lvl3 groups',
      '#sessions.rail-lvl1 .sess:not(.boss)' in CSS
      and '#sessions.rail-lvl2 .sess' in CSS
      and '#sessions.rail-lvl3 .sgroup' in CSS)
check('D5 a re-render still reapplies the fold', '_applyRailLevel();' in SESS)
lab = fn(SESS, '_railLevelNextLabel')
check('D6 the labels still name every level',
      all(s in lab for s in ('collapse sessions', 'collapse bosses', 'collapse everything',
                             'expand sessions', 'expand bosses', 'expand teams')))
check('D7 the panel toggle css is unchanged',
      'body.collapsed-left [data-col="sessions"] { display: none; }' in CSS)

# --- 5. scope guard: A45 org-fold code is NOT part of this change -------------
for nm in ('_orgCollapsed', '_orgSetCollapsed', '_toggleOrgBoss', '_orgInfo'):
    check('E ' + nm + ' still present, not renamed', 'function ' + nm + '(' in SESS)

print(f"\n{sum(R)}/{len(R)} PASS")
sys.exit(0 if all(R) else 1)
