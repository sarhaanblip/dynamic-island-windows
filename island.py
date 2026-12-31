"""Dynamic Island for Windows + AI status traffic lights.

Run:  pythonw island.py        Self-check:  python island.py --selftest
AI agents report through their hooks, which the island adds by itself: claude_link.py for Claude Code, agents.py for the others.
Anything else can use GET http://127.0.0.1:47823/set/<source>/<working|attention|done|idle|end>
"""
import sys, os, re, json, time, math, asyncio, faulthandler, threading, select, socket, subprocess, urllib.request, winreg, winsound, ctypes, ctypes.wintypes as wt
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import agents, claude_link, extras
from claude_link import PORT, QUESTION_TOOLS

PRI = {'idle': 0, 'done': 1, 'working': 2, 'attention': 3}
COL_HEX = {'attention': '#ff5f57', 'working': '#febc2e', 'done': '#28c840'}
NAMES = {'chatgpt': 'ChatGPT', **{key: a.name for key, a in agents.AGENTS.items()}}
HEUR_APPS = {'chatgpt': 'chatgpt.exe', 'antigravity': 'antigravity.exe'}  # a guess from the CPU until their hooks speak up
HOOKED = {'chatgpt': 'codex', 'antigravity': 'antigravity'}  # app -> the agent in it that has hooks
ASK_WORDS = re.compile(r'approv|permission|review|confirm|waiting|input|accept|allow', re.I)


def label(src):
    k = src.split(':')[0]
    return NAMES.get(k, k.title())


class AIState:
    """Per-source state. Pure logic (no Qt) so it can be self-tested."""
    def __init__(self, on_alert=lambda lbl, st, detail: None):
        self.src = {}            # source -> [state, last_update, state_since, what it is doing]
        self.on_alert = on_alert

    def set(self, src, st, now=None, detail='', quiet=False):
        now = now or time.time()
        prev = self.src.get(src, ['idle', now, now, ''])
        if st == 'end':
            self.src.pop(src, None)
            return
        self.src[src] = [st, now, prev[2] if prev[0] == st else now, detail]
        if st != prev[0] and st in ('attention', 'done') and not quiet:
            self.on_alert(label(src), st, detail)

    def rows(self):
        """One row per AI app: [name, most urgent state, sessions in that state, since, newest detail]."""
        out = {}
        for s, (st, upd, since, detail) in self.src.items():
            k, r = label(s), out.get(label(s))
            if not r or PRI[st] > PRI[r[0]]:
                out[k] = [st, 1, since, detail, upd]
            elif st == r[0]:
                r[1] += 1; r[2] = min(r[2], since)
                if upd > r[4]:
                    r[3], r[4] = detail, upd
        return sorted(([k] + v[:4] for k, v in out.items()), key=lambda r: -PRI[r[1]])

    def ack(self, key, now=None):
        """User switched to the window of that AI, or of one chat: its green 'done' goes back to grey."""
        now = now or time.time()
        for s, v in self.src.items():
            if key in (s, s.split(':')[0]) and v[0] == 'done' and now - v[2] > 2:
                v[0], v[2] = 'idle', now

    def expire(self, now=None):
        now = now or time.time()
        for s, v in list(self.src.items()):
            if v[0] == 'done' and now - v[1] > 600:
                v[0] = 'idle'
            # an agent that was killed sends no hook, so its light times out
            elif v[0] == 'working' and ':' in s and now - v[1] > 1800:
                v[0] = 'idle'
            elif v[0] == 'idle' and ':' in s and now - v[1] > 7200:
                del self.src[s]

    def top(self):
        best = ('idle', '')
        for s, v in self.src.items():
            if PRI[v[0]] > PRI[best[0]]:
                best = (v[0], label(s))
        return best


BROWSERS = {'Google Chrome', 'Microsoft Edge', 'Brave', 'Opera', 'Firefox'}
JUNK = re.compile(r'^you have unseen notifications\.?$', re.I)
SENDER = re.compile(r'^([^:\n]{1,40}):\s+(.+)$', re.S)


def parse_toast(app, texts):
    """Toast texts -> {'app','title','body','icon'}; None for junk. Browser toasts are named after the site
    (first line, e.g. 'Instagram'); 'name: message' bodies put the sender in the title."""
    texts = [t for t in texts if t and t.strip()]
    if app in BROWSERS and texts:
        app, texts = texts[0], texts[1:]
    if not texts:
        return {'app': app, 'title': app, 'body': '', 'icon': None}
    body = ' '.join(texts[1:])
    if len(texts) == 1:  # only a message: try 'sender: msg', else the message is the headline
        m = SENDER.match(texts[0])
        title, body = (m.group(1), m.group(2)) if m else (texts[0], '')
    else:
        title = texts[0]
    if JUNK.match(title) or JUNK.match(body):
        return None
    return {'app': app, 'title': title, 'body': body, 'icon': None}


def wrap(s, width, measure):
    """Break text into (line, first two characters of its original line) that fit, losing nothing."""
    out = []
    for ln in s.split('\n'):
        cur, w = '', 0
        for c in ln:
            cw = measure(c)
            if cur and w + cw > width:
                out.append((cur, ln[:2])); cur, w = '', 0
            cur += c; w += cw
        out.append((cur, ln[:2]))
    return out


def selftest():
    assert wrap('+ abcd\n\nx', 3, len) == [('+ a', '+ '), ('bcd', '+ '), ('', ''), ('x', 'x')]
    assert parse_toast('Google Chrome', ['Instagram', 'hi']) == {'app': 'Instagram', 'title': 'hi', 'body': '', 'icon': None}
    assert parse_toast('Google Chrome', ['Instagram', 'rahul_07: yo check']) == \
        {'app': 'Instagram', 'title': 'rahul_07', 'body': 'yo check', 'icon': None}
    assert parse_toast('Google Chrome', ['Instagram', 'You have unseen notifications.']) is None
    assert parse_toast('Phone Link', ['rahul_07', 'yo check'])['title'] == 'rahul_07'
    assert parse_toast('WhatsApp', ['Mom', 'call me', 'now'])['body'] == 'call me now'
    alerts = []
    a = AIState(lambda l, s, d: alerts.append((l, s)))
    assert a.top() == ('idle', '')
    a.set('claude:aa', 'working'); a.set('chatgpt', 'done')
    assert a.top() == ('working', 'Claude')
    a.set('claude:bb', 'attention')
    assert a.top() == ('attention', 'Claude') and alerts[-1] == ('Claude', 'attention')
    a.set('claude:bb', 'attention'); assert len(alerts) == 2  # no repeat alert
    a.set('claude:bb', 'end'); a.set('claude:aa', 'done')
    assert a.top() == ('done', 'ChatGPT') or a.top()[0] == 'done'
    a.expire(time.time() + 601); assert a.top() == ('idle', '')
    b = AIState()
    b.set('claude:1', 'working', 100); b.set('claude:2', 'working', 50); b.set('chatgpt', 'done', 100)
    b.set('claude:1', 'working', 120, 'Editing x.py')  # same state again keeps its start time
    assert b.rows() == [['Claude', 'working', 2, 50, 'Editing x.py'], ['ChatGPT', 'done', 1, 100, '']], b.rows()
    b.ack('chatgpt', 101); assert b.rows()[1][1] == 'done'   # too soon to count as seen
    b.ack('chatgpt', 103); assert b.rows()[1][1] == 'idle'
    print('selftest ok')


def autostart(on=None):
    """Start with Windows: True / False changes it, None only looks. Returns whether it is on.
    A link in the Startup folder, because an AI app that runs the installer may write to a registry copy that Windows never reads."""
    here = Path(__file__).resolve().parent
    link = Path(os.environ['APPDATA'], r'Microsoft\Windows\Start Menu\Programs\Startup\Dynamic Island.lnk')
    if on and not (link.exists() and str(here / '.venv').encode('utf-16-le') in link.read_bytes()):
        subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(here / 'shortcut.ps1'), 'Startup'],
                       creationflags=subprocess.CREATE_NO_WINDOW)
    if on is False:
        link.unlink(missing_ok=True)
    try:  # older versions used the registry
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Run', 0, winreg.KEY_WRITE) as key:
            winreg.DeleteValue(key, 'DynamicIsland')
    except OSError:
        pass
    return link.exists()


def remove():
    """For uninstall.ps1: out of every agent's settings and out of the Startup folder. An error ends it with a code, so nothing is deleted then."""
    for key, a in agents.AGENTS.items():
        if agents.place(key, a)[0].exists():
            agents.connect(key, False)
    autostart(False)


if __name__ == '__main__' and len(sys.argv) > 1:
    {'--selftest': selftest, '--autostart': lambda: autostart(True), '--remove': remove}[sys.argv[1]]()
    sys.exit()

import psutil
from PySide6.QtCore import (Qt, QObject, Signal, QTimer, QRect, QRectF, QPointF, QPoint, QSettings, QMimeData, QSize, QUrl,
                            QVariantAnimation, QEasingCurve)
from PySide6.QtGui import (QPainter, QColor, QPainterPath, QFont, QFontMetrics, QImage, QPixmap, QBrush, QDesktopServices, QDrag, QImageReader,
                           QCursor, QIcon, QRadialGradient, QPen, QGuiApplication)
from PySide6.QtWidgets import QApplication, QWidget, QSystemTrayIcon, QMenu
from winrt.windows.ui.notifications.management import UserNotificationListener, UserNotificationListenerAccessStatus
from winrt.windows.ui.notifications import NotificationKinds, KnownNotificationBindings
from winrt.windows.media.control import (GlobalSystemMediaTransportControlsSessionManager as MediaManager,
                                         GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlayStatus)
from winrt.windows.storage.streams import Buffer, InputStreamOptions
from winrt.windows.foundation import Size

from chatbox import ChatBox, Talk, plain, shimmer

u32 = ctypes.windll.user32
u32.GetForegroundWindow.restype = wt.HWND
FOCUS_APPS = {'claude': {'code.exe', 'cursor.exe'}, 'codex': {'chatgpt.exe'}}  # where an agent often runs, besides a program of its own name
HOSTS = {}  # chat -> (the programs its agent runs in, True if a script runs it and nobody chats with it)


def homes(src):
    """The programs whose window can show this chat, the certain ones first."""
    who = src.split(':')[0]
    return HOSTS.get(src, (set(), False))[0], FOCUS_APPS.get(who, set()) | {who + '.exe', 'windowsterminal.exe'}


def foreground_exe():
    pid = wt.DWORD()
    u32.GetWindowThreadProcessId(u32.GetForegroundWindow(), ctypes.byref(pid))
    try:
        return psutil.Process(pid.value).name().lower()
    except psutil.Error:
        return ''


def screen_state():
    """What fills the screen: 2 an app like a film, 3 a game, 4 a presentation."""
    st = ctypes.c_int()
    ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(st))
    return st.value


def C(hexs, a=255):
    c = QColor(hexs); c.setAlpha(a); return c


# Qt's other way to read fonts opens every font on the PC for one missing letter, which costs 46 MB
QT_ARGS = ['', '-platform', 'windows:fontengine=gdi']
UI_FONT, ICON_FONT = ['Segoe UI Variable Display', 'Segoe UI'], ['Segoe Fluent Icons', 'Segoe MDL2 Assets']  # Windows 11, Windows 10


