"""ledger_views.py - builds every view from the events . Writes ONLY into 05_Schedules/ledger/ (LEDGER.csv) and its views/ folder, temp file then os.replace.
Replaces nothing that exists elsewhere; heartbeat_push.py and owner_digest.txt are untouched.
Views: LEDGER.csv, views/status.txt, views/todo.txt, views/morning.txt (Telegram HTML, labels only, deny-words replaced, max 3,700 characters cut at a section boundary), views/needs_you.json,
views/WHEN-YOU-ARE-BACK_<date>.md (markdown), views/built.stamp (the only place with a build time). `--arrival` prints the one arrival line and writes nothing.
If the events file is missing or blocked (more than 5 bad lines) every view says "Blocked: ledger not readable".
Usage: python ledger_views.py [--arrival] [--since "YYYY-MM-DD HH:MM"]"""
import os, re, sys, csv, json, html, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ledger_lib as L
import ledger_due as D

COLS = ['id', 'kind', 'label', 'time_in', 'said_at', 'source', 'words', 'type', 'project', 'department', 'owner', 'state', 'status_as_logged', 'next_action', 'options', 'effort_for_him', 'next_check', 'due', 'hold_by', 'hold_lift',
        'evidence', 'closed_time', 'closed_by', 'verified_by', 'parent', 'nudges_sent', 'last_event']   # fix 12 (K): label and the "to be verified" mark are visible in the csv
EFFORT = ['one-word', '1-min', '5-min', 'at-laptop', 'together']
MAXTG = 3700
BLOCKED = 'Blocked: ledger not readable'
DEFAULT_DENY = ['api key', 'secret key', 'private key', 'access key', 'token', 'password', 'payout', 'confidential', 'entity', 'payroll', 'budget', 'finance', 'health']   # fix 6 (K): phrases for keys, whole-word matching below


def has_deny(text, dw):
    """whole words and whole phrases, also their plurals (s, es, y to ies) and joined forms (api-key, api_key): keyboard, turkey, monkey and key art stay ordinary text (retest 26 Nov)"""
    t = re.sub(r'[-_]+', ' ', (text or '').lower())
    for w in dw:
        w = re.sub(r'[-_]+', ' ', w)
        forms = [re.escape(w) + r'(?:s|es)?']
        if w.endswith('y'): forms.append(re.escape(w[:-1]) + 'ies')
        if any(re.search(r'(?<!\w)' + f + r'(?!\w)', t) for f in forms): return True
    return False


def csv_safe(v):
    """fix 12 (K): a cell that starts with = + - @ would be run as a formula by a spreadsheet; one leading apostrophe, and one line"""
    if isinstance(v, str):
        v = L.clean(v)
        if v[:1] in ('=', '+', '-', '@'): v = "'" + v
    return v


def deny(d):
    p = os.path.join(d, 'DENY-WORDS.txt')
    try: return [w.strip().lower() for w in open(p, encoding='utf-8') if w.strip() and not w.startswith('#')] or DEFAULT_DENY
    except OSError: return DEFAULT_DENY


def tag(it):
    s = it.get('state', '')
    if s == 'not going to happen': return '❌'
    if s == 'done' and (it.get('verified_by') or it.get('type') in ('idea', 'question', 'decision')): return '✅'
    return '⏳'          # in process, open, held, waiting on owner, blocked, in force, and "done, not verified"


def closed(it): return tag(it) in ('✅', '❌')


def line_text(it, dw, tg=True):
    t = L.clean(it.get('label') or it.get('next_action') or it['id'])[:60]   # fix 5 (K): one line
    if has_deny(t, dw): return '1 item: see chat'   # fix 14 (K), decided here: the local markdown hides deny-listed labels too (same rule as Telegram)
    return t


def ask_text(it, dw, tg):
    t = L.clean(it.get('next_action') or it.get('label') or it['id'])
    if tg: t = t[:60]
    return '1 item: see chat' if has_deny(t, dw) else t


