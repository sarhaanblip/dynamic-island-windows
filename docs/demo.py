"""Draws the README's demo.gif: the island's real code, frame by frame, on a clock of its own.   python docs/demo.py   (needs ffmpeg)"""
import math, random, struct, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.dont_write_bytecode = True


class Clock:
    t, later = 5000.0, []


time.monotonic = lambda: Clock.t
time.time = lambda: 1_800_000_000 + Clock.t

from PySide6.QtCore import QBuffer, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QRadialGradient, QRegion, QTextCursor)
from PySide6.QtWidgets import QApplication, QWidget

import claude_link
import island as I

app = QApplication.instance() or QApplication(sys.argv)
I.QTimer.singleShot = lambda ms, f: Clock.later.append((Clock.t + ms / 1000, f))
AGENT = 'Your AI agent'  # the films are about any of them


def nameless():
    """Call the agent AGENT instead of Claude."""
    draw, step = I.text, I.ChatBox.show_step
    small = lambda s: s.replace(' ' + AGENT, ' y' + AGENT[1:])
    I.NAMES['claude'] = AGENT
    I.text = lambda p, rect, s, *a, **k: draw(p, rect, small(s), *a, **k)

    def show_step(box):
        step(box); box.field.setPlaceholderText(small(box.field.placeholderText())); box.open.setText(small(box.open.text()))
    I.ChatBox.show_step = show_step


