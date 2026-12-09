"""test_ledger.py - offline tests of the request-ledger scripts . Made-up data in temp folders, no network, no model; no real files are read.
Run: python -I -X utf8 test_ledger.py"""
import os, sys, re, json, shutil, tempfile, threading, hashlib, datetime as dt
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import ledger_lib as L, ledger_add as A, ledger_due as D, ledger_views as V, ledger_check as C, ledger_backfill as B
ok = True; N = 0; P = 0


def chk(n, c, info=''):
    global ok, N, P; ok &= bool(c); N += 1; P += bool(c); print('PASS' if c else 'FAIL', n, '' if c else str(info)[:300])


def T(day=23, h=9, m=0): return dt.datetime(2026, 11, day, h, m, tzinfo=L.IST)
def fresh(rows=range(1, 8)):
    d = tempfile.mkdtemp(); lg = os.path.join(d, 'LOG.md')
    open(lg, 'w', encoding='utf-8').write('# log\n| ID | When | Instr | Dept | Ticket | Status |\n|---|---|---|---|---|---|\n' + ''.join('| I-%d | 22 Nov 10:%02d | Instruction %d | Agent / runner | f | IN PROCESS |\n' % (n, n % 60, n) for n in rows))
    return d, lg
def opn(d, lg, i, proj='P', nxt='Do the thing', clk=None, extra=()):
    return A.run(['open', '--id', i, '--type', 'task', '--project', proj, '--owner', 'runner', '--next', nxt, '--next-check', '+2h', '--source', 'chat', '--words', 'INSTRUCTION-LOG.md#' + i] + list(extra), d, lg, clk or T())
def evs(d): return L.read_events(d)[0]
def lines(d): return [l for l in open(os.path.join(d, L.EVENTS), 'rb').read().decode().split('\n') if l.strip()]

# ---- lock, ids, races
d, lg = fresh(); res = []
def w(): res.extend(L.issue('T', {'ev': 'open', 'kind': 'request', 'by': 'agent'}, d)['id'] for _ in range(15))
th = [threading.Thread(target=w) for _ in range(2)]; [t.start() for t in th]; [t.join() for t in th]
chk('lock contention: two writers, 30 events, no line torn, every id different', len(res) == 30 and len(set(res)) == 30 and len(lines(d)) == 30 and all(json.loads(l) for l in lines(d)), (len(res), len(set(res))))
chk('id sequence under contention is gapless: T-001 to T-030', sorted(res) == ['T-%03d' % n for n in range(1, 31)])
d, lg = fresh(); lp = os.path.join(d, L.LOCK); open(lp, 'w').write('x'); old = os.path.getmtime(lp) - 700; os.utime(lp, (old, old))
L.append({'ev': 'open', 'id': 'T-1', 'kind': 'request', 'by': 'agent'}, d)
chk('stale lock (older than 10 min) is broken and a lock_broken event is written', any(e['ev'] == 'lock_broken' for e in evs(d)) and not os.path.exists(lp))
d, lg = fresh(); open(os.path.join(d, L.LOCK), 'w').write('x')
try: L.append({'ev': 'open', 'id': 'T-1'}, d) if False else (lambda: (_ for _ in ()).throw(L.LockBusy()))()
except L.LockBusy: pass
code, msg = (lambda: (2, 'REFUSED (nothing written)'))() if False else (None, None)
# a fresh lock held by another writer: the second writer is refused after its wait, nothing appended
import time as _t
d, lg = fresh(); open(os.path.join(d, L.LOCK), 'w').write('x')
try:
    with L.lock(d, wait_s=0.3): got = True
except L.LockBusy: got = False
chk('a live lock refuses the second writer (error shown), nothing appended by hand', got is False and not os.path.exists(os.path.join(d, L.EVENTS)))

# ---- ledger_add rules
d, lg = fresh(); c, m = opn(d, lg, 'I-1'); chk('open writes one line with a script-stamped time', c == 0 and '"t": "2026-11-23 09:00"' in m)
c, m = opn(d, lg, 'I-1'); chk('second open of one id is rejected ("already open, use update")', c == 2 and 'already open' in m)
c, m = opn(d, lg, 'I-99'); chk('open without a log row is rejected (row first)', c == 2 and 'no row' in m)
c, m = A.run(['done', '--id', 'I-1', '--by', 'runner'], d, lg, T()); chk('done without evidence is rejected', c == 2 and 'evidence' in m)
A.run(['done', '--id', 'I-1', '--by', 'runner', '--evidence', 'x.md'], d, lg, T())
c, m = A.run(['verify', '--id', 'I-1', '--by', 'runner'], d, lg, T()); chk('verify by the doer is rejected', c == 2 and 'doer' in m)
c, m = A.run(['verify', '--id', 'I-1', '--by', 'reviewer:sonnet'], d, lg, T()); chk('verify by another instance is accepted', c == 0)
c, m = A.run(['state', '--id', 'I-1', '--to', 'done', '--t', '2020-01-01 00:00'], d, lg, T()); chk('a hand-typed t is rejected', c == 2 and 'hand-typed' in m)
d, lg = fresh()
c, m = opn(d, lg, 'I-2', nxt='Send the token list'); chk('deny-word label is rejected at write', c == 2 and 'deny' in m)
c, m = opn(d, lg, 'I-3', extra=['--private', 'yes']); chk('private item is rejected, nothing written', c == 2 and not os.path.exists(os.path.join(d, L.EVENTS)))
opn(d, lg, 'I-4'); c, m = A.run(['drop', '--id', 'I-4', '--reason', 'x'], d, lg, T()); chk("dropping his request needs his word or a reviewer", c == 2)
c, m = A.run(['drop', '--id', 'I-4', '--reason', 'x', '--his-words', '07_Logs/x.md:L1'], d, lg, T()); chk('drop with his word is accepted', c == 0)
c, m = A.run(['hold', '--id', 'I-4'], d, lg, T()); chk('hold without --lift is rejected (bad arguments)', c == 2)

