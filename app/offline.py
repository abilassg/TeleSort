"""Offline copies: the files of chosen Drive folders are also kept on this computer, in the same folders, in case the Telegram account is ever lost.
Only for this computer. Uses the same queue as the downloads (rows with ofl=1). Nothing is ever deleted here: a file that leaves Drive keeps its copy."""
import asyncio, hashlib, json, logging, os, time
import host
from core import No, clean, under
from downloads import SPARE, safe
from lists import XLSX, clock, excel

log = logging.getLogger('drive'); PLACE = 'Offline copy'


class Offline:
    def __init__(self, core, dl):
        self.c = core; self.s = core.s; self.dl = dl; dl.ofl = self; self.at = 0; self.seen = None; self.sum = None; self.note = ''; self.looked = 0; self.ask = asyncio.Event()

    def tops(self):
        """The chosen folders, without those that lie inside another chosen one."""
        L = [r['id'] for r in self.s.all("SELECT id FROM folder WHERE del=0 AND off=1 ORDER BY id")]; return [p for p in L if not any(p != q and under(p, q) for q in L)]
    def root(self): return os.path.join(self.dl.base(), PLACE)
    def where(self, p): return '/'.join([PLACE, *(safe(x) for x in p.split('/'))])

    def size_of(self, p):
        r = self.s.one("SELECT count(*) n, sum(f.size) b FROM entry e JOIN file f ON f.id=e.file WHERE e.del=0 AND (e.p=? OR substr(e.p,1,?)=?)", p, len(p) + 1, p + '/'); return r['n'], r['b'] or 0

    def measure(self, p):
        """What it would need, shown before he says yes."""
        p = clean(p)
        if not self.c.folder(p) or under(p, 'Trash'): raise No('That folder is no longer here.')
        n, b = self.size_of(p); have = self.s.one("SELECT sum(d.size) b FROM dl d JOIN entry e ON e.id=d.ent WHERE d.ofl=1 AND d.st='ok' AND e.del=0 AND (e.p=? OR substr(e.p,1,?)=?)", p, len(p) + 1, p + '/')['b'] or 0
        try: self.dl.ready(); free = host.free(self.dl.root())
        except (No, OSError) as e: raise No(str(e) if isinstance(e, No) else 'The place for downloads cannot be read.')
        return {'n': n, 'size': b, 'need': max(0, b - have), 'free': free, 'spare': SPARE, 'at': self.root()}

    def set(self, p, on):
        p = clean(p)
        if not self.c.folder(p) or under(p, 'Trash'): raise No('That folder is no longer here.')
        if on and self.s.one('SELECT 1 FROM bk WHERE once=1'): raise No('First let the offline copies go back into Drive. Settings, Backup shows how far they are.')
        with self.s: self.s.put('folder', p, off=int(bool(on)))
        if not on: self.plan(True)
        self.ask.set(); self.c.ring(); return {}

    def plan(self, now=False):
        """Brings the queue in line with Drive. New files wait to be fetched, renamed and moved ones follow on the disk, a new version is fetched again."""
        S = self.s; key = S.rev
        if key == self.seen and not now: return
        self.seen = key; self.sum = None; T = self.tops(); want = {}
        for p in T:
            for e in S.all("SELECT e.id, e.p, e.n, f.id fid, f.n fn, f.nn, f.x, f.nm, f.size, f.ver, f.del FROM entry e JOIN file f ON f.id=e.file WHERE e.del=0 AND (e.p=? OR substr(e.p,1,?)=?)", p, len(p) + 1, p + '/'): want[e['id']] = e
        have = {r['ent']: r for r in S.all('SELECT * FROM dl WHERE ofl=1')}
        new = []; now_ = int(time.time()); newer = {}
        for i, r in list(have.items()):
            if i not in want and (f := S.one('SELECT su FROM file WHERE id=? AND su>0', r['file'])):
                n = 0
                while (g := S.one('SELECT id, su FROM file WHERE id=?', f['su'])) and g['su'] and n < 9999: f = g; n += 1
                if g: newer[g['id']] = r; have.pop(i)
        S.db.execute('BEGIN')
        try:
            for i, e in want.items():
                rel = self.where(e['p']); name = self.dl.name({'x': e['x'], 'n': e['fn'], 'nm': e['nm'], 'id': e['fid']}, e['n']); r = have.get(i)
                if not r and (r := newer.pop(e['fid'], None)): S.db.execute('UPDATE dl SET ent=? WHERE id=?', (i, r['id']))      # a new version has a new line in Drive
                if not r: S.db.execute("INSERT INTO dl(file,name,rel,size,at,ofl,ent,ver) VALUES(?,?,?,?,?,1,?,?)", (e['fid'], name, rel, e['size'], now_, i, e['ver'])); continue
                if r['file'] != e['fid'] or (r['ver'] or 0) != e['ver']: S.db.execute("UPDATE dl SET file=?, size=?, ver=?, st='wait', er='' WHERE id=?", (e['fid'], e['size'], e['ver'], r['id'])); r = dict(r, st='wait')
                if r['st'] == 'off': S.db.execute("UPDATE dl SET st=? WHERE id=?", ('ok' if r['path'] else 'wait', r['id'])); r = dict(r, st='ok' if r['path'] else 'wait')
                if (r['rel'], r['name']) != (rel, name):
                    if r['path']: new.append((r['id'], rel, name))
                    else: S.db.execute('UPDATE dl SET rel=?, name=? WHERE id=?', (rel, name, r['id']))
            for i, r in [*have.items(), *((r['ent'], r) for r in newer.values())]:                 # switched off, moved to another folder, or in Trash: what is on the disk stays there
                if i not in want and r['st'] in ('wait', 'run', 'err'): S.db.execute("DELETE FROM dl WHERE id=? AND path=''", (r['id'],)); S.db.execute("UPDATE dl SET st='off', er='' WHERE id=?", (r['id'],))
            S.db.execute('COMMIT')
        except BaseException: S.db.execute('ROLLBACK'); raise
        for x in new: self.follow(*x)
        self.dl.go.set()

    def follow(self, i, rel, name):
        """The same file under its new name or in its new folder. One he changed himself, or that is not there, is left alone."""
        r = self.s.one('SELECT * FROM dl WHERE id=?', i); base = r['base'] or self.dl.base(); a = os.path.normpath(os.path.join(base, r['path'])); up = lambda p: self.s.db.execute('UPDATE dl SET rel=?, name=?, path=? WHERE id=?', (rel, name, p, i))
        try:
            if not os.path.isfile(a): return up(r['path'])
            d = os.path.join(base, *rel.split('/')); self.dl.mkdir(d); b = self.dl.free_path(d, name, a)
            if os.path.normpath(b) != a: os.rename(a, b)
            up(os.path.relpath(b, base).replace(os.sep, '/')); d = os.path.dirname(a)
            while d.startswith(os.path.normpath(os.path.join(base, PLACE)) + os.sep):      # folders that are now empty
                try: os.rmdir(d)
                except OSError: break
                d = os.path.dirname(d)
        except OSError as e: log.info('offline copy not renamed: %r', e); up(r['path'])

    async def look(self):
        """Once in six hours: is every copy still on the disk? One that is missing is fetched again. If the drive is away, nothing changes."""
        if time.time() - self.looked < 21600 or not self.tops(): return
        self.looked = time.time(); L = [dict(r) for r in self.s.all("SELECT * FROM dl WHERE ofl=1 AND st='ok'")]
        gone = await asyncio.to_thread(lambda: [r['id'] for r in L if self.dl.there(r['base'] or self.dl.base(), r['mnt'], r['path']) == 'gone'])
        for i in gone: self.s.db.execute("UPDATE dl SET st='wait', er='', path='' WHERE id=? AND st='ok'", (i,))
        self.s.db.execute("UPDATE dl SET st='wait', er='' WHERE ofl=1 AND st='err' AND at<?", (int(time.time()) - 80000,))      # once a day what did not go is tried again
        if gone: self.sum = None; self.dl.go.set(); self.c.ring()

    # after a lost account: the copies go back into a new, empty Drive ------------------
    def found(self):
        """Main folders of offline copies this list does not know, from an earlier installation or another account."""
        if self.s.one('SELECT 1 FROM dl WHERE ofl=1') or self.s.one('SELECT 1 FROM bk WHERE once=1') or self.s.kv('ofdone') or self.tops(): return []
        try: return sorted(e.name for e in os.scandir(self.root()) if e.is_dir(follow_symlinks=False) and not e.name.startswith('.'))
        except OSError: return []

    def again(self):
        if time.time() - getattr(self, 'foundat', 0) > 60 or self.c.met != getattr(self, 'foundm', None): self.foundat = time.time(); self.foundm = self.c.met; self.foundl = self.found()
        return self.foundl

    async def back(self, up, L=None):
        """Puts them back: a main folder that is missing gets a new private channel, then its files are sent one time."""
        F = self.found()
        if not F: raise No('No offline copies were found in the downloads folder.')
        for n in F:
            p = clean(n); f = self.c.folder(p)
            if not f or not f['ch']: await self.c.do('channel' if f else 'mkdir', {'p': p, 'ch': '+', 'title': p}, True)
            self.c.target(p); src = os.path.join(self.root(), n)
            if not self.s.one('SELECT 1 FROM bk WHERE src=?', src):
                i = self.s.db.execute('INSERT INTO bk(src,dst,mnt,born,keep,once) VALUES(?,?,?,?,1,1)', (src, p, self.dl.mount(src), int(time.time()))).lastrowid; up.force.add(i)
        self.s.setkv('ofdone', 1); self.foundat = 0; up.go.set(); self.c.ring(); return {'n': len(F)}

    def brief(self):
        """[folder, files, bytes, kept, waiting, failed]"""
        if self.sum is None or self.sum[0] != (self.s.rev, self.at):
            L = []
            for p in self.tops():
                n, b = self.size_of(p); r = self.s.one("SELECT sum(d.st='ok') ok, sum(d.st IN ('wait','run')) w, sum(d.st='err') e FROM dl d JOIN entry e ON e.id=d.ent WHERE d.ofl=1 AND e.del=0 AND (e.p=? OR substr(e.p,1,?)=?)", p, len(p) + 1, p + '/'); L.append([p, n, b, r['ok'] or 0, r['w'] or 0, r['e'] or 0])
            self.sum = ((self.s.rev, self.at), L)
        return {'L': self.sum[1], 'at': self.root(), 'note': self.note, 'back': self.again(), 'xl': self.s.kv('sheetpcat', 0), 'cur': self.dl.cur['name'] if self.dl.cur and self.dl.cur.get('ofl') else ''}

    def failed(self):
        return [[r['name'], r['rel'], r['er']] for r in self.s.all("SELECT * FROM dl WHERE ofl=1 AND st='err' ORDER BY id LIMIT 300")]
    def retry(self): self.s.db.execute("UPDATE dl SET st='wait', er='' WHERE ofl=1 AND st='err'"); self.looked = 0; self.at += 1; self.dl.go.set(); self.ask.set(); self.c.ring(); return {}

    async def sheet(self):
        """The Excel list, once a day, next to the downloads. If he changed or opened that file, the new one gets another name or waits."""
        S = self.s
        if not S.kv('sheetpc', 1) or time.time() - S.kv('sheetpcat', 0) < 86400 or self.c.empty(): return
        rows = self.c.list_rows(); sig = hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()[:12]; k = S.kv('sheetfile', {}); base = self.dl.base()
        if not rows: return
        if k.get('sig') == sig and k.get('base') == base and os.path.isfile(k.get('path', '')): return S.setkv('sheetpcat', int(time.time()))
        self.dl.ready(); self.dl.mkdir(base); data = await asyncio.to_thread(excel, rows, clock(), S.kv('owner', {}).get('name', ''))
        p = k.get('path', '') if k.get('base') == base and self.dl.seal(base, os.path.relpath(k['path'], base)) == k.get('seal') else ''
        p = p or self.dl.free_path(base, XLSX); t = p + '.part'
        with open(t, 'wb') as f: f.write(data)
        os.chmod(t, 0o644); os.replace(t, p); S.setkv('sheetfile', {'path': p, 'base': base, 'sig': sig, 'seal': self.dl.seal(base, os.path.relpath(p, base))}); S.setkv('sheetpcat', int(time.time())); self.c.ring()

    async def loop(self):
        hush = 0
        while True:
            self.ask.clear()
            if self.c.met:
                try: self.plan(); await self.look()
                except asyncio.CancelledError: raise
                except Exception as e: log.warning('offline copies: %r', e)
                if time.time() > hush:
                    try: await self.sheet()
                    except asyncio.CancelledError: raise
                    except Exception as e: log.info('Excel list not saved on this computer, tried again later: %r', e); hush = time.time() + 900      # for example while it is open in Excel, or the drive is away
            try: await asyncio.wait_for(self.ask.wait(), 20 if self.c.met else 3)
            except asyncio.TimeoutError: pass