def font(px, bold=False):
    f = QFont(UI_FONT); f.setPixelSize(px)
    f.setWeight(QFont.Bold if bold else QFont.Normal)
    return f


# ---------------- background: WinRT pollers + local HTTP ----------------

class Bridge(QObject):
    notif = Signal(object)
    media = Signal(object)
    ai = Signal(str, str, str)
    ask = Signal(object)             # an Ask that needs a click
    ask_over = Signal(object, bool)  # it ended without one; True = answered in the agent's own window
    stop = Signal(object)            # a Stop: an agent finished its turn and takes a reply
    stop_over = Signal(object)       # it doesn't any more


class Ask:
    """Something an agent waits for. Its HTTP thread waits on .done while the card is on screen."""
    def __init__(self, d, qs=None):
        self.src = claude_link.source(d)
        self.qs, self.answers = qs, {}  # Claude's own questions; None = a permission request
        self.alone = bool(qs) or d['agent'] != 'claude'  # its own window shows nothing until we let go of it
        self.card = {'title': 'Has a question'} if qs else claude_link.card(d)
        self.where = str(d.get('cwd') or Path.home())
        self.card['where'] = claude_link.chat_name(d.get('transcript_path')) or self.card.get('where', '')
        self.diff = d.get('tool_name') in ('Edit', 'Write')
        self.decision, self.done = None, threading.Event()

    @property
    def q(self):
        """The question on screen now."""
        return self.qs[min(len(self.answers), len(self.qs) - 1)]


class Stop:
    """An agent finished its turn. Its hook waits on .done; a reply goes on in the same chat."""
    def __init__(self, d):
        self.src = claude_link.source(d)
        self.holds = d['agent'] != 'claude'  # Claude's hook waits in the background, the others can't stop until we let go
        self.text = claude_link.visible(d.get('last_assistant_message') or '').strip()
        self.reply, self.done = '', threading.Event()


async def read_ref(ref):
    s = await ref.open_read_async()
    buf = Buffer(s.size)
    buf = await s.read_async(buf, s.size, InputStreamOptions.READ_AHEAD)
    return bytes(buf)


def notif_stamp():
    """Changes whenever Windows gets or loses a notification."""
    folder = Path(os.environ.get('LOCALAPPDATA', '')) / 'Microsoft/Windows/Notifications'
    try:
        return [(f.stat().st_mtime_ns, f.stat().st_size) for f in folder.glob('wpndatabase.db*')]
    except OSError:
        return []


async def notif_loop(bridge):
    lst = UserNotificationListener.current
    warned = False
    # keep retrying: access is denied while Windows notifications are switched off, and the user may turn them on later
    while await lst.request_access_async() != UserNotificationListenerAccessStatus.ALLOWED:
        if not warned:
            warned = True
            bridge.notif.emit({'app': 'Dynamic Island', 'title': 'Windows notifications are off',
                               'body': 'Settings > System > Notifications', 'icon': None})
        await asyncio.sleep(5)
    seen, logos, last, checked, ask = None, {}, None, 0.0, 0
    while True:
        # asking Windows for the list is slow for Windows too, so only ask when its database changed (or every 15 s to be safe)
        stamp, now = notif_stamp(), time.monotonic()
        if stamp != last or now - checked > 15:
            last, checked, ask = stamp, now, 2  # twice: the database can be a moment ahead of the list
        if not ask:
            await asyncio.sleep(0.4)
            continue
        ask -= 1
        try:
            ns = list(await lst.get_notifications_async(NotificationKinds.TOAST))
            if seen is not None:
                for n in ns:
                    if n.id in seen:
                        continue
                    try:
                        info = n.app_info.display_info
                        b = n.notification.visual.get_binding(KnownNotificationBindings.toast_generic)
                        d = parse_toast(info.display_name, [t.text for t in b.get_text_elements()] if b else [])
                        if not d:
                            continue
                        if d['app'] == info.display_name:  # a website's toast gets a letter tile, not the browser logo
                            if info.display_name not in logos:
                                try:
                                    logos[info.display_name] = await read_ref(info.get_logo(Size(64, 64)))
                                except Exception:
                                    logos[info.display_name] = None
                            d['icon'] = logos[info.display_name]
                        bridge.notif.emit(d)
                    except Exception:
                        pass
            seen = {n.id for n in ns}
        except Exception:
            pass
        # shortcut: polling, because the NotificationChanged event needs a packaged (MSIX) app
        await asyncio.sleep(0.4)


async def media_loop(bridge):
    mgr = await MediaManager.request_async()
    key, art = None, None
    while True:
        try:
            s = mgr.get_current_session()
            if not s:
                bridge.media.emit(None)
            else:
                pr = await s.try_get_media_properties_async()
                if (pr.title, pr.artist) != key or (art is None and pr.thumbnail):
                    key, art = (pr.title, pr.artist), None
                    if pr.thumbnail:
                        try:
                            art = await read_ref(pr.thumbnail)
                        except Exception:
                            pass
                playing = s.get_playback_info().playback_status == PlayStatus.PLAYING
                tl = s.get_timeline_properties()
                dur, pos = tl.end_time.total_seconds(), tl.position.total_seconds()
                if playing and dur:
                    try:
                        pos += (datetime.now(timezone.utc) - tl.last_updated_time).total_seconds()
                    except Exception:
                        pass
                app = s.source_app_user_model_id.split('!')[0].removesuffix('.exe')
                PLAYER[:] = [s]
                bridge.media.emit({'title': pr.title or 'Unknown', 'artist': pr.artist or '', 'app': app,
                                   'playing': playing, 'pos': max(0, min(pos, dur)), 'dur': dur, 'art': art})
        except Exception:
            pass
        await asyncio.sleep(0.5)


LOOP = asyncio.new_event_loop()
STATE_REF = []  # the AIState, for the /status debug endpoint
RECORDS = {}    # chat -> (its folder, its record of the chat: a file, or what the island heard itself)
PLAYER = []     # the media session; it never leaves this loop's thread, Windows wants it freed where it was made


def media_cmd(name):
    async def go():
        try:
            await getattr(PLAYER[0], name)()
        except Exception:
            pass
    LOOP.call_soon_threadsafe(lambda: asyncio.ensure_future(go()))


class Server(ThreadingHTTPServer):
    allow_reuse_address = False  # on Windows, True lets a second island start on the same port


def http_handler(bridge):
    class H(BaseHTTPRequestHandler):
        def reply(self, code, body=b''):
            self.send_response(code)
            if body:
                self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body))); self.end_headers()
            self.wfile.write(body)

        def from_this_pc(self):
            """Web pages can reach 127.0.0.1 too, but their browser always gives them away in one of these headers."""
            h, port = self.headers, self.server.server_port
            return (h.get('Host') in (f'127.0.0.1:{port}', f'localhost:{port}') and not h.get('Origin')
                    and h.get('Sec-Fetch-Site', 'none') == 'none')

        def gone(self):
            """The agent hung up: the question was answered in its own window, or it was closed."""
            try:
                return bool(select.select([self.connection], [], [], 0)[0]
                            and not self.connection.recv(1, socket.MSG_PEEK))
            except OSError:
                return True

        def do_GET(self):
            if not self.from_this_pc():
                return self.reply(403)
            if self.path == '/status':  # debug: what the lights currently know
                return self.reply(200, json.dumps(STATE_REF[0].src if STATE_REF else {}).encode())
            if self.path == '/here':  # somebody started the island a second time
                bridge.notif.emit({'app': 'Dynamic Island', 'title': "I'm already here", 'body': 'My settings: right-click my icon near the clock', 'icon': None})
                return self.reply(200)
            p = self.path.strip('/').split('/')
            ok = (len(p) == 3 and p[0] == 'set' and re.fullmatch(r'[\w:.-]{1,40}', p[1])
                  and (p[2] in PRI or p[2] == 'end'))
            if ok:
                bridge.ai.emit(p[1], p[2], '')
            self.reply(200 if ok else 404)

        def do_POST(self):
            n = self.headers.get('Content-Length', '')
            if not self.from_this_pc() or self.headers.get('X-Island') != '1':
                return self.reply(403)
            if not n.isdigit() or int(n) > 50_000_000:
                return self.reply(413)
            try:
                d = json.loads(self.rfile.read(int(n)))
            except ValueError:
                return self.reply(400)
            if not isinstance(d, dict):
                return self.reply(400)
            m = re.fullmatch(r'/agent/([a-z0-9-]{1,20})/(hook|stop|permission)', self.path)
            who, kind = m.groups() if m else ('claude', self.path[1:])
            if who != 'claude':
                d = agents.translate(who, d)
            d['agent'], src = who, claude_link.source({**d, 'agent': who})
            if d.get('session_id'):
                RECORDS[src] = str(d.get('cwd') or Path.home()), str(d.get('transcript_path') or '') if who == 'claude' else agents.LOG.setdefault(src, [])
                if src not in HOSTS:
                    HOSTS[src] = extras.host(self.client_address[1], who)
            quiet = b'' if who == 'claude' else agents.reply(who, '')
            if kind == 'hook' or (kind == 'stop' and who != 'claude' and HOSTS.get(src, (0, 0))[1]):
                ev, last = claude_link.read_event(d), claude_link.asks(d.get('last_assistant_message'))
                if ev and ev[1] == 'done' and who != 'claude':  # this one can't take a reply
                    ev = (src, 'idle', '') if HOSTS.get(src, (0, 0))[1] else (src, 'attention', last) if last else ev
                if ev:
                    bridge.ai.emit(*ev)
                self.reply(200, quiet)
            elif kind == 'permission':
                # questions and plans need a real answer, so they are never Allow / Deny
                self.wait(None if d.get('tool_name') in QUESTION_TOOLS else Ask(d), d)
            elif kind == 'question':
                qs = claude_link.questions(d.get('tool_input'))
                self.wait(Ask(d, qs) if qs else None, d)
            elif kind == 'stop':
                stop = Stop(d)
                bridge.stop.emit(stop)
                while not stop.done.wait(0.5):
                    if self.gone():
                        return bridge.stop_over.emit(stop)
                if who != 'claude':
                    agents.hear(agents.LOG.setdefault(src, []), 'me', stop.reply)
                self.reply(200, stop.reply.encode() if who == 'claude' else agents.reply(who, stop.reply))
            else:
                self.reply(404)

        def wait(self, ask, d):
            if not ask:
                return self.reply(200)  # no decision: the agent asks in its own window
            end = time.monotonic() + agents.WAIT
            bridge.ask.emit(ask)
            while not ask.done.wait(0.3):
                gone = self.gone()
                if gone or time.monotonic() > end:
                    bridge.ask_over.emit(ask, gone)
                    return None if gone else self.reply(200)
            self.reply(200, claude_link.reply(d['tool_input'], ask.decision) if ask.qs else claude_link.answer(ask.decision))

        def log_message(self, *a):
            pass
    return H


# ---------------- AI status (Qt side) ----------------

