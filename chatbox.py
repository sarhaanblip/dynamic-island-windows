"""The chat that opens on the island: a small window of its own on top of the pill, because the pill never takes the keyboard."""
import os, time
from pathlib import Path

from claude_link import chat_name, history
from PySide6.QtCore import Qt, QEvent, QRectF, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QDesktopServices, QFontMetrics, QKeySequence, QLinearGradient, QPainter, QPen, QShortcut,
                           QTextBlockFormat, QTextCharFormat, QTextCursor, QTextDocument, QTextDocumentFragment, QTextFormat, QTextTable)
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QTextBrowser, QVBoxLayout, QWidget

STYLE = '''
* { font-family: "Segoe UI Variable Display", "Segoe UI"; font-size: 14px; color: #f2f2f4; border: none; background: transparent; outline: none; }
#box { background: #000000; }
QPushButton { color: #96969b; font-size: 12px; padding: 4px 8px; border-radius: 8px; }
QPushButton:hover, QPushButton:focus { color: #ffffff; background: #1f1f23; }
QLabel { color: #96969b; font-size: 12px; padding-left: 8px; }
QLabel#name { color: #ffffff; font-size: 14px; font-weight: 700; }
QPlainTextEdit { background: #18181b; border: 1px solid #2c2c30; border-radius: 18px; padding: 5px 10px; selection-background-color: #a3322d; }
QPlainTextEdit:focus { border-color: #5a5a62; }
QTextBrowser { selection-background-color: #a3322d; }
QScrollBar:vertical { width: 5px; }
QScrollBar::handle:vertical { background: #4a4a50; border-radius: 2px; min-height: 24px; }
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page { background: none; height: 0; }
QToolTip { background: #18181b; color: #f2f2f4; border: 1px solid #2c2c30; }
'''


class Talk:
    """The chat with one agent that is open in its own window."""
    def __init__(self, cwd, path='', who='Claude'):
        self.cwd, self.path, self.who = cwd, path, who  # its folder, its record (a file, or the list the island keeps itself), the agent
        self.title = ''     # its name in Claude's window
        self.msgs = []      # [who, words], who = me / ai
        self.last = ''      # its newest answer
        self.give = None    # give(words) hands the agent a reply; None while it works
        self.step = None    # what it is doing; None = nothing
        self.sent, self.queued = '', False  # the newest message from here; True = the agent gets it when it stops
        self.draft = ''

    def load(self):
        """The real chat, plus what was just sent from here."""
        if isinstance(self.path, list):
            self.msgs = [list(m) for m in self.path[-12:]]
        else:
            self.title = chat_name(self.path)
            self.msgs = history(self.path, self.last if self.give else '')
        if self.sent and (self.queued or self.sent != next((w for who, w in reversed(self.msgs) if who == 'me'), '')):
            self.msgs.append(['me', self.sent])

    @property
    def name(self):
        return self.title or ('Home' if Path(self.cwd) == Path.home() else os.path.basename(self.cwd.rstrip('\\/')) or self.cwd)


def answer_doc(words):
    """Markdown -> document without pictures: just drawing one would make this PC fetch it, even from another computer."""
    doc = QTextDocument()
    doc.setMarkdown(words, QTextDocument.MarkdownFeature.MarkdownDialectGitHub | QTextDocument.MarkdownFeature.MarkdownNoHTML)
    while not (cur := doc.find('\ufffc')).isNull():
        alt = str(cur.charFormat().property(QTextFormat.ImageAltText) or '').replace('\ufffc', '')
        cur.insertText(f'[picture{": " + alt if alt else ""}]', QTextCharFormat())
    return doc


def plain(words):
    """The first words of an answer, on one line, without its formatting."""
    return ' '.join(answer_doc(words[:600]).toPlainText().split())[:200]


def shimmer(rect):
    """Grey text with a light sweeping over it."""
    x = rect.left() + (time.monotonic() * 0.6 % 1.7 - 0.35) * rect.width()
    g = QLinearGradient(x - 55, 0, x + 55, 0)
    for at, col in ((0, '#9c9ca4'), (0.5, '#ffffff'), (1, '#9c9ca4')):
        g.setColorAt(at, QColor(col))
    return QPen(QBrush(g), 1)


class Note(QLabel):
    """What the agent is doing right now."""
    def paintEvent(self, e):
        p, box = QPainter(self), self.rect().adjusted(8, 0, -8, 0)
        p.setPen(shimmer(box))
        p.drawText(box, Qt.AlignLeft | Qt.AlignVCenter, self.fontMetrics().elidedText(self.text(), Qt.ElideRight, box.width()))


