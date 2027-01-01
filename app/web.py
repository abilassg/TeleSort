"""Two web addresses from one program.
   8096: the app, only for the Ubuntu computer (every feature).
   8095: the web page for your own devices, with fewer features, behind a password."""
import asyncio, hashlib, hmac, io, json, logging, os, re, secrets, time
from urllib.parse import quote, urlsplit
import segno
from aiohttp import web
import host
from core import No, ids
from downloads import VIEW
from lists import PAGE, XLSX
from tg import Refused, Wait

log = logging.getLogger('drive'); HERE = os.path.dirname(os.path.abspath(__file__)); YEAR = 365 * 86400
STATIC = {'app.js': 'text/javascript', 'app.css': 'text/css', 'font.woff2': 'font/woff2', 'icon.svg': 'image/svg+xml', 'icon.png': 'image/png', 'manifest.json': 'application/manifest+json'}
SAFE = {'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; media-src 'self'; frame-src 'self'; manifest-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
        'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer', 'Cross-Origin-Opener-Policy': 'same-origin', 'Cross-Origin-Resource-Policy': 'same-origin'}


def scramble(pw, salt=None):
    salt = salt or secrets.token_bytes(16); return salt.hex() + ':' + hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 15, r=8, p=1, maxmem=2 ** 27).hex()
def matches(pw, kept): return hmac.compare_digest(scramble(pw, bytes.fromhex(kept.split(':')[0])), kept)
def bad(text, status=400, **more): return web.json_response({'error': text, **more}, status=status)


