"""ledger_lib.py - request ledger core .
Plain files, standard library only, no model, no network, fixed +5:30 clock (no ZoneInfo).
Master: 05_Schedules/ledger/LEDGER-EVENTS.jsonl (append only, never edited). Lock: .lock (O_EXCL, stale after 10 min -> a lock_broken event).
Every function takes the ledger folder `d` (default: the real one) so tests run on a made-up folder. Nothing here edits INSTRUCTION-LOG.md or any other existing file."""
import os, re, json, time, datetime as dt, contextlib
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
FMT = '%Y-%m-%d %H:%M'
EVENTS = 'LEDGER-EVENTS.jsonl'
LOCK = '.lock'
STALE_S = 600
NEEDED = ('t', 'ev', 'id')
# which event may set which fields (schema section 2)
SETS = {
    'update': ('owner', 'state', 'next_action', 'options', 'effort_for_him', 'next_check', 'due', 'department', 'label', 'project'),
    'state': ('state', 'next_action', 'next_check'),
}


def default_dir():
    import ledger_cfg
    return ledger_cfg.path('agent_root', '05_Schedules', 'ledger')


def clean(s):
    """fix 5 (K): one line of text: line breaks, tabs and runs of spaces become one space (a break would split a Telegram line from its item id)"""
    return re.sub(r'\s+', ' ', s or '').strip()


def now(clock=None):
    """IST wall clock, format YYYY-MM-DD HH:MM. `clock` (a datetime) is for tests only."""
    return (clock or dt.datetime.now(IST)).strftime(FMT)


def parse(s):
    return dt.datetime.strptime(s, FMT).replace(tzinfo=IST)


class LockBusy(Exception):
    pass


@contextlib.contextmanager
def lock(d=None, wait_s=10, clock=time.time):
    """O_EXCL lock. A lock older than 10 minutes is broken and a lock_broken event is appended afterwards (after release of the new lock, inside the context)."""
    d = d or default_dir(); os.makedirs(d, exist_ok=True); p = os.path.join(d, LOCK); broke = False; t0 = clock()
    while True:
        try:
            fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY); os.write(fd, str(os.getpid()).encode()); os.close(fd); break
        except FileExistsError:
            try: age = clock() - os.path.getmtime(p)
            except OSError: continue
            if age > STALE_S:
                try: os.remove(p); broke = True
                except OSError: pass
                continue
            if clock() - t0 > wait_s: raise LockBusy('ledger is locked by another writer')
            time.sleep(0.1)
    try:
        if broke: _append_raw(d, {'t': now(), 'ev': 'lock_broken', 'id': '-', 'by': 'script'})
        yield
    finally:
        try: os.remove(p)
        except OSError: pass


def _append_raw(d, ev):
    """append one line; if the file does not end in a newline (crash mid-write) write one first. No lock here: callers hold it."""
    p = os.path.join(d, EVENTS); os.makedirs(d, exist_ok=True)
    need_nl = False
    if os.path.exists(p) and os.path.getsize(p):
        with open(p, 'rb') as f: f.seek(-1, 2); need_nl = f.read(1) != b'\n'
    with open(p, 'ab') as f:
        if need_nl: f.write(b'\n')
        f.write((json.dumps(ev, ensure_ascii=False) + '\n').encode('utf-8')); f.flush(); os.fsync(f.fileno())


def append(ev, d=None, guard=None):
    """validate, then append under the lock. guard(items) runs INSIDE the lock on a fresh replay and returns None or a reason (then ValueError, nothing written): the check and the write are one step (retest 26 Nov: six threads opened one id five times). Returns the event written."""
    d = d or default_dir(); ev = dict(ev); ev.setdefault('t', now())
    for k in NEEDED:
        if not ev.get(k): raise ValueError('event needs %s' % k)
    if str(ev.get('private', 'no')).lower() == 'yes': raise ValueError('private items are never written ')
    with lock(d):
        if guard is not None:
            why = guard(replay(d)[0])
            if why: raise ValueError(why)
        _append_raw(d, ev)
    return ev


def next_id(prefix, d=None):
    """T-/A-/C-/R- numbers, issued inside the lock from the highest number already in the events (so two writers never get the same one)."""
    d = d or default_dir(); mx = 0
    for ev in read_events(d)[0]:
        m = re.fullmatch(re.escape(prefix) + r'-(\d+)', str(ev.get('id', '')))
        if m: mx = max(mx, int(m.group(1)))
    return '%s-%03d' % (prefix, mx + 1)


