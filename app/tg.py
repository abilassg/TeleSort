"""Telegram side. Everything the app asks of Telegram goes through this file.
The program never deletes a chat or a channel, and never the last copy of a file. Two functions remove a message:
clear_old: the old place of a file that was moved between two Elite channels (private, his own, he is the only member), and only after
           it has looked in Telegram, at that moment, that the very same file is in the other channel.
drop_old_list: this program's own old list file in Saved Messages, after the list was moved to the private channel for syncing."""
import asyncio, datetime as dt, hashlib, io, json, mimetypes, os, random, re, unicodedata
from zoneinfo import ZoneInfo
import host
from telethon import TelegramClient, errors, functions, types, utils

TZ = ZoneInfo(host.zone())
MIME_EXT = {'video/mp4': 'mp4', 'video/quicktime': 'mov', 'video/x-matroska': 'mkv', 'video/webm': 'webm', 'image/jpeg': 'jpg',
            'image/png': 'png', 'image/webp': 'webp', 'image/gif': 'gif', 'image/heic': 'heic', 'application/pdf': 'pdf', 'audio/mpeg': 'mp3', 'audio/mp4': 'm4a', 'audio/ogg': 'ogg', 'audio/flac': 'flac', 'audio/x-wav': 'wav',
            'application/zip': 'zip', 'application/x-zip-compressed': 'zip', 'application/x-rar-compressed': 'rar', 'application/vnd.rar': 'rar', 'application/x-rar': 'rar', 'application/x-7z-compressed': '7z', 'application/epub+zip': 'epub',
            'application/vnd.comicbook+zip': 'cbz', 'application/x-cbz': 'cbz', 'application/x-cbr': 'cbr', 'application/vnd.comicbook-rar': 'cbr', 'application/x-mobipocket-ebook': 'mobi', 'application/vnd.android.package-archive': 'apk',
            'application/msword': 'doc', 'application/vnd.ms-excel': 'xls', 'application/vnd.ms-powerpoint': 'ppt', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document': 'docx',
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': 'xlsx', 'application/vnd.openxmlformats-officedocument.presentationml.presentation': 'pptx', 'text/plain': 'txt', 'text/csv': 'csv', 'application/json': 'json'}
ENDING = re.compile(r'\.(\d{3}|(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{1,5}|torrent|sqlite3?)$')      # .pdf, .mp4, .7z, .001; not "Report v1.2" and not "Ticket_GOFLDS"

VER = '2.8'
LIST = 'telesort-list.json'; OLDLIST = 'telegram-drive-list.json'      # the second name: lists saved by versions before 2.8
APPS = ('telesort', 'telegram-drive')
DEVICE = re.compile(r'Device \d{2,} - (TeleSort|Telegram Drive)\.json')
MARK = 'TeleSort keeps your devices in sync here.'; MARKS = (MARK, 'Telegram Drive keeps your devices in sync here.')


class Wait(Exception):
    """Telegram asked for a pause of this many seconds."""
    def __init__(self, seconds): super().__init__(f'wait {seconds}'); self.seconds = int(seconds)


class Refused(Exception):
    """Telegram will not do this; the text is shown to the person."""


FADES = 'This message disappears by itself in Telegram, so it is not copied'
class SignedOut(Exception):
    """This program was removed under Telegram > Devices, or Telegram ended the sign-in."""


LOST = {'on': False}


def ending(name, mime):
    """The type of a file whose name has none, such as a ticket from an airline."""
    return '' if ENDING.search(name) else MIME_EXT.get((mime or '').split(';')[0].strip().lower(), '')


def sniff(b):
    """The type from the first bytes, when neither the name nor Telegram says it."""
    for head, x in ((b'%PDF', 'pdf'), (b'\xff\xd8\xff', 'jpg'), (b'\x89PNG', 'png'), (b'GIF8', 'gif'), (b'Rar!', 'rar'), (b'7z\xbc\xaf', '7z'), (b'ID3', 'mp3'), (b'\x1aE\xdf\xa3', 'mkv'), (b'fLaC', 'flac'), (b'OggS', 'ogg')):
        if b.startswith(head): return x
    if b[4:8] == b'ftyp': return 'mov' if b[8:10] == b'qt' else 'm4a' if b[8:11] == b'M4A' else 'heic' if b[8:12] in (b'heic', b'heix', b'mif1') else 'mp4'
    if b[:4] == b'RIFF' and b[8:12] in (b'WEBP', b'WAVE', b'AVI '): return {b'WEBP': 'webp', b'WAVE': 'wav', b'AVI ': 'avi'}[b[8:12]]
    if b[:4] == b'PK\x03\x04': return 'epub' if b'application/epub+zip' in b[:120] else 'docx' if b'word/' in b[:4000] else 'xlsx' if b'xl/' in b[:4000] else 'pptx' if b'ppt/' in b[:4000] else 'zip'
    return ''


def facts(m):
    """(Telegram's own number of the file, its type if the name has none). The same number means the very same file, wherever it was forwarded."""
    d = getattr(m.media, 'document', None); p = getattr(m.media, 'photo', None)
    if isinstance(p, types.Photo): return p.id, ''
    if not isinstance(d, types.Document): return 0, ''
    name = next((a.file_name for a in d.attributes if isinstance(a, types.DocumentAttributeFilename)), ''); return d.id, ending(name, d.mime_type) if name else ''


def tidy(text, n=120):
    text = re.sub(r'[\x00-\x1f\x7f/\\]+', ' ', text or '')
    return re.sub(r'\s+', ' ', text).strip()[:n].strip()


def headline(text, n=80):
    """The first line of a caption that has real words, in any script. Lines of dashes, stars or emojis are skipped."""
    kind = lambda c: 'Z' if c in '\ufe0f\ufe0e\u200d\u200b' else unicodedata.category(c)[0]; link = ''
    for line in (text or '').split('\n'):
        a, b = 0, len(line)
        while a < b and kind(line[a]) not in 'LN' and line[a] not in '([{"\'\u201c\u2018': a += 1
        while b > a and kind(line[b - 1]) not in 'LNM' and line[b - 1] not in ')]}"\'\u201d\u2019!?.%+': b -= 1
        t = tidy(line[a:b], n)
        if sum(kind(c) in 'LN' for c in t) < 2: continue
        if re.match(r'\s*(https?://|www\.|t\.me/|@)', line[a - 1 if a and line[a - 1] == '@' else a:]): link = link or t; continue
        return t
    return link


def fades(m):
    """Shown once, for some seconds, or deleted by a timer: Telegram wants such messages to disappear, so they are never listed, copied or downloaded."""
    return bool(getattr(m, 'ttl_period', None) or getattr(getattr(m, 'media', None), 'ttl_seconds', None))


def describe(m):
    """One Telegram message -> the facts the library keeps, or None when it holds no file."""
    if fades(m): return None
    when = m.date.astimezone(TZ)
    stamp = when.strftime('%d %b %Y, %H-%M')
    first = headline(m.message)
    base = {'m': m.id, 'date': int(m.date.timestamp()), 'd': when.date().isoformat(), 'nf': int(bool(getattr(m, 'noforwards', False))), 'txt': (m.message or '').strip()[:1024]}
    if isinstance(m.media, types.MessageMediaPhoto) and isinstance(m.media.photo, types.Photo):
        size = max([getattr(s, 'size', 0) or max(getattr(s, 'sizes', None) or [0]) for s in m.media.photo.sizes] or [0])
        return {**base, 'n': first or f'Photo {stamp}', 'nn': 1, 'x': 'jpg', 'size': size, 'th': 1, 'did': m.media.photo.id}
    if isinstance(m.media, types.MessageMediaDocument) and isinstance(m.media.document, types.Document):
        d = m.media.document; name = ''; kind = 'File'
        for a in d.attributes:
            if isinstance(a, types.DocumentAttributeFilename): name = tidy(a.file_name, 200)
            elif isinstance(a, types.DocumentAttributeSticker): return None
            elif isinstance(a, types.DocumentAttributeVideo):
                if a.round_message: return None
                kind = 'Video'
            elif isinstance(a, types.DocumentAttributeAudio):
                if a.voice: return None
                kind = 'Audio'
                if not name and a.title: first = first or tidy(f'{a.performer or ""} {a.title}', 80)
        th = int(any(isinstance(t, (types.PhotoSize, types.PhotoCachedSize, types.PhotoSizeProgressive)) for t in d.thumbs or []))
        if name: return {**base, 'n': name, 'nn': 0, 'x': ending(name, d.mime_type), 'size': d.size, 'th': th, 'did': d.id}
        return {**base, 'n': first or f'{kind} {stamp}', 'nn': 1, 'x': MIME_EXT.get(d.mime_type or '', 'file'), 'size': d.size, 'th': th, 'did': d.id}
    return None


def explain(e):
    if isinstance(e, ValueError): return Refused('This chat can no longer be reached')
    if isinstance(e, (errors.UnauthorizedError, errors.AuthKeyDuplicatedError)) and not isinstance(e, errors.SessionPasswordNeededError): LOST['on'] = True; return SignedOut('Telegram signed this app out')
    if isinstance(e, errors.FloodWaitError): return Wait(e.seconds + 1)
    if isinstance(e, errors.ChatForwardsRestrictedError): return Refused('This chat does not allow forwarding')
    if isinstance(e, (errors.ChatAdminRequiredError, errors.ChatWriteForbiddenError)): return Refused('You cannot post in that channel')
    if isinstance(e, (errors.ChannelPrivateError, errors.ChannelInvalidError)): return Refused('This channel is closed or you are no longer in it')
    if isinstance(e, (errors.MessageIdInvalidError, errors.MediaEmptyError)): return Refused('The original message no longer exists')
    if isinstance(e, errors.ChannelsAdminPublicTooMuchError) or isinstance(e, errors.ChannelsTooMuchError): return Refused('You have reached the number of channels Telegram allows')
    if isinstance(e, errors.RPCError): return Refused(f'Telegram said: {type(e).__name__.removesuffix("Error")}')
    return e


class Telegram:
    def __init__(self, folder):
        self.path = os.path.join(folder, 'telegram'); self.c = None; self.qr = None; self.state = 'nokey'; self.note = ''; self._qr_task = None; self._gate = asyncio.Semaphore(3)

    async def start(self, api_id, api_hash):
        await self.stop()
        self.c = TelegramClient(self.path, int(api_id), api_hash, device_model='TeleSort' + (f' on {host.name()}' if host.name() else ''), system_version='Windows' if host.WIN else 'Ubuntu', app_version=VER,
                                connection_retries=None, retry_delay=5, auto_reconnect=True, flood_sleep_threshold=20, request_retries=5, receive_updates=False)
        self.note = ''
        try:
            await asyncio.wait_for(self.c.connect(), 60)
            if await self.c.is_user_authorized(): self.state = 'ready'
            else: self.state = 'signin'
        except (errors.ApiIdInvalidError, ValueError):
            self.state = 'nokey'; self.note = 'Telegram did not accept this API key.'
        self._lock()

    def _lock(self):
        for end in ('.session', '.session-journal'):
            if os.path.exists(self.path + end): os.chmod(self.path + end, 0o600)

    async def stop(self):
        if self._qr_task: self._qr_task.cancel(); self._qr_task = None
        if self.c:
            try: await self.c.disconnect()
            except Exception: pass
        self.c = None; self.qr = None

    async def forget(self):
        """Telegram ended this sign-in, so the old key is of no use. The next start shows the code to scan. The list stays."""
        await self.stop(); LOST['on'] = False
        for end in ('.session', '.session-journal'):
            if os.path.exists(self.path + end): os.remove(self.path + end)
        self.state = 'connecting'

    # signing in -------------------------------------------------------
    async def qr_url(self):
        """The current QR address. A background task waits for the phone to scan it."""
        if self.state != 'signin': return None
        if self.qr is None or self.qr.expires < dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=3):
            if self._qr_task: self._qr_task.cancel()
            try: self.qr = await self.c.qr_login()
            except errors.ApiIdInvalidError:
                self.state = 'nokey'; self.note = 'Telegram did not accept this API key.'; return None
            self._qr_task = asyncio.create_task(self._wait_qr(self.qr))
        return self.qr.url

    async def _wait_qr(self, qr):
        try:
            await qr.wait(); self.state = 'ready'; self.note = ''; self._lock()
        except errors.SessionPasswordNeededError: self.state = 'password'
        except (asyncio.TimeoutError, asyncio.CancelledError): pass
        except Exception as e: self.note = str(explain(e))

    async def password(self, text):
        try:
            await self.c.sign_in(password=text); self.state = 'ready'; self.note = ''; self._lock(); return True
        except errors.PasswordHashInvalidError: self.note = 'This password is not right.'
        except errors.FloodWaitError as e: self.note = f'Too many tries. Wait {e.seconds} seconds.'
        return False

    async def sign_out(self):
        try: await self.c.log_out()
        finally: self.c = None; self.qr = None; self.state = 'signin'

    # reading ----------------------------------------------------------
    async def me(self):
        try: u = await self.c.get_me()
        except errors.RPCError as e: raise explain(e) from e
        photo = None
        try: photo = await self.c.download_profile_photo('me', file=bytes, download_big=False)
        except Exception: pass
        return {'id': u.id, 'name': utils.get_display_name(u) or 'Telegram', 'photo': photo}

    async def chats(self):
        out = []
        try:
            async for d in self.c.iter_dialogs(ignore_migrated=True):
                e = d.entity; x = {'id': d.id, 't': tidy(utils.get_display_name(e), 200) or 'No name', 'own': 0, 'nf': int(bool(getattr(e, 'noforwards', False))), 'link': '', 'top': d.message.id if d.message else 0}
                if isinstance(e, types.Channel):
                    if e.broadcast:
                        x['k'] = 'Channels'; r = e.admin_rights; x['own'] = int(bool(e.creator or (r and r.post_messages))); x['cr'] = int(bool(e.creator)); x['ok'] = int(x['own'] and not (e.username or any(u.active for u in e.usernames or [])))      # ok: private and he can post there, so copies may go there
                    else: x['k'] = 'Groups'
                    x['link'] = f'https://t.me/c/{e.id}/'
                elif isinstance(e, types.Chat): x['k'] = 'Groups'
                elif isinstance(e, types.User): x['k'] = 'Saved Messages' if e.is_self else 'Bots' if e.bot else 'Personal chats'
                else: continue
                if x['k'] == 'Saved Messages': x['t'] = 'Saved Messages'
                out.append(x)
        except errors.RPCError as e: raise explain(e) from e
        return out

    async def newest(self, chat):
        try:
            async for m in self.c.iter_messages(chat, limit=1): return m.id
        except errors.RPCError as e: raise explain(e) from e
        return 0

    async def files(self, chat, after=0, pos=None):
        """Files newer than message number `after`, newest first. `pos` says where to go on after a stop."""
        F = types; pos = pos if pos is not None else {'f': 0, 'o': 0}; seen = set(); kinds = (F.InputMessagesFilterDocument(), F.InputMessagesFilterPhotoVideo(), F.InputMessagesFilterMusic())
        while pos['f'] < len(kinds):
            try:
                async for m in self.c.iter_messages(chat, filter=kinds[pos['f']], min_id=after, offset_id=pos['o']):
                    pos['o'] = m.id
                    if m.id in seen: continue
                    x = describe(m)
                    if x: seen.add(m.id); yield x
            except (errors.RPCError, ValueError) as e: raise explain(e) from e
            pos['f'] += 1; pos['o'] = 0

    async def missing(self, chat, msgs):
        """Looks at up to 100 messages by number. Returns {number: reason} for those that are gone."""
        try: L = await self.c.get_messages(chat, ids=list(msgs))
        except (errors.ChannelPrivateError, errors.ChannelInvalidError, errors.PeerIdInvalidError, ValueError): return {m: 'Channel closed or not reachable' for m in msgs}
        except errors.RPCError as e: raise explain(e) from e
        out = {}; self.fading = {i for i, m in zip(msgs, L) if m and fades(m)}; self.info = {i: facts(m) for i, m in zip(msgs, L) if m and getattr(m, 'media', None)}
        for i, m in zip(msgs, L):
            why = [r for r in (getattr(m, 'restriction_reason', None) or []) if r.platform == 'all'] if m else []
            if not m or isinstance(m, types.MessageEmpty): out[i] = 'Message deleted'
            elif why: out[i] = 'Restricted by Telegram' + (', copyright' if any('copyright' in (r.reason + r.text).lower() for r in why) else '')
            elif not isinstance(m.media, (types.MessageMediaPhoto, types.MessageMediaDocument)) or not (getattr(m.media, 'photo', None) or getattr(m.media, 'document', None)): out[i] = 'File removed from the message'
        return out

    async def stream(self, chat, msg, offset=0):
        """The file itself, in pieces, from any position. A link that expires during a long download is renewed."""
        tries = 0
        while True:
            try:
                m = await self.c.get_messages(chat, ids=msg)
                if m and fades(m): raise Refused(FADES)
                media = m and m.media; doc = getattr(media, 'document', None); photo = getattr(media, 'photo', None)
                if photo: yield (await self.c.download_media(m, file=bytes) or b'')[offset:]; return
                if not isinstance(doc, types.Document): raise Refused('The file no longer exists in Telegram')
                async for b in self.c.iter_download(doc, offset=offset, request_size=512 * 1024, file_size=doc.size): offset += len(b); tries = 0; yield bytes(b)
                return
            except (errors.FileReferenceExpiredError, errors.FilerefUpgradeNeededError):
                tries += 1
                if tries > 3: raise Refused('Telegram did not give this file')
            except (errors.RPCError, ValueError) as e: raise explain(e) from e

    async def thumb(self, chat, msg, big):
        async with self._gate:
            try:
                m = await self.c.get_messages(chat, ids=msg)
                if not m or not m.media: return None
                ph = getattr(m.media, 'photo', None); doc = getattr(m.media, 'document', None)
                sizes = [s for s in (ph.sizes if ph else (doc.thumbs or []) if doc else []) if isinstance(s, (types.PhotoSize, types.PhotoCachedSize, types.PhotoSizeProgressive))]
                if not sizes: return None
                want = 800 if big else 320
                sizes.sort(key=lambda s: max(s.w, s.h)); pick = next((s for s in sizes if max(s.w, s.h) >= want), sizes[-1])
                return await self.c.download_media(m, file=bytes, thumb=pick.type)
            except errors.RPCError as e: raise explain(e) from e

    # the one careful step that takes a file out of its old place ----------
    async def only_me(self, chat):
        """'' when this is a private channel he made and it keeps its messages. Other people may be in it: he chose them. Otherwise the reason, for him to read."""
        try:
            e = await self.c.get_entity(chat)
            if not isinstance(e, types.Channel) or not e.broadcast or not e.creator: return 'You did not make this channel yourself'
            if e.username or any(u.active for u in e.usernames or []): return 'This channel is public'
            f = (await self.c(functions.channels.GetFullChannelRequest(e))).full_chat
        except (errors.RPCError, ValueError) as x: raise explain(x) from x
        if f.ttl_period: return f'Telegram deletes the messages in this channel by itself after {self.span(f.ttl_period)}'
        self.__dict__.setdefault('crowd', {})[chat] = (max(0, max(f.participants_count or 0, f.admins_count or 0) - 1), max(0, (f.admins_count or 0) - 1)); return ''

    @staticmethod
    def span(s): d = max(1, round(s / 86400)); return f'{d} day{"" if d == 1 else "s"}'

    async def timer(self, chat):
        """Does this channel delete its messages by itself? Then after how long, in words."""
        try: f = (await self.c(functions.channels.GetFullChannelRequest(await self.c.get_input_entity(chat)))).full_chat
        except (errors.RPCError, ValueError) as x: raise explain(x) from x
        return self.span(f.ttl_period) if f.ttl_period else ''

    async def clear_old(self, src, dst, pairs):
        """pairs: [(old message in src, message with the same file in dst)], at most 100. Returns {old message: 'done', 'gone' or 'kept'}.
        No other checked copy, no delete: both channels are his own and private, and Telegram shows the same file at the new place right now."""
        for c in (src, dst):
            if why := await self.only_me(c): x = Refused(why); x.chat = c; raise x
        if src == dst: raise Refused('This is one and the same channel')
        try:
            A = await self.c.get_messages(src, ids=[a for a, _ in pairs]); B = await self.c.get_messages(dst, ids=[b for _, b in pairs]); out = {}; go = []
            num = lambda m: facts(m)[0] if m and getattr(m, 'media', None) and not isinstance(m, types.MessageEmpty) and not getattr(m, 'restriction_reason', None) and not getattr(m, 'ttl_period', None) else 0
            for (a, _), x, y in zip(pairs, A, B):
                if not x or isinstance(x, types.MessageEmpty): out[a] = 'gone'
                elif num(y) and facts(x)[0] == num(y): go.append(a); out[a] = 'done'
                else: out[a] = 'kept'
            if go: await self.c.delete_messages(await self.c.get_input_entity(src), go)
            return out
        except (errors.RPCError, ValueError) as e: raise explain(e) from e

    async def upgraded(self, chat):
        """A small group that became a big one has a new number. Returns it, or 0."""
        try: m = getattr(await self.c.get_entity(chat), 'migrated_to', None); return utils.get_peer_id(types.PeerChannel(m.channel_id)) if m else 0
        except (errors.RPCError, ValueError): return 0

    # writing: new messages, captions and channels only ----------------
    async def forward(self, src, msgs, dst):
        """Copy messages into one of the person's channels. Returns {old number: new number}."""
        try:
            to = await self.c.get_input_entity(dst); frm = await self.c.get_input_entity(src)
            if any(m and fades(m) for m in await self.c.get_messages(frm, ids=list(msgs))): raise Refused(FADES)
            req = functions.messages.ForwardMessagesRequest(from_peer=frm, id=list(msgs), to_peer=to, drop_author=True, silent=True)
            res = await self.c(req); new = self.c._get_response_message(req, res, to)
            return {a: b.id for a, b in zip(msgs, new) if b}
        except (errors.RPCError, ValueError) as e: raise explain(e) from e

    async def upload(self, chat, name, size, read, text='', tell=lambda n: None):
        """Sends one new file to his channel. read(n) gives the next bytes. A pause or a lost connection is waited for, so nothing starts over.
        The message is posted only when the file is complete. Returns the facts of the new message."""
        big = size > 10 * 2 ** 20; piece = 512 * 1024; k = -(-size // piece); fid = random.getrandbits(62); sum_ = hashlib.md5(); busy = set()
        async def ask(req):
            tries = 0
            while True:
                try: return await self.c(req)
                except errors.FloodWaitError as e: await asyncio.sleep(e.seconds + 1)
                except errors.RandomIdDuplicateError: raise
                except (ConnectionError, asyncio.TimeoutError, errors.ServerError, errors.TimedOutError) as e:
                    tries += 1
                    if tries > 60: raise ConnectionError('no connection') from e
                    await asyncio.sleep(min(10, tries))
        async def part(i, b): await ask(functions.upload.SaveBigFilePartRequest(fid, i, k, b) if big else functions.upload.SaveFilePartRequest(fid, i, b)); return len(b)
        async def settle(n):
            nonlocal busy
            while len(busy) > n:
                done, busy = await asyncio.wait(busy, return_when=asyncio.FIRST_COMPLETED)
                for t in done: tell(t.result())
        try:
            to = await self.c.get_input_entity(chat)
            try:
                for i in range(k):
                    b = await read(min(piece, size - i * piece)); sum_.update(b) if not big else None; busy.add(asyncio.create_task(part(i, b))); await settle(3)
                await settle(0)
            finally:
                for t in busy: t.cancel()
            f = types.InputFileBig(fid, k, name) if big else types.InputFile(fid, k, name, sum_.hexdigest())
            req = functions.messages.SendMediaRequest(peer=to, media=types.InputMediaUploadedDocument(file=f, mime_type=mimetypes.guess_type(name)[0] or 'application/octet-stream', attributes=[types.DocumentAttributeFilename(name)], force_file=True), message=text[:1000], silent=True, random_id=random.getrandbits(62))
            try: m = self.c._get_response_message(req, await ask(req), to)
            except errors.RandomIdDuplicateError:      # it did arrive before the connection was lost
                m = None
                async for x in self.c.iter_messages(chat, limit=30):
                    if x.file and x.file.name == name and x.file.size == size: m = x; break
            if not m: raise Refused('Telegram did not confirm this file')
            return describe(m)
        except (errors.RPCError, ValueError) as e: raise explain(e) from e

    async def caption(self, chat, msg, text):
        try: await self.c.edit_message(chat, msg, text, parse_mode=None)
        except errors.MessageNotModifiedError: pass
        except (errors.RPCError, ValueError) as e: raise explain(e) from e

    async def new_channel(self, title, about='Files sorted with TeleSort'):
        try:
            r = await self.c(functions.channels.CreateChannelRequest(title=title[:120], about=about[:255], broadcast=True))
            e = r.chats[0]; return {'id': utils.get_peer_id(e), 't': title[:120], 'k': 'Channels', 'own': 1, 'ok': 1, 'nf': 0, 'link': f'https://t.me/c/{e.id}/'}
        except (errors.RPCError, ValueError) as e: raise explain(e) from e

    # the private channel where his devices leave their lists, one file per device ----
    async def find_home(self, chats):
        """The channel made for syncing, known by its first message, whatever its name is now. The oldest one, if there are several."""
        out = []
        for c in chats:
            try: L = await self.c.get_messages(c, ids=[2, 3, 4, 5])
            except (errors.RPCError, ValueError) as e:
                if isinstance(e, errors.FloodWaitError): raise explain(e) from e
                continue
            out += [(m.date.timestamp(), c) for m in L if m and (m.message or '').startswith(MARKS)][:1]
        return min(out)[1] if out else 0

    async def mark_home(self, chat):
        try:
            if await self.find_home([chat]): return
            m = await self.c.send_message(chat, MARK + '\nEach device has one file, and updates it by itself. Please do not delete this channel or its files.', silent=True, parse_mode=None)
            await self.c.pin_message(chat, m, notify=False)
        except (errors.RPCError, ValueError) as e: raise explain(e) from e

    async def retitle(self, chat, title):
        try: await self.c(functions.channels.EditTitleRequest(channel=await self.c.get_input_entity(chat), title=title[:120]))
        except errors.ChatNotModifiedError: pass
        except (errors.RPCError, ValueError) as e: raise explain(e) from e

    async def put_list(self, chat, msg, data, note, name=LIST):
        """Replaces the file inside the same message. A new message is made only if there is none to replace. `chat` 0 is Saved Messages."""
        to = chat or 'me'
        def f(): b = io.BytesIO(data); b.name = name; return b
        try:
            if msg:
                try: await self.c.edit_message(to, msg, note, parse_mode=None, file=f(), force_document=True); return msg
                except errors.MessageNotModifiedError: return msg
                except (errors.MessageIdInvalidError, errors.MessageEditTimeExpiredError, errors.MessageAuthorRequiredError, errors.MediaPrevInvalidError): pass
            return (await self.c.send_file(to, f(), caption=note, parse_mode=None, force_document=True, silent=True)).id
        except (errors.RPCError, ValueError) as e: raise explain(e) from e

    async def lists_in(self, chat, seen, skip=0):
        """[(message, stamp, file name, list)] for the device files in the channel. The list is None when it was read before."""
        out = []
        try:
            async for m in self.c.iter_messages(chat, limit=200, filter=types.InputMessagesFilterDocument()):
                if not m.file or not DEVICE.fullmatch(m.file.name or '') or (m.file.size or 0) >= 200 * 2 ** 20: continue
                stamp = str(m.media.document.id); d = None
                if m.id != skip and seen.get(f'{chat}:{m.id}') != stamp:
                    try: d = json.loads(await self.c.download_media(m, file=bytes))
                    except (ValueError, TypeError): pass
                out.append((m.id, stamp, m.file.name, d))
        except (errors.RPCError, ValueError) as e: raise explain(e) from e
        return out

    async def sheets_in(self, chat, names):
        """{file name: (message, its text)} for the Excel file and the web page in the channel. The oldest one, if there should be two."""
        out = {}
        try:
            async for m in self.c.iter_messages(chat, limit=200, filter=types.InputMessagesFilterDocument()):
                if m.file and m.file.name in names: out[m.file.name] = (m.id, m.message or '')
        except (errors.RPCError, ValueError) as e: raise explain(e) from e
        return out

    async def read_list(self, chat, msg):
        try: m = await self.c.get_messages(chat or 'me', ids=msg); return json.loads(await self.c.download_media(m, file=bytes)) if m and m.file else None
        except (ValueError, TypeError): return None
        except errors.RPCError as e: raise explain(e) from e

    async def drop_old_list(self, msg, owner, install):
        """The only thing this program ever deletes: its own list file in Saved Messages. Name, account and device inside the file must all fit."""
        try:
            m = await self.c.get_messages('me', ids=msg)
            if not m or not m.file: return True
            if m.file.name not in (LIST, OLDLIST): return False
            d = await self.read_list(0, msg)
            if not isinstance(d, dict) or d.get('app') not in APPS or d.get('owner') != owner or d.get('install') != install: return False
            await self.c.delete_messages('me', [msg]); return True
        except errors.RPCError as e: raise explain(e) from e

    # lists in Saved Messages ----
    async def kept(self, n):
        for name in (LIST, OLDLIST):
            async for m in self.c.iter_messages('me', limit=n, search=name[:-5], filter=types.InputMessagesFilterDocument()):
                if m.file and m.file.name == name: yield m

    async def lists_since(self, seen, skip=0):
        """[(message, stamp, list)] for the saved lists that are new or were changed since they were last read."""
        out = []
        try:
            async for m in self.kept(40):
                if (m.file.size or 0) >= 200 * 2 ** 20: continue
                stamp = str(m.media.document.id)
                if m.id == skip or seen.get(str(m.id)) == stamp: continue
                try: out.append((m.id, stamp, json.loads(await self.c.download_media(m, file=bytes))))
                except (ValueError, TypeError): out.append((m.id, stamp, None))
        except errors.RPCError as e: raise explain(e) from e
        return out

    async def get_lists(self):
        """Saved lists of this account, newest first."""
        out = []
        try:
            async for m in self.kept(20):
                if (m.file.size or 0) < 200 * 2 ** 20:
                    try: out.append((m.id, json.loads(await self.c.download_media(m, file=bytes))))
                    except (ValueError, TypeError): pass
        except errors.RPCError as e: raise explain(e) from e
        return out
