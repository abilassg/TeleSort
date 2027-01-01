"""The list of Drive as an Excel file and as a web page that works by itself, with all direct links.
Both are the same for all his devices. The latest pair is kept in the private channel, and replaced in its own message only when something changed."""
import asyncio, base64, hashlib, io, json, logging, os, time
from datetime import date, datetime
from tg import TZ, Refused

log = logging.getLogger('drive'); HERE = os.path.dirname(os.path.abspath(__file__))
XLSX, PAGE = 'TeleSort list.xlsx', 'TeleSort list.html'; OLD = {XLSX: 'Telegram Drive list.xlsx', PAGE: 'Telegram Drive list.html'}      # names before 2.8


def clock(t=None): d = datetime.fromtimestamp(t or time.time(), TZ); return f'{d.day} {d:%b %Y}, {d.hour % 12 or 12}:{d:%M} {"am" if d.hour < 12 else "pm"}'


def page(rows, when):
    b = lambda n, m: f'data:{m};base64,' + base64.b64encode(open(os.path.join(HERE, 'site', n), 'rb').read()).decode()
    data = json.dumps({'when': when, 'files': rows}, ensure_ascii=False, separators=(',', ':')).replace('<', '\\u003c')
    with open(os.path.join(HERE, 'list.html'), encoding='utf-8') as f: s = f.read()
    return s.replace('@ICON@', b('icon.svg', 'image/svg+xml')).replace('@FONT@', b('font.woff2', 'font/woff2')).replace('@DATA@', data).encode()


def excel(rows, when, owner=''):
    import xlsxwriter
    out = io.BytesIO(); W = xlsxwriter.Workbook(out, {'in_memory': True, 'strings_to_formulas': False, 'strings_to_urls': False, 'strings_to_numbers': False}); W.set_properties({'title': 'TeleSort list', 'author': owner})
    S = W.add_worksheet('Drive'); q = lambda **k: W.add_format({'font_name': 'Arial', 'font_size': 10, 'valign': 'top', **k})
    S.write_string(0, 0, 'TeleSort', q(bold=True, font_size=16, font_color='#0f4470')); S.write_string(1, 0, f'{len(rows):,} sorted file{"" if len(rows) == 1 else "s"}. Updated {when}.', q(font_color='#50606e'))
    H = [('Name', 46), ('Folder', 44), ('Type', 8), ('Size (MB)', 11), ('Date', 13), ('Telegram', 11), ('YouTube', 10), ('Google Drive', 13), ('Original', 10), ('Original chat', 26), ('Old name in Telegram', 42), ('Tags', 20), ('Notes', 26)]
    h = q(bold=True, font_color='#ffffff', bg_color='#1767a6', valign='vcenter'); S.set_row(3, 24)
    for i, (t, w) in enumerate(H): S.set_column(i, i, w); S.write_string(3, i, t, h)
    plain, bold, wrap, num, day, link = q(), q(bold=True, text_wrap=True), q(text_wrap=True), q(num_format='#,##0.0'), q(num_format='dd mmm yyyy', align='left', indent=1), q(font_color='#0563C1', underline=1)
    def text(r, c, t, f):
        if t: S.write_string(r, c, t[:32000], f)
    def go(r, c, u):                                  # a formula, because Excel allows only 65,530 ordinary links on one sheet
        if u and len(u) < 250 and '"' not in u: S.write_formula(r, c, f'=HYPERLINK("{u}","Open")', link, 'Open')
        else: text(r, c, u, plain)
    for r, f in enumerate(rows[:1_000_000], 4):
        text(r, 0, f['n'], bold); text(r, 1, f['p'].replace('/', ' / '), wrap); text(r, 2, f['e'], plain); S.write_number(r, 3, f['mb'], num); S.write_datetime(r, 4, date.fromisoformat(f['d']), day)
        go(r, 5, f['t']); go(r, 6, f['y']); go(r, 7, f['g']); go(r, 8, f['so']); text(r, 9, f['c'], wrap); text(r, 10, f['o'] if f['o'] != f['n'] else '', wrap); text(r, 11, f['k'], wrap); text(r, 12, f['x'], wrap)
    S.autofilter(3, 0, 3 + len(rows), len(H) - 1); S.freeze_panes(4, 1); S.set_landscape(); S.fit_to_pages(1, 0); S.repeat_rows(3); W.close(); return out.getvalue()