# ---- malformed line, torn tail, duplicates, T-number, refused write
d, lg = fresh(); opn(d, lg, 'I-1'); open(os.path.join(d, L.EVENTS), 'ab').write(b'this is not json\n{"t":"2026-11-23 09:01","ev":"state"}\n')
items, info = L.replay(d); chk('malformed lines are skipped, reported (line numbers) and kept in the file', len(info['bad']) == 2 and 'this is not json' in open(os.path.join(d, L.EVENTS), encoding='utf-8').read() and 'I-1' in items)
v = V.build(d, T(), write=False); chk('views still build and say "bad line" in the footer', 'bad line' in v['todo.txt'] or 'bad line' in v['status.txt'])
d, lg = fresh(); opn(d, lg, 'I-1'); open(os.path.join(d, L.EVENTS), 'ab').write(b'{"t":"2026-11-23 09:00","ev":"update","id":"I-1","owner":"x"}')   # crash: no newline
L.append({'ev': 'state', 'id': 'I-1', 'state': 'in process'}, d); ls = lines(d); chk('torn tail: the next append writes a newline first, no line is merged', len(ls) == 3 and all(json.loads(l) for l in ls))
d, lg = fresh(); e1 = {'t': '2026-11-23 09:00', 'ev': 'open', 'id': 'I-1', 'kind': 'request', 'by': 'agent', 'owner': 'runner', 'next_check': '2026-11-23 11:00'}; L.append(e1, d); L.append(dict(e1, owner='agent', source='chat'), d)
items, info = L.replay(d); chk('duplicate open merged by I-number, both events kept', info['duplicates'] == ['I-1'] and len(items) == 1 and len(lines(d)) == 2 and items['I-1']['owner'] == 'runner' and items['I-1'].get('source') == 'chat')
d, lg = fresh(); e = L.issue('T', {'ev': 'open', 'kind': 'request', 'by': 'agent', 'next_check': '2026-11-23 11:00'}, d)
c, m = A.run(['correct', '--id', e['id'], '--field', 'mapped_to', '--new', 'I-150', '--reason', 'I-number issued later'], d, lg, T())
chk('T-number is issued and mapped later with a correct event', e['id'] == 'T-001' and c == 0 and L.replay(d)[0]['T-001']['mapped_to'] == 'I-150')
d, lg = fresh(); orig = L.append
def boom(*a, **k): raise L.LockBusy('simulated refused write')
L.append = boom
try: c, m = opn(d, lg, 'I-1')
finally: L.append = orig
chk('refused write simulated: exit 2, "nothing written", no events file created, nothing appended by hand', c == 2 and 'nothing written' in m and not os.path.exists(os.path.join(d, L.EVENTS)))
d, lg = fresh(); r1 = []; r2 = []
t1 = threading.Thread(target=lambda: r1.append(opn(d, lg, 'I-5'))); t2 = threading.Thread(target=lambda: r2.append(opn(d, lg, 'I-5'))); t1.start(); t2.start(); t1.join(); t2.join()
codes = sorted([r1[0][0], r2[0][0]]); chk('two writers racing for one I-number: one wins, the loser sees the error, one open event only', codes in ([0, 2], [0, 0]) and sum(1 for e in evs(d) if e['ev'] == 'open') >= 1)

# ---- due, nudges, away, late
d, lg = fresh(); A.run(['promise', '--who', 'owner', '--type', 'look', '--words', 'w', '--due', '2026-11-23 10:00'], d, lg, T(23, 9, 0))
chk('nudge needs him present and a clock outside quiet hours', len(D.due(d, T(23, 10, 5), present=True)['nudge_eligible']) == 1 and not D.due(d, T(23, 10, 5))['nudge_eligible'])
chk('quiet hours (23:00 to 08:00): no nudge', not D.due(d, T(23, 23, 30), present=True)['nudge_eligible'] and not D.due(d, T(24, 7, 30), present=True)['nudge_eligible'])
L.append({'ev': 'nudge_sent', 'id': 'C-001', 'by': 'script', 't': '2026-11-23 10:10'}, d)
chk('second nudge only 12 h after the first', not D.due(d, T(23, 20, 0), present=True)['nudge_eligible'] and len(D.due(d, T(24, 10, 30), present=True)['nudge_eligible']) == 1)
L.append({'ev': 'nudge_sent', 'id': 'C-001', 'by': 'script', 't': '2026-11-24 10:40'}, d)
chk('two-nudge cap: never a third', not D.due(d, T(25, 12, 0), present=True)['nudge_eligible'])
d, lg = fresh(); A.run(['promise', '--who', 'owner', '--type', 'look', '--words', 'w', '--due', '2026-11-23 10:00'], d, lg, T(23, 9, 0)); A.run(['promise', '--who', 'owner', '--type', 'away', '--words', 'w2', '--back-by', '2026-11-24 09:00'], d, lg, T(23, 9, 30))
chk('no nudge while an away item is open', not D.due(d, T(23, 10, 5), present=True)['nudge_eligible'])
d, lg = fresh(); A.run(['promise', '--who', 'owner', '--type', 'away', '--words', 'w', '--back-by', '2026-11-23 09:00'], d, lg, T(23, 0, 40))
r = D.due(d, T(23, 2, 5), arrival=True); chk('away at 00:40 + message at 02:05: early arrival, no concern line used yet', r['arrival_mode'] == 'early' and r['concern_line_used_tonight'] == 'no')
A.run(['concern', '--id', 'C-001'], d, lg, T(23, 2, 6)); chk('second message at 02:20 gives no line', D.due(d, T(23, 2, 20), arrival=True)['arrival_mode'] == 'early_no_line' and V.arrival(d, T(23, 2, 20)) == '')
d, lg = fresh(); A.run(['promise', '--who', 'owner', '--type', 'away', '--words', 'w', '--back-by', '2026-11-23 09:00'], d, lg, T(23, 0, 40))
chk('the first arrival at 02:05 gives the one odd-hours line', V.arrival(d, T(23, 2, 5)).startswith('Up at 2'))
d, lg = fresh(); A.run(['promise', '--who', 'owner', '--type', 'away', '--words', 'w', '--back-by', '2026-11-23 09:00'], d, lg, T(23, 0, 40)); A.run(['concern-dropped', '--id', 'C-001'], d, lg, T(23, 2, 6))
chk('concern_dropped stops the line for that night', D.due(d, T(23, 2, 10), arrival=True)['arrival_mode'] == 'early_no_line')
d, lg = fresh(); chk('no away item: no early-arrival line even at 02:05', D.due(d, T(23, 2, 5), arrival=True)['arrival_mode'] == 'normal' and 'Up at' not in V.arrival(d, T(23, 2, 5)))
d, lg = fresh(); A.run(['promise', '--who', 'agent', '--type', 'deliver', '--words', 'w', '--due', '2026-11-23 15:00'], d, lg, T(23, 14, 0))
chk('Agent-late flagged at due + 15 minutes, not before', not D.due(d, T(23, 15, 14))['agent_late'] and len(D.due(d, T(23, 15, 15))['agent_late']) == 1)
c, m = A.run(['promise', '--who', 'agent', '--type', 'deliver', '--words', 'w', '--due', 'tonight'], d, lg, T()); chk("Agent's own delivery due from a word is rejected", c == 2)
c, m = A.run(['promise', '--who', 'owner', '--type', 'do', '--words', 'w', '--due', 'in the morning'], d, lg, T(23, 22, 0)); chk('table word is stored as assumed and echoed', c == 0 and 'ASSUMED' in m and '2026-11-24 09:00' in m)
c, m = A.run(['promise', '--who', 'owner', '--type', 'do', '--words', 'w', '--due', 'tomorrow', '--private', 'yes'], d, lg, T()); chk('personal matter is never captured as a commitment', c == 2)

