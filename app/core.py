"""The rules of TeleSort: what may move where, what is sent to which channel, and the 15-minute sync."""
import asyncio, hashlib, json, logging, os, re, secrets, time      # the one safe way to take a file out of its old place is Core.rearrange
from datetime import datetime
from urllib.parse import urlsplit
import clock, host
from lists import Lists
from sync import SLOT, Sync, same_number
from tg import APPS, ENDING, LIST, OLDLIST, TZ, Refused, SignedOut, Wait, headline

log = logging.getLogger('drive')
KINDS = ['Channels', 'Groups', 'Bots', 'Personal chats', 'Saved Messages']
LIST_KINDS = KINDS
BOOKS = ('pdf', 'cbr', 'cbz', 'cb7', 'epub', 'mobi', 'azw3', 'djvu')
LEFT = 'No longer in your Telegram chats'
PICK = 'Choose a private channel for '
MOVED = 'moved'                 # this message is no longer there because the app moved the file to another Elite channel


class No(Exception):
    """A plain sentence for the person. `need` names a main folder that has no channel yet."""
    def __init__(self, text, need=''): super().__init__(text); self.need = need


def clean(p): return '/'.join(x for x in (re.sub(r'[\x00-\x1f\x7f]', '', s).strip()[:120] for s in re.split(r'[/\\]', str(p))) if x not in ('', '.', '..'))
def flat(n): return re.sub(r'[\x00-\x1f\x7f]', '', re.sub(r'[/\\]', '-', str(n))).strip()[:200]
def main(p): return p.split('/')[0]
def ups(p): a = p.split('/') if p else []; return ['/'.join(a[:i + 1]) for i in range(len(a))]
def under(p, d): return not d or p == d or p.startswith(d + '/')
def ext(f): return f['x'] or (f['n'].rsplit('.', 1)[1].lower() if ENDING.search(f['n']) else 'file')
def why_(e): return json.loads(e['why']) if e['why'] else {}
def ids(v):
    if not isinstance(v, list) or len(v) > 200000 or not all(isinstance(i, int) and not isinstance(i, bool) for i in v): raise No('That request was not understood.')
    return v
def text(v, n=2000):
    if not isinstance(v, str): raise No('That request was not understood.')
    return v[:n]