class Stage:
    """The real island window, kept off the screen. Time only passes in step()."""
    def __init__(self):
        self.ai = I.AI(); self.w = w = I.Island(self.ai)
        w.sound, w.looking, w.jump, w.lyrics_on = False, (lambda src: False), (lambda who: None), False
        w.cfg = type('Cfg', (), {'setValue': lambda *a: None})()
        w.dock, w.anchor = 'top', w.screen().geometry().center(); w.anchor.setY(0); w.place(); w.r = w.target('idle')
        w.setAttribute(Qt.WA_DontShowOnScreen); w.box.setAttribute(Qt.WA_DontShowOnScreen)
        w.show(); self.anims = (w.ga, w.oa, w.ba)

    def step(self, dt):
        Clock.t += dt
        for at, f in sorted(Clock.later, key=lambda x: x[0]):
            if at <= Clock.t:
                Clock.later.remove((at, f)); f()
        for a in self.anims:
            if a.state() == a.State.Running:
                a.pause()
            if a.state() == a.State.Paused:
                at = min(a.duration(), a.currentTime() + round(dt * 1000)); a.setCurrentTime(at)
                if at >= a.duration():
                    a.stop()
        QApplication.sendPostedEvents()

    # --- what Claude Code would send ---
    def hook(self, ev, sid='a', **d):
        self.w.on_ai(*claude_link.read_event({'session_id': sid, 'hook_event_name': ev, **d}))

    def stop(self, words, sid='a', chat='Checkout fix', before=()):
        """Claude finished its turn; before = the chat up to there."""
        s = I.Stop({'agent': 'claude', 'session_id': sid, 'last_assistant_message': words}); I.RECORDS[s.src] = ('C:/shop', '')
        t = self.w.box.talks.setdefault(s.src, I.Talk('C:/shop', '', I.label(s.src)))

        def load():  # the real one reads the chat from Claude Code's files
            t.title, t.msgs = chat, t.msgs or list(before)
            if t.give and t.msgs[-1:] != [['ai', words]]:
                t.msgs.append(['ai', words])
        t.load = load
        self.w.on_stop(s)
        return s

    def ask(self, tool, sid='a', **inp):
        a = I.Ask({'agent': 'claude', 'session_id': sid, 'cwd': 'C:/shop', 'tool_name': tool, 'tool_input': inp}); self.w.on_ask(a)
        return a

    # --- everything else it can show ---
    def music(self, pos=30.0, lyrics=()):
        cover = QImage(256, 256, QImage.Format.Format_RGB32); p = QPainter(cover); film(p, 256, 256, 0, sun=(0.5, 0.45), size=0.26); p.end()
        art = QBuffer(); art.open(QBuffer.OpenModeFlag.WriteOnly); cover.save(art, 'PNG')
        self.w.on_media({'title': 'Night Train', 'artist': 'The Commuters', 'app': 'Music player', 'playing': True, 'pos': pos, 'dur': 214.0, 'art': bytes(art.data())})
        if lyrics:
            self.w.lyrics_on = True; self.w.on_lyrics(('Night Train', 'The Commuters'), list(lyrics)); self.w.refresh(); self.w._timers()

    def agents(self):
        for sid, what in (('b', 'Editing checkout.tsx'), ('c', 'Running the tests')):
            self.hook('PreToolUse', sid=sid, tool_name='Bash', tool_input={'command': 'x', 'description': what})
        self.ai.set('codex:a', 'done', quiet=True); self.ai.set('gemini:a', 'idle', quiet=True)

    def spot(self, name=None):
        """Middle of a button (or of the pill), in the island's own pixels."""
        return self.w.hits[name].center() if name else self.w.r.center()

    def draw(self, p, x, y, z, caret=True):
        """The island with the middle of its upper edge at x, y, z times its real size."""
        w, box = self.w, self.w.box
        for win, at, op in ((w, QPointF(0, 0), 1.0), (box, QPointF(box.pos() - w.pos()), w.op)):
            if win is box and not (box.isVisible() and w.mode == 'chat'):
                continue
            pm = QPixmap(math.ceil(win.width() * z), math.ceil(win.height() * z)); pm.setDevicePixelRatio(z); pm.fill(Qt.transparent)
            win.render(pm, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
            if win is box and caret and not box.field.isReadOnly() and Clock.t % 1 < 0.55:
                q = QPainter(pm); c = box.field.cursorRect().translated(box.field.viewport().mapTo(box, QPoint(0, 0)))
                q.fillRect(QRectF(c.x(), c.y(), 1.4, c.height()), QColor('#ff7a72')); q.end()
            p.setOpacity(op); p.save(); p.translate(x + (at.x() - w.width() / 2) * z, y + at.y() * z); p.scale(z, z)
            p.drawPixmap(QPointF(0, 0), pm); p.restore(); p.setOpacity(1)


LOOKS = {  # sky from top to bottom, sun, its glow, three rows of hills, the ground
    'evening': (('#4d0f10', '#8e1d17', '#e2492a', '#ff8a4c', '#5a1511'), '#ffe3c4', (255, 150, 90), ('#c23a24', '#86211a', '#3b0d0d'), (9, 3, 4)),
    'winter': (('#cfc4b6', '#e0d5c6', '#efe3d3', '#fbeedd', '#d9cab9'), '#d4301f', (255, 190, 160), ('#dccbb9', '#bfa793', '#6e4a40'), (58, 30, 26))}


def film(p, W, H, t, sun=(0.66, 0.40), size=0.17, speed=1.0, horizon=0.62, look='evening'):
    """A film to be interrupted: the view from a train window."""
    sky, disc, shine, hills, ground = LOOKS[look]
    p.save(); p.setClipRect(QRectF(0, 0, W, H)); p.setRenderHint(QPainter.Antialiasing)
    g = QLinearGradient(0, 0, 0, H)
    for at, col in zip((0, 0.28, horizon - 0.06, horizon + 0.02, 1), sky):
        g.setColorAt(max(0, min(1, at)), QColor(col))
    p.fillRect(QRectF(0, 0, W, H), g)
    c, r = QPointF(W * sun[0], H * sun[1]), H * size
    glow = QRadialGradient(c, r * 3.4); glow.setColorAt(0, QColor(*shine, 160)); glow.setColorAt(0.3, QColor(*shine, 90)); glow.setColorAt(1, QColor(*shine, 0))
    p.fillRect(QRectF(0, 0, W, H), glow)
    p.setPen(Qt.NoPen); p.setBrush(QColor(disc)); p.drawEllipse(c, r, r)
    u = H / 1000  # everything below is in thousandths of the height
    rnd = random.Random(7)
    waves = [[(rnd.uniform(0.6, 1.4), rnd.uniform(0, 6.28)) for _ in range(5)] for _ in range(4)]
    for i, (pace, base, tall, wide, col) in enumerate(((14, 0.0, 70, 520, hills[0]), (46, 0.055, 62, 300, hills[1]), (150, 0.13, 46, 210, hills[2]))):
        pts, x = [QPointF(0, H)], 0.0
        while x <= W + 8 * u:
            s = (x / u + t * pace * speed * 3) / wide
            y = sum(math.sin(s * f * (k + 1) * 1.7 + ph) / (k + 1.5) for k, (f, ph) in enumerate(waves[i]))
            if i == 2:  # a line of firs
                n = s * wide / 34; y += 0.9 * (1 - 2 * abs(n % 1 - 0.5)) * (0.5 + 0.5 * math.sin(math.floor(n) * 12.9898) ** 2)
            pts.append(QPointF(x, (horizon + base) * H - y * tall * u * 0.5)); x += 5 * u
        pts.append(QPointF(W, H)); p.setBrush(QColor(col)); p.drawPolygon(QPolygonF(pts))
    haze = QLinearGradient(0, H * (horizon - 0.05), 0, H * (horizon + 0.2)); haze.setColorAt(0, QColor(*shine, 0)); haze.setColorAt(0.4, QColor(*shine, 60)); haze.setColorAt(1, QColor(*shine, 0))
    p.fillRect(QRectF(0, H * (horizon - 0.05), W, H * 0.25), haze)
    gap, off = 900 * u, (t * 1500 * speed * u) % (900 * u)  # poles rush past, with their wires
    p.setPen(QPen(QColor(12, 4, 5), 3 * u))
    for k in range(-2, int(W / gap) + 3):
        x = k * gap - off + gap
        for lift in (0, 26, 52):
            wire = QPainterPath(QPointF(x, H * 0.33 + lift * u)); wire.quadTo(QPointF(x + gap / 2, H * 0.33 + (lift + 120) * u), QPointF(x + gap, H * 0.33 + lift * u)); p.setBrush(Qt.NoBrush); p.drawPath(wire)
    p.setPen(Qt.NoPen)
    for k in range(-2, int(W / gap) + 3):
        x = k * gap - off + gap
        for blur in range(15):
            p.setBrush(QColor(12, 4, 5, 34)); d = (blur - 7) * 2 * u * speed
            p.drawRect(QRectF(x - 9 * u + d, H * 0.3, 18 * u, H)); p.drawRect(QRectF(x - 60 * u + d, H * 0.325, 120 * u, 10 * u))
    g = QLinearGradient(0, H * 0.9, 0, H); g.setColorAt(0, QColor(*ground, 0)); g.setColorAt(1, QColor(*ground)); p.fillRect(QRectF(0, H * 0.86, W, H * 0.14 + 1), g)
    p.restore()


def cursor(p, x, y, z, down=0.0):
    p.save(); p.translate(x, y); p.scale(z * (1 - 0.14 * down), z * (1 - 0.14 * down))
    path = QPainterPath(QPointF(0, 0))
    for px, py in ((0, 17), (4.2, 13.2), (7, 19.6), (9.8, 18.4), (7.1, 12.2), (12.6, 12.2)):
        path.lineTo(px, py)
    path.closeSubpath()
    p.translate(0.8, 1.2); p.fillPath(path, QColor(0, 0, 0, 90)); p.translate(-0.8, -1.2)
    p.setPen(QPen(QColor(20, 20, 22), 1.3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)); p.setBrush(QColor(255, 255, 255)); p.drawPath(path); p.restore()


def ease(k):
    k = max(0.0, min(1.0, k)); return k * k * (3 - 2 * k)


def encoder(out, W, H, fps, *args):
    return subprocess.Popen(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'bgra', '-s', f'{W}x{H}', '-r', str(fps), '-i', '-', *args, str(out)], stdin=subprocess.PIPE)