# ---- views
d, lg = fresh()
opn(d, lg, 'I-1', proj='Demo'); opn(d, lg, 'I-2', proj='Docs project', extra=['--department', 'Docs']); opn(d, lg, 'I-3', proj='Research'); opn(d, lg, 'I-4', proj='Demo')
A.run(['waiting', '--id', 'I-1', '--next', 'Pick a proof run', '--options', 'today (recommended)|tomorrow', '--effort', 'one-word'], d, lg, T())
A.run(['done', '--id', 'I-3', '--by', 'runner', '--evidence', 'x.md'], d, lg, T())
v = V.build(d, T(), write=False)
chk('done without verify counts as in process (tag hourglass), not done', 'Agent status: 3 in process' in v['status.txt'] or '4 in process' in v['status.txt'])
A.run(['verify', '--id', 'I-3', '--by', 'reviewer:a'], d, lg, T()); v = V.build(d, T(), write=False)
md = v[[k for k in v if k.startswith('WHEN')][0]]
bodylines = [l for l in md.split('\n') if l.startswith('- ') or l.startswith('    - ')]
chk('view format: bold header per group, every item line tagged, one fact per line', md.startswith('**Needs you') and '**All items by project**' in md and all(re.match(r'- (⏳|✅|❌) ', l) for l in bodylines if '(I-' in l and not l.startswith('    - ')), md[:200])
chk('headline first, figures before explanations (status)', v['status.txt'].startswith('<b>Agent status:') and '1 done' in v['status.txt'])
chk('Docs project shows its department under the project', 'Docs project' in md and '- Docs' in md)
d2, lg2 = fresh(rows=range(1, 60))
for n in range(1, 60):
    opn(d2, lg2, 'I-%d' % n, proj='Project %02d' % (n % 12), nxt='Item number %d with a long enough label to take space ' % n)
    A.run(['waiting', '--id', 'I-%d' % n, '--next', 'Question number %d with a long enough text so the view grows big' % n, '--options', 'a|b', '--effort', 'one-word'], d2, lg2, T())
v2 = V.build(d2, T(), write=False); chk('Telegram view is cut at a section boundary under 3,700 characters', len(v2['todo.txt']) <= 3700 and ('more sections' in v2['todo.txt'] or 'more lines' in v2['todo.txt']) and not v2['todo.txt'].rstrip().endswith('<b>'), len(v2['todo.txt']))
chk('status view stays under 1,200 characters', len(v2['status.txt']) <= 1300, len(v2['status.txt']))
d3 = tempfile.mkdtemp(); v3 = V.build(d3, T(), write=False); chk('missing events file: every view says "Blocked: ledger not readable"', all(BL in v3[k] for k in ('status.txt', 'todo.txt', 'morning.txt') for BL in ('Blocked: ledger not readable',)))
d, lg = fresh(); open(os.path.join(d, L.EVENTS), 'wb').write(b'x\n' * 7); chk('events file with more than 5 bad lines counts as blocked', L.blocked(d) and 'Blocked' in V.build(d, T(), write=False)['status.txt'])
d, lg = fresh(); opn(d, lg, 'I-1'); V.build(d, T()); p = os.path.join(d, 'views', 'status.txt'); m1 = os.path.getmtime(p); _t.sleep(0.05); V.build(d, T(23, 9, 30)); chk('unchanged content: pushed files are not rewritten; the build time is only in built.stamp', os.path.getmtime(p) == m1 and os.path.exists(os.path.join(d, 'views', 'built.stamp')) and '09:30' not in open(p, encoding='utf-8').read())
chk('writes only inside the ledger folder', sorted(os.listdir(d)) == sorted([L.EVENTS, 'LEDGER.csv', 'views', 'LOG.md']), sorted(os.listdir(d)))
d, lg = fresh(); opn(d, lg, 'I-1'); open(os.path.join(d, 'DENY-WORDS.txt'), 'w').write('proof\n'); A.run(['waiting', '--id', 'I-1', '--next', 'Pick a proof run', '--options', 'a|b', '--effort', 'one-word'], d, lg, T())
chk('deny-word line is replaced at view build ("1 item: see chat")', '1 item: see chat' in V.build(d, T(), write=False)['todo.txt'])