class View(QTextBrowser):
    """The chat. The user's own messages sit in bubbles on the right."""
    MINE = QTextFormat.UserProperty + 1

    def mine(self):
        b = self.document().begin()
        while b.isValid():
            if b.blockFormat().hasProperty(self.MINE):
                yield b
            b = b.next()

    def fit(self):
        wide, fm = self.viewport().width() - 24, QFontMetrics(self.document().defaultFont())
        for b in self.mine():
            f, text = b.blockFormat(), b.text().replace('\u2028', '\n')
            f.setLeftMargin(max(60, wide - 12 - 2 - fm.boundingRect(0, 0, wide - 72, 100_000, Qt.TextWordWrap, text).width()))
            if f != b.blockFormat():
                QTextCursor(b).setBlockFormat(f)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit()

    def paintEvent(self, e):
        p = QPainter(self.viewport()); p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen); p.setBrush(QColor('#7a2320')); p.translate(0, -self.verticalScrollBar().value())
        for b in self.mine():
            t, box = b.layout(), QRectF()
            for i in range(t.lineCount()):
                box |= t.lineAt(i).naturalTextRect()
            p.drawRoundedRect(box.translated(t.position()).adjusted(-12, -5, 12, 6), 15, 15)
        p.end()
        super().paintEvent(e)


class Field(QPlainTextEdit):
    sent = Signal(str)

    def __init__(self):
        super().__init__()
        self.setTabChangesFocus(True); self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(3)
        self.textChanged.connect(self.fit)

    def fit(self):
        lines = max(1, min(5, int(self.document().size().height())))
        self.setFixedHeight(lines * self.fontMetrics().lineSpacing() + 18)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not e.modifiers() & Qt.ShiftModifier:
            if self.toPlainText().strip():
                self.sent.emit(self.toPlainText().strip())
            return
        super().keyPressEvent(e)