def counts(items):
    need = [i for i in items.values() if i.get('state') == 'waiting on owner']
    return {'done': sum(1 for i in items.values() if tag(i) == '✅'), 'in_process': len([i for i in items.values() if tag(i) == '⏳']), 'blocked': sum(1 for i in items.values() if i.get('state') == 'blocked'), 'needs_you': len(need)}


def headline(items):
    c = counts(items); return 'Agent status: %d in process (%d of them need you), %d blocked, %d done' % (c['in_process'], c['needs_you'], c['blocked'], c['done'])


def by_project(items, only=None):
    g = {}
    for it in items.values():
        if only and not only(it): continue
        g.setdefault(it.get('project', 'Other'), {}).setdefault(it.get('department', '') or '', []).append(it)
    return g


def render_groups(g, dw, b, tg=True):
    """b = (open, close) bold markers. One fact per line, tagged, grouped by project (departments indented under Department development)."""
    out = []
    for proj in sorted(g):
        out.append('%s%s%s' % (b[0], html.escape(proj) if tg else proj, b[1]))
        for dept in sorted(g[proj]):
            ind = ''
            if dept: out.append('- %s' % (html.escape(dept) if tg else dept)); ind = '    '
            for it in sorted(g[proj][dept], key=lambda x: x['id']):
                t = line_text(it, dw, tg); out.append('%s- %s %s (%s)' % (ind, tag(it), html.escape(t) if tg else t, it['id']))
        out.append('')
    return out


def cut(lines, limit=MAXTG):
    """cut at a section boundary (a blank line): keep whole sections while they fit; a section too big for what is left keeps its first lines that fit (retest 26 Nov: a group over the limit used to show nothing) and says how many lines and sections are left out"""
    secs = '\n'.join(lines).strip().split('\n\n'); out = []
    for idx, sec in enumerate(secs):
        if len('\n\n'.join(out + [sec])) <= limit - 60: out.append(sec); continue
        ls = sec.split('\n'); keep = []
        for ln in ls:
            if len('\n\n'.join(out + ['\n'.join(keep + [ln])])) > limit - 140: break
            keep.append(ln)
        rest = len(secs) - idx - 1
        if keep: return '\n\n'.join(out + ['\n'.join(keep)]) + '\n\n+%d more lines: see chat' % (len(ls) - len(keep)) + ('\n\n+%d more sections: see chat' % rest if rest else '')
        return '\n\n'.join(out) + '\n\n+%d more sections: see chat' % (len(secs) - idx)
    return '\n\n'.join(out)


def need_sorted(items):
    need = [i for i in items.values() if i.get('state') == 'waiting on owner']
    return sorted(need, key=lambda i: (EFFORT.index(i.get('effort_for_him')) if i.get('effort_for_him') in EFFORT else 9, i.get('time_in', '')))


def view_when_back(items, dw, tg):
    need = need_sorted(items); b = ('<b>', '</b>') if tg else ('**', '**'); e = (lambda x: html.escape(x)) if tg else (lambda x: x)
    c = {k: sum(1 for i in need if i.get('effort_for_him') == k) for k in EFFORT}
    out = ['%sNeeds you: %d items (%d one-word, %d at the laptop)%s' % (b[0], len(need), c['one-word'], c['at-laptop'], b[1]), '']
    for k, head in (('one-word', 'One word (about 1 minute each)'), ('1-min', 'One minute'), ('5-min', 'Five minutes'), ('at-laptop', 'Only you, at the laptop'), ('together', 'Together')):
        grp = [i for i in need if i.get('effort_for_him') == k]
        if not grp: continue
        out.append('%s%s%s' % (b[0], head, b[1]))
        for i in grp:
            out.append('- ⏳ %s: %s (%s)' % (e(i.get('project', '')), e(ask_text(i, dw, tg)), i['id']))
            if not tg:
                opts = i.get('options') or []
                for o in (opts if isinstance(opts, list) else [opts]): out.append('    - %s' % o)
        out.append('')
    return out


