"""Drives a real island window over real HTTP, on its own port.   python test_island.py [folder for screenshots]"""
import http.client, json, sys, threading, time

from collections import namedtuple

from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QImage, QLinearGradient, QPainter, QPixmap, QRegion
from PySide6.QtWidgets import QApplication, QWidget

import island as I

app = QApplication(I.QT_ARGS)
bridge, ai = I.Bridge(), I.AI()
srv = I.Server(('127.0.0.1', 0), I.http_handler(bridge))
port = srv.server_port
threading.Thread(target=srv.serve_forever, daemon=True).start()
w = I.Island(ai)
w.sound = False
w.full.stop(); w.hover.stop()  # the real mouse and other windows must not affect the test
w.looking = lambda src: False
jumped = []; w.jump = jumped.append
bridge.stop.connect(w.on_stop); bridge.stop_over.connect(w.on_stop_over)
bridge.ai.connect(w.on_ai); bridge.ask.connect(w.on_ask); bridge.ask_over.connect(w.on_ask_over)
ai.alert.connect(w.on_alert)
w.show()
SHOTS = sys.argv[1] if len(sys.argv) > 1 else None


def spin(s):
    """At least s seconds, and until the island stopped moving: on a busy laptop everything takes longer."""
    end = time.monotonic() + s
    while time.monotonic() < end or (s >= 0.5 and time.monotonic() < end + 10 and any(a.state() == a.State.Running for a in (w.ga, w.oa, w.ba))):
        app.processEvents(); time.sleep(0.005)


def until(what, s=30):
    end = time.monotonic() + s
    while not what():
        assert time.monotonic() < end, 'took too long'
        spin(0.05)


def shot(name):
    if not SHOTS:
        return
    pm = QPixmap(w.size() * 2); pm.setDevicePixelRatio(2)
    g = QLinearGradient(0, 0, w.width(), w.height()); g.setColorAt(0, QColor('#5b7fa6')); g.setColorAt(1, QColor('#c98a6b'))
    p = QPainter(pm); p.fillRect(w.rect(), g); w.render(p, I.QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren); p.end()
    pm.save(f'{SHOTS}/{name}.png')


class Call(threading.Thread):
    """A hook request running in the background, like Claude Code's."""
    def __init__(self, path, body, headers=None):
        super().__init__(daemon=True)
        self.c = http.client.HTTPConnection('127.0.0.1', port, timeout=20)
        self.args = ('POST', path, json.dumps(body), {'X-Island': '1', **(headers or {})})
        self.status = self.body = None
        self.start()

    def run(self):
        try:
            self.c.request(*self.args)
            r = self.c.getresponse(); self.body = r.read(); self.status = r.status
        except (OSError, http.client.HTTPException):
            pass


asked = [0]
bridge.ask.connect(lambda a: asked.__setitem__(0, asked[0] + 1)); bridge.stop.connect(lambda a: asked.__setitem__(0, asked[0] + 1))


def arrived(c):
    n = asked[0]
    until(lambda: asked[0] > n or c.status); spin(0.2)
    return c


def ask(command='git push', sid='aaaaaaaa1', tool='Bash', **inp):
    c = Call('/permission', {'session_id': sid, 'hook_event_name': 'PermissionRequest', 'cwd': r'C:\Code\shop',
                             'tool_name': tool, 'tool_input': inp or {'command': command}})
    return arrived(c)


def ready():
    while w.ask_t is None or time.monotonic() - w.ask_t < I.CLICK_GUARD + 0.1:
        spin(0.05)


def click(name):
    if w.asks:
        ready()
    w.repaint(); w.click(w.hits[name].center()); spin(0.6)


def state(sid='aaaaaaaa'):
    return ai.state.src.get('claude:' + sid, ['none'])[0]


def hook(ev, sid='aaaaaaaa1', **k):
    c = Call('/hook', {'session_id': sid, 'hook_event_name': ev, **k}); until(lambda: c.status); spin(0.1)


spin(0.3)

# what Claude is doing
hook('PreToolUse', tool_name='Edit', tool_input={'file_path': 'x/island.py'})
hook('UserPromptSubmit', sid='bbbbbbbb1')
hook('PreToolUse', sid='bbbbbbbb1', tool_name='Bash', tool_input={'command': 'npm test', 'description': 'Run the test suite'})
assert ai.state.rows()[0][1:3] == ['working', 2] and ai.state.rows()[0][4] == 'Run the test suite'
w.peek = True; w.refresh(); spin(1.0); shot('status'); w.peek = False; w.refresh()
hook('Interrupt', sid='bbbbbbbb1'); assert state('bbbbbbbb') == 'idle'
hook('SessionEnd', sid='bbbbbbbb1'); assert state('bbbbbbbb') == 'none'

