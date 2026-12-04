"""Qt Multimedia desktop UI with all MCP work on a dedicated worker thread."""
from __future__ import annotations

import asyncio
from html import escape
import json
import queue
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from PySide6.QtCore import QThread, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QAction, QCloseEvent, QKeySequence
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QCheckBox, QDoubleSpinBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QMainWindow, QProgressBar, QPushButton, QSlider,
    QSpinBox, QTextBrowser, QVBoxLayout, QWidget,
)

from player.mcp_client import MCPClient, MCPConnectionError, MCPToolError
from player.hazard_chat import HazardChat
from player.skip_subtitles import SkipSubtitleResult, SkipTimeline
from player.timeline import CaptionTimeline, format_time
from shared.config import Settings
from shared.media_identity import identify_media
from shared.schemas import AnalysisOptions, AnalysisResult, CapabilitiesResponse

# 분석 종류별 (상태, 결과, 취소) MCP 클라이언트 메서드 이름
JOB_METHODS = {
    "scene": ("get_job_status", "get_analysis_result", "cancel_analysis"),
    "hazard": ("get_hazard_subtitle_status", "get_hazard_subtitle_result", "cancel_hazard_subtitle_analysis"),
    "pipeline": ("get_pipeline_status", "get_pipeline_result", "cancel_pipeline_analysis"),
}
PIPELINE_TOOLS = {"start_pipeline_analysis", "get_pipeline_status", "get_pipeline_result", "cancel_pipeline_analysis"}
PIPELINE_TOOLTIP = "탐지기 판정 → 근거 수집 → 불확실 게이트 → 건너뛰기 자막을 고정 순서로 실행합니다."