def build(d=None, clock=None, write=True):
    d = d or L.default_dir(); vd = os.path.join(d, 'views'); now_ = clock or dt.datetime.now(L.IST); stamp = now_.strftime(L.FMT)
    p = os.path.join(d, L.EVENTS); ok = os.path.exists(p) and not L.blocked(d)
    if not ok:
        views = {n: BLOCKED for n in ('status.txt', 'todo.txt', 'morning.txt')}; views['needs_you.json'] = json.dumps({'built': stamp, 'blocked': BLOCKED}); views['WHEN-YOU-ARE-BACK_%s.md' % now_.strftime('%Y-%m-%d')] = BLOCKED
        if write: _write_all(d, vd, views, None, stamp)
        return views
    items, info = L.replay(d); dw = deny(d); foot = ('\n(%d bad line in the events file, kept and reported)' % len(info['bad'])) if info['bad'] else ''
    due = D.due(d, now_)
    # status.txt: headline, Running (max 5), Blocked, Waiting count, Agent owes, Next checks (3)
    running = [i for i in sorted(items.values(), key=lambda x: x['id']) if i.get('state') in ('in process', 'open') and i.get('kind') != 'ask']
    st = ['<b>%s</b>' % html.escape(headline(items)), '', '<b>Running</b>']
    st += ['- ⏳ %s (%s)' % (html.escape(line_text(i, dw)), i['id']) for i in running[:5]] + (['- +%d more: see dashboard' % (len(running) - 5)] if len(running) > 5 else [])
    blk = [i for i in items.values() if i.get('state') == 'blocked']
    if blk: st += ['', '<b>Blocked</b>'] + ['- ⏳ %s (%s)' % (html.escape(line_text(i, dw)), i['id']) for i in blk]
    nd = counts(items)['needs_you']; st += ['', '<b>Waiting on Owner</b>', '- ⏳ %d items: send /todo' % nd]
    if due['agent_late']: st += ['', '<b>Agent owes</b>'] + ['- ⏳ late %d min: %s (%s)' % (x['late_by_min'], html.escape(x['label'][:60]), x['id']) for x in due['agent_late']]
    nc = sorted(((i.get('next_check', ''), i['id']) for i in items.values() if not closed(i) and i.get('next_check')))[:3]
    st += ['', '<b>Next checks</b>'] + (['- %s %s' % (t, i) for t, i in nc] if nc else ['- none set'])
    status = cut(st, 1200) + foot
    todo = cut(view_when_back(items, dw, True), MAXTG) + foot
    # morning: headline, Agent owes, his promises due today, quickest three, pointer
    closed_n = sum(1 for i in items.values() if tag(i) == '✅'); c = counts(items)
    mo = ['<b>Morning, Owner: %d closed, %d in process (%d of them need you)</b>' % (closed_n, c['in_process'], c['needs_you']), '', '<b>Agent owes you</b>']
    mo += (['- ⏳ late %d min: %s (%s)' % (x['late_by_min'], html.escape(x['label'][:60]), x['id']) for x in due['agent_late']] or ['- ⏳ none late'])
    today = [i for i in items.values() if i.get('kind') == 'commitment' and i.get('who') == 'owner' and not closed(i) and (i.get('due') or '')[:10] == stamp[:10]]
    if today: mo += ['', '<b>Your promises due today</b>'] + ['- ⏳ %s (%s)' % (html.escape(line_text(i, dw)), i['id']) for i in today]
    q = need_sorted(items)[:3]
    mo += ['', '<b>Needs you: quickest three</b>'] + (['- ⏳ %s (%s)' % (html.escape(line_text(i, dw)), i['id']) for i in q] or ['- none']) + (['- the other %d are in /todo' % (c['needs_you'] - len(q))] if c['needs_you'] > 3 else [])
    morning = cut(mo, MAXTG) + foot
    needs = {'built': stamp, 'counts': {'needs_you': c['needs_you'], **{k.replace('-', '_'): sum(1 for i in need_sorted(items) if i.get('effort_for_him') == k) for k in EFFORT}},
             'items': [{'id': i['id'], 'project': i.get('project', ''), 'ask': ask_text(i, dw, False), 'options': [o if not has_deny(o, dw) else '1 option: see chat' for o in (i.get('options') or [])], 'effort': i.get('effort_for_him', ''), 'read_more': i.get('words', '')} for i in need_sorted(items)]}   # retest 26 Nov: masked like the other views
    # the markdown when-back file: full text, grouped, with options
    wb = '\n'.join(view_when_back(items, dw, False)) + '\n\n' + '\n'.join(['**All items by project**', ''] + render_groups(by_project(items), dw, ('**', '**'), tg=False))
    views = {'status.txt': status, 'todo.txt': todo, 'morning.txt': morning, 'needs_you.json': json.dumps(needs, ensure_ascii=False, indent=1), 'WHEN-YOU-ARE-BACK_%s.md' % now_.strftime('%Y-%m-%d'): wb + foot}
    if write: _write_all(d, vd, views, items, stamp)
    return views