class AI(QObject):
    changed = Signal()
    alert = Signal(str, str, str)

    def __init__(self):
        super().__init__()
        self.state = AIState(lambda l, s, d: self.alert.emit(l, s, d))
        STATE_REF[:] = [self.state]
        self.procs = {}    # pid -> (app, Process)
        self.hi_lo = {}    # app -> [high_ticks, low_ticks]
        self.scan_t = 0
        t = QTimer(self); t.setInterval(1000); t.timeout.connect(self.tick); t.start()
        self._t = t

    def set(self, src, st, detail='', quiet=False):
        self.state.set(src, st, detail=detail, quiet=quiet); self.changed.emit()

    def top(self):
        return self.state.top()

    def from_notification(self, app_name, text):
        for k in HEUR_APPS:
            if k in app_name.lower():
                self.set(k, 'attention' if ASK_WORDS.search(text) else 'done')

    def tick(self):
        now = time.time()
        if now - self.scan_t > 5:
            self.scan_t = now
            alive = {}
            for p in psutil.process_iter(['name']):
                nm = (p.info['name'] or '').lower()
                for app, exe in HEUR_APPS.items():
                    if nm == exe:
                        alive[p.pid] = self.procs.get(p.pid) or (app, p)
            self.procs = alive
        cpu = {}
        for pid, (app, p) in list(self.procs.items()):
            try:
                cpu[app] = cpu.get(app, 0) + p.cpu_percent(None)
            except psutil.Error:
                self.procs.pop(pid, None)
        spoke = {s.split(':')[0] for s in self.state.src if ':' in s}
        for app in HEUR_APPS:
            st = self.state.src.get(app)
            if HOOKED[app] in spoke:
                continue
            if app not in cpu:
                if st:
                    self.state.set(app, 'end')
                continue
            # shortcut: "working" = app tree >30% of one core for 3s, "done" = <8% for 5s after; its hooks take over once they run
            h = self.hi_lo.setdefault(app, [0, 0])
            c = cpu[app]
            h[0], h[1] = (h[0] + 1, 0) if c > 30 else (0, h[1] + 1 if c < 8 else 0)
            cur = st[0] if st else None
            if h[0] >= 3:
                if cur != 'working':
                    self.state.set(app, 'working')
                self.state.src[app][1] = now
            elif h[1] >= 5 and cur == 'working':
                self.state.set(app, 'done')
            elif cur is None:
                self.state.set(app, 'idle')
        fg = foreground_exe()
        for src in self.state.src:
            if any(fg in exes for exes in homes(src)):
                self.state.ack(src, now)
        self.state.expire(now)
        self.changed.emit()


def draw_dot(p, c, rad, col, pulse=1.0):
    g = QRadialGradient(c, rad * 3)
    g.setColorAt(0, C(col, int(140 * pulse))); g.setColorAt(1, C(col, 0))
    p.setPen(Qt.NoPen); p.setBrush(g); p.drawEllipse(c, rad * 3, rad * 3)
    p.setBrush(C(col)); p.drawEllipse(c, rad, rad)


def pulse_val(st):
    return 0.55 + 0.45 * math.sin(time.monotonic() * 4) if st in ('working', 'attention') else 1.0


def rounded_pixmap(p, rect, pm, rad):
    p.save()
    path = QPainterPath(); path.addRoundedRect(rect, rad, rad)
    p.setClipPath(path, Qt.IntersectClip)
    p.drawPixmap(rect, pm, QRectF(pm.rect()))
    p.restore()


def text(p, rect, s, px, col, bold=False, align=Qt.AlignLeft | Qt.AlignVCenter):
    f = font(px, bold); p.setFont(f); p.setPen(col)
    p.drawText(rect, align, QFontMetrics(f).elidedText(s, Qt.ElideRight, int(rect.width())))


def code_font():
    f = QFont(); f.setFamilies(['Cascadia Mono', 'Consolas']); f.setPixelSize(12)
    return f


def file_icon(path):
    """A small picture of an image file, else the icon Windows shows for it."""
    rd = QImageReader(path)
    if rd.canRead():
        rd.setAutoTransform(True)
        size = rd.size().scaled(QSize(96, 96), Qt.KeepAspectRatio)
        rd.setScaledSize(size)
        pm = QPixmap.fromImage(rd.read())
        if not pm.isNull():
            return pm
    icon = extras.file_icon(path)
    pm = QPixmap.fromImage(QImage.fromHICON(icon)) if icon else QPixmap()
    u32.DestroyIcon(wt.HICON(icon))
    return pm


def fmt(s):
    return f'{int(s // 60)}:{int(s % 60):02d}'


def age(s):
    return f'{int(s)}s' if s < 60 else f'{int(s // 60)}m' if s < 3600 else f'{int(s // 3600)}h {int(s % 3600 // 60)}m'


# ---------------- the island ----------------

# 'h' = normal pill at the top / anywhere; 'v' = docked on the left or right edge, tall (9:16 when expanded)
SIZES = {'h': {'idle': (126, 37), 'media': (250, 37), 'notif': (400, 84), 'expanded': (400, 184),
               'live': (290, 37), 'timer': (150, 37), 'flash': (280, 37), 'drop': (300, 92)},
         'v': {'idle': (37, 126), 'media': (37, 200), 'notif': (236, 184), 'expanded': (236, 420),
               'live': (37, 126), 'timer': (37, 126), 'flash': (200, 60), 'drop': (200, 120)}}
WIN = {'h': (580, 470), 'v': (400, 470)}
RESTING = ('idle', 'live', 'timer', 'media')  # small shapes: hovering opens the panel, scrolling sets the timer
LYRICS_W, FILES_H, OPTION_H = 440, 82, 46
CHAT_W = {'h': 460, 'v': 360}
ORANGE, GREEN = '#ff9f0a', '#30d158'

EDGE = 110  # px from a screen side that docks the island vertically
# the permission card: width, space above the text, most text lines, space under the text
ASK = {'h': (430, 46, 10, 58), 'v': (236, 64, 13, 92)}
LINE_H, ASK_MAX = 17, 100_000  # a request longer than ASK_MAX characters can't be allowed from the island
CLICK_GUARD = 0.7  # s: a card that pops up under the mouse must not catch a click meant for something else
WHITE, GRAY = QColor(255, 255, 255), QColor(150, 150, 155)


