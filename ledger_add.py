"""ledger_add.py - the only writer of the request ledger .
Every `t` is stamped by ledger_lib.now(); a time typed by a person is rejected (only --due, --next-check and --said-at take one). Prints the stored line with its real time.
Rejects: open without a row in INSTRUCTION-LOG.md; a second open for one id; done without evidence; verify by the doer; a private item; hold without --lift; drop without --reason.
`promise` (C-items) is added after COMMITMENTS-SCHEMA is built in. Never edits INSTRUCTION-LOG.md or any file other than the events file.
Usage: python ledger_add.py open --id I-145 --type task --project "Docs" --owner runner --next "Resize the cover" --next-check +2h --source chat --words "INSTRUCTION-LOG.md#I-145"
       python ledger_add.py state|waiting|hold|done|verify|answer|told|correct|drop --id I-145 ..."""
import os, re, sys, json, argparse, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ledger_lib as L

TYPES = ('task', 'standing rule', 'question', 'idea', 'decision', 'away')
STATES = ('open', 'in process', 'waiting on owner', 'blocked', 'held', 'done', 'not going to happen', 'in force')
SOURCES = ('chat', 'telegram', 'voice', 'claude-code', 'runner', 'backfill', 'late')


def log_path():
    import ledger_cfg
    return ledger_cfg.path('agent_root', '05_Schedules', 'INSTRUCTION-LOG.md')


def has_log_row(i, logp):
    try:
        for ln in open(logp, encoding='utf-8'):
            if re.match(r'\|\s*%s\s*\|' % re.escape(i), ln): return True
    except OSError: pass
    return False


def when(s, clock=None):
    """'+2h', '+45m', '+1d' or 'YYYY-MM-DD HH:MM' -> IST text. Anything else is refused (never guessed)."""
    s = (s or '').strip(); m = re.fullmatch(r'\+(\d+)([mhd])', s)
    if m:
        n = int(m.group(1))
        try:
            delta = dt.timedelta(minutes=n) if m.group(2) == 'm' else dt.timedelta(hours=n) if m.group(2) == 'h' else dt.timedelta(days=n)
            return ((clock or dt.datetime.now(L.IST)) + delta).strftime(L.FMT)
        except OverflowError: raise ValueError('due out of range: %s' % s)   # fix 7 (independent test K)
    L.parse(s); return s


DUE_WORDS = {'in the morning': ('09:00', 1), 'tonight': ('21:00', 0), 'tomorrow': ('10:00', 1)}   # fixed table, echoed back to him; marked "assumed"


def due_from_words(s, clock=None):
    """-> (due text or None, due_mode, assumed). 'when I'm back' = arrival (no clock time). '+45m' / absolute are exact; table words are `assumed`."""
    s = (s or '').strip(); lo = s.lower(); now_ = clock or dt.datetime.now(L.IST)
    if lo in ("when i'm back", 'when im back', 'arrival'): return None, 'arrival', False
    if lo in DUE_WORDS:
        hm, plus = DUE_WORDS[lo]
        if lo == 'tonight' and now_.hour >= 21: raise ValueError('"tonight" said after 21:00 would be in the past; give a time (+45m or a date and time)')   # retest 26 Nov
        if lo == 'in the morning' and now_.hour < 5: plus = 0   # said after midnight: this same morning (still echoed as assumed; ponytail: spec says next day, ask the agent)
        day = (now_ + dt.timedelta(days=plus)).date(); return '%s %s' % (day, hm), 'clock', True
    if lo == 'this weekend':
        if now_.weekday() >= 5: raise ValueError('"this weekend" said on a weekend is ambiguous; give the day and time')   # retest 26 Nov: it used to jump to next Saturday
        days = (5 - now_.weekday()) % 7 or 7; return '%s 11:00' % (now_ + dt.timedelta(days=days)).date(), 'clock', True
    return when(s, clock), 'clock', False


def deny_words():
    try:
        import ledger_cfg; p = ledger_cfg.path('agent_root', '05_Schedules', 'ledger', 'DENY-WORDS.txt')
        return [w.strip().lower() for w in open(p, encoding='utf-8') if w.strip() and not w.startswith('#')]
    except Exception: return None      # no list = no short quote is stored at all (pointer only)


