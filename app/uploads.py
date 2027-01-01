"""Files from this computer to Telegram: files he drops or picks, and folders that are backed up by themselves.
The files on this computer are only read. Nothing is copied, moved or changed there, and nothing is deleted in Telegram."""
import asyncio, hashlib, json, logging, os, random, re, time
from datetime import datetime
import clock, host
from core import MOVED, No, clean, flat, main, under, why_
from tg import TZ, Refused, SignedOut, Wait

log = logging.getLogger('drive')
PIECE = 1900 * 2 ** 20          # larger files are sent in pieces of this size, because Telegram has a limit
JUNK = re.compile(r'^(\..*|~\$.*|thumbs\.db|desktop\.ini|\$recycle\.bin|system volume information|lost\+found|telegram\.session.*|telegram-key\.json|.*\.(part|crdownload|tmp|partial))$', re.I)
SYSTEM = {'windows', 'program files', 'program files (x86)', 'programdata', 'recovery', 'perflogs', 'msocache'}
norm = os.path.normcase


class Changed(Exception): pass


def likes(a, b):
    """Is a the name b, or b with a number because the name was taken: IMG_3 (2).jpg?"""
    x, z = os.path.splitext(b); return a == b or bool(re.fullmatch(re.escape(x) + r' \(\d+\)' + re.escape(z), a))


