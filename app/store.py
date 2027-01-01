"""The list database. Every change gets a higher number (rev) so open pages only fetch what is new."""
import json, os, sqlite3, time

SCHEMA = '''
CREATE TABLE IF NOT EXISTS chat(id INTEGER PRIMARY KEY, t TEXT, k TEXT, own INT DEFAULT 0, nf INT DEFAULT 0, link TEXT DEFAULT '', a TEXT DEFAULT '',
  onn INT DEFAULT 0, sy INT DEFAULT 0, last INT DEFAULT 0, er TEXT DEFAULT '', del INT DEFAULT 0, rev INT);
CREATE TABLE IF NOT EXISTS file(id INTEGER PRIMARY KEY AUTOINCREMENT, chat INT, m INT, n TEXT, nn INT DEFAULT 0, x TEXT DEFAULT '', size INT DEFAULT 0, date INT, d TEXT,
  th INT DEFAULT 0, nf INT DEFAULT 0, txt TEXT DEFAULT '', orig INT DEFAULT 0, yt TEXT DEFAULT '', gd TEXT DEFAULT '', cap INT DEFAULT 0, del INT DEFAULT 0, rev INT, UNIQUE(chat, m));
CREATE TABLE IF NOT EXISTS entry(id INTEGER PRIMARY KEY AUTOINCREMENT, file INT, p TEXT, n TEXT, notes TEXT DEFAULT '', tags TEXT DEFAULT '[]', ch INT DEFAULT 0, cm INT DEFAULT 0,
  st TEXT DEFAULT '', er TEXT DEFAULT '', at INT DEFAULT 0, why TEXT DEFAULT '', del INT DEFAULT 0, rev INT);
CREATE TABLE IF NOT EXISTS folder(id TEXT PRIMARY KEY, ch INT DEFAULT 0, was INT DEFAULT 0, ord INT DEFAULT 0, del INT DEFAULT 0, rev INT);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS device(h TEXT PRIMARY KEY, at INT);
CREATE INDEX IF NOT EXISTS f_rev ON file(rev); CREATE INDEX IF NOT EXISTS f_orig ON file(orig, chat); CREATE INDEX IF NOT EXISTS e_file ON entry(file);
CREATE INDEX IF NOT EXISTS e_rev ON entry(rev); CREATE INDEX IF NOT EXISTS e_st ON entry(st); CREATE INDEX IF NOT EXISTS f_cap ON file(cap);
'''