class Island(QWidget):
    lyrics = Signal(object, object)  # (title, artist), lines

    def __init__(self, ai):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground); self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.cfg = QSettings('DynamicIsland', 'DynamicIsland')
        g = QApplication.primaryScreen().geometry()
        self.dock = self.cfg.value('dock', 'top')
        self.anchor = QPoint(int(self.cfg.value('ax', g.center().x())), int(self.cfg.value('ay', g.top())))
        self.press, self.dragging = None, False
        self.asks, self.ask_t, self.ask_top, self.wrapped = [], None, 0, (None, [])
        self.timer_end, self.timer_left, self.timer_len, self.touch, self.wheel = None, None, 0, -9.0, 0
        self.files, self.dropping, self.tile = [], False, None
        self.flash, self.using, self.plugged, self.low, self.senses = None, None, None, False, 0
        self.lyrics_on, self.song, self.lines = self.cfg.value('lyrics', False, bool), None, []
        self.b, self.second, self.said = 0.0, None, ('', 0.0)
        self.sound = self.cfg.value('sound', True, bool)
        for f in (font(14), font(14, True), code_font(), QFont(ICON_FONT)):  # the first use of a font can freeze for 2 s
            QFontMetrics(f).horizontalAdvance('M')
        self.place()
        self.ai = ai
        self.mode, self.media, self.pm_art, self.art_src = 'idle', None, None, None
        self.accent = WHITE
        self.queue, self.cur, self.expanded, self.hits = [], None, False, {}
        self.inside_t, self.clickthru = 0.0, None
        self.chatting, self.box = False, ChatBox(self)
        self.stops, self.film, self.back = {}, False, None  # source -> its Stop; a film fills the screen; the window to go back to
        self.peek, self.was_inside, self.enter_t = False, False, 0.0
        self.r, self.op = self.target('idle'), 1.0
        self.setAcceptDrops(True)
        self.lyrics.connect(self.on_lyrics)
        self.box.leave.connect(self.close_chat); self.box.replied.connect(self.on_replied)
        self.box.dismissed.connect(self.seen); self.box.to_agent.connect(self.show_agent)
        self.box.resized.connect(lambda: self.mode == 'chat' and self._timers())

        ec = QEasingCurve(QEasingCurve.OutBack); ec.setOvershoot(1.15)
        self.ga = QVariantAnimation(self); self.ga.setDuration(520); self.ga.setEasingCurve(ec)
        self.ga.valueChanged.connect(self._geo)
        self.oa = QVariantAnimation(self); self.oa.setDuration(240)
        self.oa.valueChanged.connect(self._op)
        self.ba = QVariantAnimation(self); self.ba.setDuration(420); self.ba.setEasingCurve(ec)
        self.ba.valueChanged.connect(self._bub)
        self.frame = QTimer(self); self.frame.setInterval(33); self.frame.timeout.connect(lambda: self.box.note.update() if self.box.isVisible() else self.update(self.r.toAlignedRect()))
        self.hover = QTimer(self); self.hover.setInterval(40); self.hover.timeout.connect(self._hover); self.hover.start()
        self.ntimer = QTimer(self); self.ntimer.setSingleShot(True); self.ntimer.timeout.connect(self._next)
        self.full = QTimer(self); self.full.setInterval(500); self.full.timeout.connect(self._sense); self.full.start()
        ai.changed.connect(self.refresh); ai.changed.connect(self._timers)
        QApplication.primaryScreen().geometryChanged.connect(lambda _: self.morph(self.place))

    @property
    def vert(self):
        return self.dock in ('left', 'right')

    def target(self, m):
        o = 'v' if self.vert else 'h'
        if m == 'status':  # grows with what there is to show
            w, h = (236 if self.vert else 400), 24 + self.row_h() * max(1, len(self.panel())) + (FILES_H if self.files else 0)
        elif m == 'chat':
            w, h = CHAT_W[o], self.box.h
        elif m == 'media' and self.lines and not self.vert:
            w, h = LYRICS_W, 37
        elif m == 'ask' and self.asks and self.asks[0].qs:
            w = ASK[o][0]
            h = 24 + self.question_h(self.asks[0].q, w) + (len(self.asks[0].q['options']) + 1) * OPTION_H + 42
        elif m == 'ask':
            w, head, most, foot = ASK[o]
            h = head + min(most, len(self.ask_lines())) * LINE_H + 16 + foot
        else:
            w, h = SIZES[o][m]
        W, H = WIN[o]
        if self.dock == 'left':
            return QRectF(8, (H - h) / 2, w, h)
        if self.dock == 'right':
            return QRectF(W - 8 - w, (H - h) / 2, w, h)
        return QRectF((W - w) / 2, min(self.rest_y, H - h - 12), w, h)

    def place(self):
        """Size/position the window from dock + anchor (pill top-centre, or edge point for side docks)."""
        W, H = WIN['v' if self.vert else 'h']
        scr = QGuiApplication.screenAt(self.anchor) or QApplication.primaryScreen()
        a, full = scr.availableGeometry(), scr.geometry()
        if self.dock == 'left':
            x, y = a.left(), self.anchor.y() - H // 2
        elif self.dock == 'right':
            x, y = a.right() - W + 1, self.anchor.y() - H // 2
        elif self.dock == 'top':
            x, y = full.center().x() - W // 2, full.top()
        else:
            x, y = self.anchor.x() - W // 2, self.anchor.y() - 6
        want, y = y, max(full.top(), min(y, a.bottom() - H + 1))
        # low on the screen the window stops at the bottom edge: the pill rests lower inside it and big cards open upwards
        self.rest_y = 6 if self.dock == 'top' else min(max(0, want - y) + 6, H - 49)
        self.setGeometry(x, y, W, H)

    def morph(self, change):
        """Apply a window move/resize, keeping the pill where it was on screen, then spring to the new shape."""
        old = self.r.translated(QPointF(self.pos()))
        change()
        self.r = old.translated(-QPointF(self.pos()))
        self.refresh(force=True)

    def redock(self, dock, anchor):
        def go():
            self.dock, self.anchor = dock, anchor
            self.place()
        self.morph(go)
        self.cfg.setValue('dock', dock); self.cfg.setValue('ax', anchor.x()); self.cfg.setValue('ay', anchor.y())

    def _geo(self, v):
        self.r = v; self.update()

    def _op(self, v):
        self.op = v; self.update()
        if self.mode == 'chat':
            self.box.setWindowOpacity(v)

    def _bub(self, v):
        self.b = v; self.update()

    def acts(self):
        """What is going on, most important first. The first is the pill, the second splits off as a bubble."""
        out = []
        if self.ai.top()[0] in ('attention', 'working'):
            out.append('live')
        if self.timer_secs():
            out.insert(0 if time.monotonic() - self.touch < 2 else len(out), 'timer')
        if self.media and self.media['playing']:
            out.insert(0 if self.lines and not self.vert else len(out), 'media')
        return out

    def bubble(self):
        if self.vert:
            return QRectF(self.r.center().x() - 18.5, self.r.bottom() + 45 * self.b - 37, 37, 37)
        return QRectF(self.r.right() + 45 * self.b - 37, self.r.top(), 37, 37)

    def set_mode(self, m, force=False):
        if m == self.mode and not force:
            return
        self.mode = m
        self.ga.stop(); self.ga.setStartValue(self.r); self.ga.setEndValue(self.target(m)); self.ga.start()
        self.oa.stop(); self.op = 0.0
        self.box.hide()
        QTimer.singleShot(150, self._fade_in)
        self._timers()

    def _place_box(self):
        self.box.setGeometry(self.target('chat').adjusted(16, 12, -16, -14).toRect().translated(self.pos()))

    def _fade_in(self):
        if self.mode == 'chat' and not self.dragging:
            self._place_box()
            self.box.setWindowOpacity(0.0); self.box.show(); self.box.raise_(); self.box.activateWindow(); self.box.field.setFocus()
        self.oa.setStartValue(0.0); self.oa.setEndValue(1.0); self.oa.start()

    def _timers(self):
        if not self.dragging and self.ga.endValue() != self.target(self.mode):  # the same shape needs another size
            self.ga.stop(); self.ga.setStartValue(self.r); self.ga.setEndValue(self.target(self.mode)); self.ga.start()
            if self.mode == 'chat':
                self._place_box()
        need = self.mode in ('media', 'expanded', 'timer') or self.ai.top()[0] in ('working', 'attention') or self.timer_secs()
        self.frame.setInterval(33 if self.mode in ('media', 'expanded') else 50)  # music moves faster than a pulsing light
        if need and not self.frame.isActive():
            self.frame.start()
        elif not need and self.frame.isActive():
            self.frame.stop()
        self.update()

    def _fullscreen(self):
        """Stay out of the way of full-screen video, games and presentations; a waiting question still shows over video."""
        st = screen_state()
        self.film = st == 2
        wanted = self.asks or self.chatting or (self.cur and self.cur.get('stay')) or self.wanted()
        hide = st in (3, 4) or (self.film and not wanted)
        if hide == self.isVisible():
            self.setVisible(not hide)
            self.clickthru = None

    def wanted(self):
        """An agent asked something that can be answered here."""
        return any(self.ai.state.src.get(src, [''])[0] == 'attention' for src in self.stops)

    def seen(self, src):
        if src in self.stops and src in self.ai.state.src:
            self.ai.set(src, 'idle')

    def _sense(self):
        """Twice a second: the slow things nobody tells us about."""
        self._fullscreen()
        now = time.monotonic()
        for src, stop in list(self.stops.items()):
            there, asked = self.looking(src), self.ai.state.src.get(src, [''])[0] == 'attention'
            if stop.holds and not (self.chatting and self.box.src == src) and (there or now - stop.t > (agents.WAIT if asked else 120)):
                self.let_go(src)  # it can't end its turn while it waits for us
            if there and asked and (stop.holds or now - stop.t > 5) and src in self.ai.state.src:
                self.ai.set(src, 'idle')
        if self.asks and self.asks[0].alone and self.looking(self.asks[0].src):
            self.release()
        if self.timer_end and self.timer_left is None and now >= self.timer_end:
            self.timer_end = None
            self.on_notif({'app': 'Timer', 'title': "Time's up", 'body': f'{self.timer_len} min', 'dot': ORANGE})
            self.ping()
        self.senses += 1
        if self.senses % 4 == 1:
            self.sense_power(psutil.sensors_battery())
            self.sense_using({'Microphone': extras.in_use('microphone'), 'Camera': extras.in_use('webcam')})
        self.refresh()

    def sense_power(self, bat):
        if not bat:
            return
        pct = f'{round(bat.percent)}%'
        if self.plugged is False and bat.power_plugged:
            self.show_flash('Charging', pct, GREEN, bat.percent)
        elif bat.percent <= 20 and not bat.power_plugged and not self.low:
            self.show_flash('Low battery', pct, COL_HEX['attention'], bat.percent)
        self.low, self.plugged = bat.percent <= 20 and not bat.power_plugged, bat.power_plugged

    def sense_using(self, using):
        for what, apps in using.items():
            new = set(apps) - set((self.using or {}).get(what, []))
            if new and self.using is not None:  # not for what was already on when the island started
                self.show_flash(f'{what} on', ', '.join(sorted(new)), ORANGE if what == 'Microphone' else GREEN)
        self.using = using

    def show_flash(self, left, right, col, battery=None):
        self.flash = (left, right, col, battery, time.monotonic() + 3)
        self.refresh(force=self.mode == 'flash')

    # --- timer: scroll on the pill to set it, click it to pause ---
    def timer_secs(self):
        if self.timer_left is not None:
            return self.timer_left
        return max(0.0, self.timer_end - time.monotonic()) if self.timer_end else 0.0

    def set_timer(self, steps):
        now, mins = time.monotonic(), math.ceil(self.timer_secs() / 60 - 0.02)
        for _ in range(abs(steps)):
            mins += (5 if mins >= 10 else 1) if steps > 0 else -(5 if mins > 10 else 1)
        mins = max(0, min(180, mins))
        self.timer_len, self.timer_left, self.touch = mins, None, now
        self.timer_end = now + mins * 60 if mins else None
        self.peek, self.enter_t = False, now + 1.5  # show the timer, not the panel, while scrolling
        self.refresh()

    def pause_timer(self):
        if self.timer_left is None:
            self.timer_left = self.timer_secs()
        else:
            self.timer_end, self.timer_left = time.monotonic() + self.timer_left, None
        self.update()

    def refresh(self, force=False):
        acts, now = self.acts(), time.monotonic()
        if self.flash and now > self.flash[4]:
            self.flash = None
        if self.asks and not (self.chatting and self.box.src == 'typed'):
            m = 'ask'
        elif self.dropping:
            m = 'drop'
        elif self.chatting:
            m = 'chat'
        elif self.cur:
            m = 'notif'
        elif self.expanded and self.media:
            m = 'expanded'
        elif self.peek:
            m = 'status'
        elif self.flash:
            m = 'flash'
        else:
            m = acts[0] if acts else 'idle'
        split = m in RESTING and len(acts) > 1 and not self.film
        if split:
            self.second = acts[1]
        if self.ba.endValue() != float(split):
            self.ba.stop(); self.ba.setStartValue(self.b); self.ba.setEndValue(float(split)); self.ba.start()
        self.set_mode(m, force)

    # --- data in ---
    def on_media(self, d):
        if d is None:
            if self.media:
                self.media, self.expanded = None, False
                self.refresh()
            return
        d['t'] = time.monotonic()
        if d['art'] is not self.art_src:
            self.art_src, self.pm_art = d['art'], None
            if d['art']:
                img = QImage.fromData(d['art'])
                if not img.isNull():
                    if img.width() > 400:  # shown at 200 at most; some players send 1200, which is 6 MB
                        img = img.scaledToWidth(400, Qt.SmoothTransformation)
                    self.pm_art = QPixmap.fromImage(img)
                    a = img.scaled(1, 1, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).pixelColor(0, 0)
                    self.accent = a.lighter(170) if a.lightness() < 110 else a
        self.media = d
        song = (d['title'], d['artist'])
        if song != self.song:
            self.song, self.lines = song, []
            self.look_up()
        self.refresh(); self._timers()

    def look_up(self):
        """Fetch the lyrics of the current song in the background, if the user switched that on."""
        song, m = self.song, self.media
        if self.lyrics_on and m and m['dur'] and all(song):
            threading.Thread(target=lambda: self.lyrics.emit(song, extras.find_lyrics(*song, m['dur'])), daemon=True).start()

    def on_lyrics(self, song, lines):
        if song == self.song and self.lyrics_on:
            self.lines = lines
            self.refresh(); self._timers()

    def set_lyrics(self, on):
        self.lyrics_on, self.lines = on, []
        self.cfg.setValue('lyrics', on)
        self.look_up(); self.refresh(); self._timers()

    def song_pos(self):
        m = self.media
        return min(m['dur'], m['pos'] + (time.monotonic() - m['t'] if m['playing'] else 0))

    def on_notif(self, d):
        pm = None
        if d.get('icon'):
            img = QImage.fromData(d['icon'])
            pm = None if img.isNull() else QPixmap.fromImage(img)
        d['pm'] = pm
        if self.film and not d.get('stay'):
            return  # over a film only what needs an answer
        self.queue.append(d)
        if not self.cur and not self.chatting:
            self._next()

    def on_alert(self, lbl, st, detail=''):
        need = st == 'attention'
        self.on_notif({'app': 'AI status', 'title': f'{lbl} needs you' if need else f'{lbl} is done',
                       'body': (detail or 'Waiting for your approval or answer') if need else 'Task finished',
                       'dot': COL_HEX[st], 'jump': lbl})
        if need:
            self.ping()

    def ping(self):
        if self.sound:
            winsound.PlaySound('SystemNotification', winsound.SND_ALIAS | winsound.SND_ASYNC | winsound.SND_NODEFAULT)

    def on_ai(self, src, st, detail):
        for app, who in HOOKED.items():
            if src.startswith(who + ':'):
                self.ai.state.src.pop(app, None)  # it speaks for itself now
        if src in self.stops:
            if st == 'working' and time.monotonic() - self.stops[src].t < 1.5:
                return  # late news from before it stopped
            self.let_go(src)
        if st == 'end':
            if self.chatting and self.box.src == src:
                self.close_chat()
            self.box.forget(src); RECORDS.pop(src, None); HOSTS.pop(src, None); agents.LOG.pop(src, None)
        self.box.progress(src, detail if st in ('working', 'attention') else None)
        if st in ('done', 'idle') or detail.startswith('Stopped'):
            self.box.take_back(src)
        if st in ('working', 'attention') and any(a.src == src for a in self.asks):
            return  # late news from a background hook must not change the light or pop up over an open card
        self.ai.set(src, st, detail)

    # --- the chat with an agent that is open in its own window ---
    def on_stop(self, a):
        """An agent finished its turn and takes a reply."""
        if a.src in self.stops:
            self.let_go(a.src)
        cwd, path = RECORDS.get(a.src) or (str(Path.home()), '')
        who, ask = label(a.src), claude_link.asks(a.text)
        t = self.box.talks.setdefault(a.src, Talk(cwd, path, who))
        shown, mine = self.chatting and self.box.src == a.src, t.sent
        if a.holds and not shown and not t.queued and self.looking(a.src):  # the user is there, so it doesn't have to wait for us
            t.sent, t.step = '', None
            a.done.set()
            return self.ai.set(a.src, 'attention' if ask else 'done', ask)

        def give(words):
            a.reply = words; a.done.set()
        t.cwd, t.path, t.last, t.give = cwd, path, a.text or 'Done', give
        if t.queued:  # written while it was still busy
            t.queued = False
            t.load(); t.give = None
            give(t.sent)
            self.ai.set(a.src, 'working', 'Thinking'); t.step = 'Thinking'
            return self.box.show_chat() if shown else None
        t.sent, t.step = '', None
        t.load()
        a.t, self.stops[a.src] = time.monotonic(), a
        self.ai.set(a.src, 'attention' if ask else 'idle' if shown else 'done', ask, quiet=True)
        if shown:
            return self.box.show_chat()
        self.on_notif({'app': f'{who}  ·  {t.name}', 'title': f'{who} asks you' if ask else f'{who} answered' if mine else f'{who} is done',
                       'body': ask or plain(a.text), 'dot': COL_HEX['attention' if ask else 'done'], 'chat': a.src,
                       'stay': bool(ask or (self.film and mine))})  # the answer to a message from here shows over a film too
        if ask:
            self.ping()

    def let_go(self, src):
        """It works again, or it is gone: nobody waits for a reply now."""
        self.stops.pop(src).done.set()
        self.queue = [n for n in self.queue if n.get('chat') != src]  # its ping is old news too
        if self.cur and self.cur.get('chat') == src:
            self._next()
        t = self.box.talks.get(src)
        if t:
            t.give = None
            if self.box.src == src:
                self.box.show_chat()

    def on_replied(self, src):
        if src in self.stops:
            self.let_go(src)
            self.ai.set(src, 'working', 'Thinking')
            if self.film:
                self.close_chat()  # back to the film; the answer comes as a notification

    def on_stop_over(self, a):
        if self.stops.get(a.src) is a:
            self.let_go(a.src)
            self.ai.set(a.src, 'idle')  # no red light for an agent that was closed

    def type_answer(self):
        """Answer the question on the card in the user's own words."""
        a, q = self.asks[0], self.asks[0].q
        words = '\n'.join(['**' + claude_link.visible(q['question']) + '**', ''] + ['- ' + claude_link.visible(o['label']) for o in q['options']])
        t = self.box.talks['typed'] = Talk(a.where, '', label(a.src))
        t.msgs, t.give = [['ai', words]], lambda said: self.answer(a, said)
        self.open_chat('typed')

    def answer(self, a, words):
        if a not in self.asks:
            return
        a.answers[a.q['question']] = words
        if self.chatting and self.box.src == 'typed':
            self.close_chat()
        if len(a.answers) < len(a.qs):
            return self.show_ask()
        a.decision = a.answers; a.done.set()
        self.close_ask(a, True)

    def open_chat(self, src):
        t = self.box.talks.get(src)
        if not t:
            if src not in RECORDS:
                return self.jump(src)  # it was closed meanwhile
            t = self.box.talks[src] = Talk(*RECORDS[src], label(src))
        if src != 'typed':
            st, _, _, detail = self.ai.state.src.get(src, ('idle', 0, 0, ''))
            t.step = detail if st in ('working', 'attention') and not t.give else None
            t.load()
            if st == 'done':
                self.ai.set(src, 'idle')
        self._place_box(); self.box.switch(src)  # its width first: that decides how high the text gets
        if not self.chatting:
            self.back = u32.GetForegroundWindow()
        self.chatting, self.peek = True, False
        if self.cur and self.cur.get('chat'):
            self.ntimer.stop(); self.cur = None
        self.refresh()

    def close_chat(self):
        self.chatting = False
        self.box.forget('typed')
        if self.box.isActiveWindow():  # closed with a key or a button: the keyboard goes back to the film
            self.box.hide(); u32.SetForegroundWindow(self.back)
        if self.cur:
            return self.refresh()
        self._next()

    def show_agent(self):
        src = self.asks[0].src if self.box.src == 'typed' and self.asks else self.box.src
        self.close_chat(); self.jump(src)

    def go(self, name):
        """To the chat the light is about, or to the app's own window if that can't be answered here."""
        row = next((x for x in self.ai.state.rows() if x[0] == name), None)
        mine = {src: v[1] for src, v in self.ai.state.src.items() if row and label(src) == name and v[0] == row[1]
                and (src in self.stops or (v[0] == 'working' and src in RECORDS))}
        if mine:
            self.open_chat(max(mine, key=mine.get))
        else:
            self.jump(name)

    # --- permission requests ---
    def looking(self, src):
        """The user is in the agent's own window already."""
        fg = foreground_exe()
        return any(fg in exes for exes in homes(src))

    def release(self):
        """Hand the first card back to the agent's own window, unanswered."""
        a = self.asks[0]
        a.done.set()
        self.close_ask(a, False)

    def on_ask(self, a):
        if self.cur and self.cur.get('jump'):
            self.cur = None  # the "needs you" alert for this same question
        w = ASK['v' if self.vert else 'h'][0]
        if a.alone and (self.looking(a.src) or any(self.question_h(q, w) > 110 for q in a.qs or [])):  # the user is there, or it is too long to fit
            self.ai.set(a.src, 'attention', a.card['title'], quiet=True)
            return a.done.set()
        self.asks.append(a)
        self.ai.set(a.src, 'attention', a.card['title'], quiet=True)
        self.ping()
        if len(self.asks) == 1:
            self.show_ask()

    def on_ask_over(self, a, answered):
        if a in self.asks:
            self.chatting = False  # nobody clicked, so they may be typing somewhere else: don't take the keyboard
            self.close_ask(a, answered)

    def close_ask(self, a, answered):
        first = a is self.asks[0]
        self.asks.remove(a)
        if self.chatting and self.box.src == 'typed':
            self.close_chat()
        if answered and not any(x.src == a.src for x in self.asks):
            self.ai.set(a.src, 'working', 'Thinking')
        if first:
            self.show_ask()

    def show_ask(self):
        self.ask_t, self.ask_top, self.hits, self.peek = None, 0, {}, False
        if not self.asks and not self.cur:
            self._next()  # notifications that arrived meanwhile
        self.refresh(force=True)

    def ask_lines(self):
        """The whole request, wrapped for the current width."""
        if not self.asks:
            return []
        key = (self.asks[0], self.vert)
        if self.wrapped[0] != key:
            fm, seen = QFontMetrics(code_font()), {}
            def measure(c):
                if c not in seen:
                    seen[c] = fm.horizontalAdvance(c)
                return seen[c]
            w = ASK['v' if self.vert else 'h'][0] - 28 - 26
            self.wrapped = (key, wrap(self.asks[0].card['body'][:ASK_MAX], w, measure))
        return self.wrapped[1]

    def scroll_ask(self, by):
        last = max(0, len(self.ask_lines()) - ASK['v' if self.vert else 'h'][2])
        self.ask_top = max(0, min(last, self.ask_top + by))
        self.update()

    def ask_state(self):
        """'ok' once every line has been on screen; Allow does nothing before that."""
        if len(self.asks[0].card['body']) > ASK_MAX:
            return 'long'
        return 'ok' if self.ask_top + ASK['v' if self.vert else 'h'][2] >= len(self.ask_lines()) else 'more'

    def click_ask(self, pos):
        if self.ask_t is None or time.monotonic() - self.ask_t < CLICK_GUARD:
            return
        name = next((n for n, rc in self.hits.items() if rc.contains(pos)), None)
        a = self.asks[0]
        if name == 'claude':  # no decision: the agent keeps asking in its own window
            self.release()
            return self.jump(a.src)
        if a.qs:
            if name == 'type':
                self.type_answer()
            elif name and name.startswith('opt:'):
                self.answer(a, a.q['options'][int(name[4:])]['label'])
            return
        state = self.ask_state()
        if name == 'text' or (name == 'allow' and state == 'more'):
            self.scroll_ask(ASK['v' if self.vert else 'h'][2] - 1)
        elif name == 'deny' or (name == 'allow' and state == 'ok'):
            a.decision = name; a.done.set()
            self.close_ask(a, True)

    def wheelEvent(self, e):
        y = e.angleDelta().y()
        if self.asks:
            if y and not self.asks[0].qs:
                self.scroll_ask(-3 if y > 0 else 3)
        elif self.mode in RESTING or self.mode == 'status':
            self.wheel += y  # touchpads send many small steps
            steps = int(self.wheel / 120)
            if steps:
                self.wheel -= steps * 120
                self.set_timer(steps)

    # --- file shelf: drop files on the island, drag them out again somewhere else ---
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and e.source() is not self:
            e.setDropAction(Qt.CopyAction); e.accept()  # never "move": the island only remembers where the files are
            self.dropping = True; self.refresh()

    def dragMoveEvent(self, e):
        e.setDropAction(Qt.CopyAction); e.accept()

    def dragLeaveEvent(self, e):
        self.dropping = False; self.refresh()

    def dropEvent(self, e):
        e.setDropAction(Qt.CopyAction); e.accept()
        self.add_files([u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()])

    def add_files(self, paths):
        """One drop is one tile, however many files are in it. The shelf holds five."""
        self.dropping = False
        paths = [os.path.normpath(p) for p in paths if p]
        if paths:
            name = os.path.basename(paths[0]) if len(paths) == 1 else f'{len(paths)} files'
            self.files = (self.files + [{'paths': paths, 'name': name, 'pm': file_icon(paths[0])}])[-5:]
            self.peek, self.inside_t = True, time.monotonic() + 1.5  # show that it landed
        self.refresh(); self._timers()

    def drag_out(self, f):
        paths = [p for p in f['paths'] if os.path.exists(p)]
        gone = not paths
        if paths:
            mime = QMimeData(); mime.setUrls([QUrl.fromLocalFile(p) for p in paths])
            d = QDrag(self); d.setMimeData(mime); d.setPixmap(f['pm'].scaled(48, 48, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            gone = d.exec(Qt.CopyAction) != Qt.IgnoreAction
        if gone and f in self.files:
            self.files.remove(f)
        self.refresh(); self._timers()

    def _next(self):
        self.cur = self.queue.pop(0) if self.queue and not self.asks and not self.chatting else None
        if self.cur:
            self.ntimer.start(12000 if self.cur.get('stay') else 5000 if not self.queue else 3000)
        self.refresh(force=bool(self.cur))

    # --- input ---
    def _hover(self):
        if self.press:
            return
        pos = QPointF(self.mapFromGlobal(QCursor.pos()))
        inside = self.r.adjusted(-4, -4, 4, 4).contains(pos) or (self.b > 0.5 and self.bubble().contains(pos))
        self.set_clickthru(not inside)
        now = time.monotonic()
        if inside:
            if not self.was_inside:
                self.enter_t = now
            self.inside_t = now
            if not self.peek and self.mode in RESTING and now - self.enter_t > 0.35:
                self.peek = True; self.refresh()  # hover = show which AI is doing what
        else:
            if self.peek and now - self.inside_t > 0.5:
                self.peek = False; self.refresh()
            if self.expanded and now - self.inside_t > 2.5:
                self.expanded = False; self.refresh()
        self.was_inside = inside

    def set_clickthru(self, on):
        if on == self.clickthru:
            return
        self.clickthru = on
        h = int(self.winId())
        ex = u32.GetWindowLongW(h, -20)
        u32.SetWindowLongW(h, -20, (ex | 0x20 | 0x80000) if on else (ex & ~0x20))

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.press, self.dragging = e.globalPosition().toPoint(), False
            name = next((n for n, rc in self.hits.items() if rc.contains(e.position())), '') if self.mode == 'status' else ''
            self.tile = self.files[int(name[5:])] if name.startswith('file:') else None

    def mouseMoveEvent(self, e):
        if not self.press:
            return
        g = e.globalPosition().toPoint()
        if not self.dragging:
            if (g - self.press).manhattanLength() < 6:
                return
            if self.tile:
                f, self.tile, self.press = self.tile, None, None
                return self.drag_out(f)
            self.dragging, self.expanded, self.peek = True, False, False
            self.box.hide()
            def to_free():
                self.dock, self.rest_y = 'free', 6
                self.resize(*WIN['h'])
            self.morph(to_free)
        self.move(g - self.target(self.mode).center().toPoint())

    def mouseReleaseEvent(self, e):
        if not self.press:
            return
        self.press = None
        if not self.dragging:
            return self.click(e.position())
        self.dragging = False
        g = e.globalPosition().toPoint()
        scr = QGuiApplication.screenAt(g) or QApplication.primaryScreen()
        a, full = scr.availableGeometry(), scr.geometry()
        if g.x() < a.left() + EDGE:
            self.redock('left', QPoint(a.left(), g.y()))
        elif g.x() > a.right() - EDGE:
            self.redock('right', QPoint(a.right(), g.y()))
        elif g.y() < full.top() + 70 and abs(g.x() - full.center().x()) < 200:
            self.redock('top', QPoint(full.center().x(), full.top()))
        else:
            self.redock('free', QPoint(g.x(), g.y() - int(self.target(self.mode).height() / 2)))

    def click(self, pos):
        if self.asks:
            return self.click_ask(pos)
        if self.mode == 'chat':
            return
        if self.b > 0.5 and self.bubble().contains(pos):
            return self.tap(self.second)
        if self.mode == 'expanded':
            for name, rc in self.hits.items():
                if rc.contains(pos):
                    media_cmd(name)
                    return
            self.expanded = False
        elif self.mode == 'notif':
            app, chat = self.cur.get('jump'), self.cur.get('chat')
            self.ntimer.stop()
            if chat:
                return self.open_chat(chat)
            self._next()
            return self.jump(app) if app else None
        elif self.mode in ('live', 'timer', 'media'):
            return self.tap(self.mode)
        else:
            name = next((n for n, rc in self.hits.items() if rc.contains(pos)), '') if self.mode == 'status' else ''
            if name.startswith('ai:'):
                self.peek = False
                self.go(name[3:])
            elif name.startswith('file:'):
                QDesktopServices.openUrl(QUrl.fromLocalFile(self.files[int(name[5:])]['paths'][0]))
            elif name == 'clear':
                self.files = []
            elif self.media:
                self.expanded = True
        self.refresh(); self._timers()

    def tap(self, act):
        """Click on the pill or the bubble."""
        if act == 'live':
            self.go(self.ai.state.rows()[0][0])
        elif act == 'timer':
            self.pause_timer()
        elif self.media:
            self.expanded = True
            self.refresh()

    def jump(self, who):
        """Bring the window of a chat to the front, or of the newest chat with that agent."""
        known = self.ai.state.src
        src = who if ':' in who else max((s for s in known if label(s) == who), key=lambda s: known[s][1], default=who.lower())
        any(extras.jump(exes) for exes in homes(src))

    # --- drawing ---
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing); p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = self.r
        if self.b > 0.02 and self.second:
            self.draw_bubble(p, self.bubble())
        rad = min(r.width() / 2, r.height() / 2, 44)
        for grow, alpha in ((7, 14), (4, 22), (2, 34)):  # soft shadow so it floats on any wallpaper
            sp = QPainterPath()
            sp.addRoundedRect(r.adjusted(-grow, -grow + 2, grow, grow + 2), rad + grow, rad + grow)
            p.fillPath(sp, QColor(0, 0, 0, alpha))
        path = QPainterPath(); path.addRoundedRect(r, rad, rad)
        p.fillPath(path, QColor(0, 0, 0))
        p.setPen(QPen(QColor(255, 255, 255, 16), 1)); p.drawPath(path)
        p.setClipPath(path)
        p.setOpacity(self.op)
        getattr(self, 'draw_' + self.mode)(p, r)

    def lights(self, p, c, vert=False):
        """The 3 mac-style lights: grey idle, yellow working, red needs you, green done."""
        st, _ = self.ai.top()
        lit = {'attention': 0, 'working': 1, 'done': 2}.get(st)
        for i, key in enumerate(('attention', 'working', 'done')):
            d = (i - 1) * 11
            pt = QPointF(c.x(), c.y() + d) if vert else QPointF(c.x() + d, c.y())
            if i == lit:
                draw_dot(p, pt, 3.6, COL_HEX[key], pulse_val(st))
            else:
                p.setPen(Qt.NoPen); p.setBrush(QColor(72, 72, 78)); p.drawEllipse(pt, 3.6, 3.6)

    def bars(self, p, x, y, playing, scale=1.0):
        t = time.monotonic()
        p.setPen(Qt.NoPen); p.setBrush(self.accent)
        for i in range(4):
            h = (4 + 13 * abs(math.sin(t * (5 + i * 1.7) + i * 1.3))) * scale if playing else 3
            p.drawRoundedRect(QRectF(x + i * 5.5, y - h / 2, 3, h), 1.5, 1.5)

    def art(self, p, rect, rad):
        if self.pm_art:
            rounded_pixmap(p, rect, self.pm_art, rad)
        else:
            p.setPen(Qt.NoPen); p.setBrush(QColor(40, 40, 45)); p.drawRoundedRect(rect, rad, rad)
            p.setFont(QFont(ICON_FONT, int(rect.height() * 0.32))); p.setPen(GRAY)
            p.drawText(rect, Qt.AlignCenter, '')

    def draw_idle(self, p, r):
        self.lights(p, r.center(), self.vert)
        using = [c for c, what in ((ORANGE, 'Microphone'), (GREEN, 'Camera')) if (self.using or {}).get(what)]
        p.setPen(Qt.NoPen)
        for i, col in enumerate(using):  # like the iPhone: orange = mic, green = camera
            p.setBrush(QColor(col))
            d = 17 + i * 9
            p.drawEllipse(QPointF(r.center().x(), r.bottom() - d) if self.vert else QPointF(r.right() - d, r.center().y()), 2.8, 2.8)
        if self.files:
            box = QRectF(r.left(), r.top() + 8, r.width(), 16) if self.vert else QRectF(r.left() + 14, r.top(), 24, r.height())
            text(p, box, str(len(self.files)), 11, GRAY, True, Qt.AlignCenter)

    def draw_live(self, p, r):
        if self.vert:
            return self.lights(p, r.center(), True)
        rows = self.ai.state.rows()
        if not rows:
            return
        name, st, n, since, detail = rows[0]
        now, words = time.monotonic(), detail or ('Needs you' if st == 'attention' else 'Working')
        if words != self.said[0] and (now - self.said[1] > 1.2 or st == 'attention'):  # quick steps would only flicker
            self.said = (words, now)
        draw_dot(p, QPointF(r.left() + 20, r.center().y()), 4, COL_HEX.get(st, '#48484e'), pulse_val(st))
        box = QRectF(r.left() + 35, r.top(), r.width() - 35 - 50, r.height())
        text(p, box, self.said[0], 13, shimmer(box) if st == 'working' else WHITE, True)
        text(p, QRectF(r.right() - 58, r.top(), 42, r.height()), age(time.time() - since), 12, GRAY, align=Qt.AlignRight | Qt.AlignVCenter)

    def ring(self, p, c, rad):
        """The timer as a circle that empties."""
        col = QColor(ORANGE) if self.timer_left is None else GRAY
        box, part = QRectF(c.x() - rad, c.y() - rad, rad * 2, rad * 2), self.timer_secs() / max(1, self.timer_len * 60)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(C(col, 60), 2.6)); p.drawEllipse(box)
        p.setPen(QPen(col, 2.6, Qt.SolidLine, Qt.RoundCap)); p.drawArc(box, 90 * 16, int(360 * 16 * min(1, part)))
        return col

    def draw_timer(self, p, r):
        s = fmt(math.ceil(self.timer_secs()))
        if self.vert:
            col = self.ring(p, QPointF(r.center().x(), r.top() + 24), 9)
            text(p, QRectF(r.left(), r.bottom() - 60, r.width(), 40), s, 11, col, True, Qt.AlignCenter)
        else:
            col = self.ring(p, QPointF(r.left() + 21, r.center().y()), 8)
            text(p, QRectF(r.left() + 40, r.top(), r.width() - 58, r.height()), s, 15, col, True, Qt.AlignRight | Qt.AlignVCenter)

    def draw_flash(self, p, r):
        if not self.flash:
            return
        left, right, col, battery, _ = self.flash
        x, w, h = r.left() + 18, r.width() - 36, r.height()
        if self.vert:
            text(p, QRectF(x, r.top() + 11, w, 18), left, 13, WHITE, True)
            text(p, QRectF(x, r.top() + 31, w, 18), right, 13, QColor(col), True)
            return
        text(p, QRectF(x, r.top(), w * 0.55, h), left, 13, WHITE, True)
        if battery is not None:
            b = QRectF(r.right() - 18 - 27, r.center().y() - 6, 24, 12)
            p.setPen(Qt.NoPen); p.setBrush(C(col, 90)); p.drawRoundedRect(b, 3.5, 3.5)
            p.drawRoundedRect(QRectF(b.right() + 1.2, b.center().y() - 2, 1.8, 4), 0.9, 0.9)
            p.setBrush(QColor(col)); p.drawRoundedRect(QRectF(b.left(), b.top(), max(5.0, 24 * battery / 100), 12), 3.5, 3.5)
            w -= 35
        text(p, QRectF(x + w * 0.5, r.top(), w * 0.5, h), right, 13, QColor(col), True, Qt.AlignRight | Qt.AlignVCenter)

    def draw_drop(self, p, r):
        p.setBrush(QColor(24, 24, 27)); p.setPen(QPen(QColor(110, 110, 118), 1.4, Qt.DashLine))
        p.drawRoundedRect(r.adjusted(12, 12, -12, -12), 30, 30)
        text(p, r, 'Drop to keep it here', 14, WHITE, True, Qt.AlignCenter)

    def draw_bubble(self, p, box):
        p.setPen(Qt.NoPen)
        for grow, alpha in ((7, 14), (4, 22), (2, 34)):
            p.setBrush(QColor(0, 0, 0, alpha)); p.drawEllipse(box.adjusted(-grow, -grow + 2, grow, grow + 2))
        p.setBrush(QColor(0, 0, 0)); p.setPen(QPen(QColor(255, 255, 255, 16), 1)); p.drawEllipse(box)
        c = box.center()
        p.save(); p.setOpacity(max(0.0, min(1.0, self.b * 2 - 1)))
        if self.second == 'live':
            st = self.ai.top()[0]
            draw_dot(p, c, 4.5, COL_HEX.get(st, '#48484e'), pulse_val(st))
        elif self.second == 'timer':
            col = self.ring(p, c, 12.5)
            text(p, box, str(math.ceil(self.timer_secs() / 60)), 11, col, True, Qt.AlignCenter)
        else:  # the album cover turns like a record
            p.translate(c); p.rotate(time.monotonic() * 24 % 360 if self.media and self.media['playing'] else 0)
            self.art(p, QRectF(-13, -13, 26, 26), 13)
        p.restore()

    def panel(self):
        """Rows of the hover panel: AI apps, then who is listening or watching."""
        rows = [('ai', *row) for row in self.ai.state.rows()[:5]]
        return rows + [('use', what, ', '.join(apps)) for what, apps in (self.using or {}).items() if apps]

    def draw_status(self, p, r):
        rows = self.panel()
        l, t, w = r.left(), r.top(), r.width()
        self.hits = {}
        if self.files:
            self.draw_files(p, QRectF(l + 16, r.bottom() - FILES_H - 6, w - 32, FILES_H))
        if not rows:
            text(p, QRectF(l + 20, t + 12, w - 40, self.row_h()), 'Scroll to set a timer. Drop files to keep them.' if not self.vert
                 else 'Scroll: timer. Drop: files.', 13, GRAY, align=Qt.AlignCenter)
            return
        words = {'attention': 'Needs you', 'working': 'Working', 'done': 'Done', 'idle': 'Idle'}
        now = time.time()
        rh = self.row_h()
        for i, row in enumerate(rows):
            y = t + 12 + rh / 2 + i * rh
            if row[0] == 'use':
                col = QColor(ORANGE if row[1] == 'Microphone' else GREEN)
                p.setPen(Qt.NoPen); p.setBrush(col); p.drawEllipse(QPointF(l + 24, y), 4, 4)
                text(p, QRectF(l + 40, y - 18 if self.vert else y - 10, 100, 20), row[1], 14, WHITE, True)
                text(p, QRectF(l + 40, y + 1, w - 56, 17) if self.vert else QRectF(l + 144, y - 10, w - 160, 20), row[2], 13, col)
                continue
            _, name, st, n, since, detail = row
            self.hits['ai:' + name] = QRectF(l, y - rh / 2, w, rh)
            what = detail if detail and st in ('working', 'attention') else words[st]
            if st == 'idle':
                p.setPen(Qt.NoPen); p.setBrush(QColor(72, 72, 78)); p.drawEllipse(QPointF(l + 24, y), 4, 4)
            else:
                draw_dot(p, QPointF(l + 24, y), 4, COL_HEX[st], pulse_val(st))
            col = C(COL_HEX[st]) if st in COL_HEX else GRAY
            when = age(now - since) if st != 'idle' else ''
            name = name + (f' ×{n}' if n > 1 else '')
            if self.vert:  # narrow: name on top, state + time under it
                text(p, QRectF(l + 40, y - 18, w - 56, 18), name, 14, WHITE, True)
                text(p, QRectF(l + 40, y + 1, w - 40 - 62, 17), what, 12, col)
                text(p, QRectF(r.right() - 62, y + 1, 46, 17), when, 12, GRAY, align=Qt.AlignRight | Qt.AlignVCenter)
            else:
                text(p, QRectF(l + 40, y - 10, 100, 20), name, 14, WHITE, True)
                text(p, QRectF(l + 144, y - 10, w - 144 - 66, 20), what, 13, col)
                text(p, QRectF(r.right() - 62, y - 10, 46, 20), when, 12, GRAY, align=Qt.AlignRight | Qt.AlignVCenter)

    def bar(self, p, name, rc, s):
        """Looks like a text field; a click opens the real one."""
        self.hits[name] = rc
        p.setBrush(QColor(24, 24, 27)); p.setPen(QPen(QColor(44, 44, 48), 1)); p.drawRoundedRect(rc, rc.height() / 2, rc.height() / 2)
        text(p, rc.adjusted(16, 0, -16, 0), s, 13, GRAY)

    def button(self, p, name, rc, s, bg, fg):
        self.hits[name] = rc
        p.setPen(Qt.NoPen); p.setBrush(bg); p.drawRoundedRect(rc, rc.height() / 2, rc.height() / 2)
        text(p, rc, s, 13, fg, True, Qt.AlignCenter)

    def draw_ask(self, p, r):
        if not self.asks:
            return
        if self.ask_t is None and self.op > 0.5:  # the click guard counts from when the card can be seen
            self.ask_t = time.monotonic()
        if self.asks[0].qs:
            return self.draw_question(p, r)
        a, lines, state = self.asks[0], self.ask_lines(), self.ask_state()
        _, head, most, foot = ASK['v' if self.vert else 'h']
        l, t, w, b = r.left(), r.top(), r.width(), r.bottom()
        self.hits = {}
        draw_dot(p, QPointF(l + 24, t + 25), 4.5, COL_HEX['attention'], pulse_val('attention'))
        who = label(a.src)
        where = '  ·  '.join(([who] if a.alone else []) + ([a.card['where']] if a.card['where'] else [])) or who
        if len(self.asks) > 1:
            where += f'  ·  1 of {len(self.asks)}'
        if self.vert:
            text(p, QRectF(l + 40, t + 14, w - 56, 22), a.card['title'], 15, WHITE, True)
            text(p, QRectF(l + 40, t + 36, w - 56, 16), where, 12, GRAY)
        else:
            text(p, QRectF(l + 40, t + 14, w - 200, 22), a.card['title'], 15, WHITE, True)
            text(p, QRectF(r.right() - 158, t + 14, 140, 22), where, 12, GRAY, align=Qt.AlignRight | Qt.AlignVCenter)
        box = QRectF(l + 14, t + head, w - 28, b - foot - t - head)
        p.setPen(Qt.NoPen); p.setBrush(QColor(24, 24, 27)); p.drawRoundedRect(box, 12, 12)
        self.hits['text'] = box
        p.setFont(code_font())
        for i, (ln, mark) in enumerate(lines[self.ask_top:self.ask_top + most]):
            col = {'+ ': QColor('#6ee787'), '- ': QColor('#ff938a')}.get(mark) if a.diff else None
            p.setPen(col or QColor(225, 225, 230))
            p.drawText(QRectF(box.left() + 12, box.top() + 8 + i * LINE_H, box.width() - 12, LINE_H),
                       Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine, ln)
        if len(lines) > most:  # scrollbar
            track = box.height() - 16
            size = max(16.0, track * most / len(lines))
            y = box.top() + 8 + (track - size) * self.ask_top / (len(lines) - most)
            p.setPen(Qt.NoPen); p.setBrush(QColor(95, 95, 102)); p.drawRoundedRect(QRectF(box.right() - 8, y, 3, size), 1.5, 1.5)
        dark, words = QColor(44, 44, 48), {'ok': 'Allow', 'more': 'Read the rest', 'long': 'Too long'}
        allow = (WHITE, QColor(0, 0, 0)) if state == 'ok' else (dark, GRAY)
        if self.vert:
            bw = (w - 36) / 2
            self.button(p, 'deny', QRectF(l + 14, b - 80, bw, 34), 'Deny', dark, WHITE)
            self.button(p, 'allow', QRectF(l + 22 + bw, b - 80, bw, 34), words[state], *allow)
            link = QRectF(l + 40, b - 36, w - 80, 20)
        else:
            self.button(p, 'allow', QRectF(r.right() - 14 - 116, b - 46, 116, 34), words[state], *allow)
            self.button(p, 'deny', QRectF(r.right() - 14 - 116 - 8 - 90, b - 46, 90, 34), 'Deny', dark, WHITE)
            link = QRectF(l + 22, b - 40, 130, 22)
        self.hits['claude'] = link
        text(p, link, f'Answer in {label(a.src)}', 12, GRAY, align=Qt.AlignCenter if self.vert else Qt.AlignLeft | Qt.AlignVCenter)

    def question_h(self, q, w):
        s = claude_link.visible(q['question'])
        return QFontMetrics(font(15, True)).boundingRect(QRect(0, 0, int(w - 62), 2000), Qt.TextWordWrap, s).height()

    def draw_question(self, p, r):
        a, l, t, w = self.asks[0], r.left(), r.top(), r.width()
        q, qh, seen = a.q, self.question_h(a.q, ASK['v' if self.vert else 'h'][0]), claude_link.visible
        self.hits = {}
        draw_dot(p, QPointF(l + 24, t + 26), 4.5, COL_HEX['attention'], pulse_val('attention'))
        p.setFont(font(15, True)); p.setPen(WHITE)
        p.drawText(QRectF(l + 40, t + 16, w - 62, qh + 2), Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignTop, seen(q['question']))
        y = t + 16 + qh + 10
        for i, o in enumerate(q['options']):
            rc = QRectF(l + 14, y + i * OPTION_H, w - 28, OPTION_H - 6)
            self.hits[f'opt:{i}'] = rc
            p.setPen(Qt.NoPen); p.setBrush(QColor(38, 38, 42)); p.drawRoundedRect(rc, 14, 14)
            more = seen(o.get('description') or '').replace('\n', ' ')
            text(p, QRectF(rc.left() + 14, rc.top() + (4 if more else 0), rc.width() - 28, 18 if more else rc.height()), seen(o['label']), 13, WHITE, True)
            if more:
                text(p, QRectF(rc.left() + 14, rc.top() + 21, rc.width() - 28, 15), more, 11, GRAY)
        self.bar(p, 'type', QRectF(l + 14, y + len(q['options']) * OPTION_H, w - 28, OPTION_H - 8), 'Type your own answer')
        link = QRectF(l + 28, r.bottom() - 34, 150, 22)
        self.hits['claude'] = link
        text(p, link, f'Answer in {label(a.src)}', 12, GRAY)
        if len(a.qs) > 1:
            text(p, QRectF(r.right() - 90, r.bottom() - 34, 64, 22), f'{len(a.answers) + 1} of {len(a.qs)}', 12, GRAY, align=Qt.AlignRight | Qt.AlignVCenter)

    def draw_chat(self, p, r):
        pass  # ChatBox lies on top

    def row_h(self):
        return 42 if self.vert else 30

    def draw_files(self, p, box):
        text(p, QRectF(box.left() + 4, box.top(), 160, 18), 'Drag out to use' if not self.vert else 'Files', 11, GRAY)
        clear = QRectF(box.right() - 48, box.top(), 44, 18)
        text(p, clear, 'Clear', 11, WHITE, True, Qt.AlignRight | Qt.AlignVCenter)
        self.hits['clear'] = clear
        n = 5
        size = box.width() / n
        for i, f in enumerate(self.files):
            tile = QRectF(box.left() + i * size, box.top() + 20, size, 58)
            self.hits[f'file:{i}'] = tile
            pm, side = f['pm'], 34 if not self.vert else 30
            k = side / max(1, pm.width(), pm.height())
            w, h = pm.width() * k, pm.height() * k
            p.drawPixmap(QRectF(tile.center().x() - w / 2, tile.top() + 2 + (side - h) / 2, w, h), pm, QRectF(pm.rect()))
            text(p, QRectF(tile.left() + 3, tile.top() + side + 6, size - 6, 14), f['name'], 10, GRAY, align=Qt.AlignCenter)

    def draw_media(self, p, r):
        c = r.center()
        if self.lines and not self.vert:  # sing along
            self.art(p, QRectF(r.left() + 6, r.top() + 6, 25, 25), 8)
            self.bars(p, r.right() - 32, c.y(), True)
            pos = self.song_pos()
            start, words = extras.line_at(self.lines, pos)
            f = max(0.0, min(1.0, (pos - start) / 0.3))
            col = QColor(255, 255, 255, int(255 * f))
            text(p, QRectF(r.left() + 40, r.top() + 7 * (1 - f) ** 2, r.width() - 84, r.height()), words or '♪', 14, col, True, Qt.AlignCenter)
            return
        if self.vert:
            self.art(p, QRectF(c.x() - 12.5, r.top() + 6, 25, 25), 8)
            self.bars(p, c.x() - 9.75, r.bottom() - 20, True)
        else:
            self.art(p, QRectF(r.left() + 6, r.top() + 6, 25, 25), 8)
            self.bars(p, r.right() - 32, c.y(), True)
        self.lights(p, c, self.vert)

    def draw_notif(self, p, r):
        c = self.cur
        if not c:
            return
        l, t, w = r.left(), r.top(), r.width()
        ic = QRectF(l + 16, t + 16, 44, 44) if self.vert else QRectF(l + 16, t + 16, 52, 52)
        if c.get('dot'):
            draw_dot(p, ic.center(), 9, c['dot'], pulse_val('attention'))
        elif c.get('pm'):
            rounded_pixmap(p, ic, c['pm'], 12)
        else:
            p.setPen(Qt.NoPen); p.setBrush(QColor(50, 50, 56)); p.drawRoundedRect(ic, 12, 12)
            text(p, ic, (c['app'] or '?')[:1].upper(), 22, WHITE, True, Qt.AlignCenter)
        if self.vert:
            text(p, QRectF(l + 70, t + 20, w - 86, 16), c['app'], 11, GRAY)
            text(p, QRectF(l + 70, t + 38, w - 86, 16), 'now', 11, GRAY)
            text(p, QRectF(l + 16, t + 72, w - 32, 22), c['title'], 15, WHITE, True)
            p.setFont(font(13)); p.setPen(QColor(200, 200, 205))
            p.drawText(QRectF(l + 16, t + 98, w - 32, r.height() - 112),
                       Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignTop, c['body'][:220])
        else:
            x, tw = l + 82, w - 82 - 22
            text(p, QRectF(x, t + 14, tw - 40, 16), c['app'], 11, GRAY)
            text(p, QRectF(x + tw - 40, t + 14, 40, 16), 'now', 11, GRAY, align=Qt.AlignRight | Qt.AlignVCenter)
            text(p, QRectF(x, t + 32, tw, 20), c['title'], 15, WHITE, True)
            text(p, QRectF(x, t + 54, tw, 18), c['body'], 13, QColor(200, 200, 205))

    def draw_expanded(self, p, r):
        m = self.media
        if not m:
            return
        l, t, w = r.left(), r.top(), r.width()
        if self.vert:  # 9:16 card: big art on top
            s = w - 36
            self.art(p, QRectF(l + 18, t + 18, s, s), 22)
            y, tx, tw = t + 18 + s + 16, l + 18, w - 36 - 34
            self.bars(p, r.right() - 40, y + 12, m['playing'])
            self.lights(p, QPointF(r.center().x(), r.bottom() - 20))
            by = y + 74
        else:
            self.art(p, QRectF(l + 18, t + 18, 68, 68), 16)
            y, tx, tw = t + 22, l + 100, w - 100 - 70
            self.bars(p, r.right() - 42, t + 62, m['playing'])
            self.lights(p, QPointF(r.right() - 32, t + 30))
            by = t + 108
        text(p, QRectF(tx, y, tw, 22), m['title'], 16, WHITE, True)
        text(p, QRectF(tx, y + 24, tw, 20), m['artist'], 13, GRAY)
        text(p, QRectF(tx, y + 44, tw, 16), m['app'], 11, QColor(110, 110, 115))
        bx, bw = l + 18, w - 36
        dur = m['dur']
        if dur > 0:
            pos = self.song_pos()
            p.setPen(Qt.NoPen); p.setBrush(QColor(60, 60, 66)); p.drawRoundedRect(QRectF(bx, by, bw, 5), 2.5, 2.5)
            p.setBrush(WHITE); p.drawRoundedRect(QRectF(bx, by, bw * pos / dur, 5), 2.5, 2.5)
            text(p, QRectF(bx, by + 9, 60, 14), fmt(pos), 11, GRAY)
            text(p, QRectF(bx + bw - 60, by + 9, 60, 14), '-' + fmt(dur - pos), 11, GRAY,
                 align=Qt.AlignRight | Qt.AlignVCenter)
        cx, cy, dx = r.center().x(), by + 46, min(76, bw / 3)
        self.hits = {}
        for name, k, glyph, size in (('try_skip_previous_async', -1, '', 20),
                                     ('try_toggle_play_pause_async', 0, '' if m['playing'] else '', 26),
                                     ('try_skip_next_async', 1, '', 20)):
            rc = QRectF(cx + k * dx - 24, cy - 22, 48, 44)
            self.hits[name] = rc
            p.setFont(QFont(ICON_FONT, size)); p.setPen(WHITE)
            p.drawText(rc, Qt.AlignCenter, glyph)