def issue(prefix, ev, d=None):
    """allocate a number and write its event in ONE lock, so no number is issued twice."""
    d = d or default_dir()
    with lock(d):
        i = next_id(prefix, d); e = dict(ev, id=i); e.setdefault('t', now()); _append_raw(d, e)
    return e


def read_events(d=None):
    """(events, bad) - bad is a list of (line_number, reason). Bad lines are skipped, kept in the file, never repaired."""
    d = d or default_dir(); p = os.path.join(d, EVENTS); evs = []; bad = []
    if not os.path.exists(p): return evs, bad
    with open(p, 'rb') as f: raw = f.read().decode('utf-8-sig', 'replace')   # fix 9 (K): a file re-saved with a BOM must not lose line 1
    for n, line in enumerate(raw.split('\n'), 1):
        if not line.strip(): continue
        try: ev = json.loads(line)
        except ValueError: bad.append((n, 'not JSON')); continue
        if not isinstance(ev, dict) or any(not ev.get(k) for k in NEEDED): bad.append((n, 'missing t, ev or id')); continue
        evs.append(ev)
    return evs, bad


def blocked(d=None):
    """blocked only when more than 5 lines are bad (the spec's "or the last 50 lines are bad" can only hold after that, so one test covers both)"""
    return len(read_events(d)[1]) > 5


def replay(d=None):
    """-> (items {id: dict}, info {bad: [...], duplicates: [ids], lines: n}). Latest value per field wins; two `open` events for one id are merged (first open's fields, later fill gaps), both events stay in the file."""
    d = d or default_dir(); evs, bad = read_events(d); items = {}; dups = []; nudges = {}
    for ev in evs:
        i = ev['id']; e = ev['ev']; it = items.get(i)
        if e == 'open':
            if it is None:
                it = {k: v for k, v in ev.items() if k not in ('ev', 'by')}; it.update(id=i, opened_by=ev.get('by', ''), time_in=ev.get('time_in') or ev.get('said_at') or ev['t'], state=ev.get('state', 'open')); items[i] = it
            else:
                dups.append(i)
                for k, v in ev.items():
                    if k not in ('ev', 'by', 't') and not it.get(k): it[k] = v
            it['last_event'] = ev['t']; continue
        if it is None: continue            # event for an unknown id: kept in the file, no item built
        it['last_event'] = ev['t']
        if e in ('update', 'state'):
            for k in SETS[e]:
                if k in ev: it[k] = ev[k]
        elif e == 'waiting': it.update(state='waiting on owner', next_action=ev.get('next_action', it.get('next_action', '')), options=ev.get('options', ''), effort_for_him=ev.get('effort_for_him', ''))
        elif e == 'hold': it.update(state='held', hold_by=ev.get('hold_by', ev.get('by', '')), hold_lift=ev.get('hold_lift', ''))
        elif e == 'done': it.update(state='done', evidence=ev.get('evidence', ''), closed_time=ev['t'], closed_by=ev.get('by', ''))
        elif e == 'verify': it['verified_by'] = ev.get('by', '')
        elif e == 'reopen': it.update(state='in process', closed_time='', closed_by='', verified_by='', evidence='')
        elif e == 'answer':   # retest 26 Nov: a late answer on a closed item is kept as the answer text but does NOT bring the item back
            it['answer'] = ev.get('words', '')
            if it.get('state') not in ('done', 'not going to happen'): it['state'] = 'in process'
        elif e == 'nudge_sent': nudges[i] = nudges.get(i, 0) + 1; it['nudges_sent'] = nudges[i]
        elif e == 'correct':
            if ev.get('field'): it[ev['field']] = ev.get('new', '')
        elif e == 'drop': it.update(state='not going to happen', closed_time=ev['t'], closed_by=ev.get('by', ''), drop_reason=ev.get('reason', ''))
    return items, {'bad': bad, 'duplicates': sorted(set(dups)), 'lines': len(evs) + len(bad)}


def counts_as_in_process(it):
    """done without a verifier counts as in process ; standing rules in force count as in process; types idea/question/decision close without verify"""
    s = it.get('state', '')
    if s == 'done': return not (it.get('verified_by') or it.get('type') in ('idea', 'question', 'decision'))
    return s in ('open', 'in process', 'waiting on owner', 'blocked', 'in force')