class Store:
    def __init__(self, folder):
        self.folder = folder; self.path = os.path.join(folder, 'list.db')
        self.db = sqlite3.connect(self.path, isolation_level=None); self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA journal_mode=WAL'); self.db.execute('PRAGMA synchronous=FULL'); self.db.executescript(SCHEMA)
        for t, c in (('file', "nm TEXT DEFAULT ''"), ('file', 'mate INT DEFAULT 0'), ('chat', "au TEXT DEFAULT ''"), ('file', "bad TEXT DEFAULT ''"), ('file', "bd TEXT DEFAULT ''"), ('file', 'chk INT DEFAULT 0'), ('chat', 'star INT DEFAULT 0'), ('chat', 'pos INT DEFAULT 0'), ('chat', 'ok INT DEFAULT -1'), ('entry', "uid TEXT DEFAULT ''"),
                     ('file', 'did INT DEFAULT 0'), ('file', 'tw INT DEFAULT 0'), ('file', 'rm INT DEFAULT 0'), ('file', 'go INT DEFAULT 0'), ('chat', 'el INT DEFAULT 0'), ('chat', "ew TEXT DEFAULT ''"), ('folder', "ic TEXT DEFAULT ''"), ('folder', "co TEXT DEFAULT ''"),
                     ('file', 'up INT DEFAULT 0'), ('file', "pt TEXT DEFAULT ''"), ('file', 'ver INT DEFAULT 0'), ('file', "old TEXT DEFAULT ''"), ('file', 'su INT DEFAULT 0'), ('file', "sha TEXT DEFAULT ''"), ('folder', 'off INT DEFAULT 0')):      # columns added after 1.4, 1.7, 1.8, 2.0, 2.1, 2.3, 2.4 and 2.7. folder.off = offline copy, only on this computer
            if c.split()[0] not in {r['name'] for r in self.db.execute(f'PRAGMA table_info({t})')}: self.db.execute(f'ALTER TABLE {t} ADD COLUMN {c}')
        self.db.execute('CREATE INDEX IF NOT EXISTS f_mate ON file(mate)'); self.db.execute('CREATE INDEX IF NOT EXISTS f_did ON file(did)'); self.db.execute('CREATE INDEX IF NOT EXISTS f_tw ON file(tw)'); self.db.execute('CREATE INDEX IF NOT EXISTS f_rm ON file(rm)'); self.db.execute('CREATE INDEX IF NOT EXISTS f_go ON file(go)')
        os.chmod(self.path, 0o600)
        self.rev = int(self.kv('rev', 1)); self.log = None; self.depth = 0; self.undo = {}

    # small helpers
    def all(self, q, *a): return self.db.execute(q, a).fetchall()
    def one(self, q, *a): return self.db.execute(q, a).fetchone()
    def get(self, table, key): return self.one(f'SELECT * FROM {table} WHERE id=?', key)
    def kv(self, k, default=None):
        r = self.one('SELECT v FROM kv WHERE k=?', k); return json.loads(r['v']) if r else default
    def setkv(self, k, v): self.db.execute('INSERT INTO kv VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v', (k, json.dumps(v)))

    # one group of changes: all of it is saved, or none of it
    def __enter__(self):
        if self.depth == 0: self.db.execute('BEGIN IMMEDIATE'); self.rev += 1
        self.depth += 1; return self

    def __exit__(self, kind, *_):
        self.depth -= 1
        if self.depth == 0:
            if kind is None: self.setkv('rev', self.rev); self.db.execute('COMMIT')
            else: self.db.execute('ROLLBACK')

    def put(self, table, key, **cols):
        """Change a row (or make it, for folders). Remembers the old values while an action is being recorded."""
        r = self.get(table, key)
        if r is None:
            names = ['id', *cols, 'rev']; self.db.execute(f'INSERT INTO {table}({",".join(names)}) VALUES({",".join("?" * len(names))})', (key, *cols.values(), self.rev)); before = {'del': 1}
        else:
            before = {c: r[c] for c, v in cols.items() if r[c] != v}
            if not before: return False
            self.db.execute(f'UPDATE {table} SET {",".join(c + "=?" for c in before)}, rev=? WHERE id=?', (*[cols[c] for c in before], self.rev, key))
        if self.log is not None: self.log.append((table, key, before, {c: cols[c] for c in before if c in cols} if r is not None else {'del': 0}))
        return True

    def add(self, table, **cols):
        cur = self.db.execute(f'INSERT INTO {table}({",".join(cols)}, rev) VALUES({",".join("?" * len(cols))}, ?)', (*cols.values(), self.rev))
        if self.log is not None: self.log.append((table, cur.lastrowid, {'del': 1}, {'del': 0}))
        return cur.lastrowid

    # undo and redo: each device has its own list of changes
    def acts(self, who):
        """[changes to undo, changes to do again] of one device."""
        A = self.undo.pop(who, None) or [[], []]; self.undo[who] = A
        while len(self.undo) > 60: self.undo.pop(next(iter(self.undo)))
        return A

    def swap(self, a, b):
        """Takes one action back. What another device changed later in the same place stays as it is."""
        if not a: return None
        name, log = a.pop(); back = []; renamed = []; moved = []; kept = 0
        with self:
            for table, key, vals, now in reversed(log):
                r = self.get(table, key); kept += any(r[c] != now[c] for c in vals if c not in ('st', 'er', 'ch', 'cm', 'rm', 'go')); vals = {c: v for c, v in vals.items() if r[c] == now[c]}
                if not vals: continue
                back.append((table, key, {c: r[c] for c in vals}, vals))
                self.db.execute(f'UPDATE {table} SET {",".join(c + "=?" for c in vals)}, rev=? WHERE id=?', (*vals.values(), self.rev, key))
                if table == 'entry' and 'n' in vals: renamed.append(r['file'])
                if table == 'entry' and 'p' in vals: moved.append(key)
        if back: b.append((name, back))
        own = [x for x in log if x[0] != 'folder']; return name, renamed, moved, kept, sum(1 for x in back if x[0] != 'folder' and set(x[2]) - {'st', 'er', 'at', 'rm', 'go'}) if own else len(back)

    def backup(self, keep=7):
        """A copy of the list on this computer, once a day."""
        folder = os.path.join(self.folder, 'list-copies'); os.makedirs(folder, mode=0o700, exist_ok=True)
        name = os.path.join(folder, time.strftime('list-%Y-%m-%d.db'))
        if os.path.exists(name): return
        tmp = name + '.part'
        if os.path.exists(tmp): os.remove(tmp)
        out = sqlite3.connect(tmp)
        with out: self.db.backup(out)
        out.execute('DELETE FROM device'); out.commit(); out.close(); os.chmod(tmp, 0o600); os.replace(tmp, name)
        for old in sorted(f for f in os.listdir(folder) if f.startswith('list-') and f.endswith('.db'))[:-keep]: os.remove(os.path.join(folder, old))