def parser():
    p = argparse.ArgumentParser(prog='ledger_add'); sub = p.add_subparsers(dest='cmd', required=True)
    def common(sp): sp.add_argument('--id', required=True); sp.add_argument('--by', default='agent'); sp.add_argument('--t', default=None)
    o = sub.add_parser('open'); common(o)
    o.add_argument('--kind', default='request'); o.add_argument('--type', required=True, choices=TYPES); o.add_argument('--project', required=True); o.add_argument('--owner', required=True)
    o.add_argument('--next', required=True); o.add_argument('--next-check', required=True); o.add_argument('--source', required=True, choices=SOURCES); o.add_argument('--words', required=True)
    o.add_argument('--label', default=None); o.add_argument('--department', default=''); o.add_argument('--said-at', default=None); o.add_argument('--due', default=None); o.add_argument('--parent', default=None)
    o.add_argument('--supersedes', default=None); o.add_argument('--private', default='no'); o.add_argument('--time-source', default=None); o.add_argument('--note', default=None)
    s = sub.add_parser('state'); common(s); s.add_argument('--to', required=True, choices=STATES); s.add_argument('--next', default=None); s.add_argument('--next-check', default=None)
    w = sub.add_parser('waiting'); common(w); w.add_argument('--next', required=True); w.add_argument('--options', required=True); w.add_argument('--effort', required=True, choices=('one-word', '1-min', '5-min', 'at-laptop', 'together'))
    h = sub.add_parser('hold'); common(h); h.add_argument('--lift', required=True); h.add_argument('--hold-by', default=None)
    d = sub.add_parser('done'); common(d); d.add_argument('--evidence', default=None)
    v = sub.add_parser('verify'); common(v)
    a = sub.add_parser('answer'); common(a); a.add_argument('--words', required=True)
    t = sub.add_parser('told'); common(t); t.add_argument('--channel', required=True); t.add_argument('--pointer', required=True)
    c = sub.add_parser('correct'); common(c); c.add_argument('--field', required=True); c.add_argument('--old', default=''); c.add_argument('--new', required=True); c.add_argument('--reason', required=True)
    r = sub.add_parser('drop'); common(r); r.add_argument('--reason', default=None); r.add_argument('--his-words', default=None)
    pr = sub.add_parser('promise'); pr.add_argument('--who', required=True); pr.add_argument('--type', required=True, choices=('do', 'look', 'away', 'deliver')); pr.add_argument('--quote', default=''); pr.add_argument('--words', required=True)
    pr.add_argument('--due', default=None); pr.add_argument('--back-by', default=None); pr.add_argument('--parent', default=None); pr.add_argument('--by', default='agent'); pr.add_argument('--t', default=None); pr.add_argument('--private', default='no')
    cn = sub.add_parser('concern'); common(cn)
    cd = sub.add_parser('concern-dropped'); common(cd)
    ro = sub.add_parser('reopen'); common(ro); ro.add_argument('--reason', required=True)
    return p


PROTECTED_FIELDS = ('state', 'closed_by', 'verified_by', 'verified', 'verified_at', 'closed_at', 'dropped', 'done')