class Core(Lists, Sync):
    def __init__(self, store, tg):
        self.s = store; self.tg = tg; self.tick = 1; self.bell = asyncio.Event(); self.work = asyncio.Event(); self.go = asyncio.Event()
        self.busy = ''; self.note = ''; self.beat = time.monotonic(); self.next = 0; self.last = self.s.kv('synced', 0); self.done = 0; self.pause = 3; self.met = False; self.offer = None; self.found = []; self.save = asyncio.Event(); self.checking = ''; self.now = asyncio.Event(); self.lost = 0; self.looked = False; self.trash = asyncio.Lock(); self.trashat = 0
        if not self.s.kv('install'): self.s.setkv('install', secrets.token_hex(8))
        if not self.s.kv('begun'):
            with self.s:
                for i, d in enumerate(['Personal', 'Professional', 'Entertainment', 'Trash']): self.s.put('folder', d, ord=999 if d == 'Trash' else i)
                self.s.setkv('begun', 1)
        self.better_names(); self.own_order(); self.numbers(); self.version_ones(); self.pc = re.sub(r'[^\w .-]', '', host.name()).strip()[:40] or 'computer'; self.who = 'app'; self.sync_start()

    def better_names(self):
        """Once after updating to 1.9: photos that were named after a line of dashes get the real title from the caption kept with them."""
        S = self.s; n = 0
        if S.kv('titles'): return 0
        with S:
            for f in S.all("SELECT id, n, x, txt, date, nm, orig FROM file WHERE nn=1 AND txt<>''"):
                new = headline(f['txt']) or (f"Photo {datetime.fromtimestamp(f['date'], TZ):%d %b %Y, %H-%M}" if f['x'] == 'jpg' else f['n'])
                if new == f['n']: continue
                S.put('file', f['id'], n=new); n += 1
                if not f['orig'] and not f['nm']:
                    for e in self.spots(f['id']):
                        if e['n'] == f['n']: S.put('entry', e['id'], n=new)
            S.db.execute("UPDATE chat SET au=''")      # covers are matched only for ticked files since 1.9
            S.setkv('titles', 1)
        log.info('%d photos got their title from the caption', n); return n

    def own_order(self):
        """Once after updating to 2.1: stars become the first places of his own order, and Trash has no channel any more."""
        S = self.s
        if S.kv('v21'): return
        with S:
            for i, r in enumerate(S.all("SELECT id FROM chat WHERE star=1 AND del=0 ORDER BY CASE WHEN a<>'' THEN a ELSE t END COLLATE NOCASE")): S.put('chat', r['id'], pos=i + 1, star=0); S.setkv('ordv', 1)
            if S.get('folder', 'Trash'): S.put('folder', 'Trash', ch=0)
            for e in S.all("SELECT id, p FROM entry WHERE del=0 AND st IN ('wait','err','no')"):
                if main(e['p']) == 'Trash': S.put('entry', e['id'], st='', er='')
            S.setkv('v21', 1)

    def numbers(self):
        """Once after updating to 2.4: the complete check runs soon, because it also reads Telegram's own number of each file, and endings that are missing."""
        if self.s.kv('v24'): return
        if self.s.kv('allchecked', 0): self.s.setkv('allchecked', int(time.time()) - 129601)
        self.s.setkv('v24', 1)

    def version_ones(self):
        """Once after updating to 2.6: files that were backed up before then show V1. And channels that lost Elite only because of other people say no reason any more."""
        S = self.s
        if S.kv('v26'): return
        with S:
            if S.one("SELECT 1 FROM sqlite_master WHERE name='bkf'"):
                for r in S.all('SELECT DISTINCT f.id FROM bkf JOIN file f ON f.id=bkf.file WHERE f.up=1 AND f.ver=0 AND f.su=0'): S.put('file', r['id'], ver=1)
            self.untangle()
            for r in S.all("SELECT id FROM chat WHERE ew LIKE '% in this channel'"): S.put('chat', r['id'], ew='')
        S.setkv('v26', 1)

    def ring(self):
        """Tell open pages that something is new."""
        self.tick += 1; self.beat = time.monotonic(); b, self.bell = self.bell, asyncio.Event(); b.set()

    # looking things up --------------------------------------------------
    def folder(self, p): r = self.s.get('folder', p); return r if r and not r['del'] else None
    def entry(self, i):
        r = self.s.get('entry', i)
        if not r or r['del']: raise No('That file is no longer in Drive. The page is now up to date.')
        return r
    def file(self, i):
        r = self.s.get('file', i)
        if not r or r['del']: raise No('That file is no longer in the list.')
        return r
    def spots(self, fid): return self.s.all('SELECT * FROM entry WHERE file=? AND del=0 ORDER BY id', fid)
    def inside(self, d): return self.s.all("SELECT * FROM entry WHERE del=0 AND (p=? OR substr(p,1,?)=?) ORDER BY id", d, len(d) + 1, d + '/')
    def folders(self, d=''): return [r for r in self.s.all('SELECT * FROM folder WHERE del=0 ORDER BY id') if under(r['id'], d)]
    def nick(self, c): r = self.s.get('chat', c); return (r['a'] or r['t']) if r else 'a chat'
    def mine(self, c):
        """May copies go there? Only a private channel that is his, or where he is an admin who can post. Until the first sync after an update (-1) the old rule counts."""
        r = self.s.get('chat', c); return bool(r and r['k'] == 'Channels' and not r['del'] and (r['ok'] == 1 or (r['ok'] < 0 and r['own'])))
    def goes(self, p): f = self.folder(main(p)); return f['ch'] if f else 0      # the channel for copies of this place; 0 for Trash, unless he chose one
    def libname(self): return self.s.kv('libname', '') or 'Telegram library'

    # one file in several places -------------------------------------------
    def elite(self, c): r = self.s.get('chat', c) if c else None; return bool(r and r['el'] and self.mine(c))      # private and his own. There may be other people in it whom he trusts
    def root(self, r): return r['orig'] or r['id']
    def family(self, fid): return self.s.all('SELECT * FROM file WHERE del=0 AND (id=? OR orig=?) ORDER BY orig>0, id', fid, fid)      # the original and the copies of it
    def twins(self, f): return self.s.all('SELECT * FROM file WHERE tw=? AND id<>? AND del=0 AND orig=0 ORDER BY id', f['tw'], f['id']) if f['tw'] else []      # the very same file in other chats
    def living(self, fid):
        f = self.s.get('file', fid); return [r for r in [*self.family(fid), *self.twins(f)] if not r['bad']]
    def blocked(self, r): c = self.s.get('chat', r['chat']); return bool(r['nf'] or (c and c['nf']))
    def source(self, fid):
        """The message a copy is made from: the original, or, if that is gone, any other place where the file still is."""
        L = self.living(fid); return next((r for r in L if not self.blocked(r)), L[0] if L else self.s.get('file', fid))
    def same(self, r):
        """The file this row stands for. If the very same file of another chat is sorted already, it is that one."""
        i = self.root(r)
        if self.spots(i): return i
        return next((t['id'] for t in self.twins(self.s.get('file', i)) if self.spots(t['id'])), i)
    def row(self, c, m): return self.s.one('SELECT * FROM file WHERE chat=? AND m=? AND del=0', c, m) if m else None
    def at(self, e): return self.row(e['ch'], e['cm']) or self.s.get('file', e['file'])      # the message this place in Drive points to now
    def leave(self, r, c):
        """The file goes from the message r to the channel c. Between two Elite channels it is a rearrangement: the old message may go, once the new one is checked."""
        if r and r['pt']: return False                # a very large file in several messages: the old copy simply stays
        if r and not r['bad'] and c and r['chat'] != c and self.elite(r['chat']) and self.elite(c): self.s.put('file', r['id'], rm=1); return True
        return False

    def number_twins(self, D):
        """Files with the same number in Telegram are the very same file, posted or forwarded in several chats."""
        for d in {d for d in D if d}:
            L = self.s.all('SELECT id, tw FROM file WHERE did=? AND orig=0 AND del=0 ORDER BY id', d)
            for r in L:
                if r['tw'] != (t := L[0]['id'] if len(L) > 1 else 0): self.s.put('file', r['id'], tw=t)

    # files sent from a computer: parts and versions -----------------------
    def extra(self, r): return [r['n'], r['size'], json.loads(r['pt'] or '[]'), r['ver'], json.loads(r['old'] or '[]'), r['sha']]
    def hide_parts(self, i):
        """The second and later parts of a very large file, and its older versions, are not files of their own in Library."""
        S = self.s; r = S.get('file', i)
        def hide(c, m, su):
            x = S.one('SELECT * FROM file WHERE chat=? AND m=?', c, m); su = su if not x or x['id'] != i else 0
            if not x: S.db.execute("INSERT INTO file(chat,m,n,size,date,d,su,del,rev) VALUES(?,?,'',0,0,'2000-01-01',?,1,?)", (c, m, su, S.rev))
            elif x['id'] != i: S.put('file', x['id'], su=su, rm=0, **{'del': 1})
        for m, _ in json.loads(r['pt'] or '[]')[1:]: hide(r['chat'], m, 0)
        for v, c, m, z, d, pt, more in json.loads(r['old'] or '[]'):
            hide(c, m, i)
            for k, _ in pt[1:]: hide(c, k, 0)
            for a, b in more: hide(a, b, i)            # the same old version in another of his channels

    def supersede(self, a, b):
        """The file b is the next version of the file a. It takes over the places in Drive, the name, notes, tags and links. The older messages stay in Telegram."""
        S = self.s; f = S.get('file', a); E = self.spots(a); r = self.at(E[0]) if E else f; r = r if not r['bad'] else self.source(a)
        old = [[max(1, f['ver']), r['chat'], r['m'], f['size'], r['d'], json.loads(r['pt'] or '[]'), [[x['chat'], k] for x in self.family(a) if x['id'] != r['id'] for k in [x['m'], *(p[0] for p in json.loads(x['pt'] or '[]')[1:])]]], *json.loads(f['old'] or '[]')]
        S.put('file', b, ver=max(1, f['ver']) + 1, old=json.dumps(old), nm=f['nm'] if f['nm'] != S.get('file', b)['n'] else '', yt=f['yt'], gd=f['gd'], mate=f['mate']); name = self.called(S.get('file', b)); mv = {}
        for c in self.covers(a): S.put('file', c['id'], mate=b)
        for e in E: mv[e['id']] = S.add('entry', file=b, p=e['p'], n=name, notes=e['notes'], tags=e['tags'], why=e['why'], **{'del': 0}); S.put('entry', e['id'], **{'del': 1})
        for x in self.family(a): S.put('file', x['id'], su=b, rm=0, go=0, tw=0, **{'del': 1})
        S.put('file', a, su=b); self.hide_parts(b)
        for i in mv.values(): self.route(i)

    def overtaken(self):
        """Another device moved a file at the moment a newer version came: the newer version goes to that place."""
        S = self.s
        for e in S.all('SELECT e.*, f.su FROM entry e JOIN file f ON f.id=e.file WHERE e.del=0 AND f.su>0'):
            i = e['su']; n = 0
            while (g := S.get('file', i)) and g['su'] and n < 9999: i = g['su']; n += 1
            S.put('entry', e['id'], **{'del': 1}); T = self.spots(i)
            if T: S.put('entry', T[0]['id'], p=e['p'], why=e['why']); self.route(T[0]['id'])
            elif g: self.route(S.add('entry', file=i, p=e['p'], n=self.called(g), notes=e['notes'], tags=e['tags'], why=e['why'], **{'del': 0}))

    def untangle(self):
        """Two devices that sent the same file at the same moment may each have taken the other message for the copy. One of the two is the original again, the same one on both devices."""
        S = self.s
        for r in S.all('SELECT a.id x, b.id y FROM file a JOIN file b ON b.id=a.orig WHERE a.orig>0 AND b.orig=a.id AND a.id<=b.id'):
            L = [S.get('file', i) for i in {r['x'], r['y']}]; L.sort(key=lambda f: (not S.one('SELECT 1 FROM entry WHERE file=? AND del=0', f['id']), not f['up'], f['date'], f['m'], f['chat'])); S.put('file', L[0]['id'], orig=0)

    # building blocks ----------------------------------------------------
    def mkdirs(self, p):
        for d in ups(p):
            if not self.folder(d):
                n = self.s.one('SELECT max(ord) o FROM folder WHERE ord<900')['o'] or 0
                self.s.put('folder', d, **{'del': 0}, **({'ord': n + 1} if '/' not in d else {}))

    def target(self, p):
        """Checks a destination before anything is changed."""
        p = clean(p)
        if not p: raise No('Choose a folder.')
        m = main(p); f = self.folder(m)
        if not f: raise No(f'The main folder {m} does not exist.')
        if m != 'Trash' and not (f['ch'] and self.mine(f['ch'])): raise No(f'{PICK}{m} first.', m)
        return p

    def route(self, e):
        """Decides which message a Drive file links to, and whether a copy must be sent. The original is never touched.
        A file in Drive always gets a copy in the channel of its main folder, also when it comes from another channel of his. Trash gets one only if he chose a channel for it, and only for files without any copy yet."""
        e = self.s.get('entry', e); c = self.goes(e['p']); f = self.s.get('file', e['file']); L = self.living(f['id']); at = self.at(e)
        if at['bad'] == MOVED and (n := next((r for r in L if self.mine(r['chat'])), None)): self.s.put('entry', e['id'], ch=n['chat'], cm=n['m']); e = self.s.get('entry', e['id']); at = n
        if not c: return self.s.put('entry', e['id'], st='', er='')
        has = next((r for r in L if r['chat'] == c and not r['rm']), None) or next((r for r in L if r['chat'] == c), None)
        if has: self.s.put('file', has['id'], rm=0); self.s.put('entry', e['id'], ch=c, cm=has['m'], st='', er='')
        elif f['chat'] == c and f['bad'] != MOVED: self.s.put('entry', e['id'], ch=c, cm=f['m'], st='', er='')
        elif main(e['p']) == 'Trash' and not (self.elite(c) and self.elite(at['chat'])) and any(r['orig'] for r in L): self.s.put('entry', e['id'], st='', er='')
        elif not self.mine(c): self.s.put('entry', e['id'], st='err', er=PICK + main(e['p']))
        elif self.blocked(self.source(f['id'])): self.s.put('entry', e['id'], st='no', er='This chat does not allow forwarding')
        else: self.s.put('entry', e['id'], st='wait', er='')

    def uncopied(self, i=None):
        """Files in Drive without a copy in the channel of their main folder, such as those moved before 2.1. They are sent only when he asks."""
        out = []; C = {r['id']: r['ch'] for r in self.folders() if '/' not in r['id'] and r['id'] != 'Trash' and r['ch']}
        for e in (self.s.all("SELECT * FROM entry WHERE del=0 AND st=''") if i is None else [self.entry(i)]):
            c = C.get(main(e['p']))
            if c and e['ch'] != c and e['st'] == '': out.append(e['id'])
        return out

    def do_sendcopies(self, q):
        L = self.uncopied() if q.get('all') else [x for i in ids(q['ids']) for x in self.uncopied(i)]
        for i in L: self.route(i)
        return {'n': len(L)}

    def track(self, e, was, at='', lib=0, ch=0):
        old = json.loads(e['why']) if e['why'] else None
        if old and old.get('clr') and main(e['p']) == 'Trash': old = {k: v for k, v in old.items() if k not in ('clr', 'gone')}; self.s.put('entry', e['id'], why=json.dumps(old))      # it is in the Trash list again
        if main(e['p']) != 'Trash': self.s.put('entry', e['id'], why='')
        elif not old or main(was) != 'Trash' or not was: self.s.put('entry', e['id'], why=json.dumps({'k': 'Moved by you', 'at': at or 'Drive/' + was, 'dp': was, **({'lib': 1} if lib else {}), **({'ch': ch} if ch else {})}))

    def shift(self, e, p, same=None):
        was = e['p']; at = self.at(e); self.s.put('entry', e['id'], p=p); self.track(self.s.get('entry', e['id']), was)
        if self.goes(was) != self.goes(p): self.leave(at, self.goes(p))
        if was == p or same is False or (same is None and self.goes(was) != self.goes(p)) or (main(p) == 'Trash' and main(was) != 'Trash'): self.route(e['id'])      # another subfolder of the same channel sends nothing

    def recent(self, p): self.s.setkv('rec', [p, *[x for x in self.s.kv('rec', []) if x != p]][:4])

    def rename_all(self, e, name):
        self.name_file(e['file'], name)

    def name_file(self, fid, name):
        f = self.file(fid); f = self.file(f['orig']) if f['orig'] else f; x = ext(f); name = flat(name)
        if not name: raise No('Type a name.')
        if x != 'file' and not name.lower().endswith('.' + x) and not (f['nn'] and name == f['n']): name += '.' + x
        old = self.stem(f); self.s.put('file', f['id'], nm='' if name == f['n'] else name)
        for v in self.spots(f['id']): self.s.put('entry', v['id'], n=name)
        self.captions(f['id'])
        for c in self.covers(f['id']):                # a cover that was named after this file follows it
            if (c['nm'] or c['n']) == old + ' (cover).jpg': self.name_file(c['id'], self.stem(self.file(f['id'])) + ' (cover).jpg')

    def called(self, f): return f['nm'] or f['n']
    def stem(self, f): n = self.called(f); x = '.' + ext(f); return n[:-len(x)] if n.lower().endswith(x) else n
    def covers(self, fid): return self.s.all('SELECT * FROM file WHERE mate=? AND del=0', fid)

    def captions(self, fid):
        for r in self.s.all('SELECT id FROM file WHERE (orig=? OR (id=? AND up=1)) AND del=0', fid, fid): self.s.db.execute('UPDATE file SET cap=1 WHERE id=?', (r['id'],))

    # everything the pages can ask for -----------------------------------
    ADMIN = {'tick', 'channel', 'libname', 'elite', 'lists', 'often', 'ai', 'sheetpc'}

    async def do(self, op, q, admin, who='app'):
        """One change. `who` is the device it comes from, because each device undoes only its own changes."""
        fn = getattr(self, 'do_' + op, None) if re.fullmatch(r'[a-z]+', op or '') else None
        if not fn: raise No('That request was not understood.')
        if op in self.ADMIN and not admin: raise No('This can only be changed on the Ubuntu computer.')
        if op in ('undo', 'redo'): self.who = who; out = fn(q)
        else:
            made = await self.before(op, q)
            self.s.log = []
            try:
                with self.s: out = fn(q, *made)
                if self.s.log: A = self.s.acts(who); A[0].append((op, self.s.log)); del A[0][:-60]; A[1].clear()
                else: out = {'same': 1, **(out or {})}
            except KeyError: raise No('That request was not understood.')
            finally: self.s.log = None
        self.work.set(); self.ring(); return out or {}

    async def before(self, op, q):
        """Making a new channel is the one thing that needs Telegram before the list can change."""
        if op == 'elite' and q.get('on'): await self.alone(self.own_channel(q['ch'])); return ()
        if op in ('mkdir', 'channel') and isinstance(q.get('ch'), int) and q['ch'] and self.mine(q['ch']) and self.tg.state == 'ready':
            try: t = await self.tg.timer(q['ch'])
            except (Refused, Wait, SignedOut): t = ''
            if t: raise No(f'Telegram deletes the messages in this channel by itself after {t}, so your files would disappear. Turn off auto-delete for the channel in Telegram first.')
        if op not in ('mkdir', 'channel') or q.get('ch') != '+': return ()
        name = flat(q.get('title') or (clean(q.get('p', '')).split('/')[0]))
        if not name: raise No('Type a name.')
        if op == 'mkdir' and self.folder(clean(q['p'])): raise No('This folder already exists.')
        if self.tg.state != 'ready': raise No('Telegram is not connected right now. Try again in a minute.')
        try: c = await self.tg.new_channel(name)
        except Wait as w: raise No(f'Telegram asks to wait {w.seconds} seconds before making a channel.')
        except Refused as e: raise No(f'The channel was not made. {e}.')
        with self.s: self.s.put('chat', c['id'], t=c['t'], k='Channels', own=1, ok=1, nf=0, link=c['link'], onn=1, sy=1)
        return (c['id'],)

    def once(self, F):
        """The very same file ticked in two chats gets one place in Drive."""
        out = []; T = set()
        for i in F:
            t = self.file(i)['tw']
            if t and t in T and not self.spots(i): continue
            T.add(t); out.append(i)
        return out

    def renamed(self, q):
        """New names he accepted because a file with the same name and size is in Drive already: [[file, name]]."""
        for i, n in q.get('names') or []: self.name_file(self.same(self.file(ids([i])[0])), text(n))

    def do_place(self, q):
        p = self.target(q['p']); X = [self.file(i) for i in ids(q['ids'])]; self.mkdirs(p); self.recent(p); come = {}
        for r in X: come.setdefault(self.same(r), r)
        F = self.once(come)
        for f in list(F):                             # the matched cover goes along, unless you put it elsewhere yourself
            sp = self.spots(f)
            for c in self.covers(f):
                cs = self.spots(c['id'])
                if c['id'] not in F and (not cs or (sp and cs[0]['p'] == sp[0]['p'])): F.append(c['id'])
        for f in F:
            o = self.file(f); sp = self.spots(f)
            if sp: self.shift(sp[0], p); continue
            r = come.get(f, o); r = r if not r['bad'] else self.source(f); i = self.s.add('entry', file=f, p=p, n=self.called(o), **{'del': 0})
            went = self.leave(r, self.goes(p)); self.track(self.s.get('entry', i), '', self.libname() + '/' + self.nick(r['chat']), 1, r['chat'] if went else 0); self.route(i)
        self.renamed(q)

    def do_move(self, q):
        p = self.target(q['p']); X = [self.entry(i) for i in ids(q['ids'])]; self.mkdirs(p); self.recent(p)
        X = [self.entry(i) for i in self.along([e['id'] for e in X])]
        for e in X: self.shift(e, p)
        self.renamed(q)

    def do_namefile(self, q):
        if not isinstance(q['items'], list): raise No('That request was not understood.')
        for i, n in q['items']: self.name_file(self.same(self.file(ids([i])[0])), text(n))

    # covers: a photo without a name, posted next to a book or magazine -------------
    def pairs(self, I, order='', gap=1800):
        """Finds neighbours among the ticked files, in the order they were posted. Looks only; changes nothing."""
        F = sorted((self.file(i) for i in dict.fromkeys(I)), key=lambda f: (f['chat'], f['m'])); pic = lambda f: f['nn'] and f['x'] == 'jpg'; P = [f for f in F if pic(f)]; K = [f for f in F if ext(f) in BOOKS]
        if len(P) == 1 and len(K) == 1:               # one photo and one book: you have paired them yourself
            return ('photo' if P[0]['m'] < K[0]['m'] else 'book'), [(P[0], K[0])] if P[0]['mate'] != (K[0]['orig'] or K[0]['id']) else []
        taken = {f['mate'] for f in F if f['mate'] > 0} | {k['id'] for k in K if self.covers(k['id'])}; best = None
        for o in ([order] if order in ('photo', 'book') else ['photo', 'book']):
            L = []; used = set(taken); total = 0
            for a, b in zip(F, F[1:]):
                p, k = (a, b) if o == 'photo' else (b, a)
                if a['chat'] == b['chat'] and pic(p) and p['mate'] <= 0 and ext(k) in BOOKS and k['id'] not in used and abs(b['date'] - a['date']) <= gap: used.add(k['id']); L.append((p, k)); total += abs(b['date'] - a['date'])
            if best is None or len(L) > len(best[1]) * 1.1 or (len(L) * 1.1 >= len(best[1]) and total < best[2]): best = (o, L, total)
        return best[0], best[1]

    def match(self, L, trash):
        for p, k in L:
            k = self.file(k['orig']) if k['orig'] else k
            for c in self.covers(k['id']): self.s.put('file', c['id'], mate=0)      # a book has one cover
            self.s.put('file', p['id'], mate=k['id']); self.name_file(p['id'], self.stem(k) + ' (cover).jpg'); sp = self.spots(p['id']); ks = self.spots(k['id'])
            if trash and not sp:
                self.mkdirs('Trash'); i = self.s.add('entry', file=p['id'], p='Trash', n=self.called(self.file(p['id'])), **{'del': 0}); self.track(self.s.get('entry', i), '', self.libname() + '/' + self.nick(p['chat']), 1); self.route(i)
            elif ks and not sp and main(ks[0]['p']) != 'Trash': i = self.s.add('entry', file=p['id'], p=ks[0]['p'], n=self.called(self.file(p['id'])), **{'del': 0}); self.route(i)

    def do_covers(self, q):
        L = q['pairs']; trash = bool(q['trash'])
        if not isinstance(L, list) or len(L) > 100000: raise No('That request was not understood.')
        P = []
        for a, b in L:
            p, k = self.file(ids([a])[0]), self.file(ids([b])[0])
            if not p['nn'] or p['x'] != 'jpg' or p['id'] == k['id'] or ext(k) not in BOOKS: raise No('The list changed. Open it again.')
            P.append((p, k))
        self.match(P, trash)

    def do_uncover(self, q):
        """A wrong pair: the photo gets its own name back and no longer moves with the book."""
        f = self.file(ids([q['id']])[0])
        if f['mate'] <= 0: raise No('This photo is not matched.')
        self.s.put('file', f['id'], mate=0); self.name_file(f['id'], f['n'])

    def do_order(self, q):
        """His own order of the chats in Library. Chats ticked later come after these."""
        L = list(dict.fromkeys(ids(q['ids'])))
        for i, c in enumerate(L): self.s.put('chat', self.chat(c)['id'], pos=i + 1)
        self.s.setkv('ordv', self.s.kv('ordv', 0) + 1)

    def do_dirorder(self, q):
        L = [p for p in q['L'] if isinstance(p, str) and '/' not in p and p != 'Trash' and self.folder(p)]; L += [r['id'] for r in self.s.all('SELECT id FROM folder WHERE del=0 ORDER BY ord, id') if '/' not in r['id'] and r['id'] != 'Trash' and r['id'] not in L]
        for i, p in enumerate(dict.fromkeys(L)): self.s.put('folder', p, ord=i)

    def do_copy(self, q):
        p = self.target(q['p'])
        if p == 'Trash': raise No('Choose another folder.')
        X = [self.entry(i) for i in ids(q['ids'])]; self.mkdirs(p); self.recent(p)
        for e in X: self.dup(e, p)
        self.renamed(q)

    def do_copyin(self, q):
        """From Library: files not in Drive yet are placed, the others get one more place."""
        p = self.target(q['p'])
        if main(p) == 'Trash': raise No('Choose another folder.')
        X = [self.file(i) for i in ids(q['ids'])]; new = []; self.mkdirs(p)
        for f in self.once(dict.fromkeys(self.same(r) for r in X)):
            sp = [v for v in self.spots(f) if main(v['p']) != 'Trash']
            if sp: self.dup(sp[0], p)
            else: new.append(f)
        if new: self.do_place({'ids': new, 'p': p})
        else: self.recent(p)
        self.renamed(q)

    def dup(self, e, p):
        if any(v['p'] == p for v in self.spots(e['file'])): return
        self.route(self.s.add('entry', file=e['file'], p=p, n=e['n'], notes=e['notes'], tags=e['tags'], ch=e['ch'], cm=e['cm'], **{'del': 0}))

    def do_rename(self, q):
        if not isinstance(q['items'], list): raise No('That request was not understood.')
        for i, name in q['items']: self.rename_all(self.entry(i), text(name))

    def do_tag(self, q):
        T = list(dict.fromkeys(t.strip().lower()[:40] for t in text(q['tags']).split(',') if t.strip()))[:30]; N = text(q['notes'], 4000).strip(); one = len(ids(q['ids'])) == 1
        for i in q['ids']:
            e = self.entry(i); old = json.loads(e['tags'])
            self.s.put('entry', i, notes=N if one or N else e['notes'], tags=json.dumps(T if one else list(dict.fromkeys(old + T)), ensure_ascii=False))

    def do_out(self, q):
        """Unsort. The file is Not sorted again. If it lies in two Elite channels, the copy this app made may go; otherwise your copy stays."""
        for i in self.along(ids(q['ids'])): e = self.entry(i); self.s.put('entry', i, **{'del': 1}); self.unsorted(e)

    def unsorted(self, e):
        f = self.s.get('file', e['file']); r = self.at(e)
        if r['orig'] and not f['bad']: self.leave(r, f['chat'])

    def do_cleartrash(self, q):
        """Empties the list in Trash. Every file stays in Telegram and stays sorted, as not needed."""
        n = 0
        for e in self.inside('Trash'):
            w = why_(e)
            if any(main(v['p']) != 'Trash' for v in self.spots(e['file'])): self.s.put('entry', e['id'], **{'del': 1}); n += 1      # the file itself is still in Drive, for example under its new name
            elif not w.get('clr'): self.s.put('entry', e['id'], p='Trash', why=json.dumps({'k': 'Moved by you', 'at': '', 'dp': '', **w, 'clr': 1})); n += 1
        for r in self.folders('Trash'):
            if r['id'] != 'Trash': self.s.put('folder', r['id'], **{'del': 1})
        return {'n': n}

    def along(self, L):
        """The chosen files, and the matched covers lying in the same folder."""
        out = list(dict.fromkeys(L))
        for i in list(out):
            e = self.entry(i)
            for c in self.covers(e['file']): out += [v['id'] for v in self.spots(c['id']) if v['p'] == e['p'] and v['id'] not in out]
        return out

    def do_back(self, q):
        for i in self.along(ids(q['ids'])):
            e = self.entry(i); w = json.loads(e['why']) if e['why'] else {}
            if not w.get('dp'):
                self.s.put('entry', i, **{'del': 1})
                if w.get('ch') and self.elite(w['ch']): self.goback(self.s.get('file', e['file']), w['ch'], self.at(e))
                continue
            p = self.target(w['dp']); self.mkdirs(p); self.shift(e, p)

    def goback(self, f, c, r):
        """The file returns to the channel c, where it was before it came to Drive, without a place in Drive."""
        L = [x for x in self.living(f['id']) if x['chat'] == c]
        if L: self.s.put('file', L[0]['id'], rm=0)
        else: self.s.put('file', f['id'], go=c)
        self.leave(r, c)

    def do_links(self, q):
        f = self.file(q['id']); out = {}
        for k, hosts in (('yt', ('youtube.com', 'youtu.be', 'music.youtube.com')), ('gd', ('drive.google.com', 'docs.google.com'))):
            t = text(q[k]).strip()
            if t:
                u = urlsplit(t if re.match(r'https?://', t, re.I) else 'https://' + t); h = re.sub(r'^(www|m)\.', '', (u.hostname or '').lower())
                if h not in hosts or u.username or re.search(r'[\s"<>]', t): raise No('That is not a YouTube link.' if k == 'yt' else 'That is not a Google Drive link.')
                t = u._replace(scheme='https').geturl()
            out[k] = t
        self.s.put('file', f['orig'] or f['id'], **out)

    def own_channel(self, c):
        if not isinstance(c, int) or not self.mine(c): raise No('Choose one of your private channels.')
        return c

    def do_mkdir(self, q, made=0):
        p = clean(q['p'])
        if not p: raise No('Type a name.')
        if self.folder(p): raise No('This folder already exists.')
        if '/' in p:
            if not self.folder(main(p)): raise No('The main folder does not exist.')
            self.mkdirs(p)
        else:
            c = made or (self.own_channel(q['ch']) if q.get('ch') else 0); self.mkdirs(p); self.s.put('folder', p, ch=c)

    COLOURS = ('yellow', 'red', 'orange', 'green', 'teal', 'blue', 'violet', 'pink', 'grey')
    def do_look(self, q):
        """The icon and colour of a folder. Empty means: chosen by the app from the name, or taken from the main folder."""
        p = clean(q['p']); ic = text(q['ic'], 20); co = text(q['co'], 20)
        if not self.folder(p): raise No('That folder is no longer here.')
        if not re.fullmatch(r'[a-z]*', ic) or (co and co not in self.COLOURS): raise No('That request was not understood.')
        self.s.put('folder', p, ic=ic, co=co)

    def relabel(self, a, b, same=None):
        """Moves a whole folder. Two folders with the same name are joined."""
        F = self.folders(a); E = self.inside(a)
        for r in F: self.s.put('folder', r['id'], **{'del': 1})
        for r in F:
            n = b + r['id'][len(a):]; self.mkdirs(n); new = self.folder(n)
            if not new['ic'] and not new['co']: self.s.put('folder', n, ic=r['ic'], co=r['co'])
            if r['off']: self.s.put('folder', n, off=1); self.s.put('folder', r['id'], off=0)
        for e in E: self.shift(e, b + e['p'][len(a):], same)
        self.s.setkv('rec', [b + x[len(a):] if under(x, a) else x for x in self.s.kv('rec', [])])

    def dirpair(self, q, copy=False):
        a, b = clean(q['a']), clean(q['b'])
        if not self.folder(a) or a == 'Trash': raise No('That folder is no longer here.')
        if not b or a == b: raise No('It is already here.')
        if under(b, a): raise No('A folder cannot go into itself.')
        return a, b

    def do_renamedir(self, q):
        a = clean(q['a']); up = a.rsplit('/', 1)[0] + '/' if '/' in a else ''; name = flat(q['n'])
        if not name: raise No('Type a name.')
        a, b = self.dirpair({'a': a, 'b': up + name})
        if self.folder(b): raise No('Another folder here has this name.')
        f = self.folder(a)
        if '/' not in a: self.s.put('folder', b, **{'del': 0}, ch=f['ch'], ord=f['ord']); self.s.put('folder', a, ch=0)
        self.relabel(a, b, True)

    def do_movedir(self, q):
        a, b = self.dirpair(q); self.target(b)
        if '/' not in b: raise No('Choose a folder to put it in.')
        self.mkdirs(b); self.recent(b); self.relabel(a, b)
        if '/' not in a: self.s.put('folder', a, ch=0)

    def do_copydir(self, q):
        a, b = self.dirpair(q); self.target(b)
        if main(b) == 'Trash' or '/' not in b: raise No('Choose another folder.')
        E = self.inside(a); F = self.folders(a); self.mkdirs(b); self.recent(b)
        for r in F: self.mkdirs(b + r['id'][len(a):])
        for e in E: self.dup(e, b + e['p'][len(a):])

    def do_trashdir(self, q):
        a, b = self.dirpair({'a': q['a'], 'b': 'Trash/' + clean(q['a']).split('/')[-1]}); f = self.folder(a)
        self.relabel(a, b)
        if '/' not in a: self.s.put('folder', b, was=f['ch']); self.s.put('folder', a, ch=0)

    def do_untrashdir(self, q):
        a = clean(q['a']); n = a.split('/')[-1]; f = self.folder(a)
        if not f or main(a) != 'Trash' or self.folder(n): raise No('This folder cannot be put back.')
        self.mkdirs(n); self.s.put('folder', n, ch=f['was']); self.relabel(a, n)

    def do_again(self, q):
        """Sends a new copy from the original chat when the copy in your channel is gone."""
        for i in ids(q['ids']):
            e = self.entry(i); f = self.file(e['file']); c = self.s.one("SELECT * FROM file WHERE orig=? AND chat=? AND m=?", f['id'], e['ch'], e['cm'])
            if not c or not c['bad']: raise No('This file is not missing.')
            if not self.living(f['id']): raise No('The original is gone too, so there is nothing to copy.')
            if 'copyright' in c['bad']: raise No('Telegram restricted this file for copyright, so the app does not send it again.')
            for v in self.spots(f['id']):
                if (v['ch'], v['cm']) == (e['ch'], e['cm']): self.s.put('entry', v['id'], ch=0, cm=0); self.route(v['id'])

    def do_retry(self, q):
        for i in ids(q['ids']):
            e = self.entry(i)
            if e['st'] in ('err', 'no'): self.s.put('entry', i, st='wait', er='')

    def whole(self):
        """A folder that still holds files, perhaps put there by another device, never disappears."""
        for r in self.s.all('SELECT DISTINCT p FROM entry WHERE del=0'):
            if any(not self.folder(q) for q in ups(r['p'])): self.mkdirs(r['p'])
        for r in self.s.all("SELECT e.id, CASE WHEN f.nm<>'' THEN f.nm ELSE f.n END n FROM entry e JOIN file f ON f.id=e.file WHERE e.del=0 AND e.n<>CASE WHEN f.nm<>'' THEN f.nm ELSE f.n END"): self.s.put('entry', r['id'], n=r['n'])      # renamed while it was out of Drive

    def do_undo(self, q): a, b = self.s.acts(self.who); return self.unredo(a, b, 'Nothing to undo on this device.', 1)
    def do_redo(self, q): a, b = self.s.acts(self.who); return self.unredo(b, a, 'Nothing to do again on this device.', 0)
    def unredo(self, a, b, none, back):
        T = {k: self.s.get('entry', k) for t, k, *_ in (a[-1][1] if a else []) if t == 'entry'}; X = {self.root(r): r for t, k, v, _ in (a[-1][1] if a else []) if t == 'file' and 'rm' in v and (r := self.s.get('file', k))}      # places before, and messages left behind by this change
        r = self.s.swap(a, b)
        if not r: raise No(none)
        if not r[4]:
            with self.s: self.whole()
            self.ring(); raise No('Another device changed this later, so it stays as it is now.')
        for f in r[1]: self.captions(f)
        with self.s:      # a file already being sent, or already sent, is not sent twice
            self.whole()
            self.follow(T, X, back, r[0])
            for e in self.s.all("SELECT * FROM entry WHERE st='wait' AND del=0"): self.route(e['id'])
            for i in r[2]:                             # back in the old place: link to the copy that is already there
                e = self.s.get('entry', i); c = self.goes(e['p']) if not e['del'] else 0
                if c and e['ch'] != c and main(e['p']) != 'Trash' and self.s.one("SELECT 1 FROM file WHERE chat=? AND del=0 AND bad='' AND (orig=? OR id=?)", c, e['file'], e['file']): self.route(i)
        return {'kept': r[3]} if r[3] else {}

    def follow(self, T, X, back, op):
        """After Undo or Redo: a file that was moved between Elite channels goes to the other channel again, in the same careful way."""
        for i, was in T.items():
            e = self.s.get('entry', i); f = self.s.get('file', e['file']); old = self.at(was)
            if not e['del']:
                c = self.goes(e['p'])
                now = self.at(e)
                if now['bad'] == MOVED or (now['chat'] != c and self.elite(c) and self.elite(now['chat'])): self.route(i)
                if (was['del'] or self.goes(was['p']) != c) and not (back and op == 'out'):
                    for r in ([old] if not was['del'] else [r for r in self.family(f['id']) if r['chat'] == f['chat']]): self.leave(r, c)
            elif not was['del']:
                if back and f['id'] in X: self.goback(f, X[f['id']]['chat'], old)
                elif not back and op == 'out': self.unsorted(was)

    # only on the Ubuntu computer
    def do_alias(self, q): self.s.put('chat', self.chat(q['id'])['id'], a=flat(q['a'])[:80])
    def do_tick(self, q):
        c = self.chat(q['id']); self.s.put('chat', c['id'], onn=int(bool(q['on'])), **({} if q['on'] else {'sy': 0, 'er': c['er'] if c['er'] == LEFT else ''}), **({'del': 1} if not q['on'] and c['er'] == LEFT and not self.used(c['id']) else {}))
    def used(self, c): return self.s.one('SELECT 1 FROM entry e JOIN file f ON f.id=e.file WHERE f.chat=? AND e.del=0 LIMIT 1', c) or self.s.one('SELECT 1 FROM folder WHERE ch=? AND del=0', c)
    def chat(self, i):
        r = self.s.get('chat', i) if isinstance(i, int) else None
        if not r or i == self.s.kv('home', 0): raise No('That chat is no longer in the list.')
        return r
    def do_channel(self, q, made=0):
        p = clean(q['p'])
        if '/' in p or not self.folder(p): raise No('That folder is no longer here.')
        self.s.put('folder', p, ch=0 if p == 'Trash' and not made and not q.get('ch') else made or self.own_channel(q.get('ch')))
        for e in self.inside(p):                      # these were waiting for a private channel
            if e['st'] == 'err' and e['er'].startswith(PICK): self.route(e['id'])
    async def alone(self, c):
        if self.tg.state != 'ready': raise No('Telegram is not connected right now. Try again in a minute.')
        try: why = await self.tg.only_me(c)
        except Wait as w: raise No(f'Telegram asks to wait {w.seconds} seconds.')
        except Refused as e: raise No(f'{e}.')
        if why: raise No(f'This channel cannot be Elite. {why}.')
        self.crowded(c)

    def crowded(self, c):
        """Keeps how many other people are in an Elite channel, and how many of them can delete messages, for the note in Settings."""
        n = getattr(self.tg, 'crowd', {}).get(c); K = self.s.kv('crowd', {})
        if n is not None and K.get(str(c)) != list(n):
            K[str(c)] = list(n); self.s.setkv('crowd', K)
            with self.s: self.s.db.execute('UPDATE chat SET rev=? WHERE id=?', (self.s.rev, c))

    # how often this device looks for news. Only for this device, so it is not synced ------
    def often(self, k): v = self.s.kv('often', {}).get(k); return v if v in clock.CHOICE[k] else clock.USUAL[k]
    def do_ai(self, q): self.s.setkv('ai', int(bool(q.get('on')))); self.ring(); return {'same': 0}
    def do_sheetpc(self, q): self.s.setkv('sheetpc', int(bool(q.get('on')))); self.ring(); return {'same': 0}
    def do_often(self, q):
        k = q.get('k'); v = q.get('v')
        if k not in clock.CHOICE or v not in clock.CHOICE[k]: raise No('That request was not understood.')
        self.s.setkv('often', {**self.s.kv('often', {}), k: v})
        if k == 'syn' and self.next: self.next = clock.after(v)
        self.ring(); return {'same': 0}

    def do_elite(self, q): self.s.put('chat', self.own_channel(q['ch']), el=int(bool(q['on'])), ew='')

    def not_elite(self, c, why):
        log.info('a channel is no longer Elite: %s', why)
        with self.s:
            self.s.put('chat', c, el=0, ew=why)
            for r in self.s.all('SELECT id FROM file WHERE rm=1 AND chat=?', c): self.s.put('file', r['id'], rm=0)
        self.ring()

    async def check_elite(self):
        """Once a day: is each Elite channel still private, his own, and does it keep its messages?"""
        if time.time() - self.s.kv('elchecked', 0) < 72000: return
        for r in self.s.all('SELECT * FROM chat WHERE el=1 AND del=0'):
            try: why = await self.patient(self.tg.only_me, r['id'])
            except Refused as e: log.info('Elite not checked: %s', e); continue
            self.crowded(r['id'])
            if why: self.not_elite(r['id'], why)
        self.s.setkv('elchecked', int(time.time()))

    def do_libname(self, q): t = flat(q['t'])[:60]; t = '' if t == 'Telegram library' else t; was = self.s.kv('libname', ''); self.s.setkv('libname', t); return {'same': int(t == was)}

    # what the pages show ------------------------------------------------
    def story(self, r):
        """0, or [version, number of parts, older versions with their links]."""
        if not r['pt'] and not r['ver'] or r['del']: return 0
        L = lambda c, m: (x['link'] + str(m) if (x := self.s.get('chat', c)) and x['link'] else '')
        return [r['ver'], len(json.loads(r['pt'] or '[]')) or 1, [[v, L(c, m), z, d] for v, c, m, z, d, *_ in json.loads(r['old'] or '[]')]]

    def changes(self, since, admin, who='app'):
        S = self.s; full = since <= 0 or since > S.rev; since = 0 if full else since; out = {'rev': S.rev, 'tick': self.tick, 'full': int(full)}
        if S.one('SELECT 1 FROM chat WHERE rev>? LIMIT 1', since):
            crowd = S.kv('crowd', {}); out['C'] = [{'n': str(r['id']), 't': r['t'], 'k': r['k'], 'l': r['link'], 'a': r['a'], 'on': r['onn'], 'sy': r['sy'], 'own': r['own'], 'er': r['er'], 'ps': r['pos'], 'ok': int(self.mine(r['id'])), 'nf': r['nf'], 'el': int(self.elite(r['id'])), 'ew': r['ew'], 'cr': crowd.get(str(r['id'])) if admin else None} for r in S.all('SELECT * FROM chat WHERE del=0 AND (?=1 OR onn=1 OR own=1 OR id IN (SELECT chat FROM file)) ORDER BY own DESC, t COLLATE NOCASE', int(admin))]
        if S.one('SELECT 1 FROM folder WHERE rev>? LIMIT 1', since):
            out['D'] = [[r['id'], str(r['ch'] or ''), r['ic'], r['co'], r['off'] if admin else 0] for r in S.all('SELECT * FROM folder WHERE del=0 ORDER BY ord, id')]
        out['L'] = [[r['id'], str(r['chat']), r['m'], r['n'], r['nn'], r['x'], r['size'], r['d'], r['date'], r['th'], r['orig'], r['yt'], r['gd'], r['del'], r['nm'], r['mate'], r['bad'], r['bd'], r['tw'], self.story(r)] for r in S.all('SELECT * FROM file WHERE rev>?', since)]
        out['V'] = [[r['id'], r['file'], r['p'], r['n'], r['notes'], json.loads(r['tags']), str(r['ch'] or ''), r['cm'], r['st'], r['er'], json.loads(r['why']) if r['why'] else None, r['del']] for r in S.all('SELECT * FROM entry WHERE rev>?', since) if not (full and r['del'])]
        q = S.one("SELECT count(*) n FROM entry WHERE st IN ('wait','send') AND del=0")['n']
        out['M'] = {'rec': S.kv('rec', []), 'ov': S.kv('ordv', 0), 'ln': S.kv('libname', ''), 'own': S.kv('owner', {}).get('name', ''), 'dp': S.kv('photo', 0), 'undo': len(S.undo.get(who, [[]])[0]), 'redo': len(S.undo.get(who, [[], []])[1]), 'mates': sorted((f'Device {m["no"]:02d} - ' if m.get('no') else '') + m['name'] for m in self.mates().values()), 'dev': f'Device {S.kv("devno"):02d} - {self.pc}' if S.kv('devno') else '', 'home': S.kv('homename', '') if S.kv('home', 0) else '',
                    'last': self.last, 'next': self.next, 'busy': self.busy, 'note': self.note, 'left': q, 'tg': self.tg.state, 'saved': S.kv('listat', 0), 'xl': S.kv('lists', 1), 'xp': S.kv('sheetpc', 1), 'ai': S.kv('ai', 0), 'xlat': S.kv('sheetat', 0), 'chk': S.kv('checked', 0), 'chking': self.checking, 'chkn': clock.after(self.often('mis')), 'oft': {k: self.often(k) for k in clock.USUAL}, 'web': int(not admin),
                    'offer': self.offer[0] if admin and self.offer and self.empty() else None}
        return out

    # sync ---------------------------------------------------------------
    async def sync_loop(self):
        while True:
            self.go.clear()
            if self.tg.state == 'ready':
                fine = True
                try: await self.sync()
                except asyncio.CancelledError: raise
                except Wait as w: self.note = f'Telegram asked to wait {w.seconds} seconds'; log.info(self.note); self.ring(); await asyncio.sleep(w.seconds); self.note = ''; continue
                except Exception as e: log.warning('sync stopped: %r', e); self.note = 'The last sync did not finish. It tries again by itself.'; fine = False
                now = time.time(); self.busy = ''; t = clock.after(self.often('syn'), now); self.next = t if fine else min(t, int(now) + 900); self.ring()
            else: self.next = 0
            while not self.go.is_set():                # by the clock, also after the computer was asleep, or when he chooses another time
                left = self.next - time.time() if self.next else 0; ready = self.tg.state == 'ready'
                if ready and left <= 0: break
                try: await asyncio.wait_for(self.go.wait(), min(20, max(.05, left)) if ready else 2)
                except asyncio.TimeoutError: pass
                if not ready: break

    async def patient(self, fn, *a):
        """When Telegram asks for a pause, waits and goes on with the same step instead of starting over."""
        while True:
            try: return await fn(*a)
            except Wait as w: self.note = f'Telegram asked for a pause of {w.seconds} seconds. Reading goes on by itself.'; log.info(self.note); self.ring(); await asyncio.sleep(w.seconds); self.note = ''; self.ring()

    async def sync(self):
        self.busy = 'Reading your chats'; self.ring(); me = await self.patient(self.tg.me)
        if me['photo'] and me['photo'] != getattr(self, '_photo', None):
            self._photo = me['photo']
            with open(self.s.folder + '/owner.jpg', 'wb') as f: f.write(me['photo'])
            self.s.setkv('photo', int(time.time()))
        self.s.setkv('owner', {'name': me['name']}); found = await self.patient(self.tg.chats); tops = {c['id']: c.get('top', 0) for c in found}; self.found = found; self.met = True; here = {c['id'] for c in found}; home = self.s.kv('home', 0); grown = await self.grown(here)
        with self.s:
            for c in found:
                if c['id'] == home: continue          # the channel for syncing is not a place for files
                self.s.put('chat', c['id'], t=c['t'], k=c['k'], own=c['own'], ok=c.get('ok', 0), nf=c['nf'], link=c['link'], **{'del': 0})
            for r in self.s.all('SELECT id FROM chat WHERE del=0'):
                if r['id'] in here:
                    if self.s.get('chat', r['id'])['er'] == LEFT: self.s.put('chat', r['id'], er='')
                elif r['id'] in grown: pass
                elif self.s.get('chat', r['id'])['onn'] or self.used(r['id']): self.s.put('chat', r['id'], own=0, ok=0, er=LEFT)
                else: self.s.put('chat', r['id'], own=0, ok=0, er='', **{'del': 1})      # nothing from it is sorted, so it just goes from the list
        self.ring(); again = True; seen = set(); todo = lambda c: not c['sy'] or c['er'] or tops.get(c['id'], 0) > c['last'] or not tops.get(c['id'])
        while again:
            again = False
            for c in self.s.all('SELECT * FROM chat WHERE onn=1 AND del=0 ORDER BY sy, t COLLATE NOCASE'):
                if c['id'] in seen or c['id'] not in here: continue
                seen.add(c['id'])
                if not todo(c): continue              # nothing new in this chat, so Telegram is not asked
                again = True; left = sum(1 for r in self.s.all('SELECT * FROM chat WHERE onn=1 AND del=0') if r['id'] in here and r['id'] not in seen and todo(r))
                try: await self.patient(self.read, c, tops.get(c['id'], 0), left)
                except (Refused, ValueError) as e:
                    log.warning('chat not read: %r', e)
                    with self.s: self.s.put('chat', c['id'], er=str(e) if isinstance(e, Refused) else 'This chat could not be read')
                    self.ring()
                break
        self.note = ''; self.last = int(time.time()); self.s.setkv('synced', self.last); await self.check_elite()

    async def grown(self, here):
        """A small group that became a big one gets a new number in Telegram. Its tick, name and place in the list go over to the new one; the older files keep their old number."""
        S = self.s; G = S.kv('grown', {})
        for r in S.all('SELECT * FROM chat WHERE del=0 AND id<0 AND id>-1000000000000'):
            if r['id'] in here or str(r['id']) in G or not (r['onn'] or r['a'] or r['pos']): continue
            n = await self.patient(self.tg.upgraded, r['id']); G[str(r['id'])] = n if n in here else 0; S.setkv('grown', G)
            if n not in here: continue
            with S:
                new = next(c for c in self.found if c['id'] == n); S.put('chat', n, t=new['t'], k=new['k'], link=new['link'], a=r['a'], onn=r['onn'], pos=r['pos'], **{'del': 0}); S.put('chat', r['id'], er='', a=(r['a'] or r['t'])[:60] + ' (older files)')
            log.info('a small group became a big one, its settings were carried over')
        return {int(k) for k, n in G.items() if n}

    async def read(self, c, top=0, left=0):
        name = c['a'] or c['t']; more = f', {left} more chat{"" if left == 1 else "s"} after this' if left else ''; self.busy = f'Reading {name}{more}'; self.ring(); key = f'part{c["id"]}'; part = self.s.kv(key); n = 0; pack = []
        if part and part['after'] == c['last']: top = part['top']; pos = part['pos']; n = part['n']      # goes on where it stopped
        else: top = top or await self.tg.newest(c['id']); pos = {'f': 0, 'o': 0}
        def save():
            with self.s:
                for x in pack:
                    self.s.db.execute('INSERT INTO file(chat,m,n,nn,x,size,date,d,th,nf,txt,did,rev) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(chat,m) DO NOTHING',
                        (c['id'], x['m'], x['n'], x['nn'], x['x'], x['size'], x['date'], x['d'], x['th'], x['nf'], x.get('txt', ''), x.get('did', 0), self.s.rev))
                if self.mates() and self.mine(c['id']):      # a copy the other computer sent a moment ago is not a new file
                    for x in pack:
                        o = self.s.one('SELECT id FROM file WHERE did=? AND orig=0 AND del=0 AND NOT (chat=? AND m=?) ORDER BY id LIMIT 1', x['did'], c['id'], x['m']) if x.get('did') and x['date'] > time.time() - 172800 else None
                        r = self.row(c['id'], x['m'])
                        if o and r and not r['orig'] and not self.spots(r['id']) and not self.s.one('SELECT 1 FROM file WHERE orig=?', r['id']): self.s.put('file', r['id'], orig=o['id'])
                self.number_twins(x.get('did', 0) for x in pack)
                self.s.setkv(key, {'after': c['last'], 'top': top, 'pos': pos, 'n': n})
            pack.clear(); self.ring()
        if top > c['last']:
            try:
                async for x in self.tg.files(c['id'], c['last'], pos):
                    if x['n'] in (LIST, OLDLIST): continue
                    pack.append(x); n += 1
                    if len(pack) >= 200: self.busy = f'Reading {name}, {n:,} files{more}'; save()
            finally:
                if pack: save()
        with self.s:
            if self.s.get('chat', c['id'])['onn']: self.s.put('chat', c['id'], last=max(top, c['last']), sy=1, er='')
            self.s.db.execute('DELETE FROM kv WHERE k=?', (key,))
        self.work.set()

    # files that disappeared from Telegram ----------------------------------
    SORTED = 'SELECT DISTINCT f.id, f.chat, f.m, f.bad, f.chk FROM file f JOIN entry e ON e.file=f.id OR (f.orig>0 AND e.file=f.orig) WHERE e.del=0 AND f.del=0 AND f.bad<>\'moved\''
    async def look_after(self, rounds, what, pause=1, since=0, left=0):
        """Asks Telegram whether files still exist, 100 at a time, the longest unchecked first. Changes only the red mark in the list."""
        S = self.s; now = int(time.time())
        if what == 'new': q = 'SELECT * FROM (' + self.SORTED + ') WHERE chk=0 AND 0<?'
        else: q = 'SELECT * FROM (SELECT f.id, f.chat, f.m, f.bad, f.chk FROM file f JOIN chat c ON c.id=f.chat WHERE f.del=0 AND f.bad<>\'moved\' AND c.onn=1 AND c.sy=1 AND c.del=0 UNION ' + self.SORTED + ') WHERE chk<?'
        L = S.all(q + ' ORDER BY chk, chat, m LIMIT ?', since or now - 72000, rounds * 100); by = {}; total = len(L); done = 0
        for f in L: by.setdefault(f['chat'], []).append(f)
        for c, F in by.items():
            for i in range(0, len(F), 100):
                pack = F[i:i + 100]
                if what != 'new' and done % 1000 == 0: self.checking = f'Looking for missing files, {max(0, left - done):,} files left'; self.ring()
                try: gone = await self.patient(self.tg.missing, c, [f['m'] for f in pack])
                except Refused as e: log.info('links not checked: %s', e); gone = None
                if gone is not None and (Z := [f for f in pack if f['m'] in getattr(self.tg, 'fading', ()) and not S.get('file', f['id'])['orig'] and not self.spots(f['id'])]):      # listed before 2.8: messages that disappear by themselves leave the library
                    with S: [S.put('file', f['id'], **{'del': 1}) for f in Z]
                    self.ring()
                if gone is not None and (P := [(f['m'], c, k) for f in pack if (q := S.get('file', f['id'])['pt']) and f['m'] not in gone for k, _ in json.loads(q)[1:]]):      # a very large file is complete only with all its parts
                    info = getattr(self.tg, 'info', None)
                    for j in range(0, len(P), 100):
                        try: g = await self.patient(self.tg.missing, c, [k for _, _, k in P[j:j + 100]])
                        except Refused: g = {}
                        gone.update({m: 'One part of this file is missing. ' + g[k] for m, _, k in P[j:j + 100] if k in g})
                    self.tg.info = info
                if gone is not None:
                    d = time.strftime('%Y-%m-%d'); ch = [f for f in pack if gone.get(f['m'], '') != f['bad']]
                    S.db.execute(f"UPDATE file SET chk=? WHERE id IN ({','.join('?' * len(pack))})", (int(time.time()), *[f['id'] for f in pack]))
                    if ch: self.mark_gone(ch, gone, d); self.ring()
                    self.learn(pack)
                else: S.db.execute(f"UPDATE file SET chk=? WHERE id IN ({','.join('?' * len(pack))})", (int(time.time()), *[f['id'] for f in pack]))
                done += len(pack); await asyncio.sleep(pause)
        return total

    def mark_gone(self, F, gone, d):
        """Red marks. A file in Trash that he deleted himself in Telegram just leaves the Trash list."""
        S = self.s
        with S:
            for f in F:
                bad = gone.get(f['m'], ''); r = S.get('file', f['id'])
                if r['bad'] == MOVED: continue
                S.put('file', f['id'], bad=bad, bd=d if bad else '', rm=0)
                if not bad.startswith('Message deleted'): continue
                for e in self.spots(self.root(r)):
                    w = why_(e)
                    if main(e['p']) == 'Trash' and e['st'] == '' and self.at(e)['id'] == f['id'] and not w.get('clr'): S.put('entry', e['id'], p='Trash', why=json.dumps({'k': 'Moved by you', 'at': '', 'dp': '', **w, 'clr': 1, 'gone': 1}))

    def learn(self, pack):
        """The check also brings the number of each file and an ending that was missing. For files read before 2.4."""
        S = self.s; I = getattr(self.tg, 'info', None) or {}; new = []
        with S:
            for f in pack:
                did, x = I.get(f['m'], (0, '')); r = S.get('file', f['id'])
                if did and r['did'] != did: S.db.execute('UPDATE file SET did=? WHERE id=?', (did, r['id'])); new.append(did)
                if x and not r['x'] and not r['nn']: S.put('file', r['id'], x=x)
            self.number_twins(new)

    def ending(self, fid, x):
        """The type was found by looking into the file itself."""
        with self.s:
            for r in self.family(fid):
                if not r['nn'] and not r['x'] or r['x'] == 'file': self.s.put('file', r['id'], x=x)
        self.ring()

    async def look_trash(self):
        """When he opens Trash: files he deleted himself in Telegram leave the list. Nothing changes if Telegram cannot be asked."""
        if self.trash.locked() or time.monotonic() - self.trashat < 20 or self.tg.state != 'ready' or not self.met: return
        async with self.trash:
            by = {}
            for e in self.inside('Trash'):
                r = self.at(e)
                if not why_(e).get('clr') and e['st'] == '' and r and r['bad'] != MOVED: by.setdefault(r['chat'], {})[r['id']] = r
            for c, F in by.items():
                L = list(F.values())
                for i in range(0, min(len(L), 3000), 100):
                    try: gone = await self.tg.missing(c, [f['m'] for f in L[i:i + 100]])
                    except (Refused, Wait, SignedOut) as e: log.info('Trash not checked: %s', e); self.trashat = time.monotonic(); return
                    G = [f for f in L[i:i + 100] if gone.get(f['m'], '').startswith('Message deleted')]
                    if G: self.mark_gone(G, gone, time.strftime('%Y-%m-%d')); self.ring()
            self.trashat = time.monotonic()

    async def night_loop(self):
        """The complete library once a day or once a week, at 12:00 am, or as soon as possible when the computer was off then."""
        while True:
            try: await asyncio.wait_for(self.now.wait(), 120)
            except asyncio.TimeoutError: pass
            asked = self.now.is_set(); self.now.clear()
            if self.tg.state != 'ready' or not self.met or (self.busy and not asked) or not self.s.one('SELECT 1 FROM file LIMIT 1'): continue
            if not self.s.kv('allchecked', 0) and not asked: self.s.setkv('allchecked', int(time.time())); continue
            if not asked and self.s.kv('allchecked', 0) >= clock.before(self.often('mis')): continue
            try:
                since = int(time.time()) - (0 if asked else 72000)
                while n := self.s.one('SELECT count(*) n FROM (SELECT f.id FROM file f JOIN chat c ON c.id=f.chat WHERE f.del=0 AND f.bad<>\'moved\' AND c.onn=1 AND c.sy=1 AND c.del=0 AND f.chk<? UNION SELECT id FROM (' + self.SORTED + ') WHERE chk<?)', since, since)['n']: await self.look_after(20, 'all', 2.5, since, n)
                self.s.setkv('allchecked', int(time.time())); self.s.setkv('checked', int(time.time())); self.checking = ''; self.ring()
            except asyncio.CancelledError: raise
            except Exception as e: log.warning('night check stopped: %r', e); self.checking = ''; await asyncio.sleep(600)

    # sending copies -------------------------------------------------------
    async def send_loop(self):
        while True:
            self.work.clear()
            try: more = self.tg.state == 'ready' and self.met and await self.send_some()
            except asyncio.CancelledError: raise
            except Wait as w:
                self.note = f'Telegram asked to wait {w.seconds} seconds. Copies continue by themselves.'; self.ring(); await asyncio.sleep(w.seconds); self.note = ''; self.ring(); more = True
            except SignedOut: await asyncio.sleep(5); more = True
            except Exception as e:
                log.warning('sending paused: %r', e); self.note = 'Copies are waiting for the connection.'; self.ring(); await asyncio.sleep(20); self.note = ''; more = True
            if not more:
                try: await asyncio.wait_for(self.work.wait(), 60 if self.tg.state == 'ready' and self.met else 3)
                except asyncio.TimeoutError: pass

    async def send_some(self):
        S = self.s
        if S.one("SELECT 1 FROM entry WHERE st='send'"): await self.adopt()
        e = S.one("SELECT * FROM entry WHERE st='wait' AND del=0 ORDER BY id LIMIT 1")
        if not e: return await self.send_back() or (not self.mates() and await self.rearrange()) or await self.caption_some() or bool(await self.look_after(1, 'new'))
        with S: self.route(e['id'])            # the folder may have changed since it was queued
        e = S.get('entry', e['id'])
        if e['st'] != 'wait': self.ring(); return True
        f = S.get('file', e['file']); s = self.source(f['id']); dst = self.goes(e['p']); src = s['chat']; pack = {}; twin = {}
        if s['pt']: return await self.send_parts(f, s, dst)
        if s['id'] != f['id'] or s['bad']:           # the original is gone or was moved: the copy is made from another place where the file is
            pack[s['m']] = [r for r in S.all("SELECT * FROM entry WHERE file=? AND st='wait' AND del=0", f['id']) if self.goes(r['p']) == dst]
        else:
            for r in S.all("SELECT e.*, f.m, f.did FROM entry e JOIN file f ON f.id=e.file WHERE e.st='wait' AND e.del=0 AND f.chat=? AND f.bad='' AND f.nf=0 AND f.pt='' ORDER BY e.id", src):
                if r['did'] and twin.setdefault(r['did'], r['m']) != r['m']: continue      # the very same file again: next time it finds the copy of this one
                if self.goes(r['p']) == dst and len(pack) < 20 and not S.one("SELECT 1 FROM file WHERE orig=? AND chat=? AND del=0 AND bad=''", r['file'], dst): pack.setdefault(r['m'], []).append(r)
        there = await self.already_there(dst, [S.get('file', L[0]['file']) for L in pack.values()])
        if there:                                    # another computer sent it a moment ago
            with S:
                for m, L in list(pack.items()):
                    if x := there.get(L[0]['file']): self.landed(S.get('file', L[0]['file']), dst, x['m'], pack.pop(m), x['date'])
            self.ring()
        if pack: await self.send(src, dst, pack); await asyncio.sleep(self.pause)
        return True

    async def send(self, src, dst, pack):
        S = self.s; now = int(time.time()); flatp = [r for L in pack.values() for r in L]
        with S:
            for r in flatp: S.put('entry', r['id'], st='send', at=now)
        try: new = await self.tg.forward(src, sorted(pack), dst)
        except Refused as x:
            with S:
                for r in flatp: S.put('entry', r['id'], st='wait')
            if len(pack) > 1:
                for m in sorted(pack): await self.send(src, dst, {m: pack[m]}); await asyncio.sleep(self.pause / 3)
                return
            no = 'forwarding' in str(x)
            with S:
                if no: S.put('chat', src, nf=1)
                for r in flatp: S.put('entry', r['id'], st='wait' if no and not self.blocked(self.source(r['file'])) else 'no' if no else 'err', er=str(x))
            return self.ring()
        except Wait:
            with S:
                for r in flatp: S.put('entry', r['id'], st='wait')
            raise
        except (OSError, EOFError, asyncio.TimeoutError): raise      # connection lost: the next round first looks whether the copy arrived
        except Exception as x:                       # anything unexpected must not hold up the other files
            log.exception('copy not sent')
            with S:
                for r in flatp: S.put('entry', r['id'], st='err', er='Telegram gave an unexpected answer')
            return self.ring()
        with S:
            for m, L in pack.items():
                if m not in new:
                    if (g := self.row(src, m))['bad'] != MOVED: S.put('file', g['id'], bad='Message deleted', bd=time.strftime('%Y-%m-%d'))
                    for r in L: S.put('entry', r['id'], **({'st': 'wait'} if self.living(r['file']) else {'st': 'err', 'er': 'The original message no longer exists'}))
                    continue
                self.landed(S.get('file', L[0]['file']), dst, new[m], L, now)
        self.done += len(new); self.ring()

    async def send_parts(self, f, s, dst):
        """A copy of a very large file: all its parts go together."""
        S = self.s; P = json.loads(s['pt']); now = int(time.time()); R = [r for r in S.all("SELECT * FROM entry WHERE file=? AND st='wait' AND del=0", f['id']) if self.goes(r['p']) == dst]
        try: new = await self.tg.forward(s['chat'], [m for m, _ in P], dst)
        except Refused as x: new = {}; er = str(x)
        else: er = 'Not all parts of this file could be copied'
        with S:
            if len(new) < len(P):
                for r in R: S.put('entry', r['id'], st='err', er=er)
            else:
                self.landed(f, dst, new[P[0][0]], R, now); i = S.one('SELECT id FROM file WHERE chat=? AND m=?', dst, new[P[0][0]])['id']
                S.put('file', i, n=f['n'], size=f['size'], up=1, pt=json.dumps([[new[m], z] for m, z in P])); self.hide_parts(i)
        self.ring(); await asyncio.sleep(self.pause); return True

    async def send_back(self):
        """Files that return to the channel they came from, after Undo or Restore."""
        S = self.s; f = S.one('SELECT * FROM file WHERE go<>0 AND del=0 LIMIT 1')
        if not f: return False
        dst = f['go']; s = self.source(f['id']); done = any(r['chat'] == dst for r in self.living(f['id'])) or self.spots(f['id']) or s['bad'] or self.blocked(s) or not self.mine(dst)
        if not done:
            try: new = await self.tg.forward(s['chat'], [s['m']], dst)
            except Refused as e: log.info('not sent back: %s', e); new = {}
            if s['m'] in new:
                with S: self.landed(f, dst, new[s['m']], [], int(time.time()))
        with S: S.put('file', f['id'], go=0)
        self.ring(); return True

    async def rearrange(self):
        """The only place where a file is taken out of its old channel: after a move between two Elite channels. No other checked copy, no delete.
        Here the list decides what may be asked; clear_old then looks in Telegram itself, at that moment, and removes only what is safe."""
        S = self.s; G = {}; drop = []
        for r in S.all('SELECT * FROM file WHERE rm=1 AND del=0 ORDER BY chat, id LIMIT 2000'):
            i = self.root(r); f = S.get('file', i); E = self.spots(i)
            if r['bad'] or not self.elite(r['chat']) or any(self.goes(e['p']) == r['chat'] or (e['st'] == '' and (e['ch'], e['cm']) == (r['chat'], r['m'])) for e in E): drop.append(r['id']); continue      # he put it back meanwhile, or it is in use
            if f['go'] or any(e['st'] in ('wait', 'send', 'away') for e in E): continue      # the new copy is still on its way
            L = [x for x in [*self.family(i), *self.twins(f)] if x['id'] != r['id'] and not x['bad'] and not x['rm'] and x['chat'] != r['chat'] and self.elite(x['chat'])]; L.sort(key=lambda x: not any((e['ch'], e['cm']) == (x['chat'], x['m']) for e in E))
            if L: G.setdefault((r['chat'], L[0]['chat']), []).append((r, L[0]))
            else: drop.append(r['id'])                 # no other copy in an Elite channel: it stays where it is
        if drop:
            with S:
                for i in drop: S.put('file', i, rm=0)
        if not G: return bool(drop)
        (a, b), P = next(iter(G.items())); P = P[:100]
        try: out = await self.tg.clear_old(a, b, [(r['m'], k['m']) for r, k in P])
        except Refused as x:
            if getattr(x, 'chat', 0): self.not_elite(x.chat, str(x))
            else:
                log.info('old place stays: %s', x)
                with S:
                    for r, _ in P: S.put('file', r['id'], rm=0)
            return True
        with S:
            for r, k in P:
                if out.get(r['m']) in ('done', 'gone'): S.put('file', r['id'], rm=0, bad=MOVED, bd=time.strftime('%Y-%m-%d'))
                else: S.put('file', r['id'], rm=0); S.db.execute('UPDATE file SET chk=0 WHERE id=?', (k['id'],))
        self.mend(); n = sum(v == 'done' for v in out.values()); log.info('%d files moved to another Elite channel', n); self.ring(); await asyncio.sleep(self.pause); return True

    def mend(self):
        """No place in Drive points to a message the file has left: it points to where the file is now."""
        S = self.s; L = S.all("SELECT e.id, e.file, e.p, e.uid FROM entry e JOIN file r ON r.chat=e.ch AND r.m=e.cm WHERE e.del=0 AND e.cm>0 AND r.bad='moved' AND e.st NOT IN ('wait','send') UNION SELECT e.id, e.file, e.p, e.uid FROM entry e JOIN file r ON r.id=e.file WHERE e.del=0 AND e.cm=0 AND r.bad='moved' AND e.st NOT IN ('wait','send') AND EXISTS(SELECT 1 FROM file x WHERE x.orig=r.id AND x.bad='' AND x.del=0)")
        near = []
        for f in self.folders():                      # and one whose copy is in the channel of its folder by now, for example sent by another device
            if f['ch'] and '/' not in f['id'] and f['id'] != 'Trash': near += S.all("SELECT id FROM entry e WHERE del=0 AND st='' AND ch<>? AND (p=? OR substr(p,1,?)=?) AND EXISTS(SELECT 1 FROM file x WHERE (x.orig=e.file OR x.id=e.file) AND x.chat=? AND x.del=0 AND x.bad='')", f['ch'], f['id'], len(f['id']) + 1, f['id'] + '/', f['ch'])
        if not L and not near: return
        with S:
            for e in near: self.route(e['id'])
            for e in L:
                A = self.living(e['file']); n = next((r for r in A if self.mine(r['chat']) and not r['rm']), None) or next((r for r in A if self.mine(r['chat'])), None)
                S.put('entry', e['id'], ch=n['chat'] if n else 0, cm=n['m'] if n else 0); c = self.goes(e['p'])
                if A and c and main(e['p']) != 'Trash' and (not n or n['chat'] != c) and S.get('entry', e['id'])['st'] == '':      # its channel has no copy now: the device that put it there sends one
                    k = S.one('SELECT by FROM share WHERE k=?', 'P:' + e['uid'])
                    if not self.mates() or not k or k['by'] == self.me: self.route(e['id']); self.work.set()
                    else: S.put('entry', e['id'], st='away', at=int(time.time()))

    def landed(self, f, dst, m, L, now):
        S = self.s; old = S.one('SELECT id FROM file WHERE chat=? AND m=?', dst, m); d = time.strftime('%Y-%m-%d', time.localtime(now))
        if old: S.put('file', old['id'], tw=0, rm=0, **({'orig': f['id']} if old['id'] != f['id'] else {})); i = old['id']
        else: i = S.add('file', chat=dst, m=m, n=f['n'], nn=f['nn'], x=f['x'], size=f['size'], date=now, d=d, th=f['th'], txt=f['txt'], did=f['did'], orig=f['id'])
        S.db.execute('UPDATE file SET chk=? WHERE id IN (?,?)', (now, i, f['id'])); name = f['n'] if L else self.called(f)
        for r in L:
            e = S.get('entry', r['id'])
            S.put('entry', r['id'], ch=dst, cm=m, **({'st': '', 'er': ''} if e['st'] == 'send' or self.goes(e['p']) in (0, dst) else {})); name = e['n']      # moved on meanwhile: the other channel still gets its copy
        if name != f['n'] or (f['nn'] and not f['txt']): S.db.execute('UPDATE file SET cap=1 WHERE id=?', (i,))

    async def adopt(self):
        """After a power cut in the middle of sending: find copies that did arrive, so nothing is sent twice."""
        S = self.s; L = S.all("SELECT * FROM entry WHERE st='send'"); groups = {}
        for e in L:
            t = self.goes(e['p']); f = S.get('file', e['file'])
            if e['del'] or not t:
                with S: S.put('entry', e['id'], st='')
            else: groups.setdefault(t, {}).setdefault(f['id'], (f, []))[1].append(e)
        for dst, F in groups.items():
            since = min(e['at'] for _, E in F.values() for e in E) - 120; new = []
            top = S.one('SELECT max(m) m FROM file WHERE chat=? AND date<?', dst, since)['m'] or 0
            try:
                async for x in self.tg.files(dst, top): new.append(x)
            except (Refused, ValueError):
                with S:
                    for _, E in F.values():
                        for e in E: S.put('entry', e['id'], st='err', er='This channel can no longer be reached')
                continue
            new = [x for x in new if x['date'] >= since and not S.one('SELECT 1 FROM file WHERE chat=? AND m=? AND (orig>0 OR up=1 OR del=1)', dst, x['m'])]; new.sort(key=lambda x: x['m'])
            with S:
                for f, E in F.values():
                    hit = next((x for x in new if x['size'] == f['size'] and (x['n'] == f['n'] or (x['nn'] and f['nn'])) and same_number(x, f)), None)
                    if hit: new.remove(hit); self.landed(f, dst, hit['m'], E, hit['date'])
                    else:
                        for e in E: S.put('entry', e['id'], st='wait')
        self.ring()

    async def caption_some(self):
        """Writes your name for the file under the copy the app itself sent. Messages you posted are left alone."""
        S = self.s; r = S.one("SELECT * FROM file WHERE cap=1 AND (orig>0 OR up=1) AND del=0 AND bad='' LIMIT 1")
        if not r: return False
        o = S.get('file', r['orig'] or r['id']); v = self.spots(o['id']); name = v[0]['n'] if v else self.called(o); body = o['txt'].strip()
        t = (name if not body or body == name else name + '\n\n' + body)[:1024]
        try: await self.tg.caption(r['chat'], r['m'], t)
        except Refused as e: log.info('caption not changed: %s', e)
        now = self.spots(o['id'])
        if (now[0]['n'] if now else self.called(S.get('file', o['id']))) == name: S.db.execute('UPDATE file SET cap=0 WHERE id=?', (r['id'],))
        await asyncio.sleep(self.pause); return True

    # the saved list, so another computer with the same Telegram login can take over ------
    def empty(self): return not self.s.one('SELECT 1 FROM entry WHERE del=0')

    def export(self):
        """Everything you did by hand: folders, places, names, tags, links, aliases. Chats and message numbers are the same on every computer."""
        S = self.s; F = S.all("""SELECT * FROM file WHERE del=0 AND (id IN (SELECT file FROM entry WHERE del=0) OR nm<>'' OR pt<>'' OR mate<>0 OR id IN (SELECT mate FROM file) OR yt<>'' OR gd<>'' OR orig IN (SELECT file FROM entry WHERE del=0) OR bad='moved' OR orig IN (SELECT id FROM file WHERE bad='moved') OR EXISTS(SELECT 1 FROM share WHERE k='F:'||chat||':'||m)) ORDER BY id"""); have = {f['id'] for f in F}; F += [S.get('file', i) for i in {f['orig'] for f in F if f['orig'] > 0} - have]; F = [f for f in F if f]; C = {f['chat'] for f in F}
        self.notice(); return self.stamps({'app': 'telesort', 'format': 1, 'owner': S.kv('ownerid', 0), 'install': S.kv('install'), 'settings': {'mv': 1, 'libname': S.kv('libname', '')},
            'chats': [{k: r[k] for k in ('id', 't', 'k', 'own', 'a', 'onn', 'pos', 'el')} for r in S.all("SELECT c.*, EXISTS(SELECT 1 FROM share WHERE k='C:'||c.id) kn FROM chat c WHERE del=0 ORDER BY id") if r['onn'] or r['a'] or r['pos'] or r['el'] or r['kn'] or r['id'] in C],
            'folders': [{'p': r['id'], 'ch': r['ch'], 'was': r['was'], 'ord': r['ord'], 'ic': r['ic'], 'co': r['co']} for r in S.all('SELECT * FROM folder WHERE del=0 ORDER BY ord, id')],
            'files': [{k: f[k] for k in ('id', 'chat', 'm', 'n', 'nn', 'x', 'size', 'date', 'd', 'th', 'nf', 'txt', 'orig', 'yt', 'gd', 'nm', 'mate')} | ({'mv': 1} if f['bad'] == MOVED else {}) | ({'up': self.extra(f)} if f['up'] else {}) for f in F],
            'places': [{'file': e['file'], 'p': e['p'], 'n': e['n'], 'notes': e['notes'], 'tags': json.loads(e['tags']), 'ch': e['ch'], 'cm': e['cm'], 'st': e['st'], 'er': e['er'], 'why': json.loads(e['why']) if e['why'] else None, 'uid': e['uid']} for e in S.all('SELECT * FROM entry WHERE del=0 ORDER BY id')]})

    def packed(self): return json.dumps({'saved': int(time.time()), **self.export()}, ensure_ascii=False, indent=1).encode()

    async def look(self):
        """On a new computer: is there a list saved by another installation?"""
        if not self.empty() or self.s.kv('nolist'): self.looked = True; return
        h = await self.home(); D = [(m, d) for m, _, _, d in await self.tg.lists_in(h, {})] if h else []
        L = [(m, d) for m, d in D + await self.tg.get_lists() if isinstance(d, dict) and d.get('app') in APPS and d.get('owner') == self.s.kv('ownerid') and d.get('places') and d.get('install') != self.s.kv('install')]
        if L: m, d = max(L, key=lambda x: int(x[1].get('saved', 0))); self.offer = ({'at': int(d.get('saved', 0)), 'n': len(d['places'])}, d); self.ring()
        self.looked = True

    async def save_list(self, now=False):
        S = self.s
        if self.empty() and not S.kv('listmsg') and (self.offer or not self.looked): return False      # first it looks for an older list, and he decides about that one
        try: to = await self.home(True)
        except Refused as e: to = 0; log.info('no channel for syncing: %s. Saved Messages is used.', e)      # for example when he has as many channels as Telegram allows
        if to: no = self.number(); name = f'Device {no:02d} - TeleSort.json'
        else: name = LIST
        h = hashlib.sha256((name + str(to) + json.dumps(self.export(), sort_keys=True)).encode()).hexdigest()
        if h == S.kv('listhash') and not now: return False
        n = S.one('SELECT count(*) n FROM entry WHERE del=0')['n']; at = S.kv('listchat', 0)
        if to != at and not at: S.setkv('oldmsg', S.kv('listmsg', 0))
        note = f'Device {no:02d}, {self.pc}: {n:,} sorted file{"" if n == 1 else "s"}. Saved {datetime.now(TZ):%d %b %Y, %H:%M}.' if to else f'TeleSort: your saved list, {n} sorted files. Keep this message. A new computer reads it to bring your sorting back.'
        m = await self.tg.put_list(to, S.kv('listmsg', 0) if to == at else 0, self.packed(), note, name); S.setkv('listmsg', m); S.setkv('listchat', to); S.setkv('listn', n)
        S.setkv('listhash', h); S.setkv('listat', int(time.time())); self.ring(); return True

    async def list_loop(self):
        looked = False; early = True
        while True:
            wait = 5
            if self.tg.state == 'ready' and self.met and self.s.kv('ownerid'):
                try:
                    if not looked: await self.look(); looked = True
                    if not self.offer:
                        await self.exchange()
                        try: await self.save_lists()
                        except (Refused, OSError, ValueError) as e: log.warning('Excel and web page list not updated: %r', e)
                    if self.mates() and not early:      # with several computers only the one whose turn it is takes files out of their old place, after it has read the news of the others
                        end = time.monotonic() + SLOT * .4 / (len(self.mates()) + 1)
                        while time.monotonic() < end and await self.rearrange(): pass
                    wait = self.turn(); self.stale()
                except asyncio.CancelledError: raise
                except Wait as w: wait = w.seconds
                except Exception as e: log.warning('list not saved yet: %r', e); wait = 300
            early = True
            try: await asyncio.wait_for(self.save.wait(), wait)
            except asyncio.TimeoutError: early = False
            self.save.clear()

    async def note_loop(self):
        while True: self.notice(); await asyncio.sleep(3)

    def stale(self):
        """A copy that the other computer should have sent a day ago is sent from here, after looking whether it did arrive."""
        L = self.s.all("SELECT id FROM entry WHERE st='away' AND del=0 AND at<?", int(time.time()) - 86400)
        if L:
            with self.s:
                for e in L: self.route(e['id']); self.s.put('entry', e['id'], st='send') if self.s.get('entry', e['id'])['st'] == 'wait' else None
            self.work.set()

    def facts(self, f):
        """The checked columns of a file from a saved list. Raises when something is odd."""
        num = lambda v: v if isinstance(v, int) and not isinstance(v, bool) and abs(v) < 2 ** 62 else 1 / 0; url = lambda v: v if v == '' or re.fullmatch(r'https://[^\s"<>]+', text(v, 2000)) else 1 / 0
        return dict(n=flat(f['n']), nn=num(f['nn']), x=re.sub(r'[^a-z0-9]', '', text(f['x'], 12)), size=num(f['size']), date=num(f['date']), d=f['d'] if re.fullmatch(r'\d{4}-\d\d-\d\d', f['d']) else 1 / 0, th=num(f['th']), nf=num(f['nf']), txt=text(f['txt'], 1024), yt=url(f['yt']), gd=url(f['gd']), nm=flat(f.get('nm', '')))

    def uplift(self, i, u):
        """Parts and versions of a file that another device sent. Raises when something is odd."""
        num = lambda v: v if isinstance(v, int) and not isinstance(v, bool) and abs(v) < 2 ** 62 else 1 / 0; pts = lambda P: [[num(m), num(z)] for m, z in P][:2000]; n, size, pt, ver, old, sha = u
        old = [[num(v), num(c), num(m), num(z), d if re.fullmatch(r'\d{4}-\d\d-\d\d', d) else 1 / 0, pts(p), pts(x)] for v, c, m, z, d, p, x in old][:5000]; pt = pts(pt)
        self.s.put('file', i, n=flat(n) or 1 / 0, size=num(size), pt=json.dumps(pt) if len(pt) > 1 else '', ver=num(ver), old=json.dumps(old) if old else '', sha=re.sub(r'[^0-9a-f]', '', text(sha, 64)), up=1, nn=0, **{'del': 0} if not self.s.get('file', i)['su'] else {}); self.hide_parts(i)

    def restore(self, d):
        """Puts a saved list into an empty Drive. Everything in the file is checked first."""
        bad = No('This file is not a TeleSort list, or it is damaged.')
        if not isinstance(d, dict) or d.get('app') not in APPS or d.get('format') != 1: raise bad
        if d.get('owner') != self.s.kv('ownerid'): raise No('This list belongs to another Telegram account.')
        if not self.empty(): raise No('Your Drive already has files. A saved list can only be put into an empty Drive.')
        S = self.s; num = lambda v: v if isinstance(v, int) and not isinstance(v, bool) and abs(v) < 2 ** 62 else 1 / 0; word = lambda v, n=300: text(v, n); url = lambda v: v if v == '' or re.fullmatch(r'https://[^\s"<>]+', word(v, 2000)) else 1 / 0
        try:
            with S:
                for c in d['chats']:
                    i = num(c['id']); k = c['k'] if c['k'] in KINDS else 1 / 0; old = S.get('chat', i)
                    S.put('chat', i, a=flat(c['a'])[:80], onn=int(bool(c['onn'])), el=int(bool(c.get('el'))), pos=num(c.get('pos', c.get('star', 0))), **({} if old else {'t': word(c['t']), 'k': k, 'own': int(bool(c['own'])), 'link': f'https://t.me/c/{-i - 10 ** 12}/' if i < -10 ** 12 else ''}))
                keep = {clean(f['p']) for f in d['folders']} | {'Trash'}
                for r in self.folders():
                    if r['id'] not in keep: S.put('folder', r['id'], **{'del': 1})
                for f in d['folders']:
                    p = clean(f['p']); self.mkdirs(p or 1 / 0); S.put('folder', p, ch=num(f['ch']) if p != 'Trash' or d.get('group') else 0, was=num(f['was']), ord=num(f['ord']), ic=re.sub(r'[^a-z]', '', word(f.get('ic', ''), 20)), co=f.get('co') if f.get('co') in self.COLOURS else '')
                ids_ = {}
                for f in sorted(d['files'], key=lambda f: num(f['orig'])):
                    vals = dict(self.facts(f), orig=ids_[f['orig']] if f['orig'] else 0, **({'bad': MOVED} if f.get('mv') else {}))
                    old = S.one('SELECT id FROM file WHERE chat=? AND m=?', num(f['chat']), num(f['m']))
                    if old: S.put('file', old['id'], **vals); ids_[num(f['id'])] = old['id']
                    else: ids_[num(f['id'])] = S.add('file', chat=f['chat'], m=f['m'], **vals)
                for f in d['files']:
                    if f.get('up'): self.uplift(ids_[f['id']], f['up'])
                for f in d['files']:
                    if f.get('mate'): S.put('file', ids_[f['id']], mate=ids_[f['mate']] if num(f['mate']) > 0 else -1)
                for e in d['places']:
                    p = clean(e['p']); self.mkdirs(p or 1 / 0); w = e['why']; st = e['st'] if e['st'] in ('', 'no', 'err') else 'away' if d.get('group') and num(d['saved']) > time.time() - 3600 else 'send'     # a copy that was on its way: the other computer may still be sending it, otherwise it is looked for first
                    S.add('entry', file=ids_[e['file']], p=p, n=flat(e['n']), notes=word(e['notes'], 4000), tags=json.dumps([word(t, 40) for t in e['tags']], ensure_ascii=False), ch=num(e['ch']), cm=num(e['cm']), st=st, er=word(e['er']), at=num(d['saved']) - (0 if st == 'away' else 86400),
                        why=json.dumps({'k': word(w['k']), 'at': word(w['at']), 'dp': clean(w['dp']), **({'lib': 1} if w.get('lib') else {}), **{k: num(w[k]) for k in ('ch', 'clr', 'gone') if w.get(k)}}, ensure_ascii=False) if w else '')
                S.setkv('ordv', S.kv('ordv', 0) + int(any(c.get('pos', c.get('star')) for c in d['chats']))); S.setkv('libname', flat(d['settings']['libname'])[:60])
        except (KeyError, TypeError, ValueError, ZeroDivisionError, AttributeError, IndexError): raise bad
        self.linked(d); self.offer = None; self.save.set(); S.undo.clear(); self.go.set(); self.work.set(); self.ring(); return {'n': len(d['places'])}
