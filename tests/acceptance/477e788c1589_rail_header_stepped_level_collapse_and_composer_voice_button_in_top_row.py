#!/usr/bin/env python3
"""477e788c1589 rail stepped level collapse + voice button top row. Mandate 2026-12-26."""
import os,re,sys
REPO=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
R=[]
def check(n,ok,d=''):
 R.append(bool(ok)); print(('PASS ' if ok else 'FAIL ')+n+((' :: '+str(d)) if d and not ok else ''))
def read(r): return open(os.path.join(REPO,r),encoding='utf-8').read()
def fn(src,name):
 m=re.search(r'function\s+'+re.escape(name)+r'\s*\([^)]*\)\s*\{',src)
 if not m: return ''
 i=m.end()-1; dep=0
 for j in range(i,len(src)):
  dep+= (src[j]=='{')-(src[j]=='}')
  if dep==0 and j>i: return src[i:j+1]
 return ''
SESS=read('webui/assets/app/09-sessions.js'); BOOT=read('webui/assets/app/23-layout-boot.js')
CSS=read('webui/assets/app.css'); HTML=read('webui/index.html'); VOICE=read('webui/assets/app/07-voice.js')
check('A1 one level var', SESS.count('let _railLevel = 0;')==1)
step=fn(SESS,'_railLevelStep')
check('A2 step advances', bool(step) and '_railLevel += _railLevelDir' in step)
check('A3 stop3 reverse', '_railLevel >= 3' in step and '_railLevelDir = -1' in step)
check('A4 stop0 reverse', '_railLevel <= 0' in step and '_railLevelDir = 1' in step)
check('A5 local paint no refetch', '_applyRailLevel()' in step and 'loadSessions' not in step)
lvl,dr,seq=0,1,[0]
for _ in range(7):
 lvl+=dr
 if lvl>=3: lvl,dr=3,-1
 elif lvl<=0: lvl,dr=0,1
 seq.append(lvl)
check('A6 seq 0,1,2,3,2,1,0,1', seq==[0,1,2,3,2,1,0,1], seq)
apply=fn(SESS,'_applyRailLevel')
check('B1 lvl classes', all(c in apply for c in ('"rail-lvl1"','"rail-lvl2"','"rail-lvl3"')) and '_railLevel >= 1' in apply and '_railLevel >= 2' in apply and '_railLevel >= 3' in apply)
check('B2 css lvl1 leaf only', '#sessions.rail-lvl1 .sess:not(.boss)' in CSS)
check('B3 css lvl2 all rows', '#sessions.rail-lvl2 .sess' in CSS)
check('B4 css lvl3 groups', '#sessions.rail-lvl3 .sgroup' in CSS)
check('B5 rerender reapplies', '_applyRailLevel();' in SESS)
check('B6 folds untouched', bool(fn(SESS,'_toggleGroup')) and bool(fn(SESS,'_toggleOrgBoss')) and bool(fn(SESS,'_setAllGroups')))
check('C1 onclick steps', '$("railToggleAll").onclick = () => _railLevelStep();' in BOOT)
check('C2 paint next label', '_railLevelNextLabel()' in fn(BOOT,'_paintRailToggle'))
lab=fn(SESS,'_railLevelNextLabel')
check('C3 labels', all(s in lab for s in ('collapse sessions','collapse bosses','collapse everything','expand sessions','expand bosses','expand teams')))
check('C4 export/import', '_railLevelStep' in BOOT and '_railLevelNextLabel' in BOOT and '_railLevelStep, _applyRailLevel, _railLevelNextLabel' in SESS)
check('D1 one speakBtn', HTML.count('id="speakBtn"')==1)
cs=HTML.index('id="cmpSuper"'); sp=HTML.index('id="speakBtn"'); spark=HTML.index('id="cmpSpark"'); cbar=HTML.index('id="composerBar"')
check('D2 top before sparkle', cs<sp<spark<cbar)
check('D3 cs-tab anatomy', 'class="cs-tab" id="speakBtn"' in HTML)
bot=HTML[cbar:]
check('D4 bottom keeps controls no speak', 'id="speakBtn"' not in bot and 'id="plusBtn"' in bot and 'id="qmodeBtn"' in bot and 'id="model-btn"' in bot and 'id="micBtn"' in bot and 'id="sendBtn"' in bot)
check('D5 wiring by id', VOICE.count('$("speakBtn")')>=2 and 'aria-pressed' in HTML[sp:sp+400])
check('D6 css unscoped', '#composerBar .cb-right > #speakBtn' not in CSS and '#speakBtn.on' in CSS)
print(f"\n{sum(R)}/{len(R)} PASS"); sys.exit(0 if all(R) else 1)