def run(argv, d=None, logp=None, clock=None):
    """-> (exit_code, one printed line). Exit 0 = written; 2 = refused (nothing written)."""
    d = d or L.default_dir()
    if argv and argv[0] == 'promise': return promise(argv, d, clock)
    try: a = parser().parse_args(argv)
    except SystemExit: return 2, 'REFUSED: bad arguments'
    if a.t: return 2, 'REFUSED: a hand-typed t is not accepted; the script stamps the time'
    items, _ = L.replay(d); it = items.get(a.id); t = L.now(clock); by = a.by
    try:
        if a.cmd == 'open':
            if str(a.private).lower() == 'yes': return 2, 'REFUSED: private items are never written'
            if it is not None: return 2, 'REFUSED: %s already open, use update' % a.id
            if a.id.startswith('I-') and not has_log_row(a.id, logp or log_path()): return 2, 'REFUSED: %s has no row in INSTRUCTION-LOG.md (row first)' % a.id
            for fld, val in (('owner', a.owner), ('project', a.project), ('next', a.next)):   # fix 2 (K): an item without owner, project or next step is not written
                if not (val or '').strip(): return 2, 'REFUSED: --%s must not be empty' % fld
            label = L.clean(a.label or a.next)[:60]   # fix 5 (K): no line breaks, tabs or runs of spaces in a label
            import ledger_views as _V
            if _V.has_deny(label, _V.deny(d)): return 2, 'REFUSED: the label holds a deny-listed word (DENY-WORDS.txt); write a neutral label, detail stays in the chat'
            if len(a.words) > 200: return 2, 'REFUSED: words must be a pointer or at most 200 characters'   # retest 26 Nov: the old rule was skipped when a dot or colon came early
            ev = {'t': t, 'ev': 'open', 'id': a.id, 'by': by, 'kind': a.kind, 'type': a.type, 'project': a.project, 'owner': a.owner, 'state': 'open', 'next_action': a.next, 'next_check': when(a.next_check, clock),
                  'source': a.source, 'words': a.words, 'label': label, 'department': a.department, 'private': 'no', 'said_at': a.said_at or t, 'said_at_source': 'message' if a.said_at else 'write_time'}
            for k, v in (('due', when(a.due, clock) if a.due else None), ('parent', a.parent), ('supersedes', a.supersedes), ('time_source', a.time_source), ('note', a.note)):
                if v: ev[k] = v
        elif it is None: return 2, 'REFUSED: %s has no open event' % a.id
        elif a.cmd == 'state':
            if a.to == 'done': return 2, 'REFUSED: use the done command with --evidence; state --to done skips the evidence rule'   # fix 1 (K)
            if a.to == 'not going to happen': return 2, 'REFUSED: use the drop command with --reason (and --his-words for his requests); state skips that rule'
            ev = {'t': t, 'ev': 'state', 'id': a.id, 'by': by, 'state': a.to}
            if a.next: ev['next_action'] = a.next
            if a.next_check: ev['next_check'] = when(a.next_check, clock)
        elif a.cmd == 'waiting':
            opts = [x.strip() for x in a.options.split('|') if x.strip()]
            if not 2 <= len(opts) <= 4: return 2, 'REFUSED: a question needs 2 to 4 options'
            ev = {'t': t, 'ev': 'waiting', 'id': a.id, 'by': by, 'next_action': a.next, 'options': opts, 'effort_for_him': a.effort}
        elif a.cmd == 'hold': ev = {'t': t, 'ev': 'hold', 'id': a.id, 'by': by, 'hold_by': a.hold_by or by, 'hold_lift': a.lift}
        elif a.cmd == 'done':
            if not a.evidence: return 2, 'REFUSED: done needs --evidence (a path to the file or log line)'
            ev = {'t': t, 'ev': 'done', 'id': a.id, 'by': by, 'evidence': a.evidence}
        elif a.cmd == 'verify':
            if it.get('state') != 'done': return 2, 'REFUSED: %s is not done, nothing to verify' % a.id
            if by == it.get('closed_by') or by.split(':')[-1] == it.get('closed_by'): return 2, 'REFUSED: verify by the doer (%s) is not allowed' % it.get('closed_by')
            ev = {'t': t, 'ev': 'verify', 'id': a.id, 'by': by}
        elif a.cmd == 'answer': ev = {'t': t, 'ev': 'answer', 'id': a.id, 'by': by, 'words': a.words}
        elif a.cmd == 'told': ev = {'t': t, 'ev': 'told', 'id': a.id, 'by': by, 'channel': a.channel, 'pointer': a.pointer}
        elif a.cmd == 'correct':
            if a.field.strip().lower() in PROTECTED_FIELDS: return 2, 'REFUSED: %r cannot be changed with correct (retest-2 N2): use done / verify / reopen / drop, which keep the checks' % a.field   # a correct of state or closed_by used to revive a closed item or dodge verify-by-someone-else
            ev = {'t': t, 'ev': 'correct', 'id': a.id, 'by': by, 'field': a.field, 'old': a.old, 'new': a.new, 'reason': a.reason}
        elif a.cmd == 'concern':
            if it.get('promise_type') != 'away': return 2, 'REFUSED: a concern line belongs to an away item'
            ev = {'t': t, 'ev': 'concern_line', 'id': a.id, 'by': by}
        elif a.cmd == 'concern-dropped':
            if it.get('promise_type') != 'away': return 2, 'REFUSED: a concern line belongs to an away item'
            ev = {'t': t, 'ev': 'concern_dropped', 'id': a.id, 'by': by}
        elif a.cmd == 'reopen':
            if it.get('state') not in ('done', 'not going to happen'): return 2, 'REFUSED: %s is not closed (state %s); nothing to reopen' % (a.id, it.get('state'))   # fix 10 (K)
            ev = {'t': t, 'ev': 'reopen', 'id': a.id, 'by': by, 'reason': a.reason}
        elif a.cmd == 'drop':
            if not a.reason: return 2, 'REFUSED: drop needs --reason'
            from_him = it.get('source') in ('chat', 'telegram', 'voice') and it.get('kind') != 'commitment' and it.get('opened_by') != 'agent-own'
            if from_him and not a.his_words and not by.startswith('reviewer:'): return 2, 'REFUSED: dropping a request that came from him needs his word (--his-words pointer) or a reviewer'
            ev = {'t': t, 'ev': 'drop', 'id': a.id, 'by': by, 'reason': a.reason, 'his_words': a.his_words or ''}
        else: return 2, 'REFUSED: unknown command'
    except ValueError as e: return 2, 'REFUSED: %s' % e
    def guard(items_now):   # runs inside the lock on a fresh replay (retest 26 Nov: the checks used to run before the lock)
        cur = items_now.get(a.id); st_ = (cur or {}).get('state')
        if a.cmd == 'open': return ('%s already open, use update' % a.id) if cur is not None else None
        if cur is None: return '%s has no open event' % a.id
        if a.cmd == 'state' and st_ in ('done', 'not going to happen') and a.to != st_: return '%s is closed (%s); only the reopen command brings it back' % (a.id, st_)
        if a.cmd in ('done', 'answer', 'waiting', 'hold') and st_ == 'not going to happen': return '%s was dropped; reopen it first' % a.id
        if a.cmd in ('waiting', 'hold', 'drop') and st_ == 'done': return '%s is done; reopen it first (retest-2 N2: a %s on a closed item is not accepted)' % (a.id, a.cmd)
        if a.cmd == 'drop' and st_ == 'not going to happen': return '%s was already dropped (a second drop is not written)' % a.id
        if a.cmd == 'done' and st_ == 'done': return '%s is already done' % a.id
        return None
    try: L.append(ev, d, guard=guard)
    except (ValueError, L.LockBusy) as e: return 2, 'REFUSED (nothing written): %s' % e
    return 0, 'WRITTEN %s' % json.dumps(ev, ensure_ascii=False)