class NetworkWorker(QThread):
    connection_changed = Signal(bool, str)
    capabilities_ready = Signal(object)
    hazard_capabilities_ready = Signal(object)
    pipeline_available = Signal(bool)
    identity_ready = Signal(int, str)
    job_changed = Signal(int, object)
    result_ready = Signal(int, object)
    skip_subtitles_ready = Signal(int, object)
    operation_error = Signal(int, str)
    analysis_finished = Signal(int)
    chat_ready = Signal(int, object)

    def __init__(self, url: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.client = MCPClient(url)
        self.commands: queue.Queue[tuple[str, tuple[Any, ...]]] = queue.Queue()

    def submit(self, command: str, *args: Any) -> None:
        self.commands.put((command, args))

    def run(self) -> None:
        asyncio.run(self._serve())

    async def _serve(self) -> None:
        tasks: set[asyncio.Task] = set()
        identity_tasks: dict[int, asyncio.Task] = {}
        analysis_task: asyncio.Task | None = None
        cancel_event: asyncio.Event | None = None

        def spawn(coroutine: Any) -> asyncio.Task:
            task = asyncio.create_task(coroutine)
            tasks.add(task)
            task.add_done_callback(tasks.discard)
            return task

        try:
            stopping = False
            while not stopping:
                try:
                    command, args = self.commands.get_nowait()
                except queue.Empty:
                    await asyncio.sleep(0.05)
                    continue
                if command == "connect":
                    spawn(self._connect())
                elif command == "chat":
                    spawn(self._ask_chat(*args))
                elif command == "identify":
                    # Keep the snapshot taken when the file was opened. An
                    # analysis request must never replace it with a newer file.
                    identity_tasks = {args[0]: spawn(self._identify(*args))}
                elif command in {"analyze", "analyze_hazards", "analyze_pipeline"}:
                    if analysis_task is not None and not analysis_task.done():
                        self.operation_error.emit(args[0], "이전 분석의 취소가 끝난 뒤 다시 시도하세요.")
                        self.analysis_finished.emit(args[0])
                    else:
                        cancel_event = asyncio.Event()
                        analysis_task = spawn(self._analyze(
                            args[0], args[1], cancel_event, identity_tasks.get(args[0]),
                            args[2] if command == "analyze" and len(args) > 2 else None,
                            args[2] if command == "analyze_hazards" else None,
                            command == "analyze_hazards" and args[2] is None,
                            pipeline=command == "analyze_pipeline",
                        ))
                elif command == "cancel":
                    if cancel_event is not None:
                        cancel_event.set()
                elif command == "shutdown":
                    stopping = True
                    if cancel_event is not None:
                        cancel_event.set()
                    if analysis_task is not None and not analysis_task.done():
                        try:
                            async with asyncio.timeout(2.0):
                                await asyncio.shield(analysis_task)
                        except (TimeoutError, Exception):
                            pass
        finally:
            for task in tuple(tasks):
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)

    async def _connect(self) -> None:
        try:
            tools = await self.client.list_tools()
            expected = {"get_capabilities", "start_analysis", "get_job_status", "get_analysis_result", "cancel_analysis"}
            if not expected.issubset(tools):
                raise RuntimeError("연결된 서버에 필요한 MCP 도구가 없습니다.")
            capabilities = await self.client.get_capabilities()
            if "scene_caption" not in capabilities.features:
                raise RuntimeError("서버가 장면 설명 기능을 지원하지 않습니다.")
            self.capabilities_ready.emit(capabilities)
            hazard_tools = {
                "get_hazard_subtitle_capabilities", "start_hazard_subtitle_analysis",
                "get_hazard_subtitle_status", "get_hazard_subtitle_result", "cancel_hazard_subtitle_analysis",
            }
            if hazard_tools.issubset(tools):
                try:
                    self.hazard_capabilities_ready.emit(await self.client.get_hazard_subtitle_capabilities())
                except Exception as exc:
                    self.hazard_capabilities_ready.emit({"ready": False, "configuration_message": f"위험 자막 설정 조회 실패: {exc}"})
            else:
                self.hazard_capabilities_ready.emit({"ready": False, "configuration_message": "연결된 서버에 위험 자막 기능이 없습니다."})
            self.pipeline_available.emit(PIPELINE_TOOLS.issubset(tools))
            self.connection_changed.emit(True, f"MCP 연결됨 · {capabilities.model_version}")
        except Exception as exc:
            self.connection_changed.emit(False, f"MCP 연결 실패 · {exc}")

    async def _ask_chat(self, serial, arguments):
        try:
            reply = await self.client.ask_hazard_question(arguments)
        except Exception as exc:
            reply = {"text": f"질문에 답할 수 없습니다. {exc}"}
        self.chat_ready.emit(serial, reply)

    async def _identify(self, generation: int, path: str) -> Any:
        try:
            identity = await asyncio.to_thread(identify_media, Path(path))
            self.identity_ready.emit(generation, identity.media_id)
            return identity
        except Exception as exc:
            self.operation_error.emit(generation, f"영상 식별 실패: {exc}")
            return None

    async def _analyze(
        self, generation: int, path: str, cancel_event: asyncio.Event,
        opened_identity_task: asyncio.Task | None,
        options: AnalysisOptions | None = None,
        hazards_file: str | None = None,
        auto_hazards: bool = False,
        *,
        pipeline: bool = False,
    ) -> None:
        job_id: str | None = None
        hazard_mode = hazards_file is not None or auto_hazards
        mode = "pipeline" if pipeline else "hazard" if hazard_mode else "scene"
        status_name, result_name, cancel_name = JOB_METHODS[mode]
        try:
            opened_identity = await asyncio.shield(opened_identity_task) if opened_identity_task is not None else None
            if opened_identity is None:
                raise RuntimeError("영상 식별 정보를 읽을 수 없습니다. 영상을 다시 여세요.")
            identity = await asyncio.to_thread(identify_media, Path(path))
            if identity.media_id != opened_identity.media_id:
                raise RuntimeError("열려 있는 영상 파일이 변경되었습니다. 영상을 다시 여세요.")
            if cancel_event.is_set():
                return
            if pipeline:
                started = await self.client.start_pipeline_analysis(path)
            elif hazard_mode:
                hazards = await asyncio.to_thread(self._read_hazards, hazards_file, identity.media_id) if hazards_file else None
                started = await self.client.start_hazard_subtitle_analysis(path, hazards)
            else:
                started = await self.client.start_analysis(path, options=options or AnalysisOptions())
            self.connection_changed.emit(True, "MCP 서버 응답 정상")
            job_id = started.job_id
            if started.media_id != identity.media_id:
                raise RuntimeError("분석을 시작하는 동안 영상 파일이 변경되었습니다. 영상을 다시 여세요.")
            while True:
                if cancel_event.is_set():
                    cancelled = await getattr(self.client, cancel_name)(job_id)
                    self.job_changed.emit(generation, {"status": cancelled.status, "progress": 0})
                    return
                status = await getattr(self.client, status_name)(job_id)
                self.job_changed.emit(generation, status.model_dump())
                if status.status == "completed":
                    result = await getattr(self.client, result_name)(job_id)
                    current = await asyncio.to_thread(identify_media, Path(path))
                    if result.media_id != identity.media_id or current.media_id != identity.media_id:
                        raise RuntimeError("영상이 변경되어 분석 결과를 표시하지 않습니다. 영상을 다시 여세요.")
                    if not cancel_event.is_set():
                        (self.skip_subtitles_ready if pipeline else self.result_ready).emit(generation, result)
                    return
                if status.status in ("failed", "cancelled"):
                    if status.status == "failed":
                        raise RuntimeError(status.error_message or "영상 분석에 실패했습니다.")
                    return
                try:
                    await asyncio.wait_for(cancel_event.wait(), timeout=0.35)
                except TimeoutError:
                    pass
        except asyncio.CancelledError:
            if job_id is not None:
                cancellation = asyncio.create_task(getattr(self.client, cancel_name)(job_id))
                cancellation.add_done_callback(lambda task: task.exception() if not task.cancelled() else None)
                try:
                    async with asyncio.timeout(1.0):
                        await asyncio.shield(cancellation)
                except (Exception, asyncio.CancelledError):
                    pass
                finally:
                    if not cancellation.done():
                        cancellation.cancel()
            raise
        except MCPToolError as exc:
            self.operation_error.emit(generation, str(exc))
        except MCPConnectionError as exc:
            self.connection_changed.emit(False, f"MCP 연결 실패 · {exc}")
            self.operation_error.emit(generation, str(exc))
        except Exception as exc:
            self.operation_error.emit(generation, str(exc))
        finally:
            self.analysis_finished.emit(generation)

    @staticmethod
    def _read_hazards(path: str, media_id: str) -> list[dict[str, Any]]:
        with Path(path).open("r", encoding="utf-8-sig") as source:
            text = source.read(256_001)
        if len(text) > 256_000:
            raise ValueError("위험 검출 결과 파일이 너무 큽니다.")
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError("루미 위험 검출 결과가 유효한 JSON이 아닙니다.") from exc
        if isinstance(payload, dict):
            if payload.get("media_id") is not None and payload["media_id"] != media_id:
                raise ValueError("위험 검출 결과가 현재 영상과 일치하지 않습니다.")
            payload = payload.get("hazards")
        if not isinstance(payload, list) or len(payload) > 100 or any(not isinstance(item, dict) for item in payload):
            raise ValueError("위험 검출 결과는 최대 100개 구간의 배열이어야 합니다.")
        return payload