def _atomic(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True); tmp = path + '.tmp'
    open(tmp, 'w', encoding='utf-8', newline='\n').write(text); os.replace(tmp, path)


def _write_all(d, vd, views, items, stamp):
    for name, text in views.items():
        p = os.path.join(vd, name)
        if os.path.exists(p) and open(p, encoding='utf-8').read() == text: continue      # unchanged content: file untouched (no build time inside pushed files)
        _atomic(p, text)
    _atomic(os.path.join(vd, 'built.stamp'), stamp)
    if items is not None:
        rows = [{c: csv_safe(json.dumps(it.get(c), ensure_ascii=False) if isinstance(it.get(c), (list, dict)) else it.get(c, '')) for c in COLS} for _, it in sorted(items.items())]
        tmp = os.path.join(d, 'LEDGER.csv.tmp')
        with open(tmp, 'w', encoding='utf-8', newline='') as f:
            w = csv.DictWriter(f, COLS); w.writeheader(); w.writerows(rows)
        os.replace(tmp, os.path.join(d, 'LEDGER.csv'))


def arrival(d=None, clock=None, since=None):
    """one line: greeting, done since he left, blocked, needs you, quickest effort; a late item of the agent's comes first; at early arrival the odd-hours line replaces it"""
    d = d or L.default_dir(); now_ = clock or dt.datetime.now(L.IST); due = D.due(d, now_, arrival=True)
    if due['arrival_mode'] == 'early': return 'Up at %d, Owner? Holding everything non-urgent for the morning.' % now_.hour
    if due['arrival_mode'] == 'early_no_line': return ''
    if not os.path.exists(os.path.join(d, L.EVENTS)) or L.blocked(d): return BLOCKED
    items, _ = L.replay(d); c = counts(items); h = now_.hour; g = 'Morning' if 5 <= h < 12 else 'Afternoon' if h < 17 else 'Evening' if h < 22 else 'Late'
    since_t = since or (now_ - dt.timedelta(hours=24)).strftime(L.FMT)
    done_n = sum(1 for i in items.values() if tag(i) == '✅' and (i.get('closed_time') or '') >= since_t)
    need = need_sorted(items); quick = need[0].get('effort_for_him', '') if need else ''
    late = ('Late: %s, %d min over. ' % (due['agent_late'][0]['label'][:60], due['agent_late'][0]['late_by_min'])) if due['agent_late'] else ''
    return '%s, Owner. %s%d done since %s, %s blocked, %d need you%s.' % (g, late, done_n, since_t[11:], c['blocked'] or 'none', c['needs_you'], ('; quickest is %s' % quick) if quick else '')


if __name__ == '__main__':
    since = sys.argv[sys.argv.index('--since') + 1] if '--since' in sys.argv else None
    if '--arrival' in sys.argv: print(arrival(since=since))
    else:
        v = build(); print('views built: %s' % ', '.join(sorted(v)))