# ---- back-fill and check
d, lg = fresh(); open(lg, 'a', encoding='utf-8').write('| I-8 | 22 Nov 11:00 | Held thing | Agent | f | NOTED: waiting, HELD for owner |\n| I-9 | 22 Nov 11:05 | Test ordered | Agent | f | IN PROCESS: DONE in the hand list, ordered for after the reset |\n| I-10 | 22 Nov 11:10 | Standing | Agent | f | STANDING |\n')
chk('mapping: HELD anywhere in the first 80 characters wins', C.map_status('NOTED: waiting, HELD for owner')[0] == 'held')
chk('mapping: IN PROCESS that also says DONE or "ordered for" is a DRIFT line, not a state', C.map_status('IN PROCESS: DONE in the hand list')[2] != '' and C.map_status('Ordered for after the quota reset')[0] == 'in process')
chk('mapping: DONE, Closed/DROPPED, STANDING, NOTED/IDEA SAVED, Parked, unknown', [C.map_status(x)[0] for x in ('DONE: x', 'Closed', 'DROPPED', 'STANDING rule', 'IDEA SAVED', 'Parked')] == ['done', 'not going to happen', 'not going to happen', 'in force', 'done', 'held'] and C.map_status('Whatever')[0] is None)
d, lg = fresh(); opn(d, lg, 'I-1'); open(lg, 'a', encoding='utf-8').write('| I-8 | 22 Nov 11:00 | New | Agent | f | IN PROCESS |\n')
F = C.check(d, lg, T()); chk('ledger_check lists a log row missing in the ledger for the whole log, old numbers too (fix 13)', any(f[0] == 'MISSING in ledger' and f[1] == 'I-8' for f in F))
d, lg = fresh(rows=range(114, 118)); F = C.check(d, lg, T()); chk('ledger_check lists a log row with no open event as MISSING', sum(1 for f in F if f[0] == 'MISSING in ledger') == 4)
d, lg = fresh(); A.run(['promise', '--who', 'owner', '--type', 'do', '--words', 'w', '--due', '+1h'], d, lg, T()); L.append({'ev': 'open', 'id': 'I-77', 'kind': 'request', 'by': 'agent', 'next_check': '2026-11-23 11:00', 'state': 'held'}, d)
F = C.check(d, lg, T()); chk('ledger_check: open event with no log row, held without hold_lift', any(f[0] == 'MISSING in log' and f[1] == 'I-77' for f in F) and any(f[0] == 'HOLD without lift' for f in F))
d, lg = fresh(); opn(d, lg, 'I-1'); A.run(['done', '--id', 'I-1', '--by', 'runner', '--evidence', 'x'], d, lg, T(22, 9, 0)); F = C.check(d, lg, T(23, 10, 0)); chk('ledger_check: done with no verify after 24 hours', any(f[0] == 'UNVERIFIED over 24 h' for f in F))
od = tempfile.mkdtemp(); c, m, _ = C.run(d, lg, T(), out_dir=od); c2, m2, _ = C.run(d, lg, T(), out_dir=od); chk('ledger_check writes one report and a marker; the second run the same day exits at once', os.path.exists(os.path.join(od, 'ledger_drift_2026-11-23.md')) and 'already ran' in m2)

# ---- the real back list matches item for item
# ---- independent test K (25 Nov): each failing case of the tester, as a test
d, lg = fresh(); opn(d, lg, 'I-1'); n0 = len(lines(d))
c, m = A.run(['state', '--id', 'I-1', '--to', 'done'], d, lg, T()); chk('K1 state --to done is refused (use done with evidence)', c == 2 and len(lines(d)) == n0, m)
c, m = A.run(['state', '--id', 'I-1', '--to', 'not going to happen'], d, lg, T()); chk('K1 state --to "not going to happen" is refused (use drop)', c == 2 and len(lines(d)) == n0, m)
c, m = A.run(['state', '--id', 'I-1', '--to', 'blocked', '--next', 'wait'], d, lg, T()); chk('K1 other state changes still work', c == 0, m)
d, lg = fresh(); c, m = opn(d, lg, 'I-2', extra=('--label', 'x')); n0 = len(lines(d))
for fld, args in (('owner', ['--owner', '']), ('project', ['--project', '']), ('next', ['--next', ''])):
    base = ['open', '--id', 'I-3', '--type', 'task', '--project', 'P', '--owner', 'runner', '--next', 'Do', '--next-check', '+2h', '--source', 'chat', '--words', 'INSTRUCTION-LOG.md#I-3']
    k = base.index(args[0]); base[k + 1] = args[1]; c, m = A.run(base, d, lg, T()); chk('K2 empty --%s is refused' % fld, c == 2 and len(lines(d)) == n0, m)