class ChatBox(QWidget):
    replied = Signal(str)     # an agent got a message, under this name
    dismissed = Signal(str)   # closed with the cross: seen, no answer needed
    resized = Signal()
    leave = Signal()
    to_agent = Signal()       # show the agent's own window

    def __init__(self, parent):
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setObjectName('box'); self.setAttribute(Qt.WA_StyledBackground); self.setStyleSheet(STYLE)
        self.talks, self.src, self.h = {}, '', 240

        def button(words, tip, do):
            b = QPushButton(words); b.setToolTip(tip); b.setAccessibleName(tip); b.setCursor(Qt.PointingHandCursor)
            b.setAutoDefault(False); b.clicked.connect(do)
            return b
        self.name = QLabel(); self.name.setObjectName('name')
        self.where = QLabel()
        head = QHBoxLayout(); head.setSpacing(2)
        head.addWidget(self.name); head.addWidget(self.where); head.addStretch()
        self.open = button('Open', "Show its own window", self.to_agent.emit); head.addWidget(self.open)
        head.addWidget(button('✕', 'Close', lambda: (self.dismissed.emit(self.src), self.leave.emit())))
        self.view = View(); self.view.setOpenLinks(False); self.view.anchorClicked.connect(self.open_link)
        self.view.document().setDocumentMargin(8); self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.note = Note()
        self.field = Field(); self.field.sent.connect(self.send); self.field.textChanged.connect(self.measure)
        box = QVBoxLayout(self); box.setContentsMargins(0, 0, 0, 0); box.setSpacing(6)
        box.addLayout(head); box.addWidget(self.view, 1); box.addWidget(self.note); box.addWidget(self.field)
        QShortcut(QKeySequence(Qt.Key_Escape), self, self.leave.emit)
        self.ensurePolished(); self.field.fit()

    # --- which chat ---
    @property
    def talk(self):
        return self.talks.get(self.src)

    def switch(self, src):
        if src != self.src:
            if self.talk:  # half a message stays with the chat it was meant for
                self.talk.draft = self.field.toPlainText()
            self.src = src
            self.field.setPlainText(self.talk.draft); self.field.moveCursor(QTextCursor.End)
        self.show_chat()

    def forget(self, src):
        """That agent was closed, or its question is gone."""
        if self.talks.pop(src, None) and self.src == src:
            self.src = ''
            self.field.clear()

    def show_chat(self):
        t = self.talk
        if not t:
            return
        self.name.setText(t.who); self.open.setText(f'Open {t.who}')
        self.where.setText(QFontMetrics(self.where.font()).elidedText(t.name, Qt.ElideMiddle, 170)); self.where.setToolTip(t.cwd)
        self.show_step()
        self.render_chat()

    def show_step(self):
        t = self.talk
        self.note.setVisible(bool(t.step)); self.note.setText((t.step or '') + ('  ·  your message is next' if t.queued else ''))
        self.field.setReadOnly(not (t.give or t.step))
        self.field.setPlaceholderText(f'Reply to {t.who}' if t.give else f'Message {t.who} for when it stops' if t.step else f"Go on in {t.who}'s own window")

    def progress(self, src, step):
        t = self.talks.get(src)
        if t:
            t.step = step
            if src == self.src:
                self.show_step()

    def take_back(self, src):
        """It stopped without taking the waiting message, so that goes back into the field."""
        t = self.talks.get(src)
        if t and t.queued:
            t.draft, t.sent, t.queued = t.sent, '', False
            t.load()
            if src == self.src:
                self.field.setPlainText(t.draft)
                self.show_chat()

    def send(self, words):
        t = self.talk
        if not t or t.queued or not (t.give or t.step):
            return  # nobody takes it now; what was typed stays in the field
        self.field.clear()
        t.msgs.append(['me', words]); t.sent = words
        if t.give:
            give, t.give, t.step, src = t.give, None, 'Thinking', self.src
            give(words); self.replied.emit(src)
        else:
            t.queued = True
        self.show_chat()
        self.view.verticalScrollBar().setValue(self.view.verticalScrollBar().maximum())

    # --- looks ---
    def render_chat(self):
        bar, doc = self.view.verticalScrollBar(), self.view.document()
        doc.clear()
        cur = QTextCursor(doc)
        for i, (who, words) in enumerate(self.talk.msgs):
            block, ch = QTextBlockFormat(), QTextCharFormat()
            if who == 'me':
                block.setProperty(View.MINE, True); block.setTopMargin(20 if i else 4); block.setBottomMargin(16); block.setRightMargin(12)
            if i:
                cur.insertBlock(block, ch)
            else:
                cur.setBlockFormat(block); cur.setCharFormat(ch)
            if who == 'me':
                cur.insertText(words.replace('\n', '\u2028'), ch)  # one block = one bubble
            else:
                cur.insertFragment(QTextDocumentFragment(answer_doc(words.strip()))); cur.movePosition(QTextCursor.End)
        self.code_look(doc); self.view.fit()
        self.measure()
        bar.setValue(bar.maximum())

    def code_look(self, doc):
        """Markdown brings Courier for code, purple links and white table lines along."""
        def is_code(b):
            return b.isValid() and (b.blockFormat().hasProperty(QTextFormat.BlockCodeFence) or b.blockFormat().hasProperty(QTextFormat.BlockCodeLanguage))
        for t in doc.rootFrame().childFrames():
            if isinstance(t, QTextTable):
                f = t.format(); f.setBorderBrush(QColor('#3a3a40')); f.setBorderCollapse(True); f.setCellPadding(5); t.setFormat(f)
        todo, b = [], doc.begin()  # first look, then change: changing a piece of text would move the ones after it
        while b.isValid():
            if is_code(b):
                f = QTextBlockFormat(); f.setBackground(QColor('#18181b')); f.setLeftMargin(6)
                f.setNonBreakableLines(False)  # wrap long lines, there is no sideways scrolling
                f.setTopMargin(0 if is_code(b.previous()) else 8); f.setBottomMargin(0 if is_code(b.next()) else 10)
                QTextCursor(b).mergeBlockFormat(f)
                todo.append((b.position(), b.length() - 1, True, '#e4e4e8'))
            else:
                it = b.begin()
                while not it.atEnd():
                    fr = it.fragment(); ch = fr.charFormat()
                    if ch.isAnchor() or ch.fontFixedPitch():
                        todo.append((fr.position(), fr.length(), not ch.isAnchor(), '#ff7a72' if ch.isAnchor() else '#ffb3ae'))
                    it += 1
            b = b.next()
        for at, n, mono, col in todo:
            cur = QTextCursor(doc); cur.setPosition(at); cur.setPosition(at + n, QTextCursor.KeepAnchor)
            ch = QTextCharFormat(); ch.setForeground(QColor(col))
            if mono:
                ch.setFontFamilies(['Cascadia Mono', 'Consolas']); ch.setProperty(QTextFormat.FontPixelSize, 12)
            cur.mergeCharFormat(ch)

    def measure(self):
        """Only a few heights, so the island doesn't wobble with every line."""
        self.view.document().setTextWidth(self.view.viewport().width() if self.isVisible() else self.width())  # never shown yet: the view has no size of its own
        tall = self.view.document().size().height() + self.field.height() - 37
        h = 240 if tall < 105 else 330 if tall < 195 else 430
        if h != self.h:
            self.h = h
            self.resized.emit()

    def open_link(self, url):
        if url.scheme() in ('http', 'https'):
            QDesktopServices.openUrl(url)

    def event(self, e):
        if e.type() == QEvent.WindowDeactivate:
            QTimer.singleShot(0, self.left)
        return super().event(e)

    def left(self):
        """A click anywhere else closes the chat; the agent keeps working."""
        if self.isVisible() and not self.isActiveWindow():
            self.leave.emit()