# Allow, with an accidental early click ignored, and a late 'working' not hiding the red light
c = ask('git push origin main')
assert w.mode == 'ask' and state() == 'attention'
w.repaint(); w.click(w.hits['allow'].center()); spin(0.1)
assert c.is_alive() and w.asks, 'a click in the first moment must be ignored'
hook('PostToolUse'); assert state() == 'attention'
ready(); shot('ask')
click('allow'); c.join(20)
assert json.loads(c.body)['hookSpecificOutput']['decision'] == {'behavior': 'allow'} and state() == 'working' and not w.asks

# Deny
c = ask(); spin(0.8); click('deny'); c.join(20)
assert json.loads(c.body)['hookSpecificOutput']['decision']['behavior'] == 'deny'

# Answer in Claude = no decision
c = ask(); spin(0.8); click('claude'); c.join(20)
assert (c.status, c.body) == (200, b'') and state() == 'attention'

# answered in Claude's own window: it hangs up and the card goes away
c = ask(); assert w.asks
c.c.sock.shutdown(2); until(lambda: not w.asks); spin(0.3)
assert not w.asks and state() == 'working'

# a long command can't be allowed before its end was on screen
c = ask('\n'.join(f'echo step {i}' for i in range(30)) + '\nrm -rf important'); ready(); shot('ask_long')
click('allow'); assert c.is_alive() and w.ask_state() == 'more'
for _ in range(5):
    w.scroll_ask(9)
assert w.ask_state() == 'ok'; shot('ask_long_end')
click('allow'); c.join(20); assert b'"allow"' in c.body
c = ask('x' * (I.ASK_MAX + 1)); spin(0.8); w.scroll_ask(10 ** 6); click('allow')
assert c.is_alive() and w.ask_state() == 'long'
click('deny'); c.join(20)

# two at once: one after the other, and a notification waits its turn
c1, c2 = ask('first'), ask('second', sid='cccccccc1')
w.on_notif({'app': 'WhatsApp', 'title': 'Mom', 'body': 'call me', 'icon': None})
ready(); assert len(w.asks) == 2 and w.mode == 'ask'; shot('ask_two')
click('allow'); c1.join(20); assert c1.body and c2.is_alive()
spin(0.8); click('deny'); c2.join(20)
assert w.mode == 'notif' and w.cur['title'] == 'Mom'
w.click(QPointF()); spin(0.3)

# questions and plans are never Allow / Deny
c = ask(tool='AskUserQuestion', questions=[]); c.join(20)
assert (c.status, c.body) == (200, b'') and not w.asks

# a web page can't reach the island
for h in ({'Origin': 'https://evil.example'}, {'Host': 'evil.example'}, {'Sec-Fetch-Site': 'cross-site'}, {'X-Island': '0'}):
    c = Call('/permission', {'tool_name': 'Bash', 'tool_input': {'command': 'x'}}, h); c.join(20)
    assert c.status == 403 and not w.asks, h
c = Call('/hook', [1]); c.join(20); assert c.status == 400

# a second island on the same port is refused
try:
    I.Server(('127.0.0.1', port), I.http_handler(bridge))
except OSError:
    pass
else:
    raise AssertionError('two islands on one port')

# every dock: the card stays inside its window and on the screen
c = ask(tool='Edit', file_path=r'C:\Code\shop\cart.py', old_string='EDGE = 110', new_string='EDGE = 90\nCLICK_GUARD = 0.7')
scr = QApplication.primaryScreen().availableGeometry()
for dock, y in (('top', 0), ('left', 400), ('right', 400), ('free', 300), ('free', scr.bottom() - 60)):
    def go():
        w.dock, w.anchor = dock, I.QPoint(scr.center().x(), y)
        w.place()
    w.morph(go); spin(1.0); shot(f'edit_{dock}_{y}')
    assert w.rect().contains(w.r.toAlignedRect()), (dock, y, w.r, w.rect())
    assert w.y() + w.r.bottom() <= scr.bottom() + 1, (dock, y)
click('deny'); c.join(20)

def go():
    w.dock, w.anchor = 'top', I.QPoint(scr.center().x(), 0)
    w.place()
w.morph(go)
hook('SessionEnd'); hook('SessionEnd', sid='cccccccc1'); spin(0.6)
assert w.mode == 'idle', w.mode


# ---------------- questions Claude asks ----------------
Q = [{'question': 'Which database should the app use?', 'header': 'Database', 'multiSelect': False, 'options': [
        {'label': 'SQLite', 'description': 'One file, nothing to set up'}, {'label': 'Postgres', 'description': 'Better once many people use it'},
        {'label': 'Decide for me', 'description': ''}]},
     {'question': 'Dark mode?', 'header': 'Look', 'multiSelect': False, 'options': [{'label': 'Yes'}, {'label': 'No'}]}]