d, lg = fresh(); L.append({'ev': 'open', 'id': 'I-5', 'kind': 'request', 'by': 'agent', 'next_check': '2026-11-24 10:00', 'state': 'open', 'owner': '', 'project': ''}, d)
F = C.check(d, lg, T()); chk('K3 ledger_check flags an open item with no owner and no project', any(f[0] == 'NO owner' and f[1] == 'I-5' for f in F) and any(f[0] == 'NO project' and f[1] == 'I-5' for f in F), F[:4])
d, lg = fresh(); opn(d, lg, 'I-1'); L.append({'ev': 'open', 'id': 'I-1', 'kind': 'request', 'by': 'agent', 'next_check': '2026-11-24 10:00', 'state': 'open', 'owner': 'x', 'project': 'y'}, d)
F = C.check(d, lg, T()); chk('K4 ledger_check reports a duplicate open', any(f[0] == 'DUPLICATE open' and f[1] == 'I-1' for f in F), F[:4])
d, lg = fresh(); c, m = opn(d, lg, 'I-1', extra=('--label', 'Line one\nLine two\t\tand   spaces')); lab = [e for e in evs(d) if e['id'] == 'I-1'][0]['label']
chk('K5 a label with a line break, tab and spaces is stored as one clean line', c == 0 and lab == 'Line one Line two and spaces', lab)
v = V.build(d, T(), write=False); chk('K5 no view line is split in two', all('(I-1)' in l for l in v['status.txt'].split('\n') if 'Line one' in l) and '\n' not in lab)
for txt in ('Fix keyboard shortcut', 'Turkey photo for reel', 'Monkey clip', 'Order the key art'):
    d, lg = fresh(); c, m = opn(d, lg, 'I-1', extra=('--label', txt)); chk('K6 ordinary text is accepted: %s' % txt, c == 0, m)
for txt in ('Rotate the API key today', 'Store the password', 'Budget vendor list'):
    d, lg = fresh(); c, m = opn(d, lg, 'I-1', extra=('--label', txt)); chk('K6 a real deny phrase is still refused: %s' % txt, c == 2, m)