class Lists:
    def list_rows(self):
        """Every sorted file with its folder and links, in the order of the folders. Trash is left out."""
        S = self.s; C = {r['id']: r for r in S.all('SELECT * FROM chat')}; out = []; url = lambda c, m: C[c]['link'] + str(m) if c in C and C[c]['link'] and m else ''
        gone = {(r['chat'], r['m']) for r in S.all("SELECT chat, m FROM file WHERE bad<>'' OR del=1")}
        for r in S.all("SELECT e.p, e.n, e.notes, e.tags, e.ch, e.cm, e.why, f.id, f.chat, f.m, f.n fn, f.nn, f.x, f.size, f.d, f.bad, f.yt, f.gd FROM entry e JOIN file f ON f.id=e.file WHERE e.del=0 AND e.p<>'Trash' AND substr(e.p,1,6)<>'Trash/'"):
            if r['why'] and json.loads(r['why']).get('clr'): continue
            a = url(r['chat'], r['m']) if not r['bad'] else ''; t = url(r['ch'], r['cm']) if r['cm'] and (r['ch'], r['cm']) not in gone else '' if r['cm'] else a; c = C.get(r['chat'])
            out.append({'n': r['n'], 'o': '' if r['nn'] else r['fn'], 'p': r['p'], 'e': r['x'] or (r['fn'].rsplit('.', 1)[-1].lower() if '.' in r['fn'] else ''), 'mb': round(r['size'] / 1048576, 3), 'd': r['d'], 'c': (c['a'] or c['t']) if c else '', 't': t, 'so': a if a != t else '', 'y': r['yt'], 'g': r['gd'], 'k': ', '.join(json.loads(r['tags'])), 'x': r['notes']})
        order = {r['id']: i for i, r in enumerate(S.all("SELECT id FROM folder WHERE del=0 AND instr(id,'/')=0 ORDER BY ord, id"))}
        out.sort(key=lambda f: (order.get(f['p'].split('/')[0], 999), f['p'].lower(), f['n'].lower(), f['t'])); return out

    async def list_file(self, kind):
        rows = self.list_rows(); return await asyncio.to_thread(page, rows, clock()) if kind == 'page' else await asyncio.to_thread(excel, rows, clock(), self.s.kv('owner', {}).get('name', ''))

    def do_lists(self, q): self.s.setkv('lists', int(bool(q['on']))); self.save.set()

    async def save_lists(self):
        """Puts the latest Excel file and web page into the channel. Each device does it in its turn, after it took over the changes of the others. Returns whether something was sent."""
        S = self.s; h = S.kv('home', 0)
        if not S.kv('lists', 1) or not h or self.empty() and not S.kv('listsig'): return False
        rows = self.list_rows(); sig = hashlib.sha256(json.dumps([4, rows], ensure_ascii=False).encode()).hexdigest()[:10]; there = await self.tg.sheets_in(h, (XLSX, PAGE, *OLD.values())); mine = S.kv('listsig', ''); sent = False
        for name in (XLSX, PAGE):
            m, note = there.get(name) or (there.get(OLD[name], (0, ''))[0], '')      # the file from before 2.8 is replaced in its own message
            if name in there and (f'({sig})' in note or sig == mine): continue      # up to date, or another device wrote it after the last change here
            when = clock(); data = await asyncio.to_thread(*((excel, rows, when, S.kv('owner', {}).get('name', '')) if name == XLSX else (page, rows, when)))
            await self.tg.put_list(h, m, data, f'{len(rows):,} sorted file{"" if len(rows) == 1 else "s"} from all your devices. Updated {when}. ({sig})', name); sent = True
        S.setkv('listsig', sig)
        if sent or not S.kv('sheetat'): S.setkv('sheetat', int(time.time())); self.ring()
        return sent
