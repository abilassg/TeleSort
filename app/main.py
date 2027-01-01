"""Starts TeleSort and keeps it running."""
import asyncio, json, logging, os, signal, sys, threading, time
import logging.handlers
from aiohttp import web
import host
from core import Core
from downloads import Downloads
from offline import Offline
from store import Store
from tg import LOST, Telegram
from uploads import Uploads
from web import Web

os.makedirs(os.environ.get('DATA', '.'), exist_ok=True) if host.WIN else None
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(message)s', datefmt='%d %b %H:%M:%S', **({'handlers': [logging.handlers.RotatingFileHandler(os.path.join(os.environ.get('DATA', '.'), 'messages.txt'), maxBytes=10 ** 6, backupCount=1, encoding='utf-8')]} if host.WIN else {}))
for n in ('telethon', 'aiohttp.access'): logging.getLogger(n).setLevel(logging.ERROR)
log = logging.getLogger('drive')


def watchdog(state):
    """If the program ever hangs, it closes itself and Docker starts it again."""
    seen = time.monotonic()
    while True:
        time.sleep(15); now = time.monotonic()
        if now - seen > 60: state['at'] = now         # the computer was asleep
        seen = now
        if now - state['at'] > 180: log.error('The app was stuck, starting again'); os._exit(3)


async def link(core, w, keyfile):
    """Connects to Telegram, and tries again for as long as the internet is away."""
    tg = core.tg
    while True:
        w.reconnect.clear()
        if os.path.exists(keyfile) and tg.state != 'ready':
            with open(keyfile) as f: k = json.load(f)
            try:
                await tg.start(k['id'], k['hash']); log.info('Telegram: %s', tg.state)
                if tg.state == 'signin' and core.lost: tg.note = 'Telegram signed this app out. Scan the code to sign in again. Your list is safe.'
                if tg.state == 'nokey': os.remove(keyfile)
            except Exception as e:
                tg.state = 'connecting'; tg.note = 'Waiting for the internet connection.'; log.info('Telegram not reached yet: %r', e); core.ring(); await asyncio.sleep(15); continue
        while not w.reconnect.is_set():
            if LOST['on'] and tg.state != 'ready': LOST['on'] = False
            if LOST['on']:
                log.warning('Telegram signed this app out'); await tg.forget(); core.lost = 1; core.ring(); break
            if tg.state == 'ready':
                if not getattr(tg, 'checked', False) and not await check_owner(core): break
                tg.checked = True
            elif tg.state == 'nokey' and os.path.exists(keyfile): os.remove(keyfile)
            try: await asyncio.wait_for(w.reconnect.wait(), 2)
            except asyncio.TimeoutError: pass
        tg.checked = False


async def check_owner(core):
    """The list belongs to one Telegram account. Another account would make every link wrong."""
    try: me = await core.tg.me()
    except Exception as e: log.info('account not read yet: %r', e); await asyncio.sleep(5); return True
    old = core.s.kv('ownerid')
    if old and old != me['id']:
        await core.tg.sign_out(); core.other = me['name'][:60]; core.tg.note = f'This list belongs to {(core.s.kv("owner") or {}).get("name") or "another Telegram account"}. Sign in with that account.'; core.ring(); return False
    core.s.setkv('ownerid', me['id']); core.s.setkv('owner', {'name': me['name']}); core.lost = 0; core.go.set(); core.ring(); return True


async def daily(core, w):
    while True:
        try: await asyncio.to_thread(w.tidy_pictures); core.s.backup()
        except Exception as e: log.warning('daily copy: %r', e)
        await asyncio.sleep(3600)


def set_aside(folder):
    """He chose to start a new list for another Telegram account. The old list stays in the folder under another name."""
    mark = os.path.join(folder, 'new-list')
    if not os.path.exists(mark): return
    to = os.path.join(folder, time.strftime('list-before-%Y-%m-%d-%H%M%S.db')); p = os.path.join(folder, 'list.db')
    if os.path.exists(p):
        import sqlite3
        d = sqlite3.connect(p); d.execute('PRAGMA wal_checkpoint(TRUNCATE)'); d.close(); os.rename(p, to)
        for end in ('-wal', '-shm'):
            if os.path.exists(p + end): os.remove(p + end)
    import shutil
    shutil.rmtree(os.path.join(folder, 'pictures'), ignore_errors=True)
    for n in ('owner.jpg', 'new-list'):
        if os.path.exists(os.path.join(folder, n)): os.remove(os.path.join(folder, n))