class Web:
    def __init__(self, core, folder, keyfile, dl, up=None, off=None):
        self.core = core; self.dl = dl; self.up = up; self.off = off; self.zips = {}; self.lanes = asyncio.Semaphore(6); self.folder = folder; self.keyfile = keyfile; self.fails = 0; self.until = 0; self.gate = asyncio.Lock(); self.boot = secrets.token_hex(6); self.thumbs = os.path.join(folder, 'pictures'); os.makedirs(self.thumbs, mode=0o700, exist_ok=True); self.pend = {}

    def app(self, admin):
        a = web.Application(middlewares=[self.guard], client_max_size=(200 if admin else 4) * 2 ** 20); a['admin'] = admin; r = a.router
        r.add_get('/', self.page); r.add_get('/f/{name}', self.static); r.add_get('/health', self.health); r.add_get('/api/hello', self.hello)
        r.add_get('/api/changes', self.changes); r.add_post('/api/do', self.do); r.add_post('/api/sync', self.sync); r.add_post('/api/pairs', self.pairs); r.add_get('/api/lists/{kind:excel|page}', self.lists); r.add_get('/api/picture/{id:\\d+}', self.picture); r.add_get('/api/owner', self.owner); r.add_post('/api/trash', self.trash); r.add_post('/api/login', self.login); r.add_post('/api/lock', self.lock)
        r.add_get('/api/file/{id:[0-9]+}/{name}', self.file); r.add_post('/api/zip', self.zip); r.add_get('/api/zip/{t}/{name}', self.zipget)
        if admin:
            r.add_post('/api/dl', self.dladd); r.add_post('/api/dl/act', self.dlact); r.add_get('/api/dl', self.dllist); r.add_get('/api/places', self.places); r.add_post('/api/places', self.place)
            r.add_get('/api/setup', self.setup); r.add_post('/api/key', self.key); r.add_post('/api/check', self.check); r.add_post('/api/twostep', self.twostep); r.add_post('/api/sitepw', self.sitepw); r.add_post('/api/signout', self.signout)
            r.add_post('/api/up', self.upload); r.add_get('/api/up', self.uplist); r.add_post('/api/bk', self.bkact); r.add_get('/api/bk/places', self.bkplaces); r.add_get('/api/bk/size', self.bksize)
            r.add_post('/api/off', self.offact); r.add_post('/api/newlist', self.newlist)
            r.add_post('/api/open', self.openit); r.add_get('/api/starts', self.starts); r.add_post('/api/starts', self.starts)
            r.add_get('/api/list', self.list_file); r.add_post('/api/list/save', self.list_save); r.add_post('/api/list/restore', self.list_restore); r.add_post('/api/list/skip', self.list_skip); r.add_post('/api/lists/now', self.lists_now)
        return a

    # who may do what ------------------------------------------------------
    def known(self, req):
        c = req.cookies.get('td', '')
        return bool(c) and bool(self.core.s.one('SELECT 1 FROM device WHERE h=? AND at>?', hashlib.sha256(c.encode()).hexdigest(), int(time.time()) - YEAR))

    def locked(self): return bool(self.core.s.kv('applock') and self.core.s.kv('sitepw'))      # the app on this computer: only when he pressed Lock. Syncing goes on

    def device(self, req): return 'app' if req.app['admin'] else hashlib.sha256(req.cookies.get('td', '').encode()).hexdigest()[:16]

    @web.middleware
    async def guard(self, req, handler):
        admin = req.app['admin']; host = req.host.lower()
        try:
            if admin and host.rsplit(':', 1)[0] not in ('localhost', '127.0.0.1') and req.path != '/health': res = bad('This page only opens on this computer.', 403)
            elif req.method == 'POST' and ('1' not in (req.headers.get('X-TeleSort'), req.headers.get('X-Telegram-Drive')) or urlsplit(req.headers.get('Origin', '')).netloc.lower() != host): res = bad('This request did not come from the app.', 403)
            elif req.path.startswith('/api/') and req.path not in ('/api/hello', '/api/login') and (self.locked() if admin else not self.known(req)): res = bad('Type the password first.', 401)
            else: res = await handler(req)
        except web.HTTPException as e: res = bad('Not found.', e.status)
        except No as e: res = bad(str(e), 409, need=e.need)
        except (ValueError, TypeError, KeyError, AttributeError) as e: log.warning('odd request %s: %r', req.path, e); res = bad('That request was not understood.')
        except asyncio.CancelledError: raise
        except Exception as e: log.exception('error in %s', req.path); res = bad('Something went wrong in the app. Try again.', 500)
        if not res.prepared:
            for k, v in SAFE.items(): res.headers.setdefault(k, v)
            res.headers.setdefault('Cache-Control', 'no-store')
        return res

    async def page(self, req): return web.FileResponse(os.path.join(HERE, 'site', 'index.html'), headers={'Cache-Control': 'no-cache', 'Content-Type': 'text/html; charset=utf-8'})
    async def static(self, req):
        n = req.match_info['name']
        if n not in STATIC: raise web.HTTPNotFound()
        return web.FileResponse(os.path.join(HERE, 'site', n), headers={'Cache-Control': 'no-cache', 'Content-Type': STATIC[n]})
    async def health(self, req): return web.json_response({'ok': 1})

    async def hello(self, req):
        admin = req.app['admin']; s = self.core.s; ready = bool(s.kv('sitepw') or host.WIN) and bool(s.kv('ownerid'))
        return web.json_response({'role': 'app' if admin else 'web', 'ready': ready, 'inn': not self.locked() if admin else self.known(req), 'boot': self.boot, 'win': int(host.WIN)})

    # the list ---------------------------------------------------------------
    async def changes(self, req):
        since = int(req.query.get('since', 0)); tick = int(req.query.get('tick', 0)); same = req.query.get('boot') == self.boot; end = time.monotonic() + 25
        if not same: since = 0
        while same and not (req.app['admin'] and self.locked()) and since == self.core.s.rev and tick == self.core.tick and (left := end - time.monotonic()) > 0:
            try: await asyncio.wait_for(self.core.bell.wait(), left)
            except asyncio.TimeoutError: pass
        if req.app['admin'] and self.locked(): return bad('Type the password first.', 401)      # locked while this page was waiting
        out = self.core.changes(since, req.app['admin'], self.device(req)); out['boot'] = self.boot
        if req.app['admin']: out['M']['dl'] = self.dl.brief(); out['M']['dlwhy'] = self.dl.why; out['M']['up'] = self.up.brief() if self.up else None; out['M']['off'] = self.off.brief() if self.off else None; out['M']['pw'] = int(bool(self.core.s.kv('sitepw')))
        res = web.Response(text=json.dumps(out, ensure_ascii=False, separators=(',', ':')), content_type='application/json')
        if len(out['L']) + len(out['V']) > 50: res.enable_compression()
        return res

    async def do(self, req):
        q = await req.json(); return web.json_response(await self.core.do(q.get('op'), q, req.app['admin'], self.device(req)))
    async def sync(self, req):
        if self.core.tg.state != 'ready': raise No('Telegram is not connected right now.')
        self.core.go.set()
        if self.up: self.up.all()
        if self.off: self.off.looked = 0; self.off.ask.set()
        return web.json_response({})

    async def check(self, req):
        if self.core.tg.state != 'ready': raise No('Telegram is not connected right now.')
        self.core.now.set(); return web.json_response({})

    async def trash(self, req): await self.core.look_trash(); return web.json_response({})

    async def pairs(self, req):
        q = await req.json(); o, L = self.core.pairs(ids(q.get('ids')), q.get('order', ''), min(604800, max(60, int(q.get('gap', 1800)))))
        return web.json_response({'order': o, 'pairs': [[p['id'], k['id']] for p, k in L]})

    async def lists(self, req):
        """Excel or a web page with every sorted file and its links."""
        kind = req.match_info['kind']; data = await self.core.list_file(kind); name = PAGE if kind == 'page' else XLSX
        return web.Response(body=data, content_type='application/octet-stream', headers={'Content-Disposition': f'attachment; filename="{name}"'})

    async def lists_now(self, req):
        if self.core.tg.state != 'ready': raise No('Telegram is not connected right now.')
        if self.core.offer: raise No('A saved list was found. First choose Bring it back or Start fresh.')
        try: await self.core.exchange(); done = await self.core.save_lists()
        except Wait as w: raise No(f'Telegram asks to wait {w.seconds} seconds.')
        except Refused as e: raise No(f'Not updated. {e}.')
        return web.json_response({'sent': int(done)})

    async def owner(self, req):
        p = os.path.join(self.folder, 'owner.jpg')
        if not os.path.exists(p): raise web.HTTPNotFound()
        return web.FileResponse(p, headers={'Content-Type': 'image/jpeg', 'Cache-Control': 'private, max-age=86400'})

    async def picture(self, req):
        i = int(req.match_info['id']); big = req.query.get('big') == '1'; p = os.path.join(self.thumbs, f'{i}{"b" if big else "s"}.jpg')
        if not os.path.exists(p):
            f = self.core.file(i)
            if not f['th'] or self.core.tg.state != 'ready': raise web.HTTPNotFound()
            if f['bad']: f = next(iter(self.core.living(self.core.root(f))), f)
            if p not in self.pend: self.pend[p] = asyncio.create_task(self.fetch(f, big, p)); self.pend[p].add_done_callback(lambda t: self.pend.pop(p, None))
            if not await asyncio.shield(self.pend[p]): raise web.HTTPNotFound()
        return web.FileResponse(p, headers={'Content-Type': 'image/jpeg', 'Cache-Control': 'private, max-age=2592000'})

    # opening and downloading ----------------------------------------------------
    async def file(self, req):
        """The file from Telegram, shown in the browser (only safe kinds) or saved by it. Works from any position, so videos can be moved forward."""
        if self.core.tg.state != 'ready': raise No('Telegram is not connected right now.')
        f, src = self.dl.source(int(req.match_info['id'])); f = await self.dl.typed(f, src); name = self.dl.name(f); kind = VIEW.get(name.rsplit('.', 1)[-1].lower()); save = req.query.get('dl') == '1' or not kind; size = src['size']; photo = src['nn'] and src['x'] == 'jpg' and size < 30 * 2 ** 20
        h = {'Content-Type': kind if not save else 'application/octet-stream', 'Content-Disposition': ('attachment' if save else 'inline') + "; filename*=UTF-8''" + quote(name), 'Accept-Ranges': 'bytes', 'Cache-Control': 'private, no-store',
             'Content-Security-Policy': "default-src 'self'; script-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; media-src 'self'; object-src 'self'; frame-ancestors 'self'"}
        if kind == 'application/pdf' and not save: h['Content-Security-Policy'] = "frame-ancestors 'self'"      # the PDF readers inside Firefox and Chrome need their own scripts
        a, b = 0, size - 1; status = 200
        if photo:
            data = b''.join([x async for x in self.core.tg.stream(src['chat'], src['m'])]); h.pop('Accept-Ranges'); return web.Response(body=data, headers=h)
        m = re.fullmatch(r'bytes=(\d*)-(\d*)', req.headers.get('Range', ''))
        if m and (m[1] or m[2]) and size:
            a, b = (int(m[1]), min(int(m[2]), size - 1) if m[2] else size - 1) if m[1] else (max(0, size - int(m[2])), size - 1)
            if a > b: return web.Response(status=416, headers={'Content-Range': f'bytes */{size}'})
            status = 206; h['Content-Range'] = f'bytes {a}-{b}/{size}'
        left = b - a + 1; h['Content-Length'] = str(left); res = web.StreamResponse(status=status, headers=h)
        for k, v in SAFE.items(): res.headers.setdefault(k, v)
        if req.method == 'HEAD': return res
        async with self.lanes:
            it = self.dl.flow(src, a)
            try:
                first = True
                async for x in it:
                    if first: await res.prepare(req); first = False
                    await res.write(x[:left]); left -= len(x)
                    if left <= 0: break
                if first: raise No('The file could not be read from Telegram.')
                await res.write_eof()
            except (ConnectionError, asyncio.CancelledError): pass          # the person closed the page or moved forward in the video
            except (Refused, Wait) as e:
                if not res.prepared: raise No(f'Telegram asks to wait {e.seconds} seconds.' if isinstance(e, Wait) else f'{e}.')
                if req.transport: req.transport.abort()
            finally: await it.aclose()
        return res

    async def zip(self, req):
        d, L = self.dl.chosen(await req.json()); total = sum(x[0]['size'] for x in L)
        if not L: raise No('There are no files in this folder.')
        if total > 20 * 2 ** 30 or len(L) > 5000: raise No('This is too large for one zip. Choose fewer files, or download it on the Ubuntu computer.')
        t = secrets.token_urlsafe(16); now = time.monotonic(); self.zips = {k: v for k, v in self.zips.items() if now - v[0] < 120}; self.zips[t] = (now, L); return web.json_response({'url': f'/api/zip/{t}/' + quote((d.split('/')[-1] if d else next(iter({x[1] for x in L})) if len({x[1] for x in L}) == 1 and L[0][1] else 'TeleSort files') + '.zip', safe='')})
    async def zipget(self, req):
        z = self.zips.pop(req.match_info['t'], None)
        if not z: raise No('This download has expired. Press Download again.')
        res = web.StreamResponse(headers={'Content-Type': 'application/zip', 'Content-Disposition': "attachment; filename*=UTF-8''" + quote(req.match_info['name'], safe=''), 'Cache-Control': 'no-store', **SAFE})
        async with self.lanes:
            await res.prepare(req); it = self.dl.zipped(z[1])
            try:
                async for x in it: await res.write(x) if x else None
                await res.write_eof()
            except (ConnectionError, asyncio.CancelledError): pass
            except Exception as e: log.warning('zip stopped: %r', e); req.transport.abort() if req.transport else None      # a broken zip must look broken
            finally: await it.aclose()
        return res

    async def dladd(self, req): q = await req.json(); return web.json_response(self.dl.have(q) if q.get('have') else self.dl.add(q))
    async def dlact(self, req): return web.json_response(self.dl.act(await req.json()))
    # uploading and backup, only in the app on this computer ----
    async def upload(self, req): return web.json_response(await self.up.take(dict(req.query), req.content))
    async def uplist(self, req): return web.json_response(self.up.listing())
    async def bkact(self, req): return web.json_response(self.up.act(await req.json()))
    async def bkplaces(self, req): return web.json_response(self.up.browse(req.query.get('path', '')))
    async def bksize(self, req): return web.json_response(await self.up.measure(req.query.get('path', '')))
    async def offact(self, req):
        q = await req.json(); op = q.get('do')
        if op == 'size': return web.json_response(self.off.measure(str(q.get('p', ''))))
        if op == 'set': return web.json_response(self.off.set(str(q.get('p', '')), q.get('on')))
        if op == 'failed': return web.json_response({'L': self.off.failed()})
        if op == 'retry': return web.json_response(self.off.retry())
        if op == 'back':
            if self.core.tg.state != 'ready': raise No('Telegram is not connected right now.')
            return web.json_response(await self.off.back(self.up))
        raise No('That request was not understood.')
    async def newlist(self, req):
        """Only after someone signed in with another account than the one of this list. The app starts again with an empty list."""
        if not getattr(self.core, 'other', ''): raise No('This is only possible after you signed in with another account.')
        with open(os.path.join(self.folder, 'new-list'), 'w'): pass
        asyncio.get_running_loop().call_later(1, self.restart); return web.json_response({})
    restart = staticmethod(lambda: os._exit(5))      # Docker, or the program near the clock, starts it again
    async def openit(self, req):
        if not host.WIN: raise web.HTTPNotFound()
        self.dl.open_here(await req.json()); return web.json_response({})
    async def starts(self, req):
        if not host.WIN: raise web.HTTPNotFound()
        if req.method == 'POST': host.set_starts(bool((await req.json()).get('on')))
        return web.json_response({'on': host.starts()})
    async def dllist(self, req): return web.json_response(await self.dl.listing())
    async def places(self, req): return web.json_response(self.dl.browse(req.query.get('path', '')))
    async def place(self, req): self.dl.choose(str((await req.json()).get('path', ''))); return web.json_response({})

    async def fetch(self, f, big, p):
        try: data = await self.core.tg.thumb(f['chat'], f['m'], big)
        except Exception as e: log.info('no picture: %r', e); return False
        if not data: return False
        with open(p + '.part', 'wb') as o: o.write(data)
        os.replace(p + '.part', p); return True

    def tidy_pictures(self, limit=800 * 2 ** 20):
        F = sorted(((e.stat().st_mtime, e.stat().st_size, e.path) for e in os.scandir(self.thumbs)), reverse=True); total = 0
        for _, size, path in F:
            total += size
            if total > limit: os.remove(path)

    # the website password -----------------------------------------------------
    async def login(self, req):
        pw = str((await req.json()).get('pw', ''))[:200]; kept = self.core.s.kv('sitepw')
        if not kept: raise No('The web page is not set up yet. Finish the setup on the Ubuntu computer.')
        async with self.gate:
            left = self.until - time.monotonic()
            if left > 0: return bad(f'Too many tries. Wait {int(left) + 1} seconds.', 429)
            if not await asyncio.to_thread(matches, pw, kept):
                self.fails += 1
                if self.fails >= 5: self.until = time.monotonic() + min(900, 15 * 2 ** (self.fails - 5))
                return bad('This password is not right.', 403)
            self.fails = 0
        if req.app['admin']: self.core.s.setkv('applock', 0); self.core.ring(); return web.json_response({})
        t = secrets.token_urlsafe(32); s = self.core.s; now = int(time.time())
        s.db.execute('DELETE FROM device WHERE at<?', (now - YEAR,)); s.db.execute('INSERT INTO device VALUES(?,?)', (hashlib.sha256(t.encode()).hexdigest(), now))
        res = web.json_response({}); res.set_cookie('td', t, max_age=YEAR, httponly=True, samesite='Strict', secure=req.headers.get('X-Forwarded-Proto') == 'https'); return res

    async def lock(self, req):
        if req.app['admin']:
            if not self.core.s.kv('sitepw'): raise No('Choose a password first, in Settings.' if host.WIN else 'There is no password yet. Finish the setup first.')
            self.core.s.setkv('applock', 1); self.core.ring(); return web.json_response({})
        self.core.s.db.execute('DELETE FROM device WHERE h=?', (hashlib.sha256(req.cookies.get('td', '').encode()).hexdigest(),)); res = web.json_response({}); res.del_cookie('td'); return res

    async def sitepw(self, req):
        pw = str((await req.json()).get('pw', ''))
        if len(pw) < 8: raise No('Use at least 8 characters.')
        self.core.s.setkv('sitepw', await asyncio.to_thread(scramble, pw[:200])); self.core.s.db.execute('DELETE FROM device'); self.fails = 0; self.until = 0; return web.json_response({})

    # first-time setup, only on the Ubuntu computer ------------------------------
    async def setup(self, req):
        t = self.core.tg; out = {'state': t.state, 'note': t.note, 'site': bool(self.core.s.kv('sitepw')), 'own': self.core.s.kv('owner', {}).get('name', ''), 'other': getattr(self.core, 'other', '')}
        if t.state == 'signin':
            try: u = await t.qr_url()
            except Exception as e: log.warning('no QR yet: %r', e); u = None; out['note'] = 'Waiting for Telegram. Check the internet connection.'
            out['state'] = t.state; out['note'] = out['note'] or t.note
            if u: b = io.BytesIO(); segno.make(u, error='m').save(b, kind='svg', border=3, omitsize=True, xmldecl=False, svgns=True, dark='#000', light='#fff'); out['qr'] = b.getvalue().decode()
        return web.json_response(out)

    async def key(self, req):
        q = await req.json(); i = str(q.get('id', '')).strip(); h = str(q.get('hash', '')).strip().lower()
        if not i.isdigit() or len(i) > 12: raise No('The first box, api_id, has only numbers.')
        if len(h) != 32 or any(c not in '0123456789abcdef' for c in h): raise No('The second box, api_hash, has 32 letters and numbers.')
        if self.core.tg.state == 'ready': raise No('You are already signed in.')
        fd = os.open(self.keyfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as f: json.dump({'id': int(i), 'hash': h}, f)
        self.core.tg.state = 'connecting'; self.reconnect.set(); return web.json_response({})

    async def twostep(self, req):
        pw = str((await req.json()).get('pw', ''))
        if self.core.tg.state != 'password': raise No('Scan the code first.')
        if not await self.core.tg.password(pw): raise No(self.core.tg.note or 'This password is not right.')
        return web.json_response({})

    async def signout(self, req):
        await self.core.tg.sign_out(); self.reconnect.set(); self.core.ring(); return web.json_response({})

    # the saved list ---------------------------------------------------------------
    async def list_file(self, req): return web.Response(body=self.core.packed(), content_type='application/json', headers={'Content-Disposition': 'attachment; filename="telesort-list.json"'})
    async def list_save(self, req):
        if self.core.tg.state != 'ready': raise No('Telegram is not connected right now.')
        if self.core.empty() and self.core.offer: raise No('A saved list was found. First choose Bring it back or Start fresh.')
        try: await self.core.exchange(True)
        except Wait as w: raise No(f'Telegram asks to wait {w.seconds} seconds.')
        except Refused as e: raise No(f'Not saved. {e}.')
        return web.json_response({})
    async def list_restore(self, req):
        q = await req.json(); d = q.get('file')
        if d is None:
            if not self.core.offer: raise No('No saved list was found in Telegram.')
            d = self.core.offer[1]
        return web.json_response(self.core.restore(d))
    async def list_skip(self, req): self.core.s.setkv('nolist', 1); self.core.offer = None; self.core.ring(); return web.json_response({})