def question(qs):
    return arrived(Call('/question', {'session_id': 'dddddddd1', 'tool_name': 'AskUserQuestion', 'tool_input': {'questions': qs}}))


c = question(Q)
hook('PreToolUse', sid='dddddddd1', tool_name='AskUserQuestion', tool_input={})
assert w.mode == 'ask' and not w.queue and not w.cur, 'no second alert for a question that is on screen'
ready(); shot('question')
click('opt:1'); assert c.is_alive() and w.asks; ready(); shot('question_2')
click('opt:0'); c.join(20)
out = json.loads(c.body)['hookSpecificOutput']
assert out['permissionDecision'] == 'allow' and out['updatedInput']['questions'] == Q
assert out['updatedInput']['answers'] == {'Which database should the app use?': 'Postgres', 'Dark mode?': 'Yes'}
c = question([{**Q[0], 'question': 'long ' * 400}]); c.join(20); assert c.body == b'' and not w.asks  # would not fit
c = question(Q); w.looking = lambda src: True; w._sense(); c.join(20)  # the user opened Claude: let it ask there
assert c.body == b'' and not w.asks
c = question(Q); c.join(20); assert c.body == b'' and not w.asks
w.looking = lambda src: False; w.flash = None
hook('SessionEnd', sid='dddddddd1')

# ---------------- live pill, split bubble, lyrics ----------------
hook('PreToolUse', tool_name='Edit', tool_input={'file_path': 'x/checkout.tsx'}); spin(1.3)
hook('PreToolUse', tool_name='Edit', tool_input={'file_path': 'x/checkout.tsx'}); spin(0.6)
assert w.mode == 'live' and w.b == 0; shot('live')
w.repaint(); w.click(w.r.center()); assert w.chatting and w.box.src == 'claude:aaaaaaaa', 'its light opens its chat'; w.close_chat(); spin(0.6)
cover = QImage(64, 64, QImage.Format.Format_RGB32); cp = QPainter(cover); g = QLinearGradient(0, 0, 64, 64)
g.setColorAt(0, QColor('#ff5a3c')); g.setColorAt(1, QColor('#3b0f4a')); cp.fillRect(cover.rect(), g); cp.setPen(QColor('white')); cp.drawEllipse(18, 18, 28, 28); cp.end()


def play(playing=True):
    w.on_media({'title': 'Test Song', 'artist': 'Nobody', 'app': 'Player', 'playing': playing, 'pos': 30.0, 'dur': 200.0,
                'art': b'x'})
    w.pm_art, w.accent = QPixmap.fromImage(cover), QColor('#ff8a5c')
    spin(0.8)


play(); assert w.mode == 'live' and w.second == 'media' and w.b == 1; shot('split')
w.repaint(); w.click(w.bubble().center()); spin(0.6); assert w.mode == 'expanded'; w.expanded = False; w.refresh()
w.on_lyrics(('Other', 'Song'), [(0.0, 'x')]); assert not w.lines, 'late lyrics of the previous song'
w.lyrics_on = True; w.on_lyrics(('Test Song', 'Nobody'), [(0.0, 'these words are made up for the test'), (900.0, 'x')]); spin(0.8)
assert w.mode == 'media' and w.second == 'live' and w.r.width() == I.LYRICS_W; shot('lyrics')
w.lyrics_on, w.lines = False, []; w.on_media(None); hook('SessionEnd'); spin(0.6)
assert w.mode == 'idle' and w.b == 0

# ---------------- timer ----------------
w.set_timer(3); spin(0.7); assert w.mode == 'timer' and 170 < w.timer_secs() <= 180; shot('timer')
w.set_timer(7); assert w.timer_len == 10; w.set_timer(2); assert w.timer_len == 20; w.set_timer(-3); assert w.timer_len == 9, w.timer_len
w.click(w.r.center()); a = w.timer_secs(); spin(0.3); assert w.timer_secs() == a, 'paused'
w.click(w.r.center()); spin(0.2); assert w.timer_secs() < a
w.set_timer(-20); assert w.timer_secs() == 0; spin(0.3); assert w.mode == 'idle'
w.set_timer(1); w.timer_end = time.monotonic() - 1; w._fullscreen = lambda: None; w._sense()
assert w.cur['title'] == "Time's up" and not w.timer_secs(); w.click(QPointF()); spin(0.3)