def promise(argv, d, clock=None):
    """C-item (commitment). Never private; the quote is a pointer, and the short phrase is stored only if DENY-WORDS.txt exists, the phrase is <= 120 characters and holds no listed word.
    Away items store no reason; back_by is never invented. Agent's own promises need a due taken from the clock plus a stated duration (+45m), never typed text for a clock time."""
    try: a = parser().parse_args(argv)
    except SystemExit: return 2, 'REFUSED: bad arguments'
    if a.t: return 2, 'REFUSED: a hand-typed t is not accepted; the script stamps the time'
    if str(a.private).lower() == 'yes': return 2, 'REFUSED: personal matters are never captured as commitments'
    try:
        due, mode, assumed = due_from_words(a.due, clock) if a.due else (None, 'clock', False)
        back = when(a.back_by, clock) if a.back_by else None
    except ValueError as e: return 2, 'REFUSED: %s' % e
    if a.type == 'away':
        due = None
        if assumed: return 2, 'REFUSED: away never takes an assumed time; give back_by exactly or leave it out'
    if a.type in ('do', 'look', 'deliver') and not (due or mode == 'arrival'): return 2, "REFUSED: a promise needs a due (a stated time, +duration, or 'when I'm back')"
    if a.who == 'agent' and a.type == 'deliver' and (assumed or mode == 'arrival'): return 2, "REFUSED: Agent's own delivery due must come from the clock plus a duration (+45m), not a word"
    ev = {'ev': 'open', 'kind': 'commitment', 'who': a.who, 'promise_type': a.type, 'words': a.words, 'due_mode': mode, 'by': a.by, 'private': 'no', 'state': 'open', 'type': 'task', 'owner': a.who,
          'source': 'chat', 'project': 'Commitments', 'label': ('%s %s' % (a.type, a.words))[:60], 'next_action': 'Follow up at the due time', 'next_check': due or back or ''}
    if due: ev['due'] = due
    if assumed: ev['due_assumed'] = 'yes'
    if back: ev['back_by'] = back
    if a.parent: ev['parent'] = a.parent
    dw = deny_words()
    if a.quote and a.type != 'away' and dw is not None and len(a.quote) <= 120 and not __import__('ledger_views').has_deny(a.quote, dw): ev['quote'] = a.quote
    try: e = L.issue('C', ev, d)
    except (ValueError, L.LockBusy) as x: return 2, 'REFUSED (nothing written): %s' % x
    return 0, 'WRITTEN %s%s' % (json.dumps(e, ensure_ascii=False), ('  | echo: due %s was ASSUMED from "%s"' % (due, a.due)) if assumed else '')


def say(msg):
    """fix 8 (K): the event is already written when this runs, so a console that cannot print the text must never turn a success into exit 1"""
    try: sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception: pass
    try: print(msg)
    except Exception: print(msg.encode('ascii', 'replace').decode('ascii'))


if __name__ == '__main__':
    code, msg = run(sys.argv[1:]); say(msg); sys.exit(code)
