"""Files from Telegram to this computer. Writes only inside the folder "TeleSort" at the place you chose. Never overwrites."""
import asyncio, errno, json, logging, os, re, shutil, time, zipfile
import host
from core import No, clean, ext, ids
from tg import Refused, SignedOut, Wait, sniff

SPARE = 5 * 2 ** 30

log = logging.getLogger('drive'); NAME = 'TeleSort'; NAMES = ('telesort', 'telegram drive')      # the second one: downloads from before 2.8
VIEW = {'pdf': 'application/pdf', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'png': 'image/png', 'webp': 'image/webp', 'gif': 'image/gif', 'mp4': 'video/mp4', 'm4v': 'video/mp4', 'webm': 'video/webm',
        'mp3': 'audio/mpeg', 'm4a': 'audio/mp4', 'ogg': 'audio/ogg', 'wav': 'audio/wav', 'txt': 'text/plain; charset=utf-8'}


def safe(n):
    """A name every disk accepts, also exFAT and NTFS drives, and never longer than Linux allows."""
    n = re.sub(r'[\x00-\x1f\x7f<>:"|?*\\/]', '-', n).strip().strip('.').strip() or 'file'; n = '_' + n if re.match(r'(con|prn|aux|nul|com\d|lpt\d)(\.|$)', n, re.I) else n; a, x = os.path.splitext(n); x = x if len(x) < 12 else ''; a = n[:len(n) - len(x)]
    while len((a + x).encode()) > 230 or (host.WIN and len(a + x) > 110): a = a[:-1]      # Windows also limits the length of the whole path
    return a.rstrip() + x


