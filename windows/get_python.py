"""Puts together the folder "runtime": Python 3.13 for Windows from conda-forge, and the libraries of the app from PyPI. Every download is checked.
   python get_python.py <build folder> <requirements.txt>"""
import glob, hashlib, io, json, os, re, shutil, subprocess, sys, tarfile, urllib.request, zipfile
import zstandard

B, REQ = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2]); RT = os.path.join(B, 'runtime.new'); RAW = os.path.join(B, 'raw'); PK = os.path.join(B, 'packages'); LIC = os.path.join(B, 'licences'); URL = 'https://conda.anaconda.org/conda-forge/'
for d in (RT, RAW, LIC): shutil.rmtree(d, ignore_errors=True)
for d in (PK, RAW, RT + '/DLLs', RT + '/Lib/site-packages', LIC): os.makedirs(d, exist_ok=True)
unzstd = lambda f: io.BytesIO(zstandard.ZstdDecompressor().stream_reader(f).read())

print('Reading the list of packages'); P = {}
for a in ('win-64', 'noarch'):
    with urllib.request.urlopen(URL + a + '/repodata.json.zst') as r: d = json.load(io.TextIOWrapper(zstandard.ZstdDecompressor().stream_reader(r)))
    P.update({(a, k): v for k, v in d['packages.conda'].items()})
nums = lambda s: tuple(int(x) for x in re.findall(r'\d+', s))
best = lambda n, ok=lambda k, v: True: max((v.get('timestamp', 0), k) for k, v in P.items() if v['name'] == n and ok(k, v))[1]
py = best('python', lambda k, v: v['version'].startswith('3.13.') and v['build'].endswith('_cp313')); needs = P[py]['depends']


def fits(n):
    """Does this package fit what Python asks for?"""
    def f(k, v):
        for dep in needs:
            if dep.split()[0] == n and len(dep.split()) > 1:
                for c in dep.split()[1].split(','):
                    m = re.match(r'(>=|<)([0-9.]+)', c)
                    if m and (nums(v['version']) < nums(m[2])) == (m[1] == '>='): return False
        return 'debug' not in k[1]
    return f


want = {'python': py, **{n: best(n, fits(n)) for n in ('vc14_runtime', 'ucrt', 'libexpat', 'libffi', 'liblzma', 'bzip2', 'libmpdec', 'libsqlite', 'libzlib', 'openssl')}}
for n, k in want.items():
    f = os.path.join(PK, k[1]); print(' ', k[1], P[k].get('license', ''))
    if not os.path.exists(f): urllib.request.urlretrieve(URL + k[0] + '/' + k[1], f)
    with open(f, 'rb') as o: assert hashlib.sha256(o.read()).hexdigest() == P[k]['sha256'], f'{k[1]} is damaged. Delete it and try again.'
    with zipfile.ZipFile(f) as z:
        for part, to in (('pkg-', n), ('info-', n + '/_info')): tarfile.open(fileobj=unzstd(z.open(next(x for x in z.namelist() if x.startswith(part))))).extractall(os.path.join(RAW, to), filter='data')
    for i, t in enumerate(sorted(x for x in glob.glob(os.path.join(RAW, n, '_info', 'info', 'licenses', '**'), recursive=True) if os.path.isfile(x))): shutil.copy(t, os.path.join(LIC, f'{n}{"" if not i else "-" + str(i + 1)}.txt'))

p = os.path.join(RAW, 'python')
for n in ('python.exe', 'pythonw.exe', 'python313.dll', 'python3.dll'): shutil.copy(os.path.join(p, n), RT)
for f in glob.glob(p + '/DLLs/*.pyd'):
    if not re.match(r'_test|_tkinter|_ctypes_test|xx', os.path.basename(f)): shutil.copy(f, RT + '/DLLs')
LEAVE = {'test', 'idlelib', 'tkinter', 'turtledemo', 'ensurepip', 'lib2to3', 'site-packages', 'venv', 'pydoc_data', 'unittest', '_pyrepl', 'turtle.py', '__pycache__'}
for e in os.scandir(p + '/Lib'):
    if e.name in LEAVE: continue
    shutil.copytree(e.path, RT + '/Lib/' + e.name, ignore=shutil.ignore_patterns('__pycache__')) if e.is_dir() else shutil.copy(e.path, RT + '/Lib')
for n in ('libcrypto-3-x64.dll', 'libssl-3-x64.dll'): shutil.copy(os.path.join(RAW, 'openssl/Library/bin', n), RT)
for n in ('libsqlite', 'libffi', 'liblzma', 'bzip2', 'libzlib', 'libexpat', 'libmpdec'):
    for f in glob.glob(os.path.join(RAW, n, '**', '*.dll'), recursive=True): shutil.copy(f, RT)
for n in ('vcruntime140.dll', 'vcruntime140_1.dll', 'msvcp140.dll'): shutil.copy(next(f for f in glob.glob(os.path.join(RAW, 'vc14_runtime', '**', '*.dll'), recursive=True) if os.path.basename(f).lower() == n), RT)

print('Libraries of the app'); W = os.path.join(B, 'wheels'); shutil.rmtree(W, ignore_errors=True); pip = [sys.executable, '-m', 'pip', '--disable-pip-version-check']
with open(REQ) as f: L = re.findall(r'^([a-z0-9_-]+==[0-9.]+)', f.read(), re.M | re.I)
win = ['--only-binary=:all:', '--platform', 'win_amd64', '--python-version', '3.13', '--implementation', 'cp', '--abi', 'cp313', '--abi', 'abi3', '--abi', 'none']
subprocess.run([*pip, 'download', '-q', '--no-deps', *win, '-d', W, *[x for x in L if not x.startswith('pyaes')], 'tzlocal==5.4.5'], check=True)
subprocess.run([*pip, 'wheel', '-q', '--no-deps', '-w', W, *[x for x in L if x.startswith('pyaes')]], check=True)
for f in sorted(glob.glob(W + '/*.whl')):
    with zipfile.ZipFile(f) as z: z.extractall(RT + '/Lib/site-packages')
with open(RT + '/python313._pth', 'w', newline='') as f: f.write('Lib\r\nDLLs\r\nLib\\site-packages\r\n..\\app\r\n')
if sys.version_info[:2] == (3, 13): subprocess.run([sys.executable, '-m', 'compileall', '-q', '--invalidation-mode', 'unchecked-hash', '-s', RT, RT + '/Lib'])
shutil.rmtree(os.path.join(B, 'runtime'), ignore_errors=True); os.rename(RT, os.path.join(B, 'runtime')); print('The runtime is ready')
