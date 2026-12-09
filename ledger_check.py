"""ledger_check.py - nightly drift check . READ ONLY on INSTRUCTION-LOG.md and the events; writes ONE report 07_Logs/ledger_drift_<date>.md and a marker 07_Logs/ledger_check_<date>.done (once per date).
Lists: I-numbers missing on either side (log row without an open event = MISSING; open event without a log row), state disagreements by the mapping table (never resolved by a script), DRIFT lines (status cell says two things), items with no next_check,
held items with no hold_lift, done with no verify after 24 h, nudges over 2, events with a bad time, bad lines in the events file. Prints one line (the count) for the tick line.
Usage: python ledger_check.py [--dry-run]"""
import os, re, sys, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ledger_lib as L

PREFIXES = (('DONE', 'done', None), ('CLOSED', 'not going to happen', None), ('DROPPED', 'not going to happen', None), ('STANDING', 'in force', 'standing rule'), ('IN FORCE', 'in force', 'standing rule'),
            ('IN PROCESS', 'in process', None), ('ORDERED', 'in process', None), ('RUNNING', 'in process', None), ('IN PROGRESS', 'in process', None), ('NOTED', 'done', 'idea'), ('IDEA SAVED', 'done', 'idea'), ('PARKED', 'held', None),
            # added 25 Nov (rework of K, fewer unclear rows): words the real log uses
            ('BUILT', 'done', None), ('ANSWERED', 'done', None), ('DELIVERED', 'done', None), ('COMPLETE', 'done', None), ('RULED', 'done', 'decision'), ('DECIDED', 'done', 'decision'), ('SCHEDULED', 'in process', None),
            ('STARTED', 'in process', None), ('QUEUED', 'in process', None), ('OPEN', 'in process', None), ('WAITING', 'waiting on owner', None), ('BLOCKED', 'blocked', None), ('ON HOLD', 'held', None), ('PAUSED', 'held', None),
            ('STOPPED', 'not going to happen', None), ('CANCELLED', 'not going to happen', None), ('REPLACED', 'not going to happen', None), ('SUPERSEDED', 'not going to happen', None))


def map_status(status):
    """-> (state, type_override, drift_reason). Rules tested top to bottom, first hit wins: HELD (first 80 characters) > DONE > Closed/DROPPED > STANDING/In force > IN PROCESS/Ordered/RUNNING/In progress > NOTED/IDEA SAVED > Parked.
    A cell that also says DONE or 'ordered for' after the prefix is a DRIFT line, not a state (I-133 type). Unknown prefix: DRIFT."""
    s = (status or '').strip(); u = s.upper()
    if re.match(r'(HELD|PARKED|PAUSED|ON HOLD)\b', u) or re.search(r'\bHELD (FOR|UNTIL|BY|TILL)\b', u[:80]): return 'held', None, ''   # retest 26 Nov: 'DONE (rule held in force)' and 'Built; nothing held' are not held
    for pre, state, typ in PREFIXES:
        if re.match(re.escape(pre) + r'\b', u):   # whole word: 'COMPLETELY STUCK' is not COMPLETE, 'OPENAI key needed' is not OPEN
            rest = u[len(pre):]
            if state == 'in process' and ('DONE' in rest or 'ORDERED FOR' in rest): return None, None, 'status says two things: "%s"' % s[:80]
            if state == 'done' and 'ORDERED FOR' in rest: return None, None, 'status says two things: "%s"' % s[:80]
            return state, typ, ''
    return None, None, 'status not in the mapping table: "%s"' % s[:60]


def read_log_ex(path):
    """-> (rows, problems). problems: ('INPUT NOT READ', path, why) when the file cannot be opened or no I-row could be read; ('UNREADABLE ROW', I-n, why) for an I-row with fewer than 6 columns.
    Retest 26 Nov: a wrong path or a different column count used to read as an empty log and the report said Clean."""
    rows = {}; problems = []; seen_i = 0
    try: lines = open(path, encoding='utf-8-sig').read().splitlines()   # retest 1 Dec B8: a BOM before the first I-row dropped it
    except (OSError, UnicodeError) as e: return {}, [('INPUT NOT READ', str(path), 'cannot read the instruction log: %s (a UTF-16 or Latin-1 file reads as this)' % type(e).__name__)]   # retest-2 N3: a wrong encoding was a traceback with no report
    for ln in lines:
        c = [x.strip() for x in ln.strip().strip('|').split('|')]
        if not c or not re.fullmatch(r'I-\d+', c[0]): continue
        seen_i += 1
        if c[0] in rows or any(p[1] == c[0] for p in problems): problems.append(('DUPLICATE ROW', c[0], 'the log has this I-number more than once; the last row used to win silently'))   # retest 1 Dec B7
        if len(c) >= 6: rows[c[0]] = {'when': c[1], 'instruction': c[2], 'dept': c[3], 'ticket': c[4], 'status': c[-1]}
        else: problems.append(('UNREADABLE ROW', c[0], 'row has %d columns, 6 are needed (when, instruction, dept, ticket, status ...)' % len(c)))
    if not rows: problems.append(('INPUT NOT READ', str(path), 'no instruction row could be read (%d I-rows seen, none with 6 columns)' % seen_i))
    return rows, problems


def read_log(path):
    return read_log_ex(path)[0]