STYLESHEET = """
QMainWindow, QWidget { background: #10151e; color: #e5edf7; font-family: 'Segoe UI'; font-size: 13px; }
QLabel#brand { color: #c4b5fd; font-size: 25px; font-weight: 700; }
QLabel#subtitle { color: #93a4bc; font-size: 12px; }
QLabel#caption { background: #080d15; color: #f8fafc; border-radius: 8px; padding: 14px; font-size: 18px; }
QLabel#skip { background: #1e1b4b; color: #e0e7ff; border: 1px solid #4338ca; border-radius: 8px; padding: 10px; font-size: 15px; }
QFrame#panel { background: #192130; border: 1px solid #2b374d; border-radius: 10px; }
QFrame#panel QLabel, QFrame#panel QCheckBox { background: transparent; }
QPushButton { background: #253148; border: 1px solid #3a4964; border-radius: 6px; padding: 8px 14px; }
QPushButton:hover { background: #344462; }
QPushButton:disabled { color: #64748b; background: #192130; border-color: #253148; }
QPushButton#primary { background: #6d4ed5; border-color: #8b6beb; color: white; font-weight: 600; }
QPushButton#primary:hover { background: #8062e3; }
QSlider::groove:horizontal { height: 5px; background: #334155; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #a78bfa; border-radius: 2px; }
QSlider::handle:horizontal { background: #e9d5ff; width: 13px; margin: -5px 0; border-radius: 6px; }
QProgressBar { border: 1px solid #334155; border-radius: 4px; background: #0f172a; text-align: center; }
QProgressBar::chunk { background: #7357d8; border-radius: 3px; }
QListWidget { background: #111926; border: 1px solid #2b374d; border-radius: 6px; padding: 4px; }
QListWidget::item { padding: 8px; border-radius: 4px; }
QListWidget::item:selected { background: #39316b; }
QStatusBar { color: #94a3b8; }
"""


