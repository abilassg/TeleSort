"""Two computers with the same Telegram account keep the same sorting.
Each device writes only its own file, Device 01, Device 02 and so on, in a private channel made for this, so none can overwrite another. Before saving, it first reads
the newest lists of the others and joins them, item by item: for each item the latest change stays. They take turns in the quarter hour."""
import hashlib, json, logging, re, secrets, time
from datetime import datetime
from tg import APPS, TZ, Refused, Wait

log = logging.getLogger('drive')
SLOT = 900                      # with two computers: each saves every 15 minutes, at evenly spaced times (8:15 and 8:30, 8:22 and 8:37)
ALONE = 900
DAY = 86400
dump = lambda v: json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


class Sync:
    """Items: C chat, E Elite channel, D folder, L its icon and colour, M a message the app moved away, F your name and links for a file, K a copy in your channel, P place in Drive, N notes and tags, U parts and versions of a file sent from a computer,
    O order of chats, R order of main folders, S library name, X whether the Excel and web page lists are kept in the channel. `share` holds when each was last changed, and on which computer."""

    def sync_start(self):
        S = self.s; S.db.execute('CREATE TABLE IF NOT EXISTS share(k TEXT PRIMARY KEY, h TEXT, t INT, by TEXT)')
        S.db.execute("CREATE INDEX IF NOT EXISTS e_uid ON entry(uid)")
        self.me = S.kv('install')[:8]
        if not S.kv('born'): S.setkv('born', int(time.time()))
        if not S.kv('group'): S.setkv('group', self.me)
        if S.kv('seen') is None:                       # names given before 1.4 were kept only with the place in Drive
            S.db.execute("UPDATE file SET nm=(SELECT n FROM entry e WHERE e.file=file.id AND e.del=0 LIMIT 1) WHERE nm='' AND orig=0 AND EXISTS(SELECT 1 FROM entry e WHERE e.file=file.id AND e.del=0 AND e.n<>file.n)")
        self.notice(first=S.kv('seen') is None)

    # what this computer has now ------------------------------------------------
    @staticmethod
    def key(f): return f'{f["chat"]}:{f["m"]}'
    def val(self, k):
        """The present value of one item, or None when it is not there."""
        S = self.s; t, _, a = k.partition(':')
        if t == 'C': r = S.get('chat', int(a)); return [r['a'], r['onn']] if r else None
        if t == 'E': r = S.get('chat', int(a)); return r['el'] if r else None
        if t == 'L': r = S.get('folder', a); return [r['ic'], r['co']] if r and not r['del'] else None
        if t == 'M': c, m = a.split(':'); r = S.one('SELECT bad FROM file WHERE chat=? AND m=?', int(c), int(m)); return int(bool(r) and r['bad'] == 'moved')
        if t == 'U': c, m = a.split(':'); r = S.one('SELECT * FROM file WHERE chat=? AND m=?', int(c), int(m)); return self.extra(r) if r and r['up'] else None
        if t == 'D': r = S.get('folder', a); return [r['ch'], r['was']] if r and not r['del'] else None
        if t in 'FK':
            c, m = a.split(':'); r = S.one('SELECT * FROM file WHERE chat=? AND m=?', int(c), int(m))
            if not r: return None
            if t == 'K': o = S.get('file', r['orig']) if r['orig'] else None; return self.key(o) if o else None
            o = S.get('file', r['mate']) if r['mate'] > 0 else None; return [r['nm'], r['yt'], r['gd'], self.key(o) if o else '-' if r['mate'] < 0 else '']
        if t in 'PN':
            r = S.one("SELECT * FROM entry WHERE uid=?" + (" AND del=0" if t == "P" else ""), a)      # notes stay with a place that was taken out, in case it comes back
            return None if not r else [r['p'], r['why']] if t == 'P' else [r['notes'], json.loads(r['tags'])]
        if t == 'O': return [r['id'] for r in S.all('SELECT id FROM chat WHERE pos>0 AND del=0 ORDER BY pos, id')]
        if t == 'R': return [r['id'] for r in S.all("SELECT id FROM folder WHERE del=0 AND ord<900 AND instr(id,'/')=0 ORDER BY ord, id")]
        return int(S.kv('lists', 1)) if t == 'X' else S.kv('libname', '')
    PLAIN = {'E': 0, 'L': ['', ''], 'M': 0, 'C': ['', 0], 'F': ['', '', '', ''], 'N': ['', []], 'O': [], 'R': [], 'S': '', 'X': 1}

    def mark(self, k, now, by=None):
        """Notes that an item changed here. An item that still has its usual empty value is not kept."""
        S = self.s; v = self.val(k); h = '' if v is None else dump(v); r = S.one('SELECT * FROM share WHERE k=?', k)
        if (r['h'] if r else '' if v is None else dump(self.PLAIN.get(k[0]))) == h: return
        S.db.execute('INSERT INTO share VALUES(?,?,?,?) ON CONFLICT(k) DO UPDATE SET h=excluded.h, t=excluded.t, by=excluded.by', (k, h, max(now, r['t'] + 1) if r else now, by or self.me))

    def notice(self, first=False):
        """Looks through the rows that changed since the last look. Quick, so it runs every few seconds."""
        S = self.s; since = S.kv('seen', 0); rev = S.rev
        if since == rev and not first: return
        now = int(time.time() * 1000) if not first else 1 if S.one('SELECT 1 FROM entry LIMIT 1') or S.one('SELECT 1 FROM chat LIMIT 1') else 0      # what was here before counts as older than any change
        S.db.execute('SAVEPOINT look')
        try:
            C = S.all('SELECT id FROM chat WHERE rev>?', since)
            for r in C: self.mark(f'C:{r["id"]}', now); self.mark(f'E:{r["id"]}', now)
            D = S.all('SELECT id FROM folder WHERE rev>?', since)
            for r in D: self.mark('D:' + r['id'], now); self.mark('L:' + r['id'], now)
            for f in S.all("SELECT chat, m FROM file WHERE rev>? AND bad='moved'", since): self.mark('M:' + self.key(f), now)
            for f in S.all("SELECT chat, m, orig FROM file f WHERE rev>? AND (nm<>'' OR yt<>'' OR gd<>'' OR mate<>0 OR orig>0 OR EXISTS(SELECT 1 FROM share WHERE k='F:'||f.chat||':'||f.m))", since): self.mark(('K:' if f['orig'] else 'F:') + self.key(f), now)
            for f in S.all('SELECT chat, m FROM file WHERE rev>? AND up=1 AND del=0', since): self.mark('U:' + self.key(f), now)
            E = S.all('SELECT * FROM entry WHERE rev>? ORDER BY del, id', since)
            for e in E:                                # every place in Drive gets a name that is the same on all computers
                if e['del']: continue
                f = S.get('file', e['file']); b = self.key(f)
                if not e['uid'] or not e['uid'].startswith(b):
                    old = S.one('SELECT id, del FROM entry WHERE uid=?', b)
                    if old and old['del']: S.db.execute("UPDATE entry SET uid='' WHERE id=?", (old['id'],)); old = None
                    S.db.execute('UPDATE entry SET uid=? WHERE id=?', (b if not old else f'{b}:{secrets.token_hex(4)}', e['id']))
            for e in E:
                u = S.get('entry', e['id'])['uid']
                if u: self.mark('P:' + u, now); self.mark('N:' + u, now)
            if C: self.mark('O:', now)
            if D: self.mark('R:', now)
            self.mark('S:', now); self.mark('X:', now); S.setkv('seen', rev); S.db.execute('RELEASE look')
        except BaseException: S.db.execute('ROLLBACK TO look'); S.db.execute('RELEASE look'); raise

    # the list with the times of change ------------------------------------------------
    def stamps(self, d):
        """Adds to the saved list when and where each item was changed, and what was taken away."""
        S = self.s; T = {r['k']: r for r in S.all('SELECT * FROM share')}; J = {f['id']: f'{f["chat"]}:{f["m"]}' for f in d['files']}
        def put(o, k, a='at', b='by'):
            r = T.get(k)
            if r and r['h']: o[a] = r['t']; o[b] = r['by']
        for c in d['chats']: put(c, f'C:{c["id"]}'); put(c, f'E:{c["id"]}', 'eat', 'eby')
        for f in d['folders']: put(f, 'D:' + f['p']); put(f, 'L:' + f['p'], 'lat', 'lby')
        for f in d['files']: put(f, 'M:' + J[f['id']], 'mat', 'mby') if f.get('mv') else None
        for f in d['files']: put(f, 'U:' + J[f['id']], 'uat', 'uby') if f.get('up') else None
        for f in d['files']: put(f, ('K:' if f['orig'] else 'F:') + J[f['id']])
        for e in d['places']: put(e, 'P:' + e['uid']); put(e, 'N:' + e['uid'], 'nat', 'nby')
        d['gone'] = [[r['k'], r['t'], r['by']] for r in T.values() if not r['h'] and r['k'][0] in 'DP' and r['t'] > 1]
        d['order'] = [[k, self.val(k), T[k]['t'], T[k]['by']] for k in ('O:', 'R:', 'S:', 'X:') if k in T]
        return {**d, 'group': S.kv('group'), 'name': self.pc, 'born': S.kv('born'), 'device': S.kv('devno', 0)}

    def items(self, d):
        """A saved list of another computer -> {item: (time, computer, value, facts)}. Everything is checked; odd lines are left out."""
        from core import clean
        out = {}; J = {f['id']: f for f in d['files']}; key = lambda i: f'{J[i]["chat"]}:{J[i]["m"]}'
        def add(k, o, v, facts=None, a='at', b='by'):
            if isinstance(o.get(a), int) and isinstance(o.get(b), str) and 0 <= o[a] < (time.time() + DAY) * 1000: out[k] = (o[a], o[b][:8], v, facts)
        for c in d['chats']: add(f'C:{int(c["id"])}', c, [str(c['a'])[:80], int(bool(c['onn']))], c); add(f'E:{int(c["id"])}', c, int(bool(c.get('el'))), None, 'eat', 'eby')
        for f in d['folders']:
            if clean(f['p']) == f['p'] and f['p']: add('D:' + f['p'], f, [int(f['ch']), int(f['was'])]); add('L:' + f['p'], f, [str(f.get('ic', ''))[:20], str(f.get('co', ''))[:20]], None, 'lat', 'lby')
        for f in d['files']:
            if f['orig'] and f['orig'] not in J: continue
            if f.get('up'): add('U:' + key(f['id']), f, f['up'], (f,), 'uat', 'uby')
            if f.get('mv'): add('M:' + key(f['id']), f, 1, (f,), 'mat', 'mby')
            if f['orig']: add('K:' + key(f['id']), f, key(f['orig']), (f, J[f['orig']]))
            else: add('F:' + key(f['id']), f, [f['nm'], f['yt'], f['gd'], key(f['mate']) if f['mate'] > 0 and f['mate'] in J else '-' if f['mate'] else ''], (f, J.get(f['mate']) if f['mate'] > 0 else None))
        for e in d['places']:
            if not str(e.get('uid', '')).startswith(key(e['file'])) or clean(e['p']) != e['p'] or not e['p']: continue
            add('P:' + e['uid'], e, [e['p'], dump_why(e['why'])], (J[e['file']], e['st'])); add('N:' + e['uid'], e, [str(e['notes'])[:4000], [str(t)[:40] for t in e['tags']]], None, 'nat', 'nby')
        for k, t, b in d.get('gone', []):
            if re.match(r'[DP]:.', k): add(k, {'at': t, 'by': b}, None)
        for k, v, t, b in d.get('order', []):
            if k in ('O:', 'R:', 'S:', 'X:'): add(k, {'at': t, 'by': b}, v)
        return out

    def join(self, d):
        """Takes over what was changed later on the other computer. Its own later changes stay. Returns how many items came in."""
        from core import LIST_KINDS, clean, flat
        self.notice(); S = self.s; T = {r['k']: (r['t'], r['by']) for r in S.all('SELECT k, t, by FROM share')}
        X = self.items(d); new = {k: x for k, x in X.items() if x[:2] > T.get(k, (-1, ''))}
        for k in [k for k, x in new.items() if k[0] == 'P' and x[2] is not None and 'N' + k[1:] in X and not S.one('SELECT 1 FROM entry WHERE uid=?', k[2:])]: new['N' + k[1:]] = X['N' + k[1:]]
        if not new and not any(e['st'] in ('no', 'err') for e in d['places']): return 0
        kept, S.log = S.log, None; ids = {}; touched = set()
        def file(f):
            k = (int(f['chat']), int(f['m']))
            if k not in ids: r = S.one('SELECT id FROM file WHERE chat=? AND m=?', *k); ids[k] = r['id'] if r else S.add('file', chat=k[0], m=k[1], **self.facts(f))
            return ids[k]
        order = 'DLCEUFKMPNORSX'; L = sorted(new.items(), key=lambda x: (x[1][2] is None, order.index(x[0][0]), x[0]))
        try:
            with S:
                for k, (t, by, v, more) in L:
                    S.db.execute('SAVEPOINT one')
                    try:
                        w = k[0]; a = k[2:]
                        if w == 'D' and v is None:
                            if a != 'Trash' and S.get('folder', a): S.put('folder', a, **{'del': 1})
                        elif w == 'D': self.mkdirs(a); S.put('folder', a, ch=v[0], was=v[1])
                        elif w == 'L':
                            if v and S.get('folder', a): S.put('folder', a, ic=re.sub(r'[^a-z]', '', v[0]), co=v[1] if v[1] in self.COLOURS else '')
                        elif w == 'E':
                            if S.get('chat', int(a)): S.put('chat', int(a), el=v, ew='')
                        elif w == 'M':
                            i = file(more[0]); S.put('file', i, bad='moved', bd=time.strftime('%Y-%m-%d'), rm=0); touched |= {e['id'] for e in self.spots(S.get('file', i)['orig'] or i)}
                        elif w == 'U': i = file(more[0]); self.uplift(i, v); S.put('file', i, date=self.facts(more[0])['date'], d=more[0]['d'])
                        elif w == 'C':
                            i = int(a); old = S.get('chat', i)
                            if not old and more['k'] not in LIST_KINDS: raise ValueError(k)
                            S.put('chat', i, a=flat(v[0])[:80], onn=v[1], **({} if v[1] else {'sy': 0}), **({} if old else {'t': str(more['t'])[:300], 'k': more['k'], 'link': f'https://t.me/c/{-i - 10 ** 12}/' if i < -10 ** 12 else ''}))
                        elif w == 'F':
                            i = file(more[0]); x = self.facts(more[0]); S.put('file', i, nm=x['nm'], yt=x['yt'], gd=x['gd'], mate=file(more[1]) if more[1] else -1 if v[3] == '-' else 0)
                            f = S.get('file', i)
                            for e in self.spots(i): S.put('entry', e['id'], n=self.called(f))
                        elif w == 'K':
                            o = file(more[1]); S.put('file', file(more[0]), orig=o); touched |= {e['id'] for e in self.spots(o)}
                        elif w == 'P':
                            e = S.one('SELECT * FROM entry WHERE uid=?', a)
                            if v is None:
                                if e: S.put('entry', e['id'], **{'del': 1})
                            else:
                                if e: S.put('entry', e['id'], p=v[0], why=v[1], **{'del': 0}); i = e['id']
                                else: o = file(more[0]); i = S.add('entry', file=o, p=v[0], why=v[1], uid=a, n=self.called(S.get('file', o)), **{'del': 0})
                                touched.add(i)
                                if more[1]: S.put('entry', i, st='away', at=int(time.time()))      # the computer where it was moved sends the copy
                                elif not e or e['p'] != v[0]: S.put('entry', i, st='')
                        elif w == 'N':
                            e = S.one('SELECT id FROM entry WHERE uid=?', a)
                            if e: S.put('entry', e['id'], notes=v[0], tags=json.dumps(v[1], ensure_ascii=False))
                        elif w == 'O':
                            P = {int(i): n + 1 for n, i in enumerate(v)}
                            for r in S.all('SELECT id, pos FROM chat WHERE del=0'): S.put('chat', r['id'], pos=P.get(r['id'], 0))
                            S.setkv('ordv', S.kv('ordv', 0) + 1)
                        elif w == 'R':
                            for n, p in enumerate(p for p in v if isinstance(p, str) and '/' not in p and p != 'Trash' and self.folder(p)): S.put('folder', p, ord=n)
                        elif w == 'S': S.setkv('libname', flat(v)[:60])
                        elif w == 'X': S.setkv('lists', int(bool(v)))
                        S.db.execute('INSERT INTO share VALUES(?,?,?,?) ON CONFLICT(k) DO UPDATE SET h=excluded.h, t=excluded.t, by=excluded.by', (k, '?', t, by)); S.db.execute('RELEASE one')
                    except (KeyError, TypeError, ValueError, ZeroDivisionError, AttributeError, IndexError) as x: S.db.execute('ROLLBACK TO one'); S.db.execute('RELEASE one'); ids.clear(); log.warning('one line of the other list left out: %s %r', k, x)
                self.untangle(); self.whole()
                for i in touched: self.relink(i)
                for e in d['places']:                  # the other computer could not send it: say so here too
                    if e['st'] in ('no', 'err') and (r := S.one("SELECT id FROM entry WHERE uid=? AND st='away'", str(e.get('uid')))): S.put('entry', r['id'], st=e['st'], er=str(e['er'])[:200])
                for r in S.all("SELECT k FROM share WHERE h='?'"): v = self.val(r['k']); S.db.execute('UPDATE share SET h=? WHERE k=?', ('' if v is None else dump(v), r['k']))
                self.overtaken()                       # after the times were noted, so the other device hears of it
                for k in [k for k, x in new.items() if k[0] == 'D' and x[2] is None and self.folder(k[2:])]:      # it still holds files here, so it stays, and the other computer hears of it
                    S.db.execute('UPDATE share SET t=max(t+1,?), by=? WHERE k=?', (int(time.time() * 1000), self.me, k))
        finally: S.log = kept
        self.notice(); self.go.set() if any(k[0] == 'C' for k in new) else None; self.work.set(); self.ring(); log.info('%d changes from %s', len(new), d.get('name') or 'another computer'); return len(new)

    def relink(self, i):
        """Points a file in Drive to the copy that is already in its channel."""
        e = self.s.get('entry', i); c = self.goes(e['p'])
        if c and not e['del'] and any(r['chat'] == c for r in self.living(e['file'])): self.route(i)
        elif (not e['cm'] or self.at(e)['bad'] == 'moved') and (r := self.s.one("SELECT chat, m FROM file WHERE orig=? AND del=0 AND bad='' ORDER BY rm, id DESC LIMIT 1", e['file'])): self.s.put('entry', i, ch=r['chat'], cm=r['m'])      # until its own copy is sent

    def linked(self, d):
        """After Bring it back: from now on both computers belong together."""
        S = self.s; S.db.execute('DELETE FROM share'); S.setkv('group', str(d.get('group') or str(d.get('install', ''))[:8] or self.me)[:16]); S.setkv('born', int(time.time())); S.setkv('seen', 0); self.notice(first=True)
        try: X = self.items(d)
        except (KeyError, TypeError, ValueError, AttributeError): X = {}
        for k, x in X.items():
            v = self.val(k); S.db.execute('INSERT INTO share VALUES(?,?,?,?) ON CONFLICT(k) DO UPDATE SET h=excluded.h, t=excluded.t, by=excluded.by', (k, '' if v is None else dump(v), x[0], x[1]))
        S.setkv('stamps', {})

    # reading, joining, saving ------------------------------------------------
    def mates(self):
        """The other computers with this list that saved something in the last 30 days."""
        return {k: m for k, m in self.s.kv('mates', {}).items() if m['saved'] > time.time() - 30 * DAY}

    async def read_others(self):
        S = self.s; seen = S.kv('stamps', {}); n = 0; h = S.kv('home', 0); mine = S.kv('listmsg', 0) if getattr(self, 'own_read', 0) else 0; at = S.kv('listchat', 0); L = []
        if h:
            devs = {}
            for m, stamp, name, d in await self.tg.lists_in(h, seen, mine if at == h else 0): devs[str(m)] = int(name.split()[1]); L.append((f'{h}:{m}', stamp, d))
            S.setkv('devs', devs)
        L += [(str(m), stamp, d) for m, stamp, d in await self.tg.lists_since(seen, mine if not at else 0)]
        for key, stamp, d in L:
            if d is None and key not in seen and not key.endswith(f':{mine}'): seen[key] = stamp      # not readable
            if d is None: continue
            seen[key] = stamp
            if not isinstance(d, dict) or d.get('app') not in APPS or d.get('format') != 1 or d.get('owner') != S.kv('ownerid') or d.get('group') != S.kv('group'): continue
            who = str(d.get('install', ''))[:8]
            try: n += self.join(d)
            except (KeyError, TypeError, ValueError, AttributeError) as x: log.warning('the list of another computer could not be read: %r', x); continue
            if who != self.me: M = S.kv('mates', {}); M[who] = {'name': str(d.get('name') or 'another computer')[:60], 'no': int(d.get('device') or 0), 'saved': int(d.get('saved', 0)), 'born': int(d.get('born', 0))}; S.setkv('mates', M)
        self.own_read = 1; S.setkv('stamps', seen); return n

    async def exchange(self, now=False):
        """First the newest from the others, then its own list with both."""
        await self.home(); self.notice(); await self.read_others(); L = self.s.all("SELECT id FROM entry WHERE st='away' AND del=0")
        if L:
            with self.s:
                for e in L: self.relink(e['id'])      # the copy may have come another way
        self.mend(); done = await self.save_list(now); await self.tidy_old(); return done

    # the private channel for syncing ----------------------------------------------
    def title(self): return (self.s.kv('owner', {}).get('name') or 'My').strip() + "'s TeleSort"

    def own_private(self): return [c['id'] for c in self.found if c['k'] == 'Channels' and c.get('cr') and c.get('ok')]

    async def home(self, make=False):
        """Finds the channel, or makes it. It is known by its number and its first message, so any name will do."""
        S = self.s; h = S.kv('home', 0); C = {c['id'] for c in self.found}
        if time.time() - getattr(self, 'homed', 0) > DAY or (h and h not in C):      # once a day also: two devices that started together may have made two channels; the older one is used
            if h and h not in C: self.found = await self.tg.chats()      # another device may have made a new one a moment ago
            C = {c['id'] for c in self.found}; f = await self.tg.find_home(self.own_private())
            if not f and h in C: f = h                 # its first message was deleted; it is still the right channel
            if f != h: S.setkv('home', f); S.setkv('homemark', 0); S.setkv('devs', {}); h = f
            self.homed = time.time()
        if not h and make:
            self.found = await self.tg.chats(); h = await self.tg.find_home(self.own_private()); S.setkv('home', h) if h else None
        if not h and make:
            t = self.title(); c = await self.tg.new_channel(t, 'TeleSort keeps your devices in sync here. Please do not delete.'); h = c['id']; S.setkv('home', h); S.setkv('homename', t); S.setkv('homemark', 0); self.found.append({**c, 'cr': 1})
        if not h: return 0
        if not S.kv('homemark'): await self.tg.mark_home(h); S.setkv('homemark', 1)
        t = self.title(); was = S.kv('homename')
        if was and was != t and next((c['t'] for c in self.found if c['id'] == h), was) == was:      # his Telegram name changed, or the app got its new name in 2.8. A name he gave the channel himself stays
            try: await self.tg.retitle(h, t); S.setkv('homename', t)
            except (Refused, Wait) as e: log.info('the channel keeps its old name for now: %s', e)      # tried again next time; saving goes on
        elif was != t: S.setkv('homename', t)
        r = S.get('chat', h)
        if r and (not r['del'] or r['onn']):
            with S: S.put('chat', h, onn=0, ok=0, own=0, **{'del': 1})
        return h

    def number(self):
        """Device 01 is the first device that saved its file here. A number is never used twice, also when two devices start together."""
        S = self.s; no = S.kv('devno', 0); own = str(S.kv('listmsg', 0)) if S.kv('listchat', 0) == S.kv('home', 0) else ''; D = {m: n for m, n in S.kv('devs', {}).items() if m != own}
        if not no or (no in D.values() and (not own or any(n == no and int(m) < int(own) for m, n in D.items()))): no = max([0, *D.values()]) + 1; S.setkv('devno', no)
        return no

    async def tidy_old(self):
        """The list moved from Saved Messages to the channel: the old file goes away, but only after the new one was read back and fits."""
        S = self.s; old = S.kv('oldmsg', 0)
        if not old or not S.kv('home', 0) or S.kv('listchat', 0) != S.kv('home', 0) or not S.kv('listmsg', 0): return
        d = await self.tg.read_list(S.kv('home'), S.kv('listmsg')); me = S.kv('install')
        if not isinstance(d, dict) or d.get('install') != me or d.get('owner') != S.kv('ownerid') or len(d.get('places', [])) != S.kv('listn', -1): return
        if await self.tg.drop_old_list(old, S.kv('ownerid'), me): log.info('the old list in Saved Messages was replaced by the one in the channel')
        S.setkv('oldmsg', 0)

    def turn(self, at=None):
        """Seconds until this computer's next turn. Alone: a quarter of an hour. With others: evenly spaced, the oldest first."""
        M = self.mates()
        if not M: return ALONE
        L = sorted([(self.s.kv('born'), self.me), *((m['born'], k) for k, m in M.items())]); at = time.time() if at is None else at; off = L.index((self.s.kv('born'), self.me)) * SLOT / len(L)
        return max(5, SLOT - (at - off) % SLOT)

    async def already_there(self, dst, F):
        """With two computers: is one of these files in the channel already, sent by the other one a moment ago? Returns {file: message}."""
        if not self.mates(): return {}
        S = self.s; W = self.__dict__.setdefault('watch', {}).setdefault(dst, {'top': 0, 'new': {}}); out = {}; top = W['top']
        async for x in self.tg.files(dst, W['top']):      # only what came since the last look; the first time, the last two days
            if x['date'] < time.time() - 2 * DAY: break
            W['new'][x['m']] = x; top = max(top, x['m'])
        W['top'] = top
        for m in [m for m in W['new'] if S.one('SELECT 1 FROM file WHERE chat=? AND m=? AND (orig>0 OR bad<>\'\' OR up=1 OR del=1)', dst, m)]: W['new'].pop(m)      # already known
        for f in F:
            hit = next((x for _, x in sorted(W['new'].items()) if x['size'] == f['size'] and (x['n'] == f['n'] or (x['nn'] and f['nn'])) and same_number(x, f)), None)
            if hit and (r := self.row(dst, hit['m'])) and r['id'] == f['id']: W['new'].pop(hit['m']); hit = None      # that is the original itself
            if hit: W['new'].pop(hit['m']); out[f['id']] = hit
        if out:                                       # is it still there at this moment? The other computer may have moved it on
            gone = await self.tg.missing(dst, [x['m'] for x in out.values()]); out = {i: x for i, x in out.items() if x['m'] not in gone}
        return out


def same_number(x, f): return not x.get('did') or not f['did'] or x['did'] == f['did']      # a forwarded copy keeps Telegram's own number of the file; another file with the same name and size has another one
def dump_why(w): return json.dumps({k: w[k] for k in ('k', 'at', 'dp', 'lib', 'ch', 'clr', 'gone') if k in w}, ensure_ascii=False) if w else ''
