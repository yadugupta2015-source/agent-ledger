"""ledger_backfill.py - stage 1b . Reads INSTRUCTION-LOG.md READ ONLY (sha256 before and after must match) and appends `open` events with source: backfill for I-114 to I-144 (or --from/--to).
Every item is marked "status as logged, to be verified"; the log's status is mapped by LEDGER-SCHEMA section 4 but never trusted: ledger_check compares it with the evidence. A row the rules cannot classify (DRIFT or unknown) is opened as `open` with the reason, for a person to decide.
time_in = the log row's When (IST; the year is taken from the clock) with time_source: log_row. Idempotent: an I-number that already has an open event is skipped. Writes events only.
Usage: python ledger_backfill.py [--from 114] [--to 144] [--dry-run]"""
import os, re, sys, hashlib, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ledger_lib as L, ledger_check as C

MONTHS = {m: i for i, m in enumerate(['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'], 1)}


def row_time(when, year):
    """fix 11 (K): '23 Nov about 11:55 (voice) and 12:04' reads as 23 Nov 11:55 (the first time); a date without a time reads as 12:00 and the caller marks it date-only; no readable date -> None (caller flags it)"""
    m = re.match(r'(\d{1,2})\s+([A-Za-z]{3})\w*\s+(?:(?:about|around|at|ca\.?)\s+)?(\d{1,2}):(\d{2})', when or '')
    hm = (int(m.group(3)), int(m.group(4))) if m else None
    if not m: m = re.match(r'(\d{1,2})\s+([A-Za-z]{3})', when or ''); hm = (12, 0)
    if not m or m.group(2).title() not in MONTHS: return None
    try: return dt.datetime(year, MONTHS[m.group(2).title()], int(m.group(1)), hm[0], hm[1]).strftime(L.FMT)
    except ValueError: return None


def has_clock_time(when):
    return bool(re.search(r'\d{1,2}:\d{2}', when or ''))


def sha(p):
    return hashlib.sha256(open(p, 'rb').read()).hexdigest()


def run(d=None, logp=None, lo=1, hi=99999, clock=None, dry=False):   # fix 13 (K): the whole log by default (every I-number in the file), not 114 to 144
    d = d or L.default_dir(); now_ = clock or dt.datetime.now(L.IST)
    if logp is None:
        import ledger_cfg; logp = ledger_cfg.path('agent_root', '05_Schedules', 'INSTRUCTION-LOG.md')
    h0 = sha(logp) if os.path.exists(logp) else ''; log, probs = C.read_log_ex(logp); items, _ = L.replay(d); written = []; unclear = []
    if any(k == 'INPUT NOT READ' for k, _, _ in probs): return 2, 'STOP: the instruction log was not read (%s); nothing written' % probs[0][2], []
    dup = sorted({i for k, i, _ in probs if k == 'DUPLICATE ROW'})
    if dup: return 2, 'STOP: the log has a duplicate I-number (%s); which row is right is for a person to decide (retest 1 Dec B7); nothing written' % ', '.join(dup[:8]), []
    short = [i for k, i, _ in probs if k == 'UNREADABLE ROW']
    if short: return 2, 'STOP: %d log row(s) could not be read (%s); a back-fill that silently leaves them out is not written (retest-2 N4); fix or list them first; nothing written' % (len(short), ', '.join(short[:8])), []
    for i in sorted(log, key=lambda x: int(x[2:])):
        n = int(i[2:])
        if not lo <= n <= hi or i in items: continue
        r = log[i]; st, typ, drift = C.map_status(r['status']); rt = row_time(r['when'], now_.year)
        if rt and dt.datetime.strptime(rt, L.FMT).replace(tzinfo=L.IST) > now_ + dt.timedelta(days=31): rt = row_time(r['when'], now_.year - 1)   # '28 Dec' read in January is last year (retest-2: year across New Year)
        ti = rt or now_.strftime(L.FMT)
        if drift or not st: unclear.append((i, drift)); st, typ = 'open', None
        dept = r['dept'].split('/')[0].strip()
        ev = {'t': now_.strftime(L.FMT), 'ev': 'open', 'id': i, 'by': 'scribe', 'kind': 'request', 'source': 'backfill', 'time_in': ti, 'time_source': 'log_row', 'said_at': ti, 'said_at_source': 'log_row',
              'words': 'INSTRUCTION-LOG.md#%s' % i, 'type': typ or 'task', 'project': 'Unsorted (back-fill)', 'department': dept, 'owner': (dept.lower() or 'agent'), 'state': st, 'private': 'no',
              'label': r['instruction'][:60], 'next_action': 'Check the status as logged against the evidence', 'next_check': (now_ + dt.timedelta(days=1)).strftime(L.FMT),
              'status_as_logged': 'status as logged, to be verified: ' + r['status'][:120]}
        if st == 'held': ev['hold_lift'] = 'as logged; to be named'; ev['hold_by'] = 'log'
        if st == 'done': ev['closed_time'] = ti; ev['closed_by'] = 'log'
        if drift: ev['note'] = drift
        if rt is None: ev['time_source'] = 'write_time: the log row time was not readable'   # fix 11 (K): never silent
        elif not has_clock_time(r['when']): ev['time_source'] = 'log_row (date only, 12:00 assumed)'
        written.append(i)
        if not dry: L.append(ev, d)
    if sha(logp) != h0: return 2, 'STOP: INSTRUCTION-LOG.md changed while reading (hash differs); nothing more written', written
    return 0, 'backfill: %d item(s) %s (%d unclear: %s)' % (len(written), 'would be written' if dry else 'written', len(unclear), ', '.join(i for i, _ in unclear) or 'none'), written


if __name__ == '__main__':
    a = sys.argv; lo = int(a[a.index('--from') + 1]) if '--from' in a else 1; hi = int(a[a.index('--to') + 1]) if '--to' in a else 99999
    code, msg, _ = run(lo=lo, hi=hi, dry='--dry-run' in a)
    try: sys.stdout.reconfigure(encoding='utf-8', errors='replace')   # fix 8 (K)
    except Exception: pass
    print(msg); sys.exit(code)