ANSWER = 'The total is fixed. `qty` came from the form as text, so **2 + 1** gave **21**.\n\nAll tests pass. **Should I ship it now?**'
REPLY = 'yes, and tell me when it is live'


CUTS = ((0, 'evening'), (2.7, 'winter'), (6.2, 'evening'), (9.3, 'winter'), (12.5, 'evening'), (14.8, 'winter'))  # the film goes on behind it all


def make(out, W=800, H=450, fps=20, z=1.2, only=None):
    """only = second to save as a picture instead."""
    s, w = Stage(), None
    w = s.w; f, mouse, to, down = 0, [W * 0.74, H * 0.86], None, 0.0
    enc = None if only is not None else encoder(out, W, H, fps, '-vf', 'split[a][b];[a]palettegen=max_colors=256[p];[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle')
    here = lambda pt: (W / 2 + (pt.x() - w.width() / 2) * z, pt.y() * z)

    def click(name=None):
        w.repaint(); w.click(s.spot(name))
    # second -> what happens; the mouse gets 0.7 s to travel to a click
    plan = [(0.0, lambda: s.hook('PreToolUse', tool_name='Bash', tool_input={'command': 'npm test', 'description': 'Running the tests'})),
            (1.5, lambda: s.stop(ANSWER, before=[['me', 'the total in the cart is wrong']])),
            (3.3, 'go'), (4.0, 'click'),
            (7.6, lambda: (w.box.field.sent.emit(REPLY))),
            (8.6, lambda: s.hook('PreToolUse', tool_name='Bash', tool_input={'command': 'x', 'description': 'Building the shop'})),
            (10.0, lambda: s.ask('Bash', command='npm run deploy -- --prod')),
            (11.0, 'go allow'), (11.9, 'click allow'),
            (13.2, lambda: s.stop('It is live. The first order just came in with the right total.')),
            (16.4, lambda: w.box.leave.emit()), (17.4, None)]
    total = plan[-1][0]
    while f / fps < total:
        t = f / fps
        while plan and plan[0][0] <= t:
            _, do = plan.pop(0)
            if callable(do):
                do()
            elif do and do.startswith('go'):
                w.repaint(); to = (t, tuple(mouse), here(s.spot(do[3:] or None)))
            elif do:
                w.ask_t = -9; click(do[6:] or None); down = 1.0; to = (t + 0.5, tuple(mouse), (W * 0.74, H * 0.86))
        if 5.0 <= t < 7.4:
            w.box.field.setPlainText(REPLY[:int((t - 5.0) / 2.2 * len(REPLY)) + 1]); w.box.field.moveCursor(QTextCursor.End)
        if to and t >= to[0]:
            k = ease((t - to[0]) / 0.65); mouse = [a + (b - a) * k for a, b in zip(to[1], to[2])]
        s.step(1 / fps); down = max(0.0, down - 0.25)
        if only is None or abs(t - only) < 0.5 / fps:
            img = QImage(W, H, QImage.Format.Format_RGB32); p = QPainter(img); p.setRenderHint(QPainter.Antialiasing); p.setRenderHint(QPainter.SmoothPixmapTransform)
            shot = [name for at, name in CUTS if at <= t][-1]
            film(p, W, H, t, speed=0.35, look=shot, **({'sun': (0.16, 0.36), 'size': 0.2, 'horizon': 0.72} if shot == 'winter' else {}))
            s.draw(p, W / 2, 0, z); cursor(p, *mouse, 1.5, down); p.end()
            if only is not None:
                return img.save(str(out))
            enc.stdin.write(img.constBits())
        f += 1
    enc.stdin.close(); enc.wait()