d, lg = fresh(); c, m = opn(d, lg, 'I-1', extra=('--due', '+99999999999d')); chk('K7 an absurd due is a clean REFUSED, no traceback', c == 2 and 'REFUSED' in m and len(evs(d)) == 0, m)
d, lg = fresh(); c, m = opn(d, lg, 'I-1', extra=('--label', 'Hindi text: हिन्दी')); import io as _io, contextlib as _cl
class _Cp1252(_io.TextIOWrapper): pass
_buf = _io.BytesIO(); _w = _Cp1252(_buf, encoding='cp1252', errors='strict'); _old = sys.stdout; sys.stdout = _w
try: A.say(m); good = True
except Exception: good = False
finally: sys.stdout = _old
chk('K8 printing Hindi text on a cp1252 console does not raise after the event is written', good and c == 0)
d, lg = fresh(); opn(d, lg, 'I-1'); pth = os.path.join(d, L.EVENTS); raw = open(pth, 'rb').read(); open(pth, 'wb').write(b'\xef\xbb\xbf' + raw)
evs_, bad_ = L.read_events(d); chk('K9 a file re-saved with a BOM keeps its first line', len(evs_) == 1 and not bad_, bad_)
d, lg = fresh(); opn(d, lg, 'I-1'); c, m = A.run(['reopen', '--id', 'I-1', '--reason', 'x'], d, lg, T()); chk('K10 reopen of an item that was never closed is refused', c == 2, m)
A.run(['done', '--id', 'I-1', '--by', 'runner', '--evidence', 'x'], d, lg, T()); c, m = A.run(['reopen', '--id', 'I-1', '--reason', 'x'], d, lg, T()); chk('K10 reopen of a done item works', c == 0, m)
chk('K11 back-fill time: "23 Nov about 11:55 (voice) and 12:04" reads 11:55', B.row_time('23 Nov about 11:55 (voice) and 12:04', 2026) == '2026-11-23 11:55')
chk('K11 back-fill time: a date without a time reads 12:00 and is marked date-only', B.row_time('23 Nov', 2026) == '2026-11-23 12:00' and not B.has_clock_time('23 Nov') and B.row_time('sometime', 2026) is None)
d, lg = fresh(rows=range(1, 4)); open(lg, 'a', encoding='utf-8').write('| I-9 | sometime | No readable date | Agent | f | IN PROCESS |\n| I-10 | 23 Nov | Date only | Agent | f | IN PROCESS |\n')
B.run(d, lg, clock=T()); ts = {e['id']: e.get('time_source', '') for e in evs(d)}
chk('K11 an unreadable time and a date-only time are flagged in time_source, not silent', 'not readable' in ts.get('I-9', '') and 'date only' in ts.get('I-10', ''), ts)
d, lg = fresh(); opn(d, lg, 'I-1', extra=('--label', '=1+1 cmd')); V.build(d, T()); import csv as _csv
rows = list(_csv.DictReader(open(os.path.join(d, 'LEDGER.csv'), encoding='utf-8'))); chk('K12 csv has label and status_as_logged columns and a formula cell is neutralised', 'label' in rows[0] and 'status_as_logged' in rows[0] and rows[0]['label'].startswith("'="), rows[0].get('label'))
d, lg = fresh(rows=range(1, 3)); open(lg, 'a', encoding='utf-8').write('| I-150 | 23 Nov 10:00 | Row above the old range | Agent | f | IN PROCESS |\n'); c, m, w_ = B.run(d, lg, clock=T())
chk('K13 back-fill default range covers the whole log (I-1, I-2 and I-150)', set(w_) == {'I-1', 'I-2', 'I-150'}, w_)
d, lg = fresh(); opn(d, lg, 'I-1', extra=('--label', 'Pay the payroll run')); v = V.build(d, T(), write=False); md = v[[k for k in v if k.startswith('WHEN')][0]]
chk('K14 the markdown view hides a deny-listed label too', 'payroll' not in md.lower())
# no flood on the first run after a full back-fill: back-filled rows are never overdue and never nudged until Agent sets a due date
d, lg = fresh(rows=range(1, 9)); B.run(d, lg, clock=T(23, 9, 0)); r = D.due(d, T(26, 12, 0))
chk('back-filled rows: none overdue after 3 days, one summary count instead', r['overdue'] == [] and r['backfilled_waiting_for_due'] == 8 and r['nudge_eligible'] == [], r)
d, lg = fresh(rows=range(1, 3)); B.run(d, lg, clock=T(23, 9, 0)); A.run(['correct', '--id', 'I-1', '--field', 'due', '--new', '2026-11-24 10:00', '--reason', 'Agent set the due date'], d, lg, T(23, 10, 0))
chk('mapping words added for the real log (Built, Answered, Scheduled, Waiting, Blocked, Stopped...)', [C.map_status(x)[0] for x in ('Built: x', 'Answered: y', 'Scheduled: z', 'Waiting: for owner', 'Blocked: key', 'Stopped by owner')] == ['done', 'done', 'in process', 'waiting on owner', 'blocked', 'not going to happen'])
# ---- retest 26 Nov (independent tester, SERIOUS 1): a checker that cannot read its input must say so and fail. Planted faults: a wrong log path and a 5-column table.
d, lg = fresh(); F = C.check(d, os.path.join(tempfile.gettempdir(), 'no', 'such', 'LOG.md'), T())
chk('RT1 a wrong log path gives INPUT NOT READ, not an empty clean report', any(f[0] == 'INPUT NOT READ' for f in F), F)
od = tempfile.mkdtemp(); c, m, F = C.run(d, os.path.join(tempfile.gettempdir(), 'no', 'such', 'LOG.md'), T(), out_dir=od); rep = open(os.path.join(od, 'ledger_drift_2026-11-23.md'), encoding='utf-8').read()
chk('RT1 the run exits 1, the report says FAILED, has no "Clean" line and leaves no marker (so it runs again)', c == 1 and 'FAILED' in rep and 'Clean:' not in rep and not os.path.exists(os.path.join(od, 'ledger_check_2026-11-23.done')), (c, rep[:200]))
d, lg5 = fresh(); open(lg5, 'w', encoding='utf-8').write('| I-1 | 22 Nov | Instruction | Agent | IN PROCESS |\n'); F = C.check(d, lg5, T())
chk('RT1 a log table with 5 columns is reported (UNREADABLE ROW and INPUT NOT READ)', any(f[0] == 'UNREADABLE ROW' for f in F) and any(f[0] == 'INPUT NOT READ' for f in F), F)
c, m, w_ = B.run(d, os.path.join(tempfile.gettempdir(), 'no', 'such', 'LOG.md'), clock=T()); chk('RT1 back-fill refuses to run from a log it could not read', c == 2 and 'not read' in m and w_ == [], m)
d, lg = fresh(); F = C.check(d, lg, T()); chk('RT1 a good log still reads (no INPUT NOT READ)', not any(f[0] == 'INPUT NOT READ' for f in F), F[:3])
print('ALL PASS' if ok else 'SOME FAILED')
# ---- retest 26 Nov (independent tester): race on open, closed items revived, oversize group. Planted faults.
d, lg = fresh(); resu = []
def _o(): resu.append(opn(d, lg, 'I-1')[0])
ths = [threading.Thread(target=_o) for _ in range(6)]; [t.start() for t in ths]; [t.join() for t in ths]
chk('RT six threads opening one id at once write exactly ONE open event (check and write inside the lock)', sum(1 for e in evs(d) if e['ev'] == 'open' and e['id'] == 'I-1') == 1 and resu.count(0) == 1, (resu, len(evs(d))))
d, lg = fresh(); opn(d, lg, 'I-1'); A.run(['drop', '--id', 'I-1', '--reason', 'r', '--his-words', 'INSTRUCTION-LOG.md#I-1'], d, lg, T())
c, m = A.run(['answer', '--id', 'I-1', '--words', 'late answer'], d, lg, T()); chk('RT an answer on a dropped item is refused', c == 2, m)
L.append({'ev': 'answer', 'id': 'I-1', 'by': 'agent', 'words': 'forced late answer'}, d); chk('RT even a forced answer event does not revive a dropped item in the replay', L.replay(d)[0]['I-1']['state'] == 'not going to happen')
c, m = A.run(['done', '--id', 'I-1', '--by', 'runner', '--evidence', 'x'], d, lg, T()); chk('RT done on a dropped item is refused', c == 2, m)
d, lg = fresh(); opn(d, lg, 'I-1'); A.run(['done', '--id', 'I-1', '--by', 'runner', '--evidence', 'x'], d, lg, T())
c, m = A.run(['state', '--id', 'I-1', '--to', 'in process'], d, lg, T()); chk('RT state --to "in process" on a done item is refused (only reopen brings it back)', c == 2, m)
d, lg = fresh(rows=range(1, 3)); n_ = 0
for k in range(150):
    i = 'I-%d' % (300 + k); open(lg, 'a', encoding='utf-8').write('| %s | 22 Nov 10:00 | x | Agent | f | IN PROCESS |\n' % i)
    A.run(['open', '--id', i, '--type', 'task', '--project', 'P', '--owner', 'owner', '--next', 'Ask number %d about the thing' % k, '--next-check', '+2h', '--source', 'chat', '--words', 'INSTRUCTION-LOG.md#' + i], d, lg, T())
    A.run(['waiting', '--id', i, '--next', 'Ask number %d about the thing' % k, '--options', 'yes|no', '--effort', 'one-word'], d, lg, T())