# ---------------- charging, low battery, mic ----------------
Bat = namedtuple('Bat', 'percent power_plugged')
w.flash = w.plugged = None; w.low = False
w.sense_power(Bat(64, True)); assert not w.flash, 'nothing to say at startup'
w.sense_power(Bat(64, False)); w.sense_power(Bat(64, True)); spin(0.7); assert w.mode == 'flash'; shot('charging')
w.flash = None; w.sense_power(Bat(20, False)); assert w.flash[0] == 'Low battery'
w.flash = None; w.sense_power(Bat(19, False)); assert not w.flash, 'only once'
w.using = None; w.sense_using({'Microphone': ['Zoom'], 'Camera': []}); assert not w.flash
w.sense_using({'Microphone': ['Zoom'], 'Camera': ['Chrome']}); spin(0.7); assert w.flash[:2] == ('Camera on', 'Chrome')
w.flash = None; w.refresh(); spin(0.6)

# ---------------- file shelf ----------------
def drop(paths):
    mime = QMimeData(); mime.setUrls([QUrl.fromLocalFile(p) for p in paths])
    both = Qt.DropAction.CopyAction | Qt.DropAction.MoveAction
    e = QDragEnterEvent(I.QPoint(290, 20), both, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    w.dragEnterEvent(e); spin(0.6); assert w.mode == 'drop' and e.dropAction() == Qt.DropAction.CopyAction
    if not w.files:
        shot('drop')
    e = QDropEvent(QPointF(290, 20), both, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    e.setDropAction(Qt.DropAction.MoveAction); w.dropEvent(e); spin(0.6)
    assert e.dropAction() == Qt.DropAction.CopyAction, 'a move would delete the original file'


here = I.Path(I.__file__).parent
cover.save(str(here / '__pycache__' / 'cover.png'))
drop([str(here / '__pycache__' / 'cover.png')]); drop([str(here / 'island.py')]); drop([str(here / 'install.ps1'), str(here / 'README.md')])
assert [f['name'] for f in w.files] == ['cover.png', 'island.py', '2 files'] and w.mode == 'status'
hook('PreToolUse', tool_name='Read', tool_input={'file_path': 'x/notes.md'}); spin(0.7); shot('panel')
for i in range(4):
    w.add_files([f'{here}/gone{i}.txt'])
assert len(w.files) == 5
w.drag_out(w.files[-1]); assert len(w.files) == 4, 'a file that no longer exists leaves the shelf'
w.repaint(); w.click(w.hits['clear'].center()); assert not w.files
w.peek = False; w.refresh()

# ---------------- a Claude in its own window stops, and the chat goes on from the island ----------------
import os, subprocess, tempfile
from island import claude_link
tmp = tempfile.mkdtemp()
claude_link.SETTINGS = I.Path(tmp).resolve() / 'settings.json'  # its records are read from next to this file
record = claude_link.SETTINGS.parent / 'projects' / 'x' / 'd.jsonl'; record.parent.mkdir(parents=True)
box = w.box
box.left = lambda: None  # other windows must not affect the test


def said(who, words):
    """Claude Code writes its record like this."""
    with record.open('a', encoding='utf-8') as f:
        f.write(json.dumps({'type': {'me': 'user', 'ai': 'assistant'}[who], 'message': {'content': words if who == 'me' else [{'type': 'text', 'text': words}]}}) + '\n')


def both(name):
    """The island with the chat window on it."""
    if SHOTS:
        shot(name); pm = QPixmap(f'{SHOTS}/{name}.png'); pm.setDevicePixelRatio(2)
        p = QPainter(pm); at = box.pos() - w.pos(); over = QPixmap(box.size() * 2); over.setDevicePixelRatio(2); box.render(over)
        p.drawPixmap(at, over); p.end(); pm.save(f'{SHOTS}/{name}.png')


def stop(text, sid='dddddddd1', cwd=r'C:\Code\video'):
    c = Call('/stop', {'session_id': sid, 'hook_event_name': 'Stop', 'cwd': cwd, 'transcript_path': str(record) if sid == 'dddddddd1' else '', 'last_assistant_message': text}); c.c.timeout = 60
    return arrived(c)


pings = []; w.ping = lambda: pings.append(1)
said('me', 'Render both takes and score them.')
hook('PreToolUse', sid='dddddddd1', cwd=r'C:\Code\video', transcript_path=str(record), tool_name='Edit', tool_input={'file_path': 'x/video.py'})
q = 'The video is ready.\n\n| Take | Score |\n|---|---|\n| 1 | 64 |\n| 2 | 71 |\n\n**Should I upload take 2 now or wait until 6 pm?**'
c = stop(q); hook('PostToolUse', sid='dddddddd1'); spin(0.5)  # late news must not turn the red light off
assert state('dddddddd') == 'attention' and pings and w.cur['title'] == 'Claude asks you' and w.mode == 'notif' and c.is_alive(); shot('reply_ping')
w.cur = None; w.refresh(); spin(1.4); assert w.mode == 'live'; shot('reply_live')
w.click(w.r.center()); spin(0.9); assert w.mode == 'chat' and box.src == 'claude:dddddddd' and box.where.text() == 'video'; h = box.h; box.measure(); assert box.h == h, 'the first chat opens as high as its text needs'; both('reply_chat')
assert box.talk.msgs == [['me', 'Render both takes and score them.'], ['ai', q]], 'the real chat, not a new one'

# the reply goes to the same chat; the window stays and shows what Claude does with it, then the answer
box.field.setPlainText('wait until 6, größer title'); box.field.sent.emit(box.field.toPlainText()); c.join(20); spin(0.6)
assert c.status == 200 and c.body.decode() == 'wait until 6, größer title' and state('dddddddd') == 'working' and w.mode == 'chat' and box.isVisible()
said('ai', q); said('me', claude_link.MARK + 'wait until 6, größer title')
with record.open('a', encoding='utf-8') as f:
    f.write(json.dumps({'type': 'custom-title', 'customTitle': 'Channel trailer'}) + '\n')
hook('PreToolUse', sid='dddddddd1', tool_name='Edit', tool_input={'file_path': 'x/title.py'}); spin(0.4)
assert box.note.text() == 'Editing title.py' and box.note.isVisible(); both('chat_busy')
w.on_notif({'app': 'WhatsApp', 'title': 'Mom', 'body': 'call me', 'icon': None}); assert not w.cur, 'waits until the chat is closed'
c = stop('Done. The title is bigger and the upload is set for 6 pm.'); spin(0.6)
assert w.mode == 'chat' and not w.cur and not box.note.isVisible() and state('dddddddd') == 'idle' and len(box.talk.msgs) == 4 and box.where.text() == 'Channel trailer'; both('chat_answer')

# it asks for permission: the card takes over, then the chat comes back
p = ask('git push', sid='dddddddd1'); ready(); assert w.mode == 'ask' and not box.isVisible()
click('deny'); p.join(20); spin(0.5); assert w.mode == 'chat' and box.isVisible()

# a message written while it works is handed over when it stops, and nothing pops up for that
hook('UserPromptSubmit', sid='dddddddd1'); c.join(20); assert (c.status, c.body) == (200, b'') and not w.stops, 'typed in Claude itself'
box.field.sent.emit('and make it red'); assert box.talk.queued and box.note.text() == 'Thinking  ·  your message is next'; both('chat_queued')
box.field.setPlainText('one more'); box.field.sent.emit('one more'); assert box.field.toPlainText() == 'one more', 'only one message can wait'
c = stop('First part is done.'); c.join(20); assert c.body == b'and make it red' and not w.stops and state('dddddddd') == 'working' and not w.cur and w.mode == 'chat'
assert [m[1] for m in box.talk.msgs[-2:]] == ['First part is done.', 'and make it red']
box.field.clear(); box.field.sent.emit('never mind'); hook('Interrupt', sid='dddddddd1'); assert box.field.toPlainText() == 'never mind' and box.field.isReadOnly(), 'stopped by hand: the message comes back'
hook('UserPromptSubmit', sid='dddddddd1'); assert not box.field.isReadOnly()

# another chat keeps its own half-written message
c2 = stop('Other one here?', sid='ffffffff1', cwd=r'C:\Code\blog'); w.open_chat('claude:ffffffff'); assert not box.field.toPlainText() and box.where.text() == 'blog'
w.open_chat('claude:dddddddd'); assert box.field.toPlainText() == 'never mind'; box.field.clear()
assert any(n.get('chat') == 'claude:ffffffff' for n in w.queue); hook('SessionEnd', sid='ffffffff1'); c2.join(20)
assert 'claude:ffffffff' not in box.talks and w.mode == 'chat' and [n['title'] for n in w.queue] == ['Mom'], 'no ping from a Claude that is gone'

# closed while it works: the light shows it, a click on the light or the notification opens the same chat again
box.leave.emit(); spin(0.4); assert not box.isVisible() and w.cur['title'] == 'Mom'; w.click(QPointF()); spin(0.8); assert w.mode == 'live'
w.click(w.r.center()); spin(0.7); assert w.mode == 'chat' and box.src == 'claude:dddddddd'; box.leave.emit(); spin(0.5)

# a long answer without a question = green; no pictures and no HTML from an answer
c = stop("""Found it. `qty` comes from the form as **text**, so `"2" + 1` gives `"21"`.

```js
const total = items.reduce(
  (sum, i) => sum + i.price * Number(i.qty), 0)
```

What I changed:

1. `checkout.tsx` now turns the quantity into a number.
2. The test for two items passes again.

![x](file://10.0.0.1/share/x.png) More in the [docs](https://react.dev) <b>raw</b>.
""" + 'The same mistake is in the invoice page. ' * 12)
spin(0.5); assert state('dddddddd') == 'done' and w.cur['title'] == 'Claude is done' and w.cur['body'].startswith('Found it. qty comes from the form as text'); shot('chat_notif')
w.click(QPointF()); spin(0.9); assert w.mode == 'chat' and w.r.height() == 430 and state('dddddddd') == 'idle'; both('chat_long')
assert '[picture: x] More in the docs' in box.view.toPlainText() and '\ufffc' not in box.view.toPlainText()
box.leave.emit(); spin(0.5)

# Claude is closed while it waits
c = stop('Which one?'); assert w.stops; c.c.sock.shutdown(2); until(lambda: not w.stops)
w.open_chat('claude:dddddddd'); assert box.field.isReadOnly(); box.field.setPlainText('too late'); box.field.sent.emit('too late'); assert box.field.toPlainText() == 'too late', 'nothing is lost'
hook('SessionEnd', sid='dddddddd1'); assert not box.talks and not w.chatting and state('dddddddd') == 'none'; w.cur = None; w.refresh()

# the real hook script: a reply ends it with code 2 (that wakes Claude), a Claude run by a script only changes the light
def hook_script(attended, text):
    p = subprocess.Popen([sys.executable, claude_link.__file__, '--wait', f'http://127.0.0.1:{port}/stop'], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, env={**os.environ, 'CLAUDE_CODE_SESSION_ATTENDED': attended, 'CLAUDE_CODE_ENTRYPOINT': 'claude-desktop'})
    p.stdin.write(json.dumps({'session_id': 'dddddddd1', 'hook_event_name': 'Stop', 'cwd': tmp, 'last_assistant_message': text}).encode()); p.stdin.close()
    return p


p = hook_script('1', 'Ship it?'); until(lambda: w.stops); w.open_chat('claude:dddddddd'); spin(0.5); box.field.sent.emit('jä, ship it'); w.close_chat()
until(lambda: p.poll() is not None); assert p.returncode == 2 and p.stdout.read().decode().endswith('\n\njä, ship it') and not p.stderr.read()
p = hook_script('1', 'Ship it?'); until(lambda: w.stops); hook('UserPromptSubmit', sid='dddddddd1'); spin(1.6); hook('UserPromptSubmit', sid='dddddddd1')
until(lambda: p.poll() is not None); assert p.returncode == 0 and not p.stdout.read(), 'answered in Claude: nothing to say'
p = hook_script('0', 'Ship it?'); until(lambda: p.poll() is not None); spin(0.3); assert p.returncode == 0 and not w.stops and state('dddddddd') == 'done'
w.cur, w.queue = None, []; hook('SessionEnd', sid='dddddddd1'); w.refresh(); spin(0.5)

# over a film: only what needs an answer shows, and it stays as the small red light
del w._fullscreen; w.set_timer(-20); w.using = None; real, I.screen_state = I.screen_state, lambda: 2
w.sense_using = w.sense_power = lambda *a: None
w._sense(); assert not w.isVisible() and w.film
w.on_notif({'app': 'WhatsApp', 'title': 'Mom', 'body': 'call me', 'icon': None}); c0 = stop('Tests pass.', sid='eeeeeeee1'); w._sense(); assert not w.isVisible() and not w.cur
c = stop('Delete the old take?'); w._sense(); spin(0.6); assert w.isVisible() and w.mode == 'notif' and w.cur['title'] == 'Claude asks you'
w.cur = None; w.refresh(); w._sense(); spin(0.6); assert w.isVisible() and w.mode == 'live'
w.click(w.r.center()); spin(0.7); assert box.src == 'claude:dddddddd' and w.mode == 'chat'
w.close_chat(); w._sense(); assert w.isVisible(), 'closed without an answer: the red light stays'
w.open_chat('claude:dddddddd'); spin(0.5); box.field.sent.emit('yes'); c.join(20); assert c.body == b'yes'; w._sense(); assert not w.isVisible(), 'back to the film'
c = stop('Deleted.'); w._sense(); assert w.isVisible() and w.cur['title'] == 'Claude answered', 'the answer to a reply from the island'
w.cur = None; w.refresh(); w._sense(); assert not w.isVisible()
c = stop('And the thumbnail?'); w._sense(); w.open_chat('claude:dddddddd'); spin(0.3); w.seen(box.src); w.close_chat(); w.cur = None; w._sense(); assert not w.isVisible(), 'closed with the cross: seen'
w.looking = lambda src: True; c = stop('Really?'); assert w.wanted(); w.stops['claude:dddddddd'].t -= 6; w._sense(); assert not w.wanted(); w.looking = lambda src: False
I.screen_state = real; w._fullscreen = lambda: None; w.show(); w.film = False; w.cur = None
for sid in ('dddddddd1', 'eeeeeeee1'):
    hook('SessionEnd', sid=sid)
w.refresh(); spin(0.5)

# a question with buttons, answered in the user's own words
two = [{'question': 'Which colour?', 'header': 'a', 'options': [{'label': 'Red'}, {'label': 'Blue'}]}, {'question': 'Sure?', 'header': 'b', 'options': [{'label': 'Yes'}, {'label': 'No'}]}]
c = Call('/question', {'session_id': 'dddddddd1', 'cwd': r'C:\Code\video', 'tool_name': 'AskUserQuestion', 'tool_input': {'questions': two}}); arrived(c); ready(); shot('type_card')
click('type'); assert w.mode == 'chat' and box.src == 'typed' and 'Which colour?' in box.view.toPlainText(); both('type_chat')
w.close_chat(); spin(0.5); assert w.mode == 'ask' and 'typed' not in box.talks
click('type'); box.field.setPlainText('dark crimson'); box.field.sent.emit('dark crimson'); spin(0.5); assert w.mode == 'ask' and c.is_alive()
click('opt:0'); c.join(20); assert json.loads(c.body)['hookSpecificOutput']['updatedInput']['answers'] == {'Which colour?': 'dark crimson', 'Sure?': 'Yes'}
hook('SessionEnd', sid='dddddddd1'); w.refresh(); spin(0.5)

# ---------------- the other agents, each through its real hook command in its own shell ----------------
import agents


def agent(key, ev, body):
    """Run the hooks this agent would run for this event."""
    h = agents.hooks(key)[ev][0]; h = h['hooks'][0] if 'hooks' in h else h
    line = h['command'].replace(str(I.PORT), str(port)) if 'command' in h and 'args' not in h else None
    if not line:
        run = [h.get('exec') or h['command']] + [a.replace(str(I.PORT), str(port)) for a in h['args']]
    elif key in ('gemini', 'cursor'):
        run = ['powershell.exe', '-NoProfile', '-Command', line]
    else:
        run = line if key == 'hermes' else 'cmd.exe /C ' + line
    p = subprocess.Popen(run, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    p.stdin.write(json.dumps(body, ensure_ascii=False).encode()); p.stdin.close()
    return p


def over(p):
    until(lambda: p.poll() is not None); spin(0.1); assert not p.stderr.read()
    return json.loads(p.stdout.read())


CHATS = {  # what each agent sends: a prompt, a step, the end of its turn with a question
    'codex': [('UserPromptSubmit', {'prompt': 'fix it'}), ('PreToolUse', {'tool_name': 'Bash', 'tool_input': {'command': 'npm test'}}), ('Stop', {'last_assistant_message': 'Grün. Ship it?'})],
    'qwen': [('UserPromptSubmit', {'prompt': 'fix it'}), ('PreToolUse', {'tool_name': 'run_shell_command', 'tool_input': {'command': 'npm test'}}), ('Stop', {'last_assistant_message': 'Grün. Ship it?'})],
    'gemini': [('BeforeAgent', {'prompt': 'fix it'}), ('BeforeTool', {'tool_name': 'run_shell_command', 'tool_input': {'command': 'npm test'}}), ('AfterAgent', {'prompt_response': 'Grün. Ship it?'})],
    'cursor': [('beforeSubmitPrompt', {'prompt': 'fix it'}), ('postToolUse', {'tool_name': 'Shell'}), ('afterAgentResponse', {'text': 'Grün. Ship it?'}), ('stop', {'status': 'completed'})],
    'antigravity': [('PreInvocation', {'lastUserInput': 'fix it', 'invocationNum': 0}), ('PreToolUse', {'toolCall': {'name': 'run_command', 'args': {'CommandLine': 'npm test'}}}), ('Stop', {})],
    'droid': [('UserPromptSubmit', {'prompt': 'fix it'}), ('PreToolUse', {'tool_name': 'Execute', 'tool_input': {'command': 'npm test'}}), ('Stop', {})],
    'copilot': [('UserPromptSubmit', {'prompt': 'fix it'}), ('PostToolUse', {'tool_name': 'powershell'}), ('Stop', {})],
}
agents.HOME = I.Path(tmp).resolve()  # for those that only name their record
for key, folder in (('antigravity', '.gemini'), ('droid', '.factory'), ('copilot', '.copilot')):
    rec = agents.HOME / folder / 'chat.jsonl'; rec.parent.mkdir()
    rec.write_text(json.dumps({'type': 'PLANNER_RESPONSE', 'content': 'Grün. Ship it?'} if key == 'antigravity' else {'type': 'assistant.message', 'data': {'content': 'Grün. Ship it?'}} if key == 'copilot'
                              else {'type': 'message', 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': 'Grün. Ship it?'}]}}, ensure_ascii=False), 'utf-8')
    CHATS[key][-1][1]['transcriptPath' if key == 'antigravity' else 'transcript_path'] = str(rec)
for key, events in CHATS.items():
    name, src = agents.AGENTS[key].name, f'{key}:12345678'
    def base(ev, more):
        ids = {'conversationId': 'x-12345678', 'hookEventName': ev, 'workspacePaths': [r'C:\Code\shop']} if key == 'antigravity' else \
              {'conversation_id': 'x-12345678', 'hook_event_name': ev, 'workspace_roots': ['/c:/Code/shop']} if key == 'cursor' else {'session_id': 'x-12345678', 'hook_event_name': ev, 'cwd': r'C:\Code\shop'}
        return {**ids, **more}
    for ev, more in events[:-1]:
        assert over(agent(key, ev, base(ev, more))) == {}, key
        if ev in ('PreToolUse', 'BeforeTool'):
            assert ai.state.src[src][0] == 'working' and ai.state.src[src][3] == 'npm test', (key, ai.state.src)
    p = agent(key, events[-1][0], base(*events[-1])); until(lambda: src in w.stops); spin(0.6)
    assert w.mode == 'notif' and w.cur['title'] == f'{name} asks you' and w.cur['body'] == 'Grün. Ship it?', (key, w.cur)
    w.click(w.r.center()); spin(0.7); assert w.mode == 'chat' and box.name.text() == name and box.field.placeholderText() == f'Reply to {name}'
    assert box.talk.msgs == [['me', 'fix it'], ['ai', 'Grün. Ship it?']], (key, box.talk.msgs); both(f'agent_{key}')
    box.field.sent.emit('jä, ship it'); said = over(p); assert (said.get('reason') or said['followup_message']).endswith('jä, ship it'), (key, said)
    assert ai.state.src[src][0] == 'working' and box.talk.msgs[-1] == ['me', 'jä, ship it']; w.close_chat()
    p = agent(key, events[-1][0], base(*events[-1])); until(lambda: src in w.stops)  # the user goes to its own window: it may stop at once
    w.looking = lambda s: True; w._sense(); assert over(p) == {} and not w.stops and ai.state.src[src][0] in ('idle', 'done'), key; w.looking = lambda s: False
    ai.set(src, 'end'); w.box.forget(src); agents.LOG.pop(src); w.cur, w.queue = None, []; w.refresh(); spin(0.3)

# Allow and Deny for the agents that ask a hook first; at its own window it asks there
for key in ('codex', 'qwen'):
    body = {'session_id': 'x-12345678', 'hook_event_name': 'PermissionRequest', 'cwd': r'C:\Code\shop', 'tool_name': 'Bash', 'tool_input': {'command': 'git push'}}
    p = agent(key, 'PermissionRequest', body); until(lambda: w.asks); spin(0.6); shot(f'ask_{key}'); click('allow'); assert over(p)['hookSpecificOutput']['decision'] == {'behavior': 'allow'}
    p = agent(key, 'PermissionRequest', body); until(lambda: w.asks); w.looking = lambda s: True; w._sense(); until(lambda: p.poll() is not None); assert not p.stdout.read(); w.looking = lambda s: False
    ai.set(f'{key}:12345678', 'end')
# Hermes takes no reply from a hook: its light turns red and a click opens its window
assert over(agent('hermes', 'post_llm_call', {'session_id': 'x-12345678', 'hook_event_name': 'post_llm_call', 'extra': {'user_message': 'hi', 'assistant_response': 'Which one?'}})) == {}
assert ai.state.src['hermes:12345678'][0] == 'attention' and w.cur['title'] == 'Hermes needs you' and w.cur['body'] == 'Which one?' and w.mode == 'notif'; spin(0.6)
w.click(w.r.center()); assert jumped[-1] == 'Hermes'; ai.set('hermes:12345678', 'end'); w.cur, w.queue = None, []
# an agent that a script runs is never kept waiting
real, I.extras.host = I.extras.host, lambda port, who: (set(), True)
assert over(agent('codex', 'Stop', {'session_id': 'script-1', 'hook_event_name': 'Stop', 'last_assistant_message': 'Ship it?'})) == {} and not w.stops and ai.state.src['codex:script-1'][0] == 'idle' and not w.cur
I.extras.host = real; ai.set('codex:script-1', 'end'); I.agents.LOG.clear(); w.refresh(); spin(0.5)

# ---------------- every shape fits its window, in both directions ----------------
w.files = [{'paths': ['x'], 'name': 'x', 'pm': QPixmap(10, 10)}]
for dock in ('left', 'top'):
    w.dock = dock; w.place()
    for m in list(I.SIZES['h']) + ['status', 'chat']:
        box.h = 430
        assert w.rect().contains(w.target(m).toAlignedRect()), (dock, m, w.target(m))
w.files = []; box.h = 240
w.dock = 'left'; w.place(); play(); w.set_timer(4); spin(0.8); shot('side')

w.hide()
print('test_island ok')
