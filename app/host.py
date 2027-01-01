"""What differs between Ubuntu (in Docker) and Windows (a normal program). Everything else is the same code."""
import asyncio, os, re, shutil, string, subprocess, sys, tempfile, uuid

WIN = sys.platform == 'win32'
RUN = r'Software\Microsoft\Windows\CurrentVersion\Run'; KEY = os.environ.get('TD_RUN') or 'TeleSort'
NEVER = ('.exe', '.msi', '.bat', '.cmd', '.com', '.scr', '.pif', '.ps1', '.psm1', '.vbs', '.vbe', '.js', '.jse', '.wsf', '.wsh', '.hta', '.jar', '.reg', '.lnk', '.url', '.cpl', '.msc', '.inf', '.chm', '.appx', '.msix', '.appinstaller', '.application', '.gadget',
         '.html', '.htm', '.svg', '.xht', '.xhtml', '.mht', '.iso', '.img', '.vhd', '.vhdx', '.py', '.pyw', '.sh', '.desktop', '.run', '.appimage', '.deb')      # programs, scripts and pages: only their folder is shown


def zone():
    """The time zone of this computer, by its international name."""
    if not WIN: return os.environ.get('TZ') or 'UTC'
    try:
        import tzlocal
        return tzlocal.get_localzone_name() or 'UTC'
    except Exception: return 'UTC'


def name(): return os.environ.get('NAME', '') or (os.environ.get('COMPUTERNAME', '') if WIN else '')


def downloads():
    """His Downloads folder in Windows, also when he moved it to another drive."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders') as k: p = os.path.expandvars(winreg.QueryValueEx(k, '{374DE290-123F-4565-9164-39C4925E467B}')[0])
        if os.path.isdir(p): return p
    except OSError: pass
    p = os.path.join(os.path.expanduser('~'), 'Downloads'); os.makedirs(p, exist_ok=True); return p


def places():
    """Where downloads may go in Windows: his own folders and every other drive. Not the system drive itself."""
    home = os.path.expanduser('~'); system = os.path.splitdrive(os.environ.get('SystemRoot', r'C:\Windows'))[0].upper()
    return [downloads(), home, *(f'{c}:\\' for c in string.ascii_uppercase if f'{c}:' != system and c not in 'AB' and os.path.isdir(f'{c}:\\'))]


def sources():
    """Where folders for backup may be chosen in Windows: his own folders and every drive. Windows' own folders are not shown."""
    return [os.path.expanduser('~'), *(f'{c}:\\' for c in string.ascii_uppercase if c not in 'AB' and os.path.isdir(f'{c}:\\'))]


def hidden(e):
    """Folders Windows itself hides (AppData, System Volume Information) are not offered."""
    try: return WIN and bool(e.stat(follow_symlinks=False).st_file_attributes & 0x406)       # hidden, system or a link
    except OSError: return True


def left_out(e):
    """Not backed up in Windows: hidden and system files, and links to other places. Files kept in OneDrive are backed up."""
    try: return WIN and (bool(e.stat(follow_symlinks=False).st_file_attributes & 0x6) or e.is_symlink() or e.is_junction())
    except OSError: return True


def free(p): return shutil.disk_usage(p).free


def writable(d):
    """Windows only tells by trying."""
    if not WIN: return os.access(d, os.W_OK)
    p = os.path.join(d, f'.telesort-{uuid.uuid4().hex[:8]}')
    try:
        with open(p, 'x'): pass
        os.remove(p); return True
    except OSError: return False


def open_file(full, show, root):
    """Opens a downloaded file with its usual program, or shows it in its folder."""
    if show or not os.path.isfile(full): return explore(full if os.path.exists(full) else root)
    with open(full, 'rb') as f: head = f.read(2)
    if os.path.splitext(full)[1].lower() in NEVER or head in (b'MZ', b'#!'): return explore(full)
    os.startfile(full)


def explore(p):
    if os.path.isdir(p): os.startfile(p)
    else: subprocess.Popen(f'explorer.exe /select,"{p}"')


async def rename(a, b, over=False):
    """In Windows the virus scanner may hold a new file for a moment. It is tried again for a few seconds."""
    for i in range(12 if WIN else 1):
        try: return (os.replace if over else os.rename)(a, b)
        except PermissionError:
            if not WIN or i == 11: raise
            await asyncio.sleep(.5)


def from_internet(p):
    """The same note a browser leaves on a downloaded file, so Word and Excel open it in their safe view."""
    if not WIN: return
    try:
        t = os.stat(p)
        with open(p + ':Zone.Identifier', 'w') as f: f.write('[ZoneTransfer]\r\nZoneId=3\r\n')
        os.utime(p, (t.st_atime, t.st_mtime))
    except OSError: pass


def starts():
    """Does it start together with Windows?"""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as k: return bool(winreg.QueryValueEx(k, KEY)[0])
    except OSError: return False


def set_starts(on):
    import winreg
    exe = os.environ.get('TD_EXE', '')
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as k:
        if on and exe: winreg.SetValueEx(k, KEY, 0, winreg.REG_SZ, f'"{exe}" --background')
        elif not on:
            try: winreg.DeleteValue(k, KEY)
            except OSError: pass