async def run(folder, tg=None, ports=(8095, 8096), addr='0.0.0.0', stop=None):
    os.makedirs(folder, mode=0o700, exist_ok=True); os.umask(0o077); set_aside(folder); keyfile = os.path.join(folder, 'telegram-key.json')
    core = Core(Store(folder), tg or Telegram(folder)); dl = Downloads(core, host.downloads(), None) if host.WIN else Downloads(core, os.environ.get('DOWNLOADS') or os.path.join(folder, 'downloads'), [os.environ.get('DOWNLOADS', ''), *os.environ.get('PLACES', '').split(':')]); up = Uploads(core, dl, None if host.WIN else [os.environ.get('HOMEDIR', ''), os.environ.get('DOWNLOADS', ''), *os.environ.get('PLACES', '').split(':')], [os.environ.get('SELF', '')]); off = Offline(core, dl); w = Web(core, folder, keyfile, dl, up, off); w.reconnect = asyncio.Event(); state = {'at': time.monotonic()}
    if core.tg.state != 'ready' and os.path.exists(keyfile): core.tg.state = 'connecting'
    threading.Thread(target=watchdog, args=(state,), daemon=True).start(); runners = []
    for admin, port in ((False, ports[0]), (True, ports[1])):
        if port is None: continue                     # Windows has only the app. The website for his other devices comes from the Ubuntu computer
        r = web.AppRunner(w.app(admin), access_log=None, shutdown_timeout=3); await r.setup()
        for n in range(20 if host.WIN else 1):        # another program may use this number already
            try: await web.TCPSite(r, addr, port + n).start(); break
            except OSError:
                if not host.WIN or n == 19: raise
        runners.append(r)
        if host.WIN:
            with open(os.path.join(folder, 'port.txt'), 'w') as f: f.write(str(port + n))
    log.info('TeleSort is running'); stop = stop or asyncio.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        try: asyncio.get_running_loop().add_signal_handler(s, stop.set)
        except (NotImplementedError, RuntimeError, ValueError): pass
    async def beat():
        while True: state['at'] = time.monotonic(); await asyncio.sleep(5)
    async def asked():                                # Windows: the icon near the clock says Exit with this small file
        p = os.path.join(folder, 'stop')
        if os.path.exists(p): os.remove(p)
        while not os.path.exists(p): await asyncio.sleep(.4)
        os.remove(p); stop.set(); await asyncio.sleep(9)
    jobs = [asyncio.create_task(c) for c in (beat(), *([asked()] if host.WIN else []), link(core, w, keyfile), core.sync_loop(), core.send_loop(), core.list_loop(), core.note_loop(), core.night_loop(), dl.loop(), up.loop(), off.loop(), daily(core, w))]
    end = asyncio.create_task(stop.wait()); done, _ = await asyncio.wait([end, *jobs], return_when=asyncio.FIRST_COMPLETED)
    code = 0 if end in done else 4
    for j in done - {end}: log.error('a part of the app stopped: %r', j.exception())
    core.ring()
    for j in jobs: j.cancel()
    await asyncio.gather(*jobs, return_exceptions=True)
    for r in runners: await r.cleanup()
    await core.tg.stop(); core.s.db.close(); return code


def new_password(folder):
    """For a forgotten password:  docker compose exec telesort python /app/main.py password"""
    from getpass import getpass
    from web import scramble
    a = getpass('New password for the website and the lock, at least 8 characters: ')
    if len(a) < 8: print('Too short. Nothing was changed.'); return 1
    if getpass('Type it again: ') != a: print('The two are not the same. Nothing was changed.'); return 1
    s = Store(folder); s.setkv('sitepw', scramble(a[:200])); s.setkv('applock', 0); s.db.execute('DELETE FROM device'); s.db.close(); print('Done. Use the new password now.'); return 0


if __name__ == '__main__' and sys.argv[1:] == ['password']: raise SystemExit(new_password(os.environ.get('DATA', '/data')))
if __name__ == '__main__' and sys.argv[1:] == ['nolock']:      # Windows, from the menu of the icon: the password was forgotten
    s = Store(os.environ['DATA']); s.setkv('sitepw', ''); s.setkv('applock', 0); s.db.close(); raise SystemExit(0)
if __name__ == '__main__' and host.WIN: raise SystemExit(asyncio.run(run(os.environ['DATA'], ports=(None, int(os.environ.get('TD_PORT', 8098))), addr='127.0.0.1')))
if __name__ == '__main__': raise SystemExit(asyncio.run(run(os.environ.get('DATA', '/data'))))