def tray_icon():
    pm = QPixmap(32, 32); pm.fill(Qt.transparent)
    p = QPainter(pm); p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen); p.setBrush(QColor(20, 20, 22)); p.drawRoundedRect(QRectF(1, 9, 30, 14), 7, 7)
    p.setBrush(QColor('#28c840')); p.drawEllipse(QPointF(24, 16), 3, 3); p.end()
    return QIcon(pm)


def main():
    if not sys.stderr:  # pythonw has none, so a crash would leave no trace
        sys.stderr = open(Path(__file__).with_name('island_log.txt'), 'a', buffering=1, encoding='utf-8')
    faulthandler.enable()
    app = QApplication(QT_ARGS)
    app.setQuitOnLastWindowClosed(False)
    bridge, ai = Bridge(), AI()
    try:
        srv = Server(('127.0.0.1', PORT), http_handler(bridge))
    except OSError:
        try:
            urllib.request.urlopen(f'http://127.0.0.1:{PORT}/here', timeout=3).close()  # the shortcut was clicked again: show where it is
        except OSError:
            pass
        sys.exit('Dynamic Island already running')
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    island = Island(ai)
    bridge.ai.connect(island.on_ai)
    bridge.ask.connect(island.on_ask)
    bridge.ask_over.connect(island.on_ask_over)
    bridge.stop.connect(island.on_stop); bridge.stop_over.connect(island.on_stop_over)
    bridge.notif.connect(island.on_notif)
    bridge.notif.connect(lambda d: ai.from_notification(d['app'] or '', f"{d['title']} {d['body']}"))
    bridge.media.connect(island.on_media)
    ai.alert.connect(island.on_alert)

    threading.Thread(target=LOOP.run_forever, daemon=True).start()
    asyncio.run_coroutine_threadsafe(notif_loop(bridge), LOOP)
    asyncio.run_coroutine_threadsafe(media_loop(bridge), LOOP)

    tray = QSystemTrayIcon(tray_icon(), app)
    menu = QMenu()
    link = menu.addAction('Connect my AI agents'); link.setCheckable(True); link.setChecked(island.cfg.value('link', True, bool))
    failed = {}

    def say(title, body=''):
        island.on_notif({'app': 'Dynamic Island', 'title': title, 'body': body, 'icon': None})

    def link_agents():
        """Add the hooks to every agent on this PC that doesn't have them yet, or take them all out again."""
        on, new = link.isChecked(), []
        for key, a in agents.AGENTS.items():
            if agents.connected(key) == on or (on and not agents.installed(key)):
                continue
            try:
                agents.connect(key, on)
                failed.pop(key, None); new.append(a)
            except (ValueError, TypeError, AttributeError, OSError) as e:  # settings it can't read are left alone
                if failed.get(key) != str(e):
                    failed[key] = str(e); say(f"Couldn't change the settings of {a.name}", str(e))
        if new:
            say('Connected' if on else 'Disconnected', ', '.join(a.name for a in new))
        for a in new:
            if on and a.todo:
                say(f'{a.name}: one step left', a.todo)
    link.triggered.connect(lambda on: (island.cfg.setValue('link', on), link_agents()))
    every = QTimer(app); every.setInterval(60_000); every.timeout.connect(lambda: link.isChecked() and link_agents()); every.start()
    QTimer.singleShot(2000, link_agents)
    every.timeout.connect(extras.give_back); QTimer.singleShot(15_000, extras.give_back)

    snd = menu.addAction('Sound when an agent needs you'); snd.setCheckable(True); snd.setChecked(island.sound)

    def toggle_sound(on):
        island.sound = on; island.cfg.setValue('sound', on)
    snd.triggered.connect(toggle_sound)

    song = menu.addAction('Live lyrics (looks songs up on lrclib.net)'); song.setCheckable(True); song.setChecked(island.lyrics_on)
    song.triggered.connect(island.set_lyrics)

    auto = menu.addAction('Start with Windows'); auto.setCheckable(True)
    auto.setChecked(autostart(island.cfg.value('auto', True, bool)))  # written again on every start, so it survives a moved folder
    auto.triggered.connect(lambda on: (island.cfg.setValue('auto', on), autostart(on)))
    menu.addAction('Quit', app.quit)
    tray.setContextMenu(menu); tray.setToolTip('Dynamic Island'); tray.show()

    island.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