def check(d=None, logp=None, clock=None):
    d = d or L.default_dir(); now_ = clock or dt.datetime.now(L.IST)
    if logp is None:
        import ledger_cfg; logp = ledger_cfg.path('agent_root', '05_Schedules', 'INSTRUCTION-LOG.md')
    log, problems = read_log_ex(logp); items, info = L.replay(d); evs, bad = L.read_events(d); F = list(problems)
    opened = {i for i in items if i.startswith('I-')}
    for i in sorted(log, key=lambda x: int(x[2:])):
        if i not in opened: F.append(('MISSING in ledger', i, 'log row has no open event (back-fill or late write)'))   # fix 13 (K): the whole log, not only 114 and up
    for i in sorted(info.get('duplicates') or []): F.append(('DUPLICATE open', i, 'two open events for one id were merged by the replay; the second is a mistake to look at'))   # fix 4 (K)
    for i in sorted(opened):
        if i not in log: F.append(('MISSING in log', i, 'open event has no log row'))
    for i in sorted(opened & set(log)):
        it = items[i]; st, typ, drift = map_status(log[i]['status'])
        if drift: F.append(('DRIFT', i, drift)); continue
        ls = it.get('state')
        same = (ls == st) or (st == 'in process' and ls in ('open', 'in process', 'waiting on owner', 'blocked'))
        if not same: F.append(('STATE DISAGREES', i, 'log says "%s" (-> %s), ledger says %s; a person or a file path decides, never this script' % (log[i]['status'][:50], st, ls)))
    for i, it in sorted(items.items()):
        s = it.get('state', ''); closed = s in ('done', 'not going to happen', 'in force')
        if not closed and not it.get('next_check'): F.append(('NO next_check', i, 'open item without a next check'))
        if not closed and not (it.get('owner') or '').strip(): F.append(('NO owner', i, 'open item without an owner'))        # fix 3 (K)
        if not closed and not (it.get('project') or '').strip(): F.append(('NO project', i, 'open item without a project'))   # fix 3 (K)
        if s == 'held' and not it.get('hold_lift'): F.append(('HOLD without lift', i, 'held, nobody named who may lift it'))
        if s == 'done' and not it.get('verified_by') and it.get('type') not in ('idea', 'question', 'decision') and it.get('closed_time'):
            try:
                if now_ - L.parse(it['closed_time']) > dt.timedelta(hours=24): F.append(('UNVERIFIED over 24 h', i, 'done %s, no verify' % it['closed_time']))
            except ValueError: pass
        if int(it.get('nudges_sent') or 0) > 2: F.append(('NUDGES over 2', i, '%s nudges' % it['nudges_sent']))
    for e in evs:
        try: L.parse(e['t'])
        except (ValueError, TypeError): F.append(('BAD time', e['id'], 'event t="%s"' % e['t']))
    for n, why in bad: F.append(('BAD line', 'line %d' % n, why))
    return F


def run(d=None, logp=None, clock=None, out_dir=None, dry=False):
    now_ = clock or dt.datetime.now(L.IST); day = now_.strftime('%Y-%m-%d')
    import ledger_cfg; od = out_dir or ledger_cfg.path('agent_root', '07_Logs'); marker = os.path.join(od, 'ledger_check_%s.done' % day)
    if os.path.exists(marker) and not dry: return 0, 'ledger_check: already ran today (marker exists)', None
    F = check(d, logp, now_); failed = any(f[0] == 'INPUT NOT READ' for f in F); partial = (not failed) and any(f[0] == 'UNREADABLE ROW' for f in F)   # retest-2 N3: some rows unread = INCOMPLETE: exit 1, no marker
    lines = ['# Ledger drift %s (read %s). Read only; nothing is fixed by this script.' % (day, now_.strftime('%H:%M')), '', ('**FAILED: THE INPUT WAS NOT READ. This report says nothing about drift.**' if failed else '**INCOMPLETE: %d row(s) of the log could not be read; the findings below cover only the rows that were read.**' % sum(1 for f in F if f[0] == 'UNREADABLE ROW') if partial else '**%d finding(s)**' % len(F)), '']
    for kind in sorted({f[0] for f in F}):
        lines.append('**%s**' % kind); lines += ['- %s: %s' % (f[1], f[2]) for f in F if f[0] == kind]; lines.append('')
    if not F: lines.append('Clean: no missing numbers, no disagreement, no drift.')
    msg = ('ledger_check %s: FAILED, input not read (%d finding(s))' if failed else 'ledger_check %s: INCOMPLETE, some rows not read (%d finding(s))' if partial else 'ledger_check %s: %d finding(s)') % (day, len(F))
    if dry: return (1 if (failed or partial) else 0), msg + ' (dry run, nothing written)', F
    os.makedirs(od, exist_ok=True)
    open(os.path.join(od, 'ledger_drift_%s.md' % day), 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
    if not (failed or partial): open(marker, 'w').write(now_.strftime(L.FMT))   # a failed or partial read leaves no marker, so the next run tries again
    return (1 if (failed or partial) else 0), msg, F


if __name__ == '__main__':
    code, msg, _ = run(dry='--dry-run' in sys.argv)
    try: sys.stdout.reconfigure(encoding='utf-8', errors='replace')   # fix 8 (K)
    except Exception: pass
    print(msg); sys.exit(code)