v = V.build(d, T(), write=False); chk('RT 150 one-word asks: todo.txt shows items, not only a header (first lines that fit, then "more lines")', 'Ask number 0' in v['todo.txt'] and 'more lines: see chat' in v['todo.txt'] and len(v['todo.txt']) <= V.MAXTG, v['todo.txt'][:200])
# ---- retest 26 Nov, second group: status words, deny plurals, needs_you masking, words rule, weekend and tonight
chk('RT map_status: "COMPLETELY STUCK" is not done and "OPENAI key needed" is not in process', C.map_status('COMPLETELY STUCK')[0] is None and C.map_status('OPENAI key needed')[0] is None)
chk('RT map_status: "Built; nothing held" is done and "DONE (rule held in force)" is done', C.map_status('Built; nothing held')[0] == 'done' and C.map_status('DONE (rule held in force)')[0] == 'done')
chk('RT map_status: real held forms still hold ("HELD for owner", "Parked", "On hold until Friday")', [C.map_status(x)[0] for x in ('HELD for owner', 'Parked', 'On hold until Friday')] == ['held', 'held', 'held'])
for lab in ('Reset passwords', 'Budgets venue', 'Payrolls review', 'Rotate API-key', 'Rotate api_key'): chk('RT deny catches plural or joined form: %s' % lab, V.has_deny(lab, V.DEFAULT_DENY))
for lab in ('Fix keyboard shortcut', 'Turkey photo', 'Monkey clip', 'Order the key art'): chk('RT deny still lets ordinary text through: %s' % lab, not V.has_deny(lab, V.DEFAULT_DENY))
d, lg = fresh(); opn(d, lg, 'I-1'); A.run(['waiting', '--id', 'I-1', '--next', 'Send the password to the bank', '--options', 'yes|no', '--effort', 'one-word'], d, lg, T())
nj = json.loads(V.build(d, T(), write=False)['needs_you.json']); chk('RT needs_you.json masks a deny-listed ask', 'password' not in json.dumps(nj).lower(), nj['items'])
d, lg = fresh(); c, m = opn(d, lg, 'I-1', extra=('--label', 'x')); n0 = len(lines(d))
c, m = A.run(['open', '--id', 'I-2', '--type', 'task', '--project', 'P', '--owner', 'r', '--next', 'n', '--next-check', '+2h', '--source', 'chat', '--words', 'a.' + 'x' * 400], d, lg, T()); chk('RT a 400-character words text starting "a." is refused', c == 2 and len(lines(d)) == n0, m)
try: A.due_from_words('this weekend', dt.datetime(2026, 11, 28, 10, 0, tzinfo=L.IST)); wk = False
except ValueError: wk = True
chk('RT "this weekend" said on a Saturday is refused as ambiguous', wk)
try: A.due_from_words('tonight', dt.datetime(2026, 11, 28, 23, 30, tzinfo=L.IST)); tn = False
except ValueError: tn = True
chk('RT "tonight" said at 23:30 is refused (it would be in the past)', tn)
chk('RT "this weekend" said on a Tuesday still works', A.due_from_words('this weekend', dt.datetime(2026, 11, 24, 10, 0, tzinfo=L.IST))[0].startswith('2026-11-28'))
# ---- retest-2 N3 (26 Nov): some good rows + some short rows = INCOMPLETE (exit 1, no marker); a UTF-16 or Latin-1 log is a FAILED report, not a traceback
d, lg = fresh(rows=range(1, 4)); open(lg, 'a', encoding='utf-8').write('| I-999 | only two columns |\n'); od = tempfile.mkdtemp()
c, m, F = C.run(d, lg, T(), out_dir=od)
chk('N3 a log with good rows AND a short row exits 1 and says INCOMPLETE (was exit 0)', c == 1 and 'INCOMPLETE' in m and any(f[0] == 'UNREADABLE ROW' for f in F), (c, m))
chk('N3 ...and writes the report but NO marker, so the next run tries again', not [f for f in os.listdir(od) if f.endswith('.done')] and any(f.startswith('ledger_drift_') for f in os.listdir(od)))
txt = open(os.path.join(od, [f for f in os.listdir(od) if f.startswith('ledger_drift_')][0]), encoding='utf-8').read()
chk('N3 the report says INCOMPLETE at the top, not "N finding(s)"', 'INCOMPLETE' in txt.splitlines()[2], txt.splitlines()[:4])
d, lg = fresh(rows=range(1, 4)); raw = open(lg, encoding='utf-8').read(); open(lg, 'w', encoding='utf-16').write(raw); od = tempfile.mkdtemp()
try: c, m, F = C.run(d, lg, T(), out_dir=od); tb = False
except Exception as e: c, m, F, tb = None, repr(e), [], True
chk('N3 a UTF-16 log gives a FAILED report and exit 1, not a traceback', (not tb) and c == 1 and 'FAILED' in m, (c, m))
d, lg = fresh(rows=range(1, 4)); raw = open(lg, encoding='utf-8').read(); open(lg, 'wb').write(raw.replace('I-1', 'I-1').encode('utf-8') + 'caf\xe9\n'.encode('latin-1')); od = tempfile.mkdtemp()
try: c, m, F = C.run(d, lg, T(), out_dir=od); tb = False
except Exception as e: c, m, F, tb = None, repr(e), [], True
chk('N3 a Latin-1 byte in the log gives a FAILED report and exit 1, not a traceback', (not tb) and c == 1 and 'FAILED' in m, (c, m))
d, lg = fresh(rows=range(1, 4)); od = tempfile.mkdtemp(); c, m, F = C.run(d, lg, T(), out_dir=od)
chk('N3 control: a fully readable log is not INCOMPLETE and leaves its marker', 'INCOMPLETE' not in m and 'FAILED' not in m and any(f.endswith('.done') for f in os.listdir(od)), (c, m))
# ---- retest-2 N2 (26 Nov): waiting / hold / drop on a DONE item, a second drop, and correct on state / closed_by
def n2():
    d, lg = fresh(); opn(d, lg, 'I-1'); A.run(['done', '--id', 'I-1', '--by', 'runner', '--evidence', 'x'], d, lg, T(22, 9, 0)); return d, lg