def features(out, W=1600, H=900, z=1.75):
    """One picture of the smaller things."""
    def panel(s): s.agents(); s.w.using = {'Microphone': ['Discord']}; s.w.peek = True; s.w.refresh()
    def player(s): s.music(); s.w.expanded = True; s.w.refresh()
    def both(s): s.hook('PreToolUse', tool_name='Edit', tool_input={'file_path': 'checkout.tsx'}); s.music()
    def files(s): [s.w.add_files([str(HERE / n)]) for n in ('features.png', 'demo.gif', 'demo.py')]; s.agents(); s.w.peek = True; s.w.refresh()
    img = QImage(W, H, QImage.Format.Format_RGB32); p = QPainter(img); p.setRenderHint(QPainter.Antialiasing); p.setRenderHint(QPainter.SmoothPixmapTransform)
    scenes = ((panel, 'evening'), (player, 'winter'), (both, 'winter'), (files, 'evening'))
    for i, (scene, look) in enumerate(scenes):
        s = Stage(); scene(s)
        for _ in range(60):
            s.step(1 / 30)
        x, y, w, h = i % 2 * W / 2, i // 2 * H / 2, W / 2, H / 2
        p.save(); p.setClipRect(QRectF(x, y, w, h)); p.translate(x, y); film(p, w, h, 3.0 + i, look=look, **({'sun': (0.16, 0.5)} if look == 'winter' else {'sun': (0.8, 0.5)}))
        s.draw(p, w / 2, 0, z); p.restore(); s.w.hide()
    p.end(); img.save(str(out))