class PlayerWindow(QMainWindow):
    def __init__(self, settings: Settings | None = None, *, connect_on_start: bool = True) -> None:
        super().__init__()
        self.settings = settings or Settings.from_env()
        self.timeline = CaptionTimeline()
        self.media_id: str | None = None
        self.video_path: str | None = None
        self.generation = 0
        self._seeking = False
        self._analyzing = False
        self._closing = False
        self._worker_stopped = False
        self._provider_ready = True
        self._provider = ""
        self._backend_description = "서버 연결 후 분석 모델을 확인합니다."
        self._configuration_message: str | None = None
        self._hazard_ready = False
        self._auto_hazard_supported = False
        self._auto_hazard_pending = False
        self._hazard_description = "서버 연결 후 위험 자막 설정을 확인합니다."
        self._analysis_mode = "scene"
        self._hazard_knowledge_result: AnalysisResult | None = None
        self._hazard_knowledge_signature: tuple | None = None
        self.skip_timeline = SkipTimeline()
        self._pipeline_ready = False
        self.setWindowTitle("LUMI · 로컬 미디어 플레이어")
        self.resize(1180, 820)
        self.setMinimumSize(850, 650)
        self.setStyleSheet(STYLESHEET)
        self.media_player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.audio_output.setVolume(0.6)
        self.media_player.setAudioOutput(self.audio_output)
        self._build_ui()
        self.worker = NetworkWorker(self.settings.server_url, self)
        self.worker.connection_changed.connect(self._connection_changed)
        self.worker.capabilities_ready.connect(self._capabilities_ready)
        self.worker.hazard_capabilities_ready.connect(self._hazard_capabilities_ready)
        self.worker.identity_ready.connect(self._identity_ready)
        self.worker.job_changed.connect(self._job_changed)
        self.worker.result_ready.connect(self._result_ready)
        self.worker.pipeline_available.connect(self._pipeline_available)
        self.worker.skip_subtitles_ready.connect(self._skip_ready)
        self.worker.operation_error.connect(self._operation_error)
        self.worker.analysis_finished.connect(self._analysis_finished)
        self.worker.finished.connect(self._on_worker_finished)
        self.chat = HazardChat(self)
        self.chat.submitted.connect(lambda serial, arguments: self.worker.submit("chat", serial, arguments))
        self.worker.chat_ready.connect(self.chat.receive)
        self.worker.start()
        self.reconnect_button.clicked.connect(lambda: self.worker.submit("connect"))
        self._connect_playback()
        if connect_on_start:
            QTimer.singleShot(100, lambda: self.worker.submit("connect"))

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(22, 18, 22, 12)
        layout.setSpacing(12)
        header = QHBoxLayout()
        brand = QLabel("LUMI")
        brand.setObjectName("brand")
        header.addWidget(brand)
        subtitle = QLabel("로컬 미디어 플레이어")
        subtitle.setObjectName("subtitle")
        header.addWidget(subtitle)
        header.addStretch()
        self.connection_label = QLabel("MCP 미연결 · 영상 재생 가능")
        self.connection_label.setMaximumWidth(310)
        header.addWidget(self.connection_label)
        self.reconnect_button = QPushButton("서버 연결")
        header.addWidget(self.reconnect_button)
        self.chat_button = QPushButton("위험 유형 채팅")
        self.chat_button.clicked.connect(self._open_chat)
        header.addWidget(self.chat_button)
        self.open_button = QPushButton("영상 열기")
        self.open_button.clicked.connect(self._choose_video)
        header.addWidget(self.open_button)
        layout.addLayout(header)
        self.file_label = QLabel("영상을 열어 재생을 시작하세요.")
        self.file_label.setTextFormat(Qt.TextFormat.PlainText)
        self.file_label.setObjectName("subtitle")
        layout.addWidget(self.file_label)

        self.video_widget = QVideoWidget()
        self.video_widget.setMinimumSize(320, 240)
        self.video_widget.setStyleSheet("background: black; border-radius: 10px;")
        self.media_player.setVideoOutput(self.video_widget)
        layout.addWidget(self.video_widget, 1)
        self.caption_label = QLabel("")
        self.caption_label.setObjectName("caption")
        self.caption_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.caption_label.setTextFormat(Qt.TextFormat.PlainText)
        self.caption_label.setWordWrap(True)
        self.caption_label.setMinimumHeight(72)
        layout.addWidget(self.caption_label)
        # 건너뛰기 자막(게이트형 파이프라인). 기존 경고 자막 줄과 따로 표시하고, 내용이 없으면 숨긴다.
        self.skip_label = QLabel("")
        self.skip_label.setObjectName("skip")
        self.skip_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.skip_label.setTextFormat(Qt.TextFormat.PlainText)
        self.skip_label.setWordWrap(True)
        self.skip_label.setVisible(False)
        layout.addWidget(self.skip_label)

        seek_row = QHBoxLayout()
        self.seek_slider = QSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setRange(0, 10000)
        self.seek_slider.setEnabled(False)
        self.seek_slider.sliderPressed.connect(self._seek_pressed)
        self.seek_slider.sliderReleased.connect(self._seek_released)
        self.seek_slider.sliderMoved.connect(self._seek_preview)
        # Keyboard arrows and clicks must seek too, not only handle dragging.
        self.seek_slider.actionTriggered.connect(self._seek_action)
        seek_row.addWidget(self.seek_slider, 1)
        self.time_label = QLabel("00:00:00 / 00:00:00")
        seek_row.addWidget(self.time_label)
        layout.addLayout(seek_row)
        controls = QHBoxLayout()
        self.play_button = QPushButton("재생")
        self.play_button.setEnabled(False)
        self.play_button.clicked.connect(self.toggle_playback)
        controls.addWidget(self.play_button)
        self.stop_button = QPushButton("정지")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.media_player.stop)
        controls.addWidget(self.stop_button)
        controls.addStretch()
        controls.addWidget(QLabel("볼륨"))
        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(60)
        self.volume_slider.setMaximumWidth(150)
        self.volume_slider.valueChanged.connect(lambda value: self.audio_output.setVolume(value / 100.0))
        controls.addWidget(self.volume_slider)
        self.volume_label = QLabel("60%")
        self.volume_slider.valueChanged.connect(lambda value: self.volume_label.setText(f"{value}%"))
        controls.addWidget(self.volume_label)
        layout.addLayout(controls)

        panel = QFrame()
        panel.setObjectName("panel")
        panel_layout = QVBoxLayout(panel)
        row = QHBoxLayout()
        self.analyze_button = QPushButton("장면 설명만 분석")
        self.analyze_button.setObjectName("secondary")
        self.analyze_button.setEnabled(False)
        self.analyze_button.clicked.connect(self.start_analysis)
        row.addWidget(self.analyze_button)
        self.hazard_button = QPushButton("루미 분석 · 위험 자막")
        self.hazard_button.setObjectName("primary")
        self.hazard_button.setEnabled(False)
        self.hazard_button.setToolTip("로컬 루미가 현재 영상의 위험을 직접 검출하고 경고 자막을 생성합니다.")
        self.hazard_button.clicked.connect(lambda: self.start_hazard_analysis())
        row.addWidget(self.hazard_button)
        self.pipeline_button = QPushButton("게이트형 분석 · 건너뛰기 자막")
        self.pipeline_button.setObjectName("secondary")
        self.pipeline_button.setEnabled(False)
        self.pipeline_button.setToolTip(PIPELINE_TOOLTIP)
        self.pipeline_button.clicked.connect(self.start_pipeline_analysis)
        row.addWidget(self.pipeline_button)
        self.cancel_button = QPushButton("분석 취소")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_analysis)
        row.addWidget(self.cancel_button)
        row.addStretch()
        self.caption_toggle = QCheckBox("자막 표시")
        self.caption_toggle.setChecked(True)
        self.caption_toggle.toggled.connect(lambda _: self._refresh_caption())
        row.addWidget(self.caption_toggle)
        panel_layout.addLayout(row)
        self.hazard_label = QLabel(self._hazard_description)
        self.hazard_label.setTextFormat(Qt.TextFormat.PlainText)
        self.hazard_label.setWordWrap(True)
        panel_layout.addWidget(self.hazard_label)
        scene_row = QHBoxLayout()
        self.scene_detection_toggle = QCheckBox("장면 전환 감지")
        self.scene_detection_toggle.setChecked(True)
        scene_row.addWidget(self.scene_detection_toggle)
        scene_row.addWidget(QLabel("최대 구간"))
        self.max_scene_seconds = QDoubleSpinBox()
        self.max_scene_seconds.setRange(0.5, 60.0)
        self.max_scene_seconds.setSingleStep(0.5)
        self.max_scene_seconds.setDecimals(1)
        self.max_scene_seconds.setSuffix(" 초")
        self.max_scene_seconds.setValue(3.0)
        scene_row.addWidget(self.max_scene_seconds)
        scene_row.addWidget(QLabel("분석 프레임 한도"))
        self.max_frames_spin = QSpinBox()
        self.max_frames_spin.setRange(1, 2000)
        self.max_frames_spin.setValue(120)
        self.max_frames_spin.setToolTip("높일수록 분석 시간과 외부 AI 사용량이 늘어날 수 있습니다.")
        scene_row.addWidget(self.max_frames_spin)
        scene_row.addStretch()
        panel_layout.addLayout(scene_row)
        self.analysis_label = QLabel(self._backend_description)
        self.analysis_label.setTextFormat(Qt.TextFormat.PlainText)
        self.analysis_label.setWordWrap(True)
        panel_layout.addWidget(self.analysis_label)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        panel_layout.addWidget(self.progress_bar)
        self.caption_list = QListWidget()
        self.caption_list.setMaximumHeight(115)
        self.caption_list.setMinimumHeight(70)
        self.caption_list.itemClicked.connect(self._caption_clicked)
        panel_layout.addWidget(self.caption_list)
        self.knowledge_toggle = QPushButton("위험 유형 설명 ▾")
        self.knowledge_toggle.setCheckable(True)
        self.knowledge_toggle.setChecked(True)
        self.knowledge_toggle.setToolTip("검출된 위험 유형의 일반적인 의미와 설명 출처를 확인합니다.")
        knowledge_controls = QHBoxLayout()
        knowledge_controls.addWidget(self.knowledge_toggle, 1)
        self.scene_question = QPushButton("이 장면 질문하기")
        self.scene_question.setEnabled(False)
        self.scene_question.clicked.connect(self._ask_current_scene)
        knowledge_controls.addWidget(self.scene_question)
        self.rag_details_toggle = QPushButton("검색 원문·기록 보기")
        self.rag_details_toggle.setCheckable(True)
        self.rag_details_toggle.setToolTip("검색한 정의와 지식 버전, 생성 모델, 기록 ID를 확인합니다.")
        self.rag_details_toggle.toggled.connect(lambda _: self._refresh_hazard_knowledge())
        knowledge_controls.addWidget(self.rag_details_toggle)
        panel_layout.addLayout(knowledge_controls)
        self.hazard_knowledge_browser = QTextBrowser()
        self.hazard_knowledge_browser.setObjectName("hazardKnowledge")
        self.hazard_knowledge_browser.setOpenExternalLinks(True)
        self.hazard_knowledge_browser.setMinimumHeight(70)
        self.hazard_knowledge_browser.setMaximumHeight(150)
        self.hazard_knowledge_browser.setStyleSheet(
            "QTextBrowser { background: #111926; border: 1px solid #2b374d; border-radius: 6px; padding: 6px; }"
        )
        self.hazard_knowledge_browser.document().setDefaultStyleSheet(
            "p { margin-top: 0px; margin-bottom: 4px; } a { color: #c4b5fd; }"
        )
        self.hazard_knowledge_browser.setPlainText("위험 분석 후 유형 설명을 확인할 수 있습니다.")
        self.knowledge_toggle.toggled.connect(self._toggle_hazard_knowledge)
        panel_layout.addWidget(self.hazard_knowledge_browser)
        layout.addWidget(panel)
        self.statusBar().showMessage(f"MCP: {self.settings.server_url}")
        play_action = QAction(self)
        play_action.setShortcut(QKeySequence(Qt.Key.Key_Space))
        play_action.triggered.connect(self.toggle_playback)
        self.addAction(play_action)
        open_action = QAction(self)
        open_action.setShortcut(QKeySequence.StandardKey.Open)
        open_action.triggered.connect(self._choose_video)
        self.addAction(open_action)

    def _open_chat(self):
        self.chat.show()
        self.chat.raise_()
        self.chat.activateWindow()
        self.chat.input.setFocus()

    def _ask_current_scene(self):
        self._open_chat()
        if self.chat.pending:
            return
        position = self.media_player.position()
        active = [i for i, event in enumerate(self.chat.events, 1)
                  if event.warning_start_ms <= position < event.end_ms]
        if len(active) == 1:
            self.chat.select(active[0])
        else:
            self.chat.status.setText("질문할 장면을 선택하세요.")
            self.chat.completer.setCompletionPrefix("@장면 ")
            self.chat.completer.complete()

    def _connect_playback(self) -> None:
        self.media_player.positionChanged.connect(self._position_changed)
        self.media_player.durationChanged.connect(self._duration_changed)
        self.media_player.seekableChanged.connect(lambda seekable: self.seek_slider.setEnabled(seekable and self.media_player.duration() > 0))
        self.media_player.playbackStateChanged.connect(self._playback_changed)
        self.media_player.errorOccurred.connect(self._playback_error)

    def _choose_video(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "영상 파일 열기", "", "영상 파일 (*.mp4 *.mkv *.avi *.mov *.webm *.m4v *.wmv);;모든 파일 (*)"
        )
        if path:
            self.open_video(path)

    def open_video(self, path: str | Path) -> None:
        self.worker.submit("cancel")
        self.generation += 1
        self.chat.reset()
        self.scene_question.setEnabled(False)
        self.media_id = None
        self.timeline.clear()
        self.caption_list.clear()
        self.caption_label.clear()
        self._clear_skip()
        self._hazard_knowledge_result = None
        self._hazard_knowledge_signature = None
        self._refresh_hazard_knowledge()
        self.progress_bar.setValue(0)
        self.analysis_label.setText(self._analysis_context())
        self._analyzing = False
        self._auto_hazard_pending = True
        self.cancel_button.setEnabled(False)
        self.video_path = str(Path(path).absolute())
        self.file_label.setText(Path(path).name)
        self.file_label.setToolTip(self.video_path)
        self.media_player.stop()
        self.media_player.setSource(QUrl.fromLocalFile(self.video_path))
        self.play_button.setEnabled(True)
        self.stop_button.setEnabled(True)
        self.analyze_button.setEnabled(self._provider_ready)
        self.hazard_button.setEnabled(self._hazard_ready)
        self.pipeline_button.setEnabled(self._pipeline_ready)
        self.worker.submit("identify", self.generation, self.video_path)

    def toggle_playback(self) -> None:
        if self.video_path is None:
            return
        if self.media_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.media_player.pause()
        else:
            self.media_player.play()

    def seek_to(self, position_ms: int) -> None:
        self.media_player.setPosition(max(0, min(position_ms, self.media_player.duration())))
        self._refresh_caption()

    def _seek_pressed(self) -> None:
        self._seeking = True

    def _seek_released(self) -> None:
        self._seeking = False
        self.seek_to(round(self.seek_slider.value() * self.media_player.duration() / 10000))

    def _seek_action(self, _: int) -> None:
        if not self._seeking:
            self.seek_to(round(self.seek_slider.sliderPosition() * self.media_player.duration() / 10000))

    def _seek_preview(self, value: int) -> None:
        position = round(value * self.media_player.duration() / 10000)
        self.time_label.setText(f"{format_time(position)} / {format_time(self.media_player.duration())}")

    def _position_changed(self, position: int) -> None:
        duration = self.media_player.duration()
        if not self._seeking:
            self.seek_slider.setValue(round(position * 10000 / duration) if duration else 0)
            self.time_label.setText(f"{format_time(position)} / {format_time(duration)}")
        self._refresh_caption()

    def _duration_changed(self, duration: int) -> None:
        self.seek_slider.setEnabled(duration > 0 and self.media_player.isSeekable())
        self._position_changed(self.media_player.position())

    def _playback_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        self.play_button.setText("일시정지" if state == QMediaPlayer.PlaybackState.PlayingState else "재생")

    def _playback_error(self, _error: Any, message: str) -> None:
        if message:
            self.statusBar().showMessage(f"재생 오류: {message}")

    def start_analysis(self) -> None:
        if not self.video_path or self._analyzing or not self._provider_ready:
            return
        self._analyzing = True
        self._analysis_mode = "scene"
        self.analyze_button.setEnabled(False)
        self.hazard_button.setEnabled(False)
        self.pipeline_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.progress_bar.setValue(0)
        self.analysis_label.setText(f"분석 요청 중… · {self._analysis_context()}")
        duration_ms = round(self.max_scene_seconds.value() * 1000)
        options = AnalysisOptions(
            scene_detection=self.scene_detection_toggle.isChecked(),
            segment_ms=duration_ms, max_scene_ms=duration_ms,
            max_frames=self.max_frames_spin.value(),
        )
        self.worker.submit("analyze", self.generation, self.video_path, options)

    def _choose_hazards(self) -> None:
        if not self.video_path or self._analyzing or not self._hazard_ready:
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "현재 영상의 루미 위험 검출 결과 선택", str(Path(self.video_path).parent),
            "루미 검출 결과 (*.json)",
        )
        if path:
            self.start_hazard_analysis(path)

    def start_hazard_analysis(self, hazards_file: str | Path | None = None) -> None:
        if not self.video_path or self._analyzing or not self._hazard_ready:
            return
        self._analysis_mode = "hazard"
        self._auto_hazard_pending = False
        self._analyzing = True
        self.analyze_button.setEnabled(False)
        self.hazard_button.setEnabled(False)
        self.pipeline_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.progress_bar.setValue(0)
        self.analysis_label.setText("위험 자막 요청 중… · " + self._hazard_description)
        self.worker.submit("analyze_hazards", self.generation, self.video_path, str(hazards_file) if hazards_file is not None else None)

    def start_pipeline_analysis(self) -> None:
        if not self.video_path or self._analyzing or not self._pipeline_ready:
            return
        self._analysis_mode = "pipeline"
        self._analyzing = True
        self.analyze_button.setEnabled(False)
        self.hazard_button.setEnabled(False)
        self.pipeline_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.progress_bar.setValue(0)
        self.analysis_label.setText(f"건너뛰기 자막 요청 중… · {self._analysis_context()}")
        self.worker.submit("analyze_pipeline", self.generation, self.video_path)

    def _maybe_auto_hazard(self) -> None:
        if (self._auto_hazard_pending and self._auto_hazard_supported and self._hazard_ready
                and self.video_path and self.media_id is not None and not self._analyzing):
            self.start_hazard_analysis()

    def cancel_analysis(self) -> None:
        self.worker.submit("cancel")
        self.cancel_button.setEnabled(False)
        self.analysis_label.setText("분석 취소 요청 중…")

    def _connection_changed(self, connected: bool, message: str) -> None:
        self.connection_label.setText("MCP 연결됨" if connected else "MCP 미연결 · 영상 재생 가능")
        self.connection_label.setToolTip(message)
        self.connection_label.setStyleSheet("color: #86efac;" if connected else "color: #fbbf24;")
        self.statusBar().showMessage(message)
        if not connected:
            self._hazard_ready = False
            self.hazard_button.setEnabled(False)
            self._pipeline_ready = False
            self.pipeline_button.setEnabled(False)

    def _analysis_context(self) -> str:
        if self._analysis_mode == "hazard":
            return self._hazard_description
        if self._analysis_mode == "pipeline":
            return "게이트형 파이프라인 · 탐지 → 근거 수집 → 불확실 게이트 → 건너뛰기 자막"
        if not self._provider_ready:
            return self._configuration_message or "AI 모델 설정이 필요합니다 (.env)."
        if self._provider == "mock":
            return "MOCK 테스트 데이터 · 실제 AI 장면 분석이 아닙니다."
        return self._backend_description

    def _capabilities_ready(self, capabilities: CapabilitiesResponse) -> None:
        self._provider = capabilities.provider
        self._provider_ready = capabilities.ready
        self._configuration_message = capabilities.configuration_message
        self._backend_description = f"{capabilities.provider} · {capabilities.model_version} · {capabilities.caption_backend}"
        self.analyze_button.setText("장면 설명만 · MOCK" if self._provider == "mock" else "장면 설명만 · AI")
        self.analyze_button.setEnabled(self.video_path is not None and self._provider_ready and not self._analyzing)
        self.scene_detection_toggle.setEnabled(capabilities.scene_detection)
        if not capabilities.scene_detection:
            self.scene_detection_toggle.setChecked(False)
        if not self._analyzing:
            self.analysis_label.setText(self._analysis_context())

    def _hazard_capabilities_ready(self, capabilities: dict[str, Any]) -> None:
        self._auto_hazard_supported = capabilities.get("auto_detection") is True
        self._hazard_ready = capabilities.get("ready") is True
        if self._hazard_ready:
            self._hazard_description = (
                f"위험 자막 · {capabilities.get('model', 'Gemini')} · "
                "로컬 루미 위험 검출 → 대표 이미지 설명 → 3초 전 경고"
            )
        else:
            self._hazard_description = "위험 자막 · " + str(capabilities.get("configuration_message") or "설정이 필요합니다.")
        self.hazard_label.setText(self._hazard_description)
        self.hazard_button.setEnabled(self.video_path is not None and self._hazard_ready and not self._analyzing)
        self._maybe_auto_hazard()
        if self._analysis_mode == "hazard" and not self._analyzing:
            self.analysis_label.setText(self._hazard_description)

    def _identity_ready(self, generation: int, media_id: str) -> None:
        if generation == self.generation:
            if self.media_id is not None and self.media_id != media_id:
                self.timeline.clear()
                self.caption_list.clear()
                self.caption_label.clear()
                self._clear_skip()
                self.chat.reset()
                self.scene_question.setEnabled(False)
                self._hazard_knowledge_result = None
                self._hazard_knowledge_signature = None
                self._refresh_hazard_knowledge()
            self.media_id = media_id
            self._maybe_auto_hazard()

    def _job_changed(self, generation: int, status: dict[str, Any]) -> None:
        if generation != self.generation:
            return
        labels = {"queued": "대기 중", "running": "분석 중", "completed": "분석 완료", "failed": "분석 실패", "cancelled": "분석 취소됨"}
        stages = {
            "probe": "영상 정보 확인", "metadata": "영상 정보 확인",
            "detecting_risks": "로컬 루미 위험 검출 중", "extracting": "대표 이미지 추출",
            "describing": "장면 설명 생성",
            "rag_generation": "자료 검색 · RAG 유형 설명 생성",
            "detect_scenes": "장면 전환 감지", "scene_detection": "장면 전환 감지",
            "extract_frames": "대표 프레임 추출", "frame_extraction": "대표 프레임 추출",
            "caption": "AI 장면 설명", "captioning": "AI 장면 설명",
            "validation": "결과 검증", "validate": "결과 검증",
            "storage": "결과 저장", "persist": "결과 저장",
            "extracting": "위험 구간 대표 이미지 추출", "describing": "짧은 장면 설명 생성",
            "detecting": "위험 구간 탐지", "scenes": "장면 전환 감지",
            "evidence": "근거 수집 · 건너뛰기 자막 생성", "warning": "경고 자막 정리",
        }
        stage = status.get("stage")
        detail = f" · {stages.get(stage, stage)}" if stage else ""
        self.analysis_label.setText(f"{labels.get(status['status'], status['status'])}{detail} · {self._analysis_context()}")
        self.progress_bar.setValue(round(status["progress"]))

    def _result_ready(self, generation: int, result: AnalysisResult) -> None:
        if generation != self.generation or result.media_id != self.media_id:
            return
        self.timeline.load(result.media_id, result.results)
        if result.feature == "hazard_subtitles" and result.hazard_job_id != self.chat.job_id:
            self.chat.reset(result)
        self.scene_question.setEnabled(bool(self.chat.events))
        self._hazard_knowledge_result = result if result.feature == "hazard_subtitles" else None
        self._hazard_knowledge_signature = None
        self.caption_list.clear()
        for segment in self.timeline.segments:
            item = QListWidgetItem(f"{format_time(segment.start_ms)} – {format_time(segment.end_ms)}  {segment.text}")
            item.setData(Qt.ItemDataRole.UserRole, segment.start_ms)
            self.caption_list.addItem(item)
        self.progress_bar.setValue(100)
        label = "MOCK 테스트 데이터 · 실제 AI 장면 분석이 아닙니다." if result.is_mock else f"모델: {result.model_version}"
        kind = "위험 자막 완료" if result.feature == "hazard_subtitles" else "분석 완료"
        if result.feature == "hazard_subtitles":
            kind += f" · 루미 검출 위험 {result.hazard_count or 0}개"
        self.analysis_label.setText(f"{kind} · 자막 {len(result.results)}개 · {label}")
        self._refresh_caption()

    def _operation_error(self, generation: int, message: str) -> None:
        if generation == self.generation:
            self.analysis_label.setText(f"오류: {message}")
            self.statusBar().showMessage(message)

    def _analysis_finished(self, generation: int) -> None:
        if generation == self.generation:
            self._analyzing = False
            self.analyze_button.setEnabled(self.video_path is not None and self._provider_ready)
            self.hazard_button.setEnabled(self.video_path is not None and self._hazard_ready)
            self.pipeline_button.setEnabled(self.video_path is not None and self._pipeline_ready)
            self.cancel_button.setEnabled(False)

    def _refresh_caption(self) -> None:
        text = self.timeline.caption_at(self.media_player.position(), self.media_id) if self.caption_toggle.isChecked() else ""
        self.caption_label.setText(text)
        self._refresh_skip()
        self._refresh_hazard_knowledge()

    # --- 건너뛰기 자막 (게이트형 파이프라인) ---------------------------------------------------------------

    def _pipeline_available(self, available: bool) -> None:
        self._pipeline_ready = available
        self.pipeline_button.setEnabled(self.video_path is not None and available and not self._analyzing)
        self.pipeline_button.setToolTip(PIPELINE_TOOLTIP if available else "연결된 서버에 게이트형 파이프라인 기능이 없습니다.")

    def _skip_ready(self, generation: int, result: SkipSubtitleResult) -> None:
        if generation != self.generation or result.media_id != self.media_id:
            return
        self.skip_timeline.load(result)
        self.progress_bar.setValue(100)
        self.analysis_label.setText(
            f"건너뛰기 자막 완료 · 위험 구간 {len(result.cues)}개 · 불확실 {result.uncertain_count}개 · 게이트형 파이프라인")
        self._refresh_skip()

    def _clear_skip(self) -> None:
        self.skip_timeline.clear()
        self.skip_label.clear()
        self.skip_label.setVisible(False)

    def _refresh_skip(self, position_ms: int | None = None) -> None:
        position = self.media_player.position() if position_ms is None else position_ms
        text = self.skip_timeline.text_at(position, self.media_id) if self.caption_toggle.isChecked() else ""
        self.skip_label.setText(text)
        self.skip_label.setVisible(bool(text))

    def _toggle_hazard_knowledge(self, expanded: bool) -> None:
        self.hazard_knowledge_browser.setVisible(expanded)
        self.knowledge_toggle.setText("위험 유형 설명 ▾" if expanded else "위험 유형 설명 ▸")

    def _refresh_hazard_knowledge(self, position_ms: int | None = None) -> None:
        """Render retrieved definitions from structured events; never infer types from captions."""
        result = self._hazard_knowledge_result
        position = self.media_player.position() if position_ms is None else position_ms
        active = set()
        matching = result is not None and result.media_id == self.media_id
        if matching:
            active = {risk_type for event in result.hazard_events
                      if event.warning_start_ms <= position < event.end_ms
                      for risk_type in event.risk_types}
        signature = (id(result), self.media_id, tuple(sorted(active)), matching, self.rag_details_toggle.isChecked())
        if signature == self._hazard_knowledge_signature:
            return
        self._hazard_knowledge_signature = signature
        if not matching:
            self.hazard_knowledge_browser.setPlainText("위험 분석 후 유형 설명을 확인할 수 있습니다.")
            return
        if not result.hazard_events:
            message = ("검출된 위험 유형이 없습니다." if result.hazard_count == 0
                       else "이 분석 결과에 유형 설명을 위한 구간 정보가 없습니다.")
            self.hazard_knowledge_browser.setPlainText(message)
            return
        if not active:
            self.hazard_knowledge_browser.setPlainText("현재 표시할 위험 유형이 없습니다. 위험 예고·발생 구간에서 설명이 표시됩니다.")
            return
        explanations = {item.risk_type: item for item in result.hazard_explanations}
        sections = []
        for risk_type in sorted(active):
            entry = explanations.get(risk_type)
            description = entry.description if entry is not None else "등록된 설명이 없습니다."
            section = f"<p><b>{escape(risk_type)}</b></p>"
            generation_status = getattr(entry, "generation_status", "retrieved") if entry is not None else "not_found"
            if entry is not None and entry.found:
                if generation_status == "generated":
                    label = "RAG 생성 설명"
                    if entry.cache_hit:
                        label += " · 저장된 응답"
                else:
                    label = {
                        "failed": "참고 정의 · RAG 생성 실패",
                        "unavailable": "참고 정의 · RAG 사용 불가",
                    }.get(generation_status, "참고 정의 · RAG 미생성")
                section += f'<p style="font-size:11px;color:#c4b5fd">{escape(label)}</p>'
            section += f"<p>{escape(description)}</p>"
            if entry is not None and entry.found and entry.sources:
                sources = []
                for source in entry.sources:
                    title = escape(source.title)
                    try:
                        parsed = urlsplit(source.url)
                    except ValueError:
                        parsed = None
                    if (parsed is not None and parsed.scheme.lower() == "https" and parsed.netloc
                            and not parsed.username and not parsed.password
                            and not any(ord(character) < 32 for character in source.url)):
                        sources.append(f'<a href="{escape(source.url, quote=True)}" title="{escape(source.revision, quote=True)}">{title}</a>')
                    else:
                        sources.append(title)
                section += '<p style="font-size:11px;color:#9caec8">유형 설명 출처: ' + " · ".join(sources) + "</p>"
            if self.rag_details_toggle.isChecked() and entry is not None:
                original = entry.retrieved_definition
                if original is None and generation_status != "generated" and entry.found:
                    original = entry.description
                version = entry.knowledge_version or result.hazard_knowledge_version or "기록 없음"
                source_ids = ", ".join(source.id for source in entry.sources) or "기록 없음"
                section += (
                    '<p style="font-size:11px;color:#9caec8"><b>검색한 원문</b><br>'
                    + escape(original or "검색 원문 기록이 없습니다.") + "<br>"
                    + "지식 버전: " + escape(version) + "<br>"
                    + "사용 출처 ID: " + escape(source_ids) + "<br>"
                    + "생성 모델: " + escape(entry.generation_model or "기록 없음") + "<br>"
                    + "기록 ID: " + escape(entry.trace_id or "기록 없음") + "</p>"
                )
            sections.append(section)
        sections.append('<p style="font-size:11px;color:#9caec8">위험 유형의 일반 설명입니다.</p>')
        self.hazard_knowledge_browser.setHtml("".join(sections))

    def _caption_clicked(self, item: QListWidgetItem) -> None:
        self.seek_to(item.data(Qt.ItemDataRole.UserRole))

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._worker_stopped:
            event.accept()
            return
        event.ignore()
        if not self._closing:
            self._closing = True
            self.media_player.stop()
            self.setEnabled(False)
            self.statusBar().showMessage("MCP 작업을 정리하고 종료하는 중…")
            self.worker.submit("shutdown")

    def _on_worker_finished(self) -> None:
        self._worker_stopped = True
        if self._closing:
            self.close()