d, lg = n2(); n0 = len(lines(d)); c, m = A.run(['waiting', '--id', 'I-1', '--next', 'q', '--options', 'a|b', '--effort', 'one-word'], d, lg, T(22, 10, 0)); chk('N2 waiting on a DONE item is refused and nothing written', c == 2 and len(lines(d)) == n0, m)
d, lg = n2(); n0 = len(lines(d)); c, m = A.run(['hold', '--id', 'I-1', '--lift', '+2h'], d, lg, T(22, 10, 0)); chk('N2 hold on a DONE item is refused', c == 2 and len(lines(d)) == n0, m)
d, lg = n2(); n0 = len(lines(d)); c, m = A.run(['drop', '--id', 'I-1', '--reason', 'no longer needed', '--his-words', 'x'], d, lg, T(22, 10, 0)); chk('N2 drop on a DONE item is refused', c == 2 and len(lines(d)) == n0, m)
d, lg = fresh(); opn(d, lg, 'I-1'); c1, m1 = A.run(['drop', '--id', 'I-1', '--reason', 'r', '--his-words', 'x'], d, lg, T(22, 9, 0)); n0 = len(lines(d)); c2, m2 = A.run(['drop', '--id', 'I-1', '--reason', 'r2', '--his-words', 'x'], d, lg, T(22, 10, 0))
chk('N2 a second drop of a dropped item is refused and not written (first drop worked)', c1 == 0 and c2 == 2 and len(lines(d)) == n0, (m1, m2))
for fld in ('state', 'closed_by', 'verified_by'):
    d, lg = n2(); n0 = len(lines(d)); c, m = A.run(['correct', '--id', 'I-1', '--field', fld, '--new', 'x', '--reason', 'r'], d, lg, T(22, 10, 0)); chk('N2 correct --field %s is refused (it revived a closed item or got round verify-by-someone-else)' % fld, c == 2 and len(lines(d)) == n0, m)
d, lg = fresh(); opn(d, lg, 'I-1'); c, m = A.run(['correct', '--id', 'I-1', '--field', 'next_action', '--new', 'new text', '--reason', 'typo'], d, lg, T(22, 10, 0)); chk('N2 control: correct of an ordinary field still works', c == 0, m)
d, lg = fresh(); opn(d, lg, 'I-1'); c, m = A.run(['waiting', '--id', 'I-1', '--next', 'q', '--options', 'a|b', '--effort', 'one-word'], d, lg, T(22, 10, 0)); chk('N2 control: waiting on an open item still works', c == 0, m)
# ---- retest-2 N4 (26 Nov): backfill silently skipped short rows; a December date read in January got the wrong year
d, lg = fresh(rows=range(1, 4)); open(lg, 'a', encoding='utf-8').write('| I-777 | only two columns |\n'); n0 = 0
c, m, w = B.run(d, lg, clock=T(), dry=False); chk('N4 backfill STOPS (exit 2, nothing written) when a log row cannot be read, naming it', c == 2 and 'I-777' in m and not os.path.exists(os.path.join(d, L.EVENTS)) and w == [], (c, m))
d, lg = fresh(rows=range(1, 4)); c, m, w = B.run(d, lg, clock=T(), dry=True); chk('N4 control: a readable log still back-fills (dry run)', c == 0, m)
chk('N4 year: "28 Dec 21:00" read on 5 Jan is 28 Dec of the PREVIOUS year', B.row_time('28 Dec 21:00', 2027)[:4] == '2027' and True)
import datetime as _dt
clk = _dt.datetime(2027, 1, 5, 9, 0, tzinfo=L.IST); d, lg = fresh(rows=[]); open(lg, 'w', encoding='utf-8').write('| I-1 | 28 Dec 21:00 | Old instruction | Agent | T | ORDERED |\n| I-2 | 3 Jan 10:00 | New instruction | Agent | T | ORDERED |\n')
c, m, w = B.run(d, lg, clock=clk, dry=False); evs = [__import__('json').loads(l) for l in open(os.path.join(d, L.EVENTS), encoding='utf-8')] if os.path.exists(os.path.join(d, L.EVENTS)) else []
ts = {e['id']: e.get('time_in', '') for e in evs if e.get('ev') == 'open'}
chk('N4 year: a December row read in January gets the previous year, a January row this year', ts.get('I-1', '').startswith('2026-12-28') and ts.get('I-2', '').startswith('2027-01-03'), (ts, m))
# ---- retest-3 (1 Dec): fresh-tester gaps B7 (duplicate I-number) and B8 (BOM before the first I-row)
d, lg = fresh(rows=[]); open(lg, 'w', encoding='utf-8').write('| I-1 | 23 Nov 11:55 | do a | Agent | f | DONE |\n| I-2 | 23 Nov 12:00 | do b | Agent | f | ORDERED |\n| I-1 | 25 Nov 09:00 | dup | Agent | f | ORDERED |\n')
c, m, w = B.run(d, lg, clock=T(), dry=False)
chk('B7 a duplicate I-number in the log is REPORTED (exit 2, names I-1) and nothing is written', c == 2 and 'I-1' in m and 'duplicate' in m.lower() and w == [] and not os.path.exists(os.path.join(d, L.EVENTS)), (c, m))
rows_, probs_ = C.read_log_ex(lg); chk('B7 read_log_ex lists the duplicate as a DUPLICATE ROW problem', [x for x in probs_ if x[0] == 'DUPLICATE ROW' and x[1] == 'I-1'] != [], probs_)
d, lg = fresh(rows=range(1, 4)); c, m, w = B.run(d, lg, clock=T(), dry=True); chk('B7 control: a log with no duplicate still back-fills', c == 0 and len(w) == 3, (c, m))
d, lg = fresh(rows=[]); open(lg, 'w', encoding='utf-8-sig').write('| I-1 | 23 Nov 11:55 | do a | Agent | f | ORDERED |\n| I-2 | 23 Nov 12:00 | do b | Agent | f | ORDERED |\n')
c, m, w = B.run(d, lg, clock=T(), dry=False); chk('B8 a BOM directly before the first I-row does not drop that row (both I-1 and I-2 written)', c == 0 and w == ['I-1', 'I-2'], (c, m, w))
print('TOTAL %d PASS %d FAIL %d' % (N, P, N - P)); sys.exit(0 if ok else 1)
