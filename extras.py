"""Small Windows helpers for the island: who is using the mic or camera, synced lyrics, bringing an app to the front, file icons.

Self-check:  python extras.py
"""
import bisect, ctypes, ctypes.wintypes as wt, json, re, urllib.parse, urllib.request, uuid, winreg

import psutil

CONSENT = r'Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore'
STAMP = re.compile(r'\[(\d+):(\d+(?:\.\d+)?)\]')
u32 = ctypes.windll.user32


def app_name(key):
    """Registry name -> readable name: 'C:#Program Files#...#chrome.exe' or 'Microsoft.WindowsCamera_8wekyb3d8bbwe'."""
    name = key.split('#')[-1].removesuffix('.exe') if '#' in key else key.split('_')[0].split('.')[-1]
    return name[:1].upper() + name[1:]


def in_use(what):
    """Apps using the 'microphone' or 'webcam' now. Windows keeps LastUsedTimeStop at 0 for as long as they do."""
    keys = []

    def walk(path):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                names = [winreg.EnumKey(key, i) for i in range(winreg.QueryInfoKey(key)[0])]
        except OSError:
            return
        for n in names:
            if n == 'NonPackaged':
                walk(f'{path}\\{n}')
                continue
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, f'{path}\\{n}') as k:
                    if winreg.QueryValueEx(k, 'LastUsedTimeStop')[0] == 0 and winreg.QueryValueEx(k, 'LastUsedTimeStart')[0]:
                        keys.append(n)
            except OSError:
                pass
    walk(f'{CONSENT}\\{what}')
    if any('#' in k for k in keys):  # an app that crashed while recording keeps its 0 for ever
        running = {(p.info['name'] or '').lower() for p in psutil.process_iter(['name'])}
        keys = [k for k in keys if '#' not in k or k.split('#')[-1].lower() in running]
    return sorted({app_name(k) for k in keys})


def lrc(s):
    """Synced lyrics file -> [(second, words)]."""
    out = []
    for ln in s.splitlines():
        words = STAMP.sub('', ln).strip()
        out += [(int(m) * 60 + float(sec), words) for m, sec in STAMP.findall(ln)]
    return sorted(out)


def line_at(lines, pos):
    """The (second, words) being sung at this moment."""
    i = bisect.bisect_right(lines, pos, key=lambda ln: ln[0]) - 1
    return lines[i] if i >= 0 else (0.0, '')


def find_lyrics(title, artist, dur):
    """Look the song up on lrclib.net (free, no account). Only sends the title and artist."""
    q = urllib.parse.urlencode({'track_name': title, 'artist_name': artist})
    req = urllib.request.Request(f'https://lrclib.net/api/search?{q}', headers={'User-Agent': 'windows-island'})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            hits = [h for h in json.load(r) if h.get('syncedLyrics') and abs((h.get('duration') or 0) - dur) <= 4]
        return lrc(min(hits, key=lambda h: abs(h['duration'] - dur))['syncedLyrics']) if hits else []
    except (OSError, ValueError, TypeError, AttributeError):
        return []


SCRIPTED = {'exec', 'e', '-p', '--print', '--prompt', '-z', '--oneshot'}  # how agents are told to do one job without a chat


def host(port, who):
    """(names of the programs above the hook that is calling from this port, True if a script runs the agent and nobody chats with it)"""
    names, alone = set(), False
    try:
        pid = next(c.pid for c in psutil.net_connections('tcp4') if c.pid and c.laddr and c.laddr.port == port)
        for p in [(me := psutil.Process(pid)), *me.parents()]:
            name = p.name().lower()
            if name in ('explorer.exe', 'svchost.exe', 'services.exe'):
                break
            names.add(name)
            args = p.cmdline()
            if any({'antigravity': 'agy'}.get(who, who) in re.split(r'[\\/]', a.lower())[-1] or f'{who}-' in a.lower() for a in args[:2]):
                alone = alone or not SCRIPTED.isdisjoint(args[1:])
    except (StopIteration, OSError, psutil.Error):
        pass
    return names - {'curl.exe'}, alone


def jump(exes):
    """Bring the most recently used window of one of these programs to the front."""
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def look(h, _):  # windows come front to back
        if u32.IsWindowVisible(h) and u32.GetWindowTextLengthW(h):
            pid = wt.DWORD()
            u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
            try:
                if psutil.Process(pid.value).name().lower() in exes:
                    found.append(h)
            except psutil.Error:
                pass
        return not found
    u32.EnumWindows(look, 0)
    if found:
        h = wt.HWND(found[0])
        if u32.IsIconic(h):
            u32.ShowWindow(h, 9)  # restore
        u32.SetForegroundWindow(h)
    return bool(found)


def give_back(limit=70 * 2**20):
    """Hand Windows the memory that only starting up, a chat or a file icon needed. What is used again comes back by itself."""
    if psutil.Process().memory_info().rss > limit:
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = wt.HANDLE
        k32.SetProcessWorkingSetSize(wt.HANDLE(k32.GetCurrentProcess()), ctypes.c_size_t(-1), ctypes.c_size_t(-1))


class FileInfo(ctypes.Structure):
    _fields_ = [('hIcon', wt.HICON), ('iIcon', ctypes.c_int), ('attributes', wt.DWORD), ('name', wt.WCHAR * 260), ('type', wt.WCHAR * 80)]


def file_icon(path):
    """The 48 px icon Windows shows for a file, as a handle to destroy after use. Qt's own way loads 7 MB more of Explorer."""
    shell, comctl, info, images = ctypes.windll.shell32, ctypes.windll.comctl32, FileInfo(), ctypes.c_void_p()
    shell.SHGetFileInfoW(path, 0, ctypes.byref(info), ctypes.sizeof(info), 0x4000)  # its number in Windows' list of icons
    shell.SHGetImageList(2, uuid.UUID('46EB5926-582E-4017-9FDF-E8998DAA0950').bytes_le, ctypes.byref(images))
    comctl.ImageList_GetIcon.restype = wt.HICON
    return comctl.ImageList_GetIcon(images, info.iIcon, 1)


def selftest():
    assert app_name('C:#Program Files#Google#chrome.exe') == 'Chrome'
    assert app_name('Microsoft.WindowsCamera_8wekyb3d8bbwe') == 'WindowsCamera'
    lines = lrc('[ti:x]\n[00:10.50]one\n[01:02.00][00:05.00]two\n[00:20.00]\nno stamp')
    assert lines == [(5.0, 'two'), (10.5, 'one'), (20.0, ''), (62.0, 'two')], lines
    assert line_at(lines, 4)[1] == '' and line_at(lines, 10.5) == (10.5, 'one') and line_at(lines, 999)[1] == 'two'
    assert line_at([], 3) == (0.0, '')
    assert isinstance(in_use('microphone'), list) and in_use('no such thing') == []
    assert jump({'no-such-program.exe'}) is False
    assert u32.DestroyIcon(wt.HICON(file_icon(__file__)))
    before = psutil.Process().memory_info().rss; give_back(0); assert psutil.Process().memory_info().rss < before / 2
    print('extras ok')


if __name__ == '__main__':
    selftest()
