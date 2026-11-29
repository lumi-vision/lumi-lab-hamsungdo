"""Scene tags and retrieval-backed questions share one chat composer."""

import re
from html import escape
from urllib.parse import urlsplit

from PySide6.QtCore import Qt, Signal, QStringListModel
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QCompleter, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QTextBrowser, QVBoxLayout,
)


MENTION = re.compile(r"@(?:장(?:면)?)?\s*\d*$")
REFERENCE = re.compile(r"(?:장면\s*(\d+)\s*(?:번)?|(\d+)\s*번\s*장면)")


class HazardChat(QDialog):
    submitted = Signal(int, object)

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("LUMI · 위험 장면 질문")
        self.resize(590, 410)
        self.setModal(False)
        layout = QVBoxLayout(self)
        self.history = QTextBrowser()
        self.history.setOpenExternalLinks(True)
        self.history.setPlaceholderText("위험 유형을 질문하거나 @장면으로 검출 구간을 선택하세요.")
        layout.addWidget(self.history)
        self.status = QLabel("")
        layout.addWidget(self.status)
        composer = QFrame()
        composer.setObjectName("panel")
        row = QHBoxLayout(composer)
        self.tag = QPushButton()
        self.tag.setToolTip("장면 선택 해제")
        self.tag.clicked.connect(lambda: self.select(None))
        self.tag.hide()
        row.addWidget(self.tag)
        self.input = QLineEdit()
        self.input.setPlaceholderText("적색 플래시는 뭔가요?  또는  @장면")
        self.input.setMaxLength(600)
        row.addWidget(self.input, 1)
        self.send = QPushButton("전송")
        row.addWidget(self.send)
        layout.addWidget(composer)
        self.input.returnPressed.connect(self.submit)
        self.send.clicked.connect(self.submit)
        for b in (self.tag, self.send):
            b.setAutoDefault(False)
        self.options = QStringListModel(self)
        self.completer = QCompleter(self.options, self)
        self.completer.setWidget(self.input)
        self.completer.setFilterMode(Qt.MatchFlag.MatchStartsWith)
        self.completer.activated[str].connect(self.choose_completion)
        self.input.textEdited.connect(self.complete)
        self.serial = 0
        self.reset()

    def reset(self, result=None):
        self.serial += 1
        self.job_id = result.hazard_job_id if result else None
        self.events = list(result.hazard_events) if result else []
        self.pending = False
        self.topic = None
        self.selected = None
        self.tag.hide()
        self.history.clear()
        self.input.clear()
        self.status.clear()
        self.input.setEnabled(True)
        self.send.setEnabled(True)
        self.tag.setEnabled(True)
        self.options.setStringList([
            f"@장면 {n} · {e.start_ms / 1000:g}–{e.end_ms / 1000:g}초 · {' / '.join(e.risk_types)}"
            for n, e in enumerate(self.events, 1)
        ])

    def select(self, number):
        self.selected = number
        self.tag.setVisible(number is not None)
        if number is not None:
            self.tag.setText(f"[장면 {number}에 대해 질문하기 ×]")
        self.topic = None
        self.status.clear()
        self.input.setFocus()

    def complete(self, _text):
        match = MENTION.search(self.input.text()[:self.input.cursorPosition()])
        if not match:
            self.completer.popup().hide()
            return
        if not self.events:
            self.status.setText("영상을 위험 분석하면 선택할 장면이 표시됩니다.")
            return
        number = re.search(r"\d+$", match[0])
        self.completer.setCompletionPrefix("@장면 " + (number[0] if number else ""))
        self.completer.complete()

    def choose_completion(self, entry):
        number = int(entry.split(" · ", 1)[0].split()[-1])
        cursor = self.input.cursorPosition()
        before = MENTION.sub("", self.input.text()[:cursor])
        self.input.setText(before + self.input.text()[cursor:])
        self.input.setCursorPosition(len(before))
        self.select(number)

    def append_message(self, who, message):
        self.history.append(f"<p><b>{escape(who)}</b><br>{escape(message).replace(chr(10), '<br>')}</p>")

    def submit(self):
        if self.pending or self.completer.popup().isVisible():
            return
        question = self.input.text().strip()
        numbers = {int(a or b) for a, b in REFERENCE.findall(question)}
        if self.selected is not None:
            numbers.add(self.selected)
        if len(numbers) > 1:
            self.status.setText("이번 질문에 사용할 장면 하나를 선택해 주세요.")
            return
        number = next(iter(numbers), None)
        if number is not None and not (self.job_id and 1 <= number <= len(self.events)):
            self.status.setText("현재 분석 결과에 해당 번호의 장면이 없습니다.")
            return
        if not question and number is None:
            return
        if number is not None:
            self.select(number)
        self.pending = True
        self.serial += 1
        question = question or "이 장면은 왜 위험으로 검출됐나요?"
        heading = "나" if number is None else f"나 · 장면 {number}"
        self.append_message(heading, question)
        self.input.clear()
        self.status.setText("검출 기록과 근거 자료를 조회하고 있어요…")
        self.send.setEnabled(False)
        self.input.setEnabled(False)
        self.tag.setEnabled(False)
        event_id = (self.events[number - 1].event_id or f"event-{number}") if number else None
        self.submitted.emit(self.serial, {"question": question, "event_id": event_id,
                                         "job_id": self.job_id if number else None,
                                         "previous_topic": self.topic})

    def receive(self, serial, reply):
        if self.serial != serial:
            return
        self.pending = False
        self.send.setEnabled(True)
        self.input.setEnabled(True)
        self.tag.setEnabled(True)
        self.topic = reply.get("topic", self.topic)
        self.status.setText({"fallback": "AI 응답을 사용할 수 없어 검색한 근거를 표시했어요.",
                             "retrieved": "검색한 근거를 표시했어요."}.get(reply.get("mode"), ""))
        self.append_message("LUMI", reply["text"])
        for source in reply.get("sources", []):
            url = source["url"]
            if urlsplit(url).scheme == "https":
                self.history.append(f'<a href="{escape(url, quote=True)}">{escape(source["title"])}</a>')
        self.history.moveCursor(QTextCursor.MoveOperation.End)
        self.input.setFocus()
