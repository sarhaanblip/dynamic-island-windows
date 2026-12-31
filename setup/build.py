"""Makes dist/DynamicIslandSetup.exe: the app, a small Python of its own and the packages in one file.
Needs nothing but the .venv from install.ps1 and the C# compiler that every Windows has.   .venv\\Scripts\\python setup\\build.py"""
import io, os, py_compile, subprocess, sys, tempfile, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY, PKG = Path(sys.base_prefix), ROOT / '.venv/Lib/site-packages'
APP = ('island.py', 'agents.py', 'chatbox.py', 'claude_link.py', 'extras.py', 'island.ico', 'shortcut.ps1', 'uninstall.ps1',
       'Start Island.bat', 'LICENSE', 'README.md')
NOT = {'test', 'idlelib', 'tkinter', 'ensurepip', 'lib2to3', 'turtledemo', 'site-packages', '__pycache__', 'venv', 'pydoc_data', 'turtle.py'}
DLLS = ('_asyncio _bz2 _ctypes _decimal _hashlib _lzma _multiprocessing _overlapped _queue _socket _ssl _uuid _wmi select unicodedata winsound').split()
QT = ('__init__.py', '_config.py', '_git_pyside_version.py', 'QtCore.pyd', 'QtGui.pyd', 'QtWidgets.pyd', 'pyside6.abi3.dll', 'Qt6Core.dll', 'Qt6Gui.dll',
      'Qt6Widgets.dll', 'Qt6Svg.dll', 'msvcp140*.dll', 'vcruntime140*.dll', 'concrt140.dll', 'plugins/platforms/qwindows.dll', 'plugins/styles/*.dll', 'plugins/imageformats/*.dll')

files = {name: (ROOT / name).read_bytes() for name in APP}


def add(src, to):
    files[to] = src.read_bytes()


# Python: where the app and its shortcuts look for it. The ._pth file makes it blind to any other Python on the PC
S = '.venv/Scripts/'
v = f'python{sys.version_info[0]}{sys.version_info[1]}'
for name in ('python.exe', 'pythonw.exe', 'python3.dll', f'{v}.dll', 'vcruntime140.dll', 'vcruntime140_1.dll'):
    add(PY / name, S + name)
for p in [*(PY / f'DLLs/{d}.pyd' for d in DLLS), *(PY / 'DLLs').glob('lib[cfs]*.dll')]:
    add(p, S + p.name)
files[S + f'{v}._pth'] = f'{v}.zip\n.\n..\\Lib\\site-packages\n..\\..\n'.encode()
lib = io.BytesIO()
with zipfile.ZipFile(lib, 'w', zipfile.ZIP_STORED) as z, tempfile.TemporaryDirectory() as tmp:
    for p in sorted((PY / 'Lib').rglob('*.py')):
        rel = p.relative_to(PY / 'Lib')
        if not NOT & set(rel.parts):  # dfile: without it every file would carry the path on this PC
            z.write(py_compile.compile(str(p), str(Path(tmp, 'x.pyc')), dfile=rel.as_posix(), doraise=True,
                                       invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH), rel.as_posix() + 'c')
files[S + f'{v}.zip'] = lib.getvalue()

# the packages, of Qt only what the island loads
P = '.venv/Lib/site-packages/'
for pattern in QT:
    found = list((PKG / 'PySide6').glob(pattern))
    assert found or '*' in pattern or 'concrt' in pattern, pattern
    for p in found:
        add(p, P + p.relative_to(PKG).as_posix())
for folder in ('shiboken6', 'psutil', 'winrt', *(d.name for d in PKG.glob('*.dist-info'))):
    for p in (PKG / folder).rglob('*'):
        if p.is_file() and '__pycache__' not in p.parts and p.suffix not in ('.pyi', '.h', '.hpp', '.lib') and p.name != 'direct_url.json':
            add(p, P + p.relative_to(PKG).as_posix())
add(PKG / 'typing_extensions.py', P + 'typing_extensions.py')
add(PY / 'LICENSE.txt', 'licenses/Python.txt')
for p in (ROOT / 'setup/licenses').iterdir():  # Qt and PySide6 are LGPL 3: its text has to come with them
    add(p, f'licenses/{p.name}')

home = str(Path.home()).lower()
for name, data in files.items():
    low = data.lower()
    assert not any(h in low for h in (home.encode(), home.replace('\\', '/').encode(), home.encode('utf-16-le'))), f'{name} names a folder of this PC'

out = ROOT / 'dist'
out.mkdir(exist_ok=True)
# zip only holds the files together; Windows' own cab format packs a fifth smaller, which keeps the exe under the 25 MB per file of free hosts
with zipfile.ZipFile(out / 'app.zip', 'w', zipfile.ZIP_STORED) as z:
    for name in sorted(files):
        z.writestr(zipfile.ZipInfo(name), files[name])
subprocess.run(['makecab', '/D', 'CompressionType=LZX', '/D', 'CompressionMemory=21', str(out / 'app.zip'), str(out / 'app.cab')], check=True, stdout=subprocess.DEVNULL)
exe = out / 'DynamicIslandSetup.exe'
refs = ('System.Management', 'System.IO.Compression', 'System.IO.Compression.FileSystem', 'System.Windows.Forms', 'System.Drawing')
subprocess.run([os.environ['WINDIR'] + r'\Microsoft.NET\Framework64\v4.0.30319\csc.exe', '/nologo', '/target:winexe', '/platform:x64', '/optimize', '/debug-',
                f'/out:{exe}', f'/win32icon:{ROOT / "island.ico"}', f'/win32manifest:{ROOT / "setup/app.manifest"}', f'/resource:{out / "app.cab"},app.cab',
                *(f'/r:{r}.dll' for r in refs), str(ROOT / 'setup/setup.cs')], check=True)
(out / 'app.zip').unlink(); (out / 'app.cab').unlink()
print(f'{exe}  {exe.stat().st_size / 2**20:.1f} MB, {sum(map(len, files.values())) / 2**20:.0f} MB installed, {len(files)} files')