class Downloads:
    def __init__(self, core, default, places):
        self.c = core; self.s = core.s; self.default = default; self.places = places; self.go = asyncio.Event(); self.cur = None; self.stop = set(); self.rung = 0
        self.s.db.execute("""CREATE TABLE IF NOT EXISTS dl(id INTEGER PRIMARY KEY AUTOINCREMENT, file INT, name TEXT, rel TEXT, path TEXT DEFAULT '', size INT DEFAULT 0, st TEXT DEFAULT 'wait', er TEXT DEFAULT '', at INT DEFAULT 0)""")
        for c in ('base', 'mnt', 'wrote'):                      # since 2.1: where each file was saved, so it is found also after the place was changed
            if c not in {r['name'] for r in self.s.db.execute('PRAGMA table_info(dl)')}: self.s.db.execute(f"ALTER TABLE dl ADD COLUMN {c} TEXT DEFAULT ''")
        for c in ('ofl', 'ent', 'ver'):                         # since 2.8: offline copies
            if c not in {r['name'] for r in self.s.db.execute('PRAGMA table_info(dl)')}: self.s.db.execute(f'ALTER TABLE dl ADD COLUMN {c} INT DEFAULT 0')
        self.s.db.execute('CREATE INDEX IF NOT EXISTS dl_ent ON dl(ent)'); self.ofl = None; self.newname()
        self.s.db.execute("UPDATE dl SET base=?, mnt=? WHERE st='ok' AND base=''", (self.base(), self.s.kv('dlmount') or self.mount(self.base())))
        self.s.db.execute("UPDATE dl SET st='wait' WHERE st='run'"); self.mark()

    def newname(self):
        """Since 2.8 the folder for downloads is called TeleSort. The one of earlier versions gets that name once, if this app made it and nothing is in the way."""
        r = self.root(); a, b = os.path.join(r, 'Telegram Drive'), os.path.join(r, NAME)
        if os.path.basename(r).lower() in NAMES or not os.path.isdir(a) or not (os.path.isdir(os.path.join(a, '.unfinished')) or self.s.one("SELECT 1 FROM dl WHERE st='ok' AND (base=? OR base='')", a)) or os.path.lexists(b): return
        try: os.rename(a, b)
        except OSError as e: return log.info('the old downloads folder keeps its name: %r', e)
        self.s.db.execute('UPDATE dl SET base=? WHERE base=?', (b, a))

    @property
    def allowed(self):
        """The folders he can choose from. In Windows also a drive that was connected later."""
        return list(dict.fromkeys(os.path.realpath(p) for p in (host.places() if host.WIN and self.places is None else self.places) if p and os.path.isdir(p)))

    # the place --------------------------------------------------------------
    def root(self): return self.s.kv('dlroot') or self.default
    def base(self): r = self.root(); return r if os.path.basename(r).lower() in NAMES else os.path.join(r, NAME)
    def mount(self, p):
        while not os.path.ismount(p) and os.path.dirname(p) != p: p = os.path.dirname(p)
        return p
    def inside(self, p): n = os.path.normcase; return any(n(p) == n(a) or n(p).startswith(n(a).rstrip(os.sep) + os.sep) for a in self.allowed)

    def mark(self):
        """The helper on the desktop reads this file, so it opens things only from these folders: the present one first, then earlier ones."""
        L = [self.base(), *(r['base'] for r in self.s.all("SELECT base FROM dl WHERE st='ok' AND base<>'' GROUP BY base ORDER BY max(at) DESC LIMIT 20"))]
        with open(os.path.join(self.s.folder, 'download-folder.txt'), 'w') as f: f.write('\n'.join(dict.fromkeys(L)))

    def browse(self, p):
        if not p: return {'path': '', 'up': None, 'dirs': [{'n': a, 'p': a} for a in self.allowed], 'ok': False}
        q = os.path.realpath(p)
        if not self.inside(q) or not os.path.isdir(q): raise No('This folder cannot be used.')
        try: D = sorted((e.name for e in os.scandir(q) if e.is_dir(follow_symlinks=False) and not e.name.startswith(('.', '$', 'lost+found')) and not host.hidden(e)), key=str.lower)[:2000]
        except PermissionError: raise No('This folder cannot be opened.')
        return {'path': q, 'up': '' if q in self.allowed else os.path.dirname(q), 'dirs': [{'n': n, 'p': os.path.join(q, n)} for n in D], 'ok': host.writable(q) and q not in ('/mnt', '/media'), 'free': shutil.disk_usage(q).free}

    def choose(self, p):
        b = self.browse(p)
        if not b['ok']: raise No('Files cannot be saved in this folder. Choose another one.')
        self.s.setkv('dlroot', b['path']); self.s.setkv('dlmount', self.mount(b['path'])); self.mark(); self.go.set(); self.c.ring()

    def ready(self):
        r = self.root(); m = self.s.kv('dlmount')
        if (m and self.mount(r) != m) or not os.path.isdir(r): raise No('The drive for downloads is not connected. Downloads continue when it is back.')
        if not host.writable(r): raise No('Files cannot be saved in the downloads folder.')

    # what to fetch ------------------------------------------------------------
    def source(self, fid):
        """The message that holds the file: your own copy first, then the original."""
        f = self.c.file(fid); f = self.c.file(f['orig']) if f['orig'] else f; L = [*self.s.all("SELECT * FROM file WHERE orig=? AND del=0 AND bad='' ORDER BY id", f['id']), f, *(t for t in self.c.twins(f) if not t['bad'])]; why = ''
        for r in L:
            c = self.s.get('chat', r['chat'])
            if r['bad']: why = why or 'This file is missing in Telegram'
            elif r['nf'] or (c and c['nf']): why = 'This chat does not allow saving'
            else: return f, r
        raise No(why + '.')
    async def flow(self, src, offset=0):
        """The bytes of a file from any position. A very large file lies in several messages; here they come as one."""
        for m, z in (json.loads(src['pt']) if src['pt'] else [[src['m'], 0]]):
            if z and offset >= z: offset -= z; continue
            it = self.c.tg.stream(src['chat'], m, offset); offset = 0
            try:
                async for b in it: yield b
            finally: await it.aclose()
    async def typed(self, f, src):
        """A file without an ending and without a type from Telegram: its first bytes tell what it is."""
        if ext(f) != 'file' or not src['size']: return f
        it = self.c.tg.stream(src['chat'], src['m'])
        try: b = await it.__anext__()
        except (StopAsyncIteration, Refused, Wait, OSError): return f
        finally: await it.aclose()
        if x := sniff(bytes(b[:8192])): self.c.ending(f['id'], x); return self.s.get('file', f['id'])
        return f

    def name(self, f, n=''): n = n or self.c.called(f); x = ext(f); return safe(n if x == 'file' or n.lower().endswith('.' + x) else n + '.' + x)

    def top(self, d, name='', par=''):
        """The folder name inside TeleSort. Two different Drive folders with one name are kept apart."""
        T = self.s.kv('dltops', {}); last = safe(name or d.split('/')[-1]); par = par or (d.split('/')[-2] if '/' in d else d.split('/')[0]); n = last; i = 2
        if T.get(n.lower(), d) != d: n = safe(f'{last} ({par})')
        while T.get(n.lower(), d) != d: n = f'{last} ({i})'; i += 1
        T[n.lower()] = d; self.s.setkv('dltops', T); return n

    def chosen(self, q):
        """[(file, folder inside TeleSort, name)] for a folder or for ticked files."""
        if q.get('folder'):
            d = clean(q['folder'])
            if not self.c.folder(d): raise No('That folder is no longer here.')
            return d, [(self.s.get('file', e['file']), e['p'][len(d):].strip('/'), e['n']) for e in self.c.inside(d)]
        if q.get('entries'):                          # one file: directly in TeleSort. Several: each in a folder with the name of its folder
            E = [self.c.entry(i) for i in dict.fromkeys(ids(q['entries']))]; T = {p: self.top(p) for p in {e['p'] for e in E}} if len(E) > 1 else {}
            return '', [(self.c.file(e['file']), T.get(e['p'], ''), e['n']) for e in E]
        F = {f['id']: f for f in (self.c.file(f['orig']) if f['orig'] else f for f in (self.c.file(i) for i in ids(q['ids'])))}; T = {c: self.top(f'chat:{c}', self.c.nick(c), 'Library') for c in {f['chat'] for f in F.values()}} if len(F) > 1 else {}
        return '', [(f, T.get(f['chat'], ''), '') for f in F.values()]

    def add(self, q):
        d, L = self.chosen(q)
        if not L: raise No('There are no files in this folder.')
        self.ready(); top = self.top(d) if d else ''; n = 0; now = int(time.time())
        with self.s:
            for f, sub, name in L:
                rel = '/'.join([x for x in (top, *(safe(y) for y in sub.split('/') if y)) if x]); nm = self.name(f, name)
                if self.s.one("SELECT 1 FROM dl WHERE file=? AND rel=? AND name=? AND ofl=0 AND st IN ('wait','run')", f['id'], rel, nm): continue
                self.s.db.execute("DELETE FROM dl WHERE file=? AND rel=? AND name=? AND ofl=0", (f['id'], rel, nm)); self.s.db.execute('INSERT INTO dl(file,name,rel,size,at) VALUES(?,?,?,?,?)', (f['id'], nm, rel, f['size'], now)); n += 1
        self.go.set(); self.c.ring(); return {'n': n}

    def have(self, q):
        """Is this file already on the disk? Then it opens without asking."""
        _, L = self.chosen(q); f = L[0][0]
        for r in self.s.all("SELECT * FROM dl WHERE file=? AND st='ok' ORDER BY ofl, id DESC", f['id']):
            p = os.path.join(r['base'] or self.base(), r['path'])
            if r['path'] and os.path.isfile(p) and (os.path.getsize(p) == f['size'] or f['nn']): return {'have': p}
        return {'have': ''}

    def open_here(self, q):
        """Windows: opens a downloaded file, or its folder. Only inside the TeleSort folders this app saved files in."""
        p = str(q.get('path', '')); base = self.base(); full = os.path.realpath(p if os.path.isabs(p) else os.path.join(base, p)); n = os.path.normcase
        roots = [os.path.realpath(r) for r in (base, *(r['base'] for r in self.s.all("SELECT DISTINCT base FROM dl WHERE st='ok' AND base<>''"))) if os.path.isdir(r)]
        root = next((r for r in roots if n(full) == n(r) or n(full).startswith(n(r) + os.sep)), None)
        if not root:
            if not p: return host.explore(self.root())      # nothing downloaded yet: the place itself
            raise No('This file is not in the TeleSort folder.')
        host.open_file(full, q.get('what') != 'open', root)

    def act(self, q):
        op = q.get('do'); db = self.s.db
        if op == 'retry': db.execute("UPDATE dl SET st='wait', er='' WHERE st='err' AND ofl=0")
        elif op == 'again':                           # it was moved or deleted on the disk: fetch it once more
            for i in ids([q.get('id')]): db.execute("UPDATE dl SET st='wait', er='', path='' WHERE id=? AND ofl=0 AND st IN ('ok','err')", (i,))
        elif op == 'delete': return self.delete(ids([q.get('id')])[0], bool(q.get('sure')))
        elif op == 'cancel': self.stop.add(self.cur['id']) if self.cur and not self.cur['ofl'] else None; db.execute("DELETE FROM dl WHERE ofl=0 AND st IN ('wait','run')")
        elif op == 'clear': db.execute("DELETE FROM dl WHERE ofl=0 AND st IN ('ok','err')")      # only this list; the files stay on the disk
        else: raise No('That request was not understood.')
        self.go.set(); self.c.ring(); return {}

    def delete(self, i, sure):
        """Deletes one downloaded file from this computer. Only a file this app saved, only inside a TeleSort folder. Telegram and Drive are not touched."""
        r = self.s.one("SELECT * FROM dl WHERE id=? AND ofl=0 AND st='ok'", i)
        if not r or not r['path']: raise No('This file is not in the list any more.')
        base = os.path.realpath(r['base'] or self.base()); p = os.path.join(base, r['path']); x = self.there(base, r['mnt'], r['path'])
        if x == 'away': raise No('The drive with this file is not connected.')
        if x == 'gone': self.c.ring(); return {'gone': 1}
        if os.path.basename(base).lower() not in NAMES or os.path.islink(p) or not os.path.realpath(p).startswith(base + os.sep): raise No('This file cannot be deleted from here.')
        t = os.stat(p); f = self.s.get('file', r['file'])
        if not sure:
            if (r['wrote'] != f'{t.st_size}:{int(t.st_mtime)}') if r['wrote'] else (f and not f['nn'] and f['size'] != t.st_size): return {'ask': 'You changed this file after it was downloaded. Those changes are only on this computer and will be lost.'}
            try: self.source(r['file'])
            except No: return {'ask': 'This file is no longer available in Telegram, so it cannot be downloaded again. This may be your only copy.'}
        try: os.remove(p)
        except OSError as e: log.warning('not deleted: %r', e); raise No('The file could not be deleted. It may be protected or open in another program.')
        d = os.path.dirname(p)
        while d.startswith(base + os.sep):             # folders that are now empty go too
            try: os.rmdir(d)
            except OSError: break
            d = os.path.dirname(d)
        self.s.db.execute("UPDATE dl SET er='removed' WHERE st='ok' AND path=? AND base=?", (r['path'], r['base'])); self.c.ring(); return {}

    def brief(self):
        o = self.s.one("SELECT sum(st IN ('wait','run')) w, sum(st='err') e, count(*) n FROM dl WHERE ofl=0"); c = self.cur if self.cur and not self.cur['ofl'] else None
        b = (self.s.one("SELECT sum(size) b FROM dl WHERE ofl=0 AND st='wait'")['b'] or 0) + (max(0, c['size'] - c['got']) if c else 0)
        return {'w': o['w'] or 0, 'e': o['e'] or 0, 'n': o['n'], 'cur': c and [c['name'], c['got'], c['size'], self.speed()], 'b': b, 'at': self.base(), 'fin': [[r['file'], os.path.join(r['base'] or self.base(), r['path']), r['at']] for r in self.s.all("SELECT * FROM dl WHERE ofl=0 AND st='ok' ORDER BY at DESC, id DESC LIMIT 3")]}
    def speed(self):
        """Bytes per second over the last seconds, so it follows the connection without jumping."""
        L = self.cur['seen'] if self.cur else []; now = time.monotonic()
        while len(L) > 2 and now - L[0][0] > 12: L.pop(0)
        return int((self.cur['got'] - L[0][1]) / (now - L[0][0])) if L and now - L[0][0] > 1.5 else 0

    def there(self, base, mnt, path):
        """'' = the file is where it was saved, 'gone' = moved, renamed or deleted, 'away' = its drive is not connected."""
        try:
            if path and os.path.isfile(os.path.join(base, path)): return ''
            return 'away' if mnt and self.mount(base) != mnt else 'gone'
        except OSError: return 'away'

    async def listing(self):
        L = [dict(r) for r in self.s.all("SELECT * FROM dl WHERE ofl=0 ORDER BY CASE st WHEN 'run' THEN 0 WHEN 'wait' THEN 1 WHEN 'err' THEN 2 ELSE 3 END, CASE WHEN st='ok' THEN -at ELSE id END LIMIT 300")]
        look = lambda: [self.there(r['base'] or self.base_, r['mnt'], r['path']) if r['st'] == 'ok' else '' for r in L]; self.base_ = self.base(); S = await asyncio.to_thread(look)      # a sleeping disk must not hold up the app
        return [[r['id'], r['name'], r['rel'], r['size'], r['st'], r['er'], os.path.join(r['base'] or self.base_, r['path']) if r['path'] else '', r['at'], 'removed' if x == 'gone' and r['er'] == 'removed' else x, r['path']] for r, x in zip(L, S)]

    # doing it -------------------------------------------------------------------
    async def loop(self):
        while True:
            self.go.clear(); r = self.s.one("SELECT * FROM dl WHERE ofl=0 AND st IN ('wait','run') ORDER BY id LIMIT 1") or self.offline_next(); pause = 60
            if r and self.c.tg.state == 'ready' and self.c.met:
                try: self.ready(); await self.fetch(r); self.note(''); continue
                except asyncio.CancelledError: raise
                except No as e: self.note(str(e)); pause = 20
                except SignedOut: pause = 5
                except Wait as w: self.note(f'Telegram asked for a pause of {w.seconds} seconds. Downloads go on by themselves.'); await asyncio.sleep(w.seconds); continue
                except (ConnectionError, asyncio.TimeoutError, EOFError): self.note('Downloads are waiting for the internet connection.'); pause = 15
                finally: self.cur = None; self.c.ring()
            elif r: pause = 3
            try: await asyncio.wait_for(self.go.wait(), pause)
            except asyncio.TimeoutError: pass
    def offline_next(self):
        """Offline copies come after his own downloads, and stop before the disk is full."""
        r = self.s.one("SELECT * FROM dl WHERE ofl=1 AND st IN ('wait','run') ORDER BY id LIMIT 1") if self.ofl else None
        if not self.ofl: return None
        why = ''
        if r:
            try: full = shutil.disk_usage(self.root()).free < r['size'] + SPARE
            except OSError: full = False
            if full: why = 'Waiting for space: about 5 GB of the disk always stays free.'; r = None
        if why != self.ofl.note: self.ofl.note = why; self.c.ring()
        return r
    why = ''
    def note(self, t):
        if t != self.why: self.why = t; self.c.ring()

    def done(self, r, st, er='', path=''): b = self.base(); self.s.db.execute('UPDATE dl SET st=?, er=?, path=?, at=?, base=?, mnt=?, wrote=? WHERE id=?', (st, er, path, int(time.time()), b, self.mount(b), self.seal(b, path), r['id'])); self.ofl.__dict__.update(at=self.ofl.at + 1) if r['ofl'] and self.ofl else None; self.c.ring()
    def seal(self, base, path):
        """Size and time of the saved file, to notice later whether he changed it."""
        try: t = os.stat(os.path.join(base, path)); return f'{t.st_size}:{int(t.st_mtime)}' if path else ''
        except OSError: return ''

    def free_path(self, folder, name, mine=''):
        """A path nothing else uses: name, name (2), name (3)..."""
        a, x = os.path.splitext(name); a = a[:max(12, 236 - len(folder) - len(x))] if host.WIN else a; p = os.path.join(folder, a + x); i = 2
        while os.path.lexists(p) and os.path.normpath(p) != os.path.normpath(mine or '.'): p = os.path.join(folder, f'{a} ({i}){x}'); i += 1
        return p

    async def fetch(self, r):
        try: f, src = self.source(r['file'])
        except No as e: return self.done(r, 'err', str(e).rstrip('.'))
        if (g := await self.typed(f, src)) is not f: f = g; self.s.db.execute('UPDATE dl SET name=? WHERE id=?', (self.name(f, r['name']), r['id'])); r = self.s.one('SELECT * FROM dl WHERE id=?', r['id'])      # now it has an ending
        base = self.base(); folder = os.path.join(base, r['rel']) if r['rel'] else base; hold = os.path.join(base, '.unfinished'); part = os.path.join(hold, f'{r["id"]}-{f["id"]}.part'); photo = src['nn'] and src['x'] == 'jpg'
        try:
            for d in (base, folder, hold): self.mkdir(d)
            old = os.path.normpath(os.path.join(base, r['path'])) if r['ofl'] and r['path'] and r['base'] == base and r['wrote'] and self.seal(base, r['path']) == r['wrote'] else ''      # an offline copy of the version before, not touched since: the new version takes its place
            a, x = os.path.splitext(r['name']); a = a[:max(12, 236 - len(folder) - len(x))] if host.WIN else a; final = os.path.join(folder, a + x); i = 2
            while os.path.lexists(final) and os.path.normpath(final) != old:
                if not (r['ofl'] and r['path']) and os.path.isfile(final) and os.path.getsize(final) == src['size']: return self.done(r, 'ok', 'Already there', os.path.relpath(final, base).replace(os.sep, '/'))
                final = os.path.join(folder, f'{a} ({i}){x}'); i += 1
            got = os.path.getsize(part) if os.path.exists(part) else 0
            if photo or got > src['size']: got = 0
            if shutil.disk_usage(base).free < src['size'] - got + 200 * 2 ** 20: return self.done(r, 'err', 'Not enough free space on the disk')
            self.s.db.execute("UPDATE dl SET st='run' WHERE id=?", (r['id'],)); self.cur = {'id': r['id'], 'ofl': r['ofl'], 'name': r['name'], 'got': got, 'size': src['size'], 'seen': [(time.monotonic(), got)]}; self.c.ring()
            with open(part, 'ab' if got else 'wb') as o:
                if photo or got < src['size']:
                    async for b in self.flow(src, got):
                        if r['id'] in self.stop: break
                        await asyncio.to_thread(o.write, b); self.cur['got'] += len(b)
                        if time.monotonic() - self.rung > 1.5: self.rung = time.monotonic(); self.cur['seen'].append((self.rung, self.cur['got'])); self.c.ring()
                o.flush(); os.fsync(o.fileno())
            if r['id'] in self.stop: self.stop.discard(r['id']); os.remove(part); return
            if not photo and os.path.getsize(part) != src['size']: os.remove(part); return self.done(r, 'err', 'The file came incomplete. Try again')
            self.ready()
            if os.path.lexists(final) and os.path.normpath(final) != old: raise ConnectionError      # something new appeared there meanwhile: choose the name again
            await host.rename(part, final, os.path.normpath(final) == old)
            for fn in (lambda: os.chmod(final, 0o644), lambda: os.utime(final, (time.time(), src['date']))):
                try: fn()
                except OSError: pass
            host.from_internet(final); self.done(r, 'ok', '', os.path.relpath(final, base).replace(os.sep, '/'))
        except Refused as e: self.done(r, 'err', str(e))
        except OSError as e:
            if isinstance(e, (ConnectionError, TimeoutError)) or e.errno in (None, errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ETIMEDOUT): raise ConnectionError from e
            if e.errno == errno.EIO: raise No('The drive for downloads does not answer.')
            log.warning('download not saved: %r', e); self.done(r, 'err', {errno.ENOSPC: 'The disk is full', errno.EFBIG: 'This disk does not allow such a large file', errno.EACCES: 'Not allowed to write there', errno.EROFS: 'The disk can only be read'}.get(e.errno, 'The disk gave an error'))

    def mkdir(self, d):
        if not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
            try: os.chmod(d, 0o755)
            except OSError: pass

    # a whole folder for another device, as one zip ----------------------------------
    async def zipped(self, L):
        """Yields the zip while it is being made, so nothing is stored on this computer."""
        class Pipe:
            def __init__(s): s.b = bytearray(); s.n = 0
            def write(s, d): s.b += d; s.n += len(d); return len(d)
            def flush(s): pass
            def tell(s): return s.n
            def take(s): d = bytes(s.b); s.b.clear(); return d
        p = Pipe(); used = set(); missed = []
        with zipfile.ZipFile(p, 'w', zipfile.ZIP_STORED, allowZip64=True) as z:
            for f, sub, name in L:
                n = '/'.join([*(safe(y) for y in sub.split('/') if y), self.name(f, name)]); a, x = os.path.splitext(n); i = 2
                while n.lower() in used: n = f'{a} ({i}){x}'; i += 1
                used.add(n.lower())
                try: _, src = self.source(f['id'])
                except No as e: missed.append(f'{n}: {e}'); continue
                with z.open(zipfile.ZipInfo(n, time.localtime(max(src['date'], 315532800))[:6]), 'w', force_zip64=True) as w:
                    async for b in self.flow(src): w.write(b); yield p.take()
            if missed: z.writestr('Files not included.txt', '\n'.join(missed))
        yield p.take()