class Uploads:
    """Tables, only for this device: bk = backup folders, bkf = every file in them, up = the list on the page."""
    def __init__(self, core, dl, roots, skip=()):
        self.c = core; self.s = core.s; self.dl = dl; self.roots = roots; self.skip = [os.path.realpath(p) for p in skip if p]; self.go = asyncio.Event(); self.cur = {}; self.stop = set(); self.rung = 0; self.why = ''; self.looking = 0; self.force = set(); self.held = {}; self.quiet = 30; self.piece = PIECE; self.pause = 1; self.due = 0; self.step = 0; self.later = False
        db = self.s.db
        db.execute("CREATE TABLE IF NOT EXISTS bk(id INTEGER PRIMARY KEY AUTOINCREMENT, src TEXT, dst TEXT, ison INT DEFAULT 1, at INT DEFAULT 0, mnt TEXT DEFAULT '', note TEXT DEFAULT '', born INT DEFAULT 0)")
        db.execute("CREATE TABLE IF NOT EXISTS bkf(id INTEGER PRIMARY KEY AUTOINCREMENT, bk INT, rel TEXT, size INT, mt INT, file INT DEFAULT 0, sha TEXT DEFAULT '', st TEXT DEFAULT 'wait', er TEXT DEFAULT '', at INT DEFAULT 0, nsize INT DEFAULT 0, nmt INT DEFAULT 0, sent TEXT DEFAULT '', UNIQUE(bk, rel))")
        db.execute("CREATE TABLE IF NOT EXISTS up(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, place TEXT, size INT, st TEXT, er TEXT DEFAULT '', at INT, kind TEXT DEFAULT '')")
        for t, c in (('bk', 'keep'), ('bkf', 'k'), ('bk', 'once')):      # since 2.7: Back up and forget, and files that were deleted here while that was on. Since 2.8: offline copies that go back into Drive, one time
            if c not in {r['name'] for r in db.execute(f'PRAGMA table_info({t})')}: db.execute(f'ALTER TABLE {t} ADD COLUMN {c} INT DEFAULT 0')
        db.execute('CREATE INDEX IF NOT EXISTS bkf_st ON bkf(st)')
        db.execute("UPDATE up SET st='err', er='TeleSort was closed before this file was complete' WHERE st='run'")

    # folders on this computer ---------------------------------------------------
    @property
    def allowed(self): return list(dict.fromkeys(os.path.realpath(p) for p in (host.sources() if self.roots is None else self.roots) if p and os.path.isdir(p)))
    def inside(self, p): return any(norm(p) == norm(a) or norm(p).startswith(norm(a).rstrip(os.sep) + os.sep) for a in self.allowed)
    def own(self, p):
        """The app's own folders and its downloads are never backed up."""
        return any(norm(p) == norm(x) for x in self.hold)
    def arm(self): self.hold = (*self.skip, os.path.realpath(self.dl.base()), os.path.realpath(self.s.folder))      # read here, because the folder is looked through in another thread
    def shown(self, d):
        """Folders inside d that can be chosen or are backed up. Hidden and system folders are not."""
        top = os.path.dirname(d) == d
        for e in os.scandir(d):
            if e.is_dir(follow_symlinks=False) and not JUNK.match(e.name) and not host.left_out(e) and not (host.WIN and top and e.name.lower() in SYSTEM) and not self.own(os.path.join(d, e.name)): yield e.name

    def browse(self, p):
        if not p: return {'path': '', 'up': None, 'dirs': [{'n': a, 'p': a} for a in self.allowed], 'ok': False}
        q = os.path.realpath(p); self.arm()
        if not self.inside(q) or not os.path.isdir(q) or self.own(q): raise No('This folder cannot be used.')
        try: D = sorted(self.shown(q), key=str.lower)[:3000]
        except PermissionError: raise No('This folder cannot be opened.')
        return {'path': q, 'up': '' if q in self.allowed else os.path.dirname(q), 'dirs': [{'n': n, 'p': os.path.join(q, n)} for n in D], 'ok': not self.unfit(q), 'why': self.unfit(q)}

    def unfit(self, q):
        if os.path.dirname(q) == q or q in ('/mnt', '/media') or os.path.dirname(q) == '/media': return 'Open this and choose a folder inside.'
        for b in self.s.all('SELECT src FROM bk'):
            if norm(q) == norm(b['src']): return 'This folder is in your backup list already.'
            if norm(q).startswith(norm(b['src']) + os.sep): return 'This is inside a folder that is backed up already.'
            if norm(b['src']).startswith(norm(q) + os.sep): return 'A folder inside this one is backed up already.'
        return ''

    def look(self, src):
        """{path inside the folder: (size, time)}, folders that could not be read, and how many empty files were left out."""
        out = {}; shut = []; none = 0; todo = ['']
        while todo:
            r = todo.pop(); d = os.path.join(src, r) if r else src
            try:
                for n in self.shown(d): todo.append(f'{r}/{n}' if r else n)
                for e in os.scandir(d):
                    if JUNK.match(e.name) or not e.is_file(follow_symlinks=False) or host.left_out(e): continue
                    t = e.stat(follow_symlinks=False)
                    if not t.st_size: none += 1; continue
                    out[f'{r}/{e.name}' if r else e.name] = (t.st_size, t.st_mtime_ns)
            except OSError:
                if not r: raise
                shut.append(r)
        return out, shut, none

    async def measure(self, p):
        q = os.path.realpath(p); self.browse(p)
        if w := self.unfit(q): raise No(w)
        F, _, none = await asyncio.to_thread(self.look, q); return {'n': len(F), 'size': sum(x[0] for x in F.values()), 'none': none}

    # his backup list ---------------------------------------------------------------
    def place(self, b): return b['dst'] if b['once'] else b['dst'] + '/' + (flat(os.path.basename(b['src'])) or 'Backup')
    def bk(self, i):
        r = self.s.one('SELECT * FROM bk WHERE id=?', i)
        if not r: raise No('This folder is no longer in the backup list.')
        return r

    def act(self, q):
        op = q.get('do'); db = self.s.db
        if (b := self.s.one('SELECT once FROM bk WHERE id=?', q['id']) if isinstance(q.get('id'), int) else None) and b['once'] and op != 'remove': raise No('These files are on their way back into Drive.')
        if op == 'add':
            src = os.path.realpath(str(q['src'])); self.browse(src)
            if w := self.unfit(src): raise No(w)
            p = self.c.target(q['dst'])
            if main(p) == 'Trash': raise No('Choose another folder.')
            if self.s.one('SELECT 1 FROM bk WHERE dst=? AND src<>?', p, src) and any(self.place(b).lower() == (p + '/' + flat(os.path.basename(src))).lower() for b in self.s.all('SELECT * FROM bk')): raise No('Another backup folder with this name goes to the same place. Choose another place in Drive.')
            i = db.execute('INSERT INTO bk(src,dst,mnt,born,keep) VALUES(?,?,?,?,?)', (src, p, self.dl.mount(src), int(time.time()), int(bool(q.get('keep'))))).lastrowid; self.force.add(i)
        elif op == 'place':
            b = self.bk(q['id']); p = self.c.target(q['dst'])
            if main(p) == 'Trash': raise No('Choose another folder.')
            db.execute('UPDATE bk SET dst=? WHERE id=?', (p, b['id']))
        elif op == 'type':                            # Working backup, or Back up and forget. What was deleted before the change stays where it is
            b = self.bk(q['id']); k = int(bool(q.get('keep'))); db.execute('UPDATE bk SET keep=? WHERE id=?', (k, b['id']))
            if k: db.execute("UPDATE bkf SET k=1 WHERE bk=? AND st='gone'", (b['id'],))
        elif op == 'pause': b = self.bk(q['id']); db.execute('UPDATE bk SET ison=?, note=? WHERE id=?', (int(not b['ison']), '', b['id'])); self.force.add(b['id']); self.stop.add(('bk', b['id'])) if b['ison'] else self.stop.discard(('bk', b['id']))
        elif op == 'now': b = self.bk(q['id']); db.execute("UPDATE bk SET ison=1, note='' WHERE id=?", (b['id'],)); db.execute("UPDATE bkf SET st='wait', er='' WHERE bk=? AND st='err'", (b['id'],)); self.held.pop(b['id'], None); self.force.add(b['id'])
        elif op == 'remove': b = self.bk(q['id']); self.stop.add(('bk', b['id'])); db.execute('DELETE FROM bk WHERE id=?', (b['id'],)); db.execute('DELETE FROM bkf WHERE bk=?', (b['id'],))
        elif op == 'retry': db.execute("UPDATE bkf SET st='wait', er='' WHERE st='err'"); db.execute("DELETE FROM up WHERE st='err' AND kind='bk'")
        elif op == 'clear': db.execute("DELETE FROM up WHERE st<>'run'")
        elif op == 'stop': self.stop.update(k for k in self.cur if k[0] == 'up')
        else: raise No('That request was not understood.')
        self.go.set(); self.c.ring(); return {}

    def all(self):
        """Sync now: looks at every backup folder too, and tries the failed files again. While files are being uploaded it waits until they are done. Paused folders stay paused."""
        db = self.s.db; db.execute("UPDATE bkf SET st='wait', er='' WHERE st='err' AND bk IN (SELECT id FROM bk WHERE ison=1)"); db.execute("DELETE FROM up WHERE st='err' AND kind='bk'"); self.later = True; self.held = {}; self.go.set(); self.c.ring()
    def sending(self): return any(k[0] == 'up' for k in self.cur) or bool(self.first())
    def first(self):
        """The next file that can be sent now. A file that is still being written waits."""
        return self.s.one(f"SELECT bkf.* FROM bkf JOIN bk ON bk.id=bkf.bk WHERE st='wait' AND ison=1 AND nmt<? AND bk NOT IN ({','.join(str(int(k)) for k in self.held)}) ORDER BY bkf.id LIMIT 1", time.time_ns() - self.quiet * 10 ** 9)

    def brief(self):
        """For Settings, the side bar and the page with uploads."""
        w = self.s.one("SELECT count(*) n, sum(CASE WHEN nsize>0 THEN nsize ELSE size END) b FROM bkf JOIN bk ON bk.id=bkf.bk WHERE st='wait' AND ison=1"); e = self.s.one("SELECT (SELECT count(*) FROM bkf WHERE st='err') + (SELECT count(*) FROM up WHERE st='err' AND kind='') n")['n']
        got = sum(c['got'] for k, c in self.cur.items() if k[0] == 'bk'); L = []
        for b in self.s.all('SELECT * FROM bk ORDER BY id'):
            n = self.s.one("SELECT sum(st='ok' OR st='kept') ok, sum(st='wait') w, sum(st='err') e FROM bkf WHERE bk=?", b['id']); L.append([b['id'], b['src'], self.place(b), b['ison'], b['at'], b['note'], n['ok'] or 0, n['w'] or 0, n['e'] or 0, int(self.looking == b['id']), b['keep'], b['once']])
        return {'bk': L, 'w': (w['n'] or 0) + sum(1 for k in self.cur if k[0] == 'up'), 'b': max(0, (w['b'] or 0) - got), 'e': e, 'n': self.s.one('SELECT count(*) n FROM up')['n'], 'cur': [[c['name'], c['got'], c['size'], self.speed(c), c['place'], k[0]] for k, c in self.cur.items()], 'why': self.why, 'next': clock.after(self.c.often('bk')), 'busy': int(self.sending())}

    @staticmethod
    def speed(c):
        L = c['seen']; now = time.monotonic()
        while len(L) > 2 and now - L[0][0] > 12: L.pop(0)
        return int((c['got'] - L[0][1]) / (now - L[0][0])) if L and now - L[0][0] > 1.5 else 0

    def listing(self):
        L = [[r['id'], r['name'], r['place'], r['size'], r['st'], r['er'], r['at'], r['kind']] for r in self.s.all("SELECT * FROM up WHERE st<>'run' ORDER BY st='ok', id DESC LIMIT 200")]
        W = [[-r['id'], os.path.basename(r['rel']), '', r['nsize'] or r['size'], 'wait', '', 0, 'bk'] for r in self.s.all("SELECT bkf.* FROM bkf JOIN bk ON bk.id=bkf.bk WHERE st='wait' AND ison=1 ORDER BY bkf.id LIMIT 60") if ('bk', r['bk']) not in self.cur or self.cur[('bk', r['bk'])]['id'] != r['id']]
        return W + L
    def note(self, t):
        if t != self.why: self.why = t; self.c.ring()
    def wrote(self, name, place, size, st, er='', kind=''): self.s.db.execute('INSERT INTO up(name,place,size,st,er,at,kind) VALUES(?,?,?,?,?,?,?)', (name, place, size, st, er, int(time.time()), kind)); self.s.db.execute("DELETE FROM up WHERE st='ok' AND id<(SELECT max(id) FROM up)-3000")

    # sending one file, in pieces if it is very large -------------------------------------
    async def send(self, key, chat, name, size, read, place, done=None, kept=None):
        """read(n) gives the next n bytes. Returns ([[message, size]], facts of the first message, fingerprint)."""
        k = max(1, -(-size // self.piece)); done = list(done or []); sha = hashlib.sha256(); first = None
        if self.cur.get(key) is None: self.cur[key] = {'id': 0, 'name': name, 'got': 0, 'size': size, 'seen': [], 'place': place}
        c = self.cur[key]; c['seen'] = [(time.monotonic(), 0)]
        def tell(n):
            c['got'] += n; now = time.monotonic()
            if now - self.rung > 1.5: self.rung = now; c['seen'].append((now, c['got'])); self.c.ring()
            if key in self.stop: raise Changed('stopped')
        async def chunk(n):
            b = await read(n)
            if len(b) != n: raise Changed('The file changed while it was read')
            sha.update(b); return b
        for i in range(k):
            n = min(self.piece, size - i * self.piece)
            if i < len(done) and done[i][1] == n:      # this piece was sent before an interruption
                left = n
                while left: b = await chunk(min(left, 2 ** 20)); left -= len(b); tell(len(b))
                continue
            m = await self.c.tg.upload(chat, name if k == 1 else f'{name}.{i + 1:03d}', n, chunk, '' if k == 1 else f'{name}\n\nPart {i + 1} of {k}. TeleSort joins the parts when you download it.', tell)
            done = done[:i] + [[m['m'], n]]; first = first or (m if i == 0 else None)
            if kept: kept(done)
        return done, first, sha.hexdigest()

    def settle(self, chat, name, size, parts, facts, sha, p='', old=None, ver=0):
        """Enters the uploaded file in the list. `old` is the file it replaces: then it becomes the next version, at the same places in Drive. Returns the number of the file."""
        S = self.s; C = self.c; now = int(time.time()); d = datetime.fromtimestamp(now, TZ).date().isoformat(); vals = dict(n=name, nn=0, x='', size=size, date=now, d=d, th=(facts or {}).get('th', 0) if len(parts) == 1 else 0, nf=0, txt='', did=(facts or {}).get('did', 0) if len(parts) == 1 else 0, orig=0, tw=0, bad='', up=1, pt=json.dumps(parts) if len(parts) > 1 else '', sha=sha, chk=now, **({'ver': ver} if ver and not old else {}), **{'del': 0})
        if '.' not in name: vals['x'] = (facts or {}).get('x', '')
        kept, S.log = S.log, None
        try:
            with S:
                r = S.one('SELECT id FROM file WHERE chat=? AND m=?', chat, parts[0][0])
                if r: S.put('file', r['id'], **vals); i = r['id']
                else: i = S.add('file', chat=chat, m=parts[0][0], **vals)
                if old: C.supersede(old, i)
                elif p: C.mkdirs(p); e = S.add('entry', file=i, p=p, n=name, **{'del': 0}); C.track(S.get('entry', e), '', '', 0); C.route(e)
                C.hide_parts(i)
        finally: S.log = kept
        C.work.set(); C.ring(); return i

    def free_name(self, p, name):
        """A dropped file never hides behind another one with the same name in the same folder."""
        T = {r['n'].lower() for r in self.s.all('SELECT n FROM entry WHERE del=0 AND p=?', p)}; a, x = os.path.splitext(name); n = name; i = 2
        while n.lower() in T: n = f'{a} ({i}){x}'; i += 1
        return n

    # a file he dropped on the page or picked with Upload ------------------------------------
    async def take(self, q, content):
        """The page sends the file, and each piece goes on to Telegram at once. Nothing is stored on this computer."""
        name = flat(q.get('name', '')); size = int(q.get('size', 0)); C = self.c
        if not name or size <= 0: raise No('This file is empty, so Telegram does not accept it.')
        if C.tg.state != 'ready' or not C.met: raise No('Telegram is not connected right now. Try again in a minute.')
        if q.get('p'):
            p = C.target(q['p'] + '/' + clean(q.get('rel', '')) if q.get('rel') else q['p'])
            if main(p) == 'Trash': raise No('Choose another folder.')
            chat = C.goes(p); name = self.free_name(p, name)
        else:
            p = ''; chat = int(q.get('chat') or 0)
            if not C.elite(chat): raise No('Open one of your Elite channels, or drop it in Drive.')
        place = 'Drive / ' + p.replace('/', ' / ') if p else C.nick(chat); key = ('up', random.getrandbits(40)); st = 'err'; er = 'It was stopped before the file was complete'
        async def read(n):
            try: return await content.readexactly(n)
            except Exception: raise Changed('The page was closed before the file was complete')
        try:
            parts, facts, sha = await self.send(key, chat, name, size, read, place)
            st = 'ok'; er = ''; return {'id': self.settle(chat, name, size, parts, facts, sha, p)}
        except Changed as e: er = 'Stopped' if str(e) == 'stopped' else str(e); raise No(er + '.')
        except Refused as e: er = str(e); raise No(er + '.')
        except No as e: er = str(e).rstrip('.'); raise
        except (ConnectionError, asyncio.TimeoutError, OSError): er = 'The connection was lost'; raise No(er + '. Try again.')
        finally: self.cur.pop(key, None); self.stop.discard(key); self.wrote(name, place, size, st, er); C.ring()

    # backup --------------------------------------------------------------------------------
    async def loop(self):
        started = False
        while True:
            self.go.clear(); wait = 20
            if self.c.tg.state == 'ready' and self.c.met and not self.c.offer:
                try:
                    now = time.time(); step = self.c.often('bk'); self.due = self.due if step == self.step else 0; self.step = step; up = self.sending(); all_ = not up and (not started or self.later or (self.due and now >= self.due)); t = clock.after(step, now)
                    if t != self.due and (all_ or up or not self.due or t < self.due or now >= self.due): self.due = t; self.c.ring()      # while files are being uploaded, no folder is looked through; the next time counts after that
                    if all_ or self.force:
                        F, self.force = self.force, set()
                        if all_: started = True; self.later = False
                        for b in self.s.all('SELECT * FROM bk WHERE ison=1 ORDER BY id'):
                            if all_ and not b['once'] or b['id'] in F: await self.scan(b)
                    more = await self.next(); self.note(''); self.finished()
                    if more: await asyncio.sleep(self.pause); continue
                except asyncio.CancelledError: raise
                except SignedOut: wait = 5
                except Wait as w: self.note(f'Telegram asked for a pause of {w.seconds} seconds. The backup goes on by itself.'); await asyncio.sleep(w.seconds); continue
                except (OSError, asyncio.TimeoutError, EOFError): self.note('The backup is waiting for the internet connection.'); wait = 15
                except Exception as e: log.exception('backup paused'); self.note('The backup had a problem and tries again by itself.'); wait = 60
                finally:
                    for k in [k for k in self.cur if k[0] == 'bk']: self.cur.pop(k)
                    self.looking = 0; self.c.ring()
            try: await asyncio.wait_for(self.go.wait(), min(wait, max(.05, self.due - time.time())) if self.due and wait == 20 else wait)
            except asyncio.TimeoutError: pass

    def finished(self):
        """Offline copies that are all back in Drive: the folder leaves this list, so the two never feed each other."""
        for b in self.s.all("SELECT * FROM bk WHERE once=1 AND at>0 AND NOT EXISTS(SELECT 1 FROM bkf WHERE bk=bk.id AND st IN ('wait','err'))"):
            self.s.db.execute('DELETE FROM bk WHERE id=?', (b['id'],)); self.s.db.execute('DELETE FROM bkf WHERE bk=?', (b['id'],)); self.c.ring()

    def latest(self, i):
        """The file as it is now: a newer version may have taken its place, also from another device."""
        f = self.s.get('file', i) if i else None; n = 0
        while f and f['su'] and n < 9999: f = self.s.get('file', f['su']); n += 1
        return f

    def say(self, b, t): self.s.db.execute('UPDATE bk SET note=? WHERE id=?', (t, b['id'])); self.c.ring()

    async def scan(self, b):
        """Compares the folder with what was backed up. A folder that is away or suddenly empty changes nothing."""
        S = self.s; db = S.db; src = b['src']; self.looking = b['id']; self.arm(); self.c.ring()
        try:
            if not os.path.isdir(src) or self.dl.mount(src) != b['mnt']: return self.say(b, 'This folder is not there now. The backup goes on when it is back.')
            F, shut, none = await asyncio.to_thread(self.look, src)
        except OSError as e: log.info('backup folder not read: %r', e); return self.say(b, 'This folder cannot be read now.')
        finally: self.looking = 0
        if not S.one('SELECT 1 FROM bk WHERE id=?', b['id']): return
        K = {r['rel']: r for r in S.all('SELECT * FROM bkf WHERE bk=?', b['id'])}; have = [r for r in K.values() if r['st'] == 'ok']
        if have and not F and not b['keep']: return self.say(b, 'This folder is empty now. Nothing was moved to Trash. If that is right, remove it from this list.')
        gone = [r for r in have if r['rel'] not in F and not any(under(r['rel'], s) for s in shut)]; new = sorted(r for r in F if r not in K or K[r]['st'] in ('gone', 'kept')); by = {}
        for r in gone: by.setdefault((r['size'], r['mt']), []).append(r)
        said = '; '.join(x for x in ('This folder is empty now. Everything backed up stays in Drive' if have and not F else '', f'{none:,} empty file{"" if none == 1 else "s"} left out' if none else '', f'{len(shut):,} folder{"" if len(shut) == 1 else "s"} cannot be opened' if shut else '') if x); now = time.time_ns(); n = 0
        for rel in list(new):                          # the same size and the same time to the split second under another name: it was renamed or moved
            L = by.get(F[rel]) or []; L.sort(key=lambda r: os.path.basename(r['rel']) != os.path.basename(rel))
            if L and rel not in K: r = L.pop(0); gone.remove(r); new.remove(rel); self.renamed(b, r, rel)
        for r in gone: self.lost(b, r)
        for r in K.values():                           # never sent, and not there any more
            if r['st'] in ('wait', 'err') and r['rel'] not in F and not any(under(r['rel'], s) for s in shut):
                if r['file']: self.lost(b, r)
                else: db.execute('DELETE FROM bkf WHERE id=?', (r['id'],))
        for rel in new:
            z, t = F[rel]
            if rel in K and K[rel]['st'] == 'kept' and (K[rel]['size'], K[rel]['mt']) == (z, t): db.execute("UPDATE bkf SET st='ok', k=0 WHERE id=?", (K[rel]['id'],))      # a kept photo is on the computer again
            elif rel in K: db.execute("UPDATE bkf SET st='wait', nsize=?, nmt=?, er='' WHERE id=?", (z, t, K[rel]['id']))
            else: db.execute('INSERT INTO bkf(bk,rel,size,mt,nsize,nmt) VALUES(?,?,?,?,?,?)', (b['id'], rel, z, t, z, t))
            n += 1
            if n % 500 == 0: await asyncio.sleep(0)
        for rel, r in K.items():
            if rel in F and r['st'] in ('ok', 'err', 'wait') and F[rel] != ((r['size'], r['mt']) if r['st'] == 'ok' else (r['nsize'], r['nmt'])): db.execute("UPDATE bkf SET st='wait', nsize=?, nmt=?, er='', sent='' WHERE id=?", (*F[rel], r['id']))
        if not b['keep']:                              # its message was deleted in Telegram while the file is still here: it is backed up again
            for r in S.all("SELECT bkf.* FROM bkf JOIN file f ON f.id=bkf.file WHERE bkf.bk=? AND bkf.st='ok' AND (f.bad<>'' OR f.su>0)", b['id']):
                if r['rel'] in F and self.dead(r): db.execute("UPDATE bkf SET st='wait', er='', sent='' WHERE id=?", (r['id'],))
        db.execute('UPDATE bk SET at=?, note=? WHERE id=?', (int(time.time()), said, b['id'])); self.held.pop(b['id'], None); self.c.ring()

    def first_version(self, i):
        with self.s: self.s.put('file', i, ver=max(1, self.s.get('file', i)['ver']))

    def dead(self, r):
        """Is a sorted file deleted in Telegram everywhere? Not when it was only moved, blocked for copyright, or when he put it in Trash himself."""
        f, E = self.spot(r); return bool(f and E and f['bad'] and not self.c.living(f['id']) and f['bad'].startswith(('Message deleted', 'File removed from the message')))

    def spot(self, r):
        """(the file now, its places in Drive outside Trash)"""
        f = self.latest(r['file']); return f, [e for e in self.c.spots(f['id']) if main(e['p']) != 'Trash'] if f else []

    def renamed(self, b, r, rel):
        """Renamed or moved on the computer. Nothing is uploaded: the file in Drive gets the new name, and the old name is noted in Trash."""
        S = self.s; C = self.c; f, E = self.spot(r); a, z = os.path.basename(r['rel']), os.path.basename(rel); sub = lambda x: clean('/'.join([self.place(b), *([os.path.dirname(x)] if os.path.dirname(x) else [])])); kept, S.log = S.log, None
        try:
            with S:
                if f and E:
                    e = next((e for e in E if e['p'] == sub(r['rel'])), E[0])
                    if a != z:
                        w = json.dumps({'k': 'Renamed on the computer', 'at': os.path.join(b['src'], *r['rel'].split('/')), 'dp': ''}, ensure_ascii=False)
                        S.add('entry', file=f['id'], p='Trash', n=e['n'], ch=e['ch'], cm=e['cm'], why=w, **{'del': 0})
                        if likes(e['n'], flat(a)): C.name_file(f['id'], z)      # a name he gave in Drive himself stays
                    if e['p'] == sub(r['rel']) != sub(rel): C.mkdirs(sub(rel)); C.shift(S.get('entry', e['id']), sub(rel))
                S.db.execute('DELETE FROM bkf WHERE bk=? AND rel=?', (b['id'], rel)); S.db.execute('UPDATE bkf SET rel=? WHERE id=?', (rel, r['id']))
        finally: S.log = kept
        C.work.set()

    def lost(self, b, r):
        """Deleted on the computer. In a Working backup it goes to Trash in Drive, with its old path. Telegram keeps it."""
        S = self.s; C = self.c
        if b['keep']: S.db.execute("UPDATE bkf SET st='kept', k=1, at=? WHERE id=?", (int(time.time()), r['id'])); return      # Back up and forget: it stays in its folder in Drive
        f, E = self.spot(r); kept, S.log = S.log, None
        try:
            with S:
                for e in E:
                    was = e['p']; C.shift(e, 'Trash'); S.put('entry', e['id'], why=json.dumps({'k': 'Deleted on the computer', 'at': os.path.join(b['src'], *r['rel'].split('/')), 'dp': was}, ensure_ascii=False))
                S.db.execute("UPDATE bkf SET st='gone', at=? WHERE id=?", (int(time.time()), r['id']))
        finally: S.log = kept
        C.work.set()

    async def print_of(self, path):
        def f():
            h = hashlib.sha256()
            with open(path, 'rb') as o:
                while b := o.read(2 ** 20): h.update(b)
            return h.hexdigest()
        return await asyncio.to_thread(f)

    async def next(self):
        """Backs up one waiting file. Returns whether there was one."""
        S = self.s; C = self.c
        self.held = {k: t for k, t in self.held.items() if time.time() - t < 300 and k not in self.force}
        r = self.first()
        if not r: return False
        b = self.bk(r['bk']); path = os.path.join(b['src'], *r['rel'].split('/')); name = flat(os.path.basename(r['rel'])); ok = lambda **k: S.db.execute(f"UPDATE bkf SET st='ok', k=0, er='', sent='', size=nsize, mt=nmt, at={int(time.time())}{''.join(f', {x}=?' for x in k)} WHERE id=?", (*k.values(), r['id']))
        def fail(t): S.db.execute("UPDATE bkf SET st='err', er=? WHERE id=?", (t, r['id'])); self.wrote(name, 'Drive / ' + self.place(b).replace('/', ' / '), r['nsize'], 'err', t, 'bk'); C.ring(); return True
        try: t = os.stat(path)
        except FileNotFoundError:
            if self.dl.mount(b['src']) != b['mnt'] or not os.path.isdir(b['src']): self.say(b, 'This folder is not there now. The backup goes on when it is back.'); self.held[b['id']] = time.time(); return True
            self.force.add(b['id']); S.db.execute('DELETE FROM bkf WHERE id=? AND file=0', (r['id'],)); return True
        except OSError: return fail('This file cannot be read')
        if (t.st_size, t.st_mtime_ns) != (r['nsize'], r['nmt']): S.db.execute("UPDATE bkf SET nsize=?, nmt=?, sent='' WHERE id=?", (t.st_size, t.st_mtime_ns, r['id'])); return True
        sub = clean(self.place(b) + '/' + os.path.dirname(r['rel'])); f, E = self.spot(r)
        try: C.target(sub)
        except No as e: self.say(b, str(e)); self.held[b['id']] = time.time(); return True      # its main folder or channel is gone: it waits for him, and looks again later
        again = bool(f) and self.dead(r)
        if f and r['k'] and not (f['size'] == t.st_size and f['sha'] and await self.print_of(path) == f['sha']): S.db.execute("UPDATE bkf SET file=0, sent='' WHERE id=?", (r['id'],)); return True      # another photo with the name of a deleted one: a file of its own, not a version
        if f:
            if not E and not any(why_(e).get('k') == 'Deleted on the computer' for e in C.spots(f['id'])): S.db.execute("UPDATE bkf SET st='ok', sent='' WHERE id=?", (r['id'],)); return True      # he took this file out of Drive, or put it in Trash himself: it is left alone, and looked at again if he brings it back
            if not again and f['size'] == t.st_size and f['sha'] and await self.print_of(path) == f['sha']:      # only the date changed, or a deleted file came back
                if r['size'] and not E and (T := next((e for e in C.spots(f['id']) if why_(e).get('k') == 'Deleted on the computer' and not why_(e).get('clr')), None)):
                    with S: C.mkdirs(sub); C.shift(T, sub)
                    C.work.set()
                ok(); C.ring(); return True
        elif (g := next((x for x in S.all('SELECT f.* FROM entry e JOIN file f ON f.id=e.file WHERE e.del=0 AND e.p=? AND f.up=1 AND f.size=? AND f.bad=\'\'', sub, t.st_size) if likes(C.called(x), name) and x['sha'] and not S.one('SELECT 1 FROM bkf WHERE file=?', x['id'])), None)) and await self.print_of(path) == g['sha']: ok(file=g['id'], sha=g['sha']); self.first_version(g['id']); C.ring(); return True      # backed up before, for example from an earlier installation
        if r['k'] and not f: name = self.free_name(sub, name)
        elif f and likes(f['n'], name): name = f['n']      # the next version of IMG_3 (2).jpg keeps that number
        chat = C.goes((E[0]['p'] if E else sub)); sent = json.loads(r['sent'] or '{}'); key = ('bk', b['id']); self.stop.discard(key)
        if sent and (sent.get('c'), sent.get('z'), sent.get('t')) != (chat, t.st_size, t.st_mtime_ns): sent = {}
        parts = sent.get('p', []); note = lambda p: S.db.execute('UPDATE bkf SET sent=? WHERE id=?', (json.dumps({'c': chat, 'z': t.st_size, 't': t.st_mtime_ns, 'p': p, 'at': int(time.time())}), r['id']))
        if sent: parts = await self.arrived(chat, name, t.st_size, parts, sent.get('at', 0))
        note(parts); place = 'Drive / ' + (E[0]['p'] if E else sub).replace('/', ' / '); self.cur[key] = {'id': r['id'], 'name': name, 'got': 0, 'size': t.st_size, 'seen': [], 'place': place}; C.ring()
        try:
            with open(path, 'rb') as o:
                async def read(n):
                    try: d = await asyncio.to_thread(o.read, n)
                    except OSError: raise Refused('This file cannot be read')
                    if o.tell() >= t.st_size:
                        try: q = os.stat(path)
                        except OSError: raise Changed('changed')      # moved or deleted at this moment, or its drive was taken off
                        if (q.st_size, q.st_mtime_ns) != (t.st_size, t.st_mtime_ns): raise Changed('changed')
                    return d
                parts, facts, sha = await self.send(key, chat, name, t.st_size, read, place, parts, note)
        except Changed: self.force.add(b['id']) if S.one('SELECT 1 FROM bk WHERE id=? AND ison=1', b['id']) else None; return True      # it was changed at this moment, or he pressed Pause
        except Refused as e: return fail(str(e))
        except PermissionError: return fail('This file cannot be read')
        except (Wait, SignedOut, OSError, asyncio.TimeoutError, EOFError): raise
        except Exception as e: log.exception('file not backed up'); return fail('Telegram gave an unexpected answer')      # one odd file must not hold up the others
        finally: self.cur.pop(key, None)
        if facts is None and len(parts) == 1: facts = self.met_ if getattr(self, 'met_', None) and self.met_['m'] == parts[0][0] else None
        again = again and sha == f['sha']; i = self.settle(chat, name, t.st_size, parts, facts, sha, sub, f['id'] if f else None, 1)
        if again:                                     # the same content: the same version number, without the deleted message among the older ones
            with S: S.put('file', i, ver=max(1, f['ver']), old=f['old'])
        if S.one('SELECT 1 FROM bkf WHERE id=?', r['id']): ok(file=i, sha=sha)
        g = S.get('file', i); self.wrote(name, place, t.st_size, 'ok', 'Sent again' if again else f'Version {g["ver"]}' if g['ver'] > 1 else '', 'bk'); C.ring(); return True

    async def arrived(self, chat, name, size, parts, at):
        """After a power cut: did the last piece reach the channel after all? Then it is not sent twice."""
        k = max(1, -(-size // self.piece)); i = len(parts)
        if i >= k: return parts
        want = name if k == 1 else f'{name}.{i + 1:03d}'; n = min(self.piece, size - i * self.piece); known = max([p[0] for p in parts], default=0)
        async for x in self.c.tg.files(chat, known):
            if x['date'] < at - 60: break
            if x['n'] == want and x['size'] == n and not self.s.one('SELECT 1 FROM file WHERE chat=? AND m=? AND (up=1 OR del=1)', chat, x['m']): self.met_ = x; return parts + [[x['m'], n]]
        return parts
