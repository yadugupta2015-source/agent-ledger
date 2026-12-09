"""ledger_due.py - READ ONLY. What is overdue, due soon, nudge-eligible, late (Agent's own), and the arrival decision .
Prints one JSON line: {now, overdue[], due_next_2h[], nudge_eligible[], agent_late[], arrival_mode, away_open, concern_line_used_tonight, quiet_hours}.
Writes nothing. Quiet hours 23:00 to 08:00 IST (defaults, H1). Never more than 3 nudge lines in one run. Never while an away item is open. Never about a personal matter (none are captured).
Usage: python ledger_due.py [--arrival] [--present]   (--present: he wrote in the last 30 minutes; the script cannot see chat, the agent says so)"""
import os, sys, json, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ledger_lib as L

QUIET = (23, 8)
LATE_MIN = 15
NUDGE_GAP_H = 12
MAX_NUDGES_RUN = 3
AWAY_OPEN_MAX_H = 12


def quiet(now_):
    h = now_.hour
    return h >= QUIET[0] or h < QUIET[1]


def _p(s):
    try: return L.parse(s) if s else None
    except ValueError: return None


def tonight_window(now_):
    """the night that contains `now` (from 20:00 of the evening to 08:00): used for concern_line once per night"""
    start = now_.replace(hour=20, minute=0, second=0, microsecond=0)
    if now_.hour < 20: start -= dt.timedelta(days=1)
    return start, start + dt.timedelta(hours=12)


def due(d=None, clock=None, present=False, arrival=False):
    d = d or L.default_dir(); now_ = (clock or dt.datetime.now(L.IST)).replace(second=0, microsecond=0)
    items, info = L.replay(d); evs, _ = L.read_events(d)
    out = {'now': now_.strftime(L.FMT), 'overdue': [], 'due_next_2h': [], 'nudge_eligible': [], 'agent_late': [], 'arrival_mode': None, 'away_open': [], 'concern_line_used_tonight': 'no', 'quiet_hours': quiet(now_), 'bad_lines': len(info['bad']), 'backfilled_waiting_for_due': 0}
    # away items still open: not expired (12 h after open when no back_by; with back_by: until his first message after it, which the agent closes with a state event)
    for i, it in items.items():
        if it.get('promise_type') != 'away' or it.get('state') in ('done', 'not going to happen'): continue
        opened = _p(it.get('time_in')) or _p(it.get('said_at'))
        back = _p(it.get('back_by'))
        expired = (back is None and opened and now_ - opened > dt.timedelta(hours=AWAY_OPEN_MAX_H))
        if not expired: out['away_open'].append(i)
    away_now = bool(out['away_open'])
    lo_start, lo_end = tonight_window(now_)
    for e in evs:
        if e['ev'] == 'concern_line' and e['id'] in out['away_open'] and lo_start <= (_p(e['t']) or lo_start) <= lo_end: out['concern_line_used_tonight'] = 'yes'
    dropped = any(e['ev'] == 'concern_dropped' and e['id'] in out['away_open'] and lo_start <= (_p(e['t']) or lo_start) <= lo_end for e in evs)
    nudges = {}
    for e in evs:
        if e['ev'] == 'nudge_sent': nudges.setdefault(e['id'], []).append(_p(e['t']))
    for i, it in sorted(items.items()):
        if not L.counts_as_in_process(it) or it.get('promise_type') == 'away': continue
        if it.get('source') == 'backfill' and not it.get('due'):   # an earlier spec: a back-filled row is never "overdue" and never nudged until Agent sets its due date; one summary count instead
            out['backfilled_waiting_for_due'] += 1; continue
        nc = _p(it.get('next_check')); dd = _p(it.get('due'))
        label = it.get('label') or it.get('next_action', '')
        if (nc and nc <= now_) or (dd and dd <= now_): out['overdue'].append({'id': i, 'label': label, 'due': it.get('due', ''), 'next_check': it.get('next_check', '')})
        elif dd and now_ < dd <= now_ + dt.timedelta(hours=2): out['due_next_2h'].append({'id': i, 'label': label, 'due': it.get('due', '')})
        # the agent's, runner's, departments': a deliver promise is late at due + 15 minutes
        if it.get('kind') == 'commitment' and it.get('promise_type') == 'deliver' and it.get('who') != 'owner' and dd and now_ >= dd + dt.timedelta(minutes=LATE_MIN) and it.get('state') in ('open', 'in process'):
            out['agent_late'].append({'id': i, 'who': it.get('who'), 'label': label, 'due': it.get('due', ''), 'late_by_min': int((now_ - dd).total_seconds() // 60)})
        # his promises: nudge 1 at due when he is present, outside quiet hours; nudge 2 at least 12 h after nudge 1; never more than 2; never while away
        if it.get('kind') == 'commitment' and it.get('who') == 'owner' and it.get('promise_type') in ('do', 'look') and it.get('state') in ('open', 'in process'):
            sent = nudges.get(i, [])
            if len(sent) >= 2: continue
            arrived_ok = it.get('due_mode') == 'arrival' and arrival
            time_ok = (dd and dd <= now_) or arrived_ok
            gap_ok = not sent or (sent[-1] and now_ - sent[-1] >= dt.timedelta(hours=NUDGE_GAP_H))
            if time_ok and gap_ok and not quiet(now_) and not away_now and (present or arrived_ok or sent):
                out['nudge_eligible'].append({'id': i, 'label': label, 'nudge_no': len(sent) + 1})
    out['nudge_eligible'] = out['nudge_eligible'][:MAX_NUDGES_RUN]
    # arrival decision (section 4)
    if arrival:
        early = False
        for i in out['away_open']:
            back = _p(items[i].get('back_by'))
            if back and now_ < back and quiet(now_): early = True
        out['arrival_mode'] = 'early' if early else 'normal'
        if early and (out['concern_line_used_tonight'] == 'yes' or dropped): out['arrival_mode'] = 'early_no_line'   # one line a night; none after concern_dropped
    return out


if __name__ == '__main__':
    r = due(present='--present' in sys.argv, arrival='--arrival' in sys.argv); print(json.dumps(r, ensure_ascii=False))