def icon(out, sizes=(256, 64, 48, 32, 24, 16)):
    """The desktop icon: the island with its red light on."""
    pics = []
    for n in sizes:
        img = QImage(n, n, QImage.Format_ARGB32); img.fill(0)
        p = QPainter(img); p.setRenderHint(QPainter.Antialiasing); p.scale(n / 256, n / 256); p.setPen(Qt.NoPen)
        g = QLinearGradient(0, 0, 0, 256); g.setColorAt(0, QColor('#b3261e')); g.setColorAt(1, QColor('#3a0a0c'))
        p.setBrush(g); p.drawRoundedRect(QRectF(8, 8, 240, 240), 58, 58)
        p.setBrush(QColor(0, 0, 0)); p.drawRoundedRect(QRectF(34, 84, 188, 88), 44, 44)
        for x, col in ((82, '#ff5f57'), (128, '#5a5a62'), (174, '#5a5a62')) if n > 32 else ((82, '#ff5f57'),):
            if x == 82:
                I.draw_dot(p, QPointF(x, 128), 17 if n > 32 else 24, col)
            else:
                p.setPen(Qt.NoPen); p.setBrush(QColor(col)); p.drawEllipse(QPointF(x, 128), 15, 15)
        p.end()
        buf = QBuffer(); buf.open(QBuffer.WriteOnly); img.save(buf, 'PNG'); pics.append(bytes(buf.data()))
    at, head = 6 + 16 * len(sizes), struct.pack('<HHH', 0, 1, len(sizes))
    for n, b in zip(sizes, pics):
        head += struct.pack('<BBBBHHII', n % 256, n % 256, 0, 0, 1, 32, len(b), at); at += len(b)
    Path(out).write_bytes(head + b''.join(pics))


if __name__ == '__main__':
    features(HERE / 'features.png'); nameless()
    if len(sys.argv) > 1:
        make(HERE / 'demo.png' if len(sys.argv) < 3 else sys.argv[2], only=float(sys.argv[1]))
    else:
        make(HERE / 'demo.gif'); print(round((HERE / 'demo.gif').stat().st_size / 1e6, 1), 'MB')
