"""Hauptfenster des Splash Studios.

Bedienung (Tab „Splash“)
    F5                      Splash zeigen wie beim Start aus dem Quellcode (Laufzeit-Text am Anker)
    F6                      Testlauf wie AUTOBUILD: Overlay rechnen (qt_splash.bake), Splash damit zeigen

Bedienung (Tab „Text & Look“)
    Zonen-Ecken ziehen      Platz für den Text auf der Fläche (Rechteck in Flächen-Koordinaten)
    „Gerechneten Text“      Vorschau so, wie der Build ihn in jeden Frame rechnet

Bedienung (Fläche)
    4 Klicks                Fläche im aktuellen Frame setzen: oben links, oben rechts, unten rechts, unten links
    Ecke ziehen             verschieben – der Frame wird Keyframe, das Tracking läuft neu
    Umschalt + Ziehen       Anker des Laufzeit-Texts auf der Fläche (Start ohne Build)
    Mausrad / rechte Taste  zoomen / Ausschnitt verschieben, F = einpassen
    ← / →, Pos1 / Ende      Frame wechseln
    Bild↑ / Bild↓           vorheriger / nächster Keyframe
    Leertaste               Abspielen / Anhalten
    Entf                    Keyframe im aktuellen Frame löschen
    Strg+O / Strg+S         Öffnen / Speichern
"""

from __future__ import annotations

import hashlib
import tempfile
import time
from pathlib import Path

from PyQt6.QtCore import Qt, QThread, QTimer
from PyQt6.QtGui import QAction, QCloseEvent, QDragEnterEvent, QDropEvent, QKeySequence
from PyQt6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSlider,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

import tracking_core as core
from qt_splash import ProjectError, project_path, save_project
from qt_splash.bake import TECHNIQUES, Look, TextContent, TextSpec, suggested_settings
from qt_splash.bake.settings import MIN_LEGIBLE_PX, legibility
from qt_splash.tracking import sidecar_path

from .look_panel import LookPanel, SampleText, critical_frame_reasons
from .media import ASSETS_DIR, absolute, find_media
from .model import InvalidSurface, StudioModel, anchor_text, sections_summary
from .splash_panel import SplashPanel
from .views import FrameView, Timeline
from .workers import AnalysisWorker, BakeWorker, LoadWorker, PreviewWorker, TrackWorker

TITLE = "Splash Studio"
TRACK_DELAY_MS = 250
ANALYSIS_DELAY_MS = 400
PREVIEW_DELAY_MS = 60
WORK_DIR = Path(tempfile.gettempdir()) / "qt_splash_studio"   # Testlauf: Projekt-Stand und Overlay


class MainWindow(QMainWindow):
    def __init__(self, assets_dir: Path = ASSETS_DIR, work_dir: Path = WORK_DIR) -> None:
        super().__init__()
        self.assets_dir = assets_dir
        self.work_root = work_dir
        self.show_after_load = False      # --show: Splash zeigen, sobald das Medium geladen ist
        self._bake_worker: BakeWorker | None = None
        self.model = StudioModel()
        self._load_worker: LoadWorker | None = None
        self._track_worker: TrackWorker | None = None
        self._old_workers: list[QThread] = []
        self._generation = 0
        self._track_started = 0.0
        self._track_timer = QTimer(self, singleShot=True, interval=TRACK_DELAY_MS)
        self._track_timer.timeout.connect(self._start_tracking)
        self._play_timer = QTimer(self)
        self._play_timer.timeout.connect(self._play_tick)
        # Analyse und Vorschau („Text & Look“)
        self._crops = None
        self._analysis = None
        self._suggestions = None
        self._analysed_version = -1
        self._analysis_gen = 0
        self._analysis_worker: AnalysisWorker | None = None
        self._analysis_timer = QTimer(self, singleShot=True, interval=ANALYSIS_DELAY_MS)
        self._analysis_timer.timeout.connect(self._start_analysis)
        self._preview_gen = 0
        self._preview_worker: PreviewWorker | None = None
        self._renderer = None
        self._preview_timer = QTimer(self, singleShot=True, interval=PREVIEW_DELAY_MS)
        self._preview_timer.timeout.connect(self._start_preview)

        self.setAcceptDrops(True)
        self.resize(1400, 900)
        self._build_ui()
        self._build_actions()
        self.model.changed.connect(self._refresh)
        self.model.changed.connect(self._schedule_preview)
        self.model.tracking_needed.connect(self._schedule_tracking)
        self.model.dirty_changed.connect(lambda _: self._update_title())
        self.rescan_media()
        self._refresh()
        self._update_title()

    # ---------------------------------------------------------------- Aufbau

    def _build_ui(self) -> None:
        self.view = FrameView(self.model)
        self.view.message.connect(lambda text: self.statusBar().showMessage(text, 6000))
        self.timeline = Timeline(self.model)
        self.timeline.frame_selected.connect(self.model.set_frame)

        self.play_btn = QPushButton("▶")
        self.play_btn.setCheckable(True)
        self.play_btn.setFixedWidth(40)
        self.play_btn.toggled.connect(self._toggle_play)
        self.frame_label = QLabel("–")
        fit_btn = QPushButton("Einpassen (F)")
        fit_btn.clicked.connect(self.view.fit)
        self.preview_check = QCheckBox("Gerechneten Text zeigen")
        self.preview_check.setChecked(True)
        self.preview_check.toggled.connect(self._toggle_preview)
        controls = QHBoxLayout()
        controls.addWidget(self.play_btn)
        controls.addWidget(self.frame_label, 1)
        controls.addWidget(self.preview_check)
        controls.addWidget(fit_btn)
        center = QWidget()
        center_layout = QVBoxLayout(center)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.addWidget(self.view, 1)
        center_layout.addWidget(self.timeline)
        center_layout.addLayout(controls)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self._build_media_panel())
        splitter.addWidget(center)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_surface_panel(), "Fläche")
        self.look_panel = LookPanel()
        self.look_panel.settings_changed.connect(self._settings_edited)
        self.look_panel.content_changed.connect(lambda: self._content_edited(self.look_panel.sample_text))
        self.look_panel.apply_suggestions.connect(self.apply_suggestions)
        self.look_panel.reanalyse.connect(lambda: self._ensure_analysis(force=True))
        self.look_panel.frame_requested.connect(self.model.set_frame)
        self.tabs.addTab(self.look_panel, "Text && Look")
        self.splash_panel = SplashPanel()
        self.splash_panel.show_requested.connect(self.show_splash)
        self.splash_panel.test_run_requested.connect(self.test_run)
        self.splash_panel.content_changed.connect(lambda: self._content_edited(self.splash_panel.sample_text))
        self.tabs.addTab(self.splash_panel, "Splash")
        self.tabs.currentChanged.connect(self._tab_changed)
        self.view.zone_changed.connect(self.look_panel.set_area)
        splitter.addWidget(self.tabs)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 4)
        splitter.setStretchFactor(2, 1)
        splitter.setSizes([240, 800, 400])
        self.setCentralWidget(splitter)

        self.progress = QProgressBar()
        self.progress.setMaximumWidth(220)
        self.progress.setVisible(False)
        self.statusBar().addPermanentWidget(self.progress)

    def _build_media_panel(self) -> QWidget:
        panel = QGroupBox("Medien")
        layout = QVBoxLayout(panel)
        self.media_list = QListWidget()
        self.media_list.itemActivated.connect(lambda item: self.open_media(item.data(Qt.ItemDataRole.UserRole)))
        self.media_list.itemDoubleClicked.connect(lambda item: self.open_media(item.data(Qt.ItemDataRole.UserRole)))
        layout.addWidget(self.media_list, 1)
        row = QHBoxLayout()
        for text, slot in [("Datei …", self.open_media_dialog), ("PNG-Ordner …", self.open_folder_dialog),
                           ("Neu einlesen", self.rescan_media)]:
            button = QPushButton(text)
            button.clicked.connect(slot)
            row.addWidget(button)
        layout.addLayout(row)
        self.media_info = QLabel("–")
        self.media_info.setWordWrap(True)
        layout.addWidget(self.media_info)
        return panel

    def _build_surface_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        hint = QLabel(
            "Fläche: in einem gut sichtbaren Frame die vier Ecken anklicken (oben links, oben rechts, "
            "unten rechts, unten links). Gut sind kleine, kontrastreiche Punkte wie Schrauben oder "
            "Kartenecken. In unsicheren Frames (rot) eine Ecke nachziehen – das wird ein Keyframe."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #8b949e;")
        layout.addWidget(hint)

        keys = QGroupBox("Keyframes")
        keys_layout = QVBoxLayout(keys)
        self.keys_label = QLabel("–")
        keys_layout.addWidget(self.keys_label)
        row = QHBoxLayout()
        self.reset_btn = QPushButton("Ecken neu setzen")
        self.reset_btn.setToolTip("Im aktuellen Frame vier neue Ecken anklicken")
        self.reset_btn.clicked.connect(self.start_new_quad)
        self.delete_btn = QPushButton("Keyframe löschen")
        self.delete_btn.clicked.connect(self.delete_keyframe)
        row.addWidget(self.reset_btn)
        row.addWidget(self.delete_btn)
        keys_layout.addLayout(row)
        clear_btn = QPushButton("Alle Keyframes löschen")
        clear_btn.clicked.connect(self._clear_keyframes)
        keys_layout.addWidget(clear_btn)
        layout.addWidget(keys)

        track = QGroupBox("Tracking")
        form = QFormLayout(track)
        self.smooth_slider = QSlider(Qt.Orientation.Horizontal)
        self.smooth_slider.setRange(0, 12)
        self.smooth_slider.setValue(self.model.smoothing)
        self.smooth_label = QLabel()
        self.smooth_slider.valueChanged.connect(self.model.set_smoothing)
        smooth_row = QHBoxLayout()
        smooth_row.addWidget(self.smooth_slider, 1)
        smooth_row.addWidget(self.smooth_label)
        form.addRow("Glättung:", smooth_row)
        self.radius_spin = QSpinBox()
        self.radius_spin.setRange(4, 60)
        self.radius_spin.setSuffix(" px")
        self.search_spin = QSpinBox()
        self.search_spin.setRange(4, 120)
        self.search_spin.setSuffix(" px")
        for spin in (self.radius_spin, self.search_spin):
            spin.valueChanged.connect(self._apply_tracking_options)
        form.addRow("Vorlage um jede Ecke:", self.radius_spin)
        form.addRow("Suchbereich pro Frame:", self.search_spin)
        self.track_state = QLabel("–")
        self.track_state.setWordWrap(True)
        form.addRow("Stand:", self.track_state)
        self.next_unsure_btn = QPushButton("Nächster unsicherer Frame")
        self.next_unsure_btn.clicked.connect(self.jump_to_unsure)
        form.addRow("", self.next_unsure_btn)
        layout.addWidget(track)

        anchor = QGroupBox("Laufzeit-Text (Start ohne Build)")
        anchor_layout = QVBoxLayout(anchor)
        self.anchor_label = QLabel("–")
        self.anchor_label.setWordWrap(True)
        anchor_layout.addWidget(self.anchor_label)
        anchor_btn = QPushButton("Anker auf Flächenmitte")
        anchor_btn.clicked.connect(lambda: self.model.set_anchor((0.5, 0.5)))
        anchor_layout.addWidget(anchor_btn)
        layout.addWidget(anchor)

        project = QGroupBox("Projekt")
        project_layout = QVBoxLayout(project)
        self.project_label = QLabel("–")
        self.project_label.setWordWrap(True)
        project_layout.addWidget(self.project_label)
        save_btn = QPushButton("Speichern (Strg+S)")
        save_btn.clicked.connect(self.save)
        project_layout.addWidget(save_btn)
        layout.addWidget(project)
        layout.addStretch(1)
        return panel

    def _build_actions(self) -> None:
        def add(text: str, shortcut, slot) -> QAction:
            action = QAction(text, self)
            action.setShortcut(QKeySequence(shortcut))
            action.triggered.connect(slot)
            self.addAction(action)
            return action

        add("Öffnen", QKeySequence.StandardKey.Open, self.open_media_dialog)
        add("PNG-Ordner öffnen", "Ctrl+Shift+O", self.open_folder_dialog)
        add("Speichern", QKeySequence.StandardKey.Save, self.save)
        add("Vorheriger Frame", "Left", lambda: self.model.set_frame(self.model.current - 1))
        add("Nächster Frame", "Right", lambda: self.model.set_frame(self.model.current + 1))
        add("Erster Frame", "Home", lambda: self.model.set_frame(0))
        add("Letzter Frame", "End", lambda: self.model.set_frame(self.model.frame_count - 1))
        add("Vorheriger Keyframe", "PgUp", lambda: self._jump_keyframe(-1))
        add("Nächster Keyframe", "PgDown", lambda: self._jump_keyframe(1))
        add("Abspielen", "Space", lambda: self.play_btn.toggle())
        add("Keyframe löschen", "Delete", self.delete_keyframe)
        add("Einpassen", "F", self.view.fit)
        add("Ecken anklicken abbrechen", "Escape", self.model.cancel_collecting)
        add("Splash zeigen", "F5", self.show_splash)
        add("Testlauf wie AUTOBUILD", "F6", self.test_run)

    # --------------------------------------------------------------- Medien

    def rescan_media(self) -> None:
        current = self.model.media_path
        self.media_list.clear()
        for path in find_media(self.assets_dir):
            self._add_media_item(path)
        if current is not None:
            self._select_item(current)

    def _add_media_item(self, path: Path) -> QListWidgetItem:
        try:
            label = str(path.relative_to(self.assets_dir))
        except ValueError:
            label = str(path)
        if path.is_dir():
            label += "  (PNG-Sequenz)"
        item = QListWidgetItem(label)
        item.setData(Qt.ItemDataRole.UserRole, path)
        item.setToolTip(str(path))
        self.media_list.addItem(item)
        return item

    def _select_item(self, path: Path) -> None:
        for i in range(self.media_list.count()):
            item = self.media_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == path:
                self.media_list.setCurrentItem(item)
                return
        self.media_list.setCurrentItem(self._add_media_item(path))

    def open_media_dialog(self) -> None:
        file, _ = QFileDialog.getOpenFileName(
            self, "Medium öffnen", str(self.assets_dir), "Bilder und Animationen (*.webp *.gif *.png *.jpg *.jpeg *.bmp)"
        )
        if file:
            self.open_media(absolute(file))

    def open_folder_dialog(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Ordner mit PNG-Frames öffnen", str(self.assets_dir))
        if folder:
            self.open_media(absolute(folder))

    def open_media(self, path: Path) -> None:
        if path == self.model.media_path or not self._confirm_discard():
            return
        self.play_btn.setChecked(False)
        self._stop_tracking()
        if self._load_worker is not None:
            self._retire(self._load_worker)
        self._select_item(path)
        self.statusBar().showMessage(f"Lade {path.name} …")
        self.progress.setVisible(True)
        worker = LoadWorker(path)
        worker.progress.connect(self._on_progress)
        worker.loaded.connect(self._on_loaded)
        worker.failed.connect(self._on_load_failed)
        self._load_worker = worker
        worker.start()

    def _on_load_failed(self, message: str) -> None:
        self.progress.setVisible(False)
        QMessageBox.warning(self, TITLE, f"Medium nicht lesbar:\n{message}")

    def _on_loaded(self, path: Path, stack: core.FrameStack) -> None:
        self.progress.setVisible(False)
        self._forget_analysis()
        self.model.load(stack, path)
        self.view.fit()
        message = f"{path.name}: {len(stack)} Frames, {stack.source_size[0]}×{stack.source_size[1]} px"
        try:
            project = self.model.load_project_file()
        except ProjectError as exc:
            QMessageBox.warning(self, TITLE, f"Projektdatei passt nicht und wird nicht geladen:\n{exc}")
            project = None
        if project is not None:
            message += f" · Projekt geladen ({len(self.model.keyframes)} Keyframes)"
            self.smooth_slider.blockSignals(True)
            self.smooth_slider.setValue(self.model.smoothing)
            self.smooth_slider.blockSignals(False)
            if self.model.keyframes:
                self._schedule_tracking()     # Treffer-Qualität neu bestimmen
        elif self.model.legacy_track is not None:
            message += " · alte .track.json: deren Textposition wird übernommen"
        self._load_look_settings()
        self.splash_panel.set_media(path)
        self.statusBar().showMessage(message, 8000)
        self._refresh()
        self._ensure_analysis()
        if self.show_after_load:
            self.show_after_load = False
            QTimer.singleShot(0, self.show_splash)

    # -------------------------------------------------------------- Tracking

    def _schedule_tracking(self) -> None:
        if self.model.keyframes:
            self._track_timer.start()

    def _start_tracking(self) -> None:
        model = self.model
        if model.frames is None or not model.keyframes:
            return
        self._stop_tracking(keep_timer=True)
        self._generation += 1
        worker = TrackWorker(self._generation, model.frames.gray, model.keyframes, model.radius, model.search)
        worker.progress.connect(self._on_progress)
        worker.done.connect(self._on_tracked)
        worker.failed.connect(lambda m: self.statusBar().showMessage(f"Tracking fehlgeschlagen: {m}", 8000))
        worker.finished.connect(lambda w=worker: self._on_worker_finished(w))
        self._track_worker = worker
        self._track_started = time.monotonic()
        self.progress.setVisible(True)
        worker.start()
        self._refresh()

    def _stop_tracking(self, *, keep_timer: bool = False) -> None:
        if not keep_timer:
            self._track_timer.stop()
        if self._track_worker is not None:
            self._retire(self._track_worker)
            self._track_worker = None

    def _retire(self, worker: QThread) -> None:
        """Läufer abbrechen, aber erst freigeben, wenn er wirklich fertig ist."""
        worker.requestInterruption()
        if worker.isRunning():
            self._old_workers.append(worker)
            worker.finished.connect(lambda w=worker: self._old_workers.remove(w) if w in self._old_workers else None)

    def _on_tracked(self, generation: int, result: core.QuadTrackResult) -> None:
        if generation != self._generation:
            return
        self.model.set_result(result)
        unsure = len(self.model.low_confidence_frames())
        seconds = time.monotonic() - self._track_started
        self.statusBar().showMessage(
            f"Fläche verfolgt in {seconds:.1f} s" + (f" · {unsure} unsichere Frames" if unsure else ""), 8000
        )

    def _on_worker_finished(self, worker: TrackWorker) -> None:
        if worker is self._track_worker:
            self._track_worker = None
            self.progress.setVisible(False)
            self._refresh()
            self._ensure_analysis()

    def tracking_running(self) -> bool:
        return self._track_timer.isActive() or (self._track_worker is not None and self._track_worker.isRunning())

    def wait_for_tracking(self, timeout_ms: int = 20_000) -> bool:
        """Für Tests: wartet, bis die Fläche fertig verfolgt ist."""
        from PyQt6.QtWidgets import QApplication

        deadline = time.monotonic() + timeout_ms / 1000
        while self.tracking_running() and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        QApplication.processEvents()
        return not self.tracking_running()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.setMaximum(max(total, 1))
        self.progress.setValue(done)

    def _apply_tracking_options(self) -> None:
        self.model.set_tracking_options(self.radius_spin.value(), self.search_spin.value())

    # ------------------------------------------------- Analyse und Vorschau

    def look_tab_active(self) -> bool:
        return self.tabs.currentWidget() is self.look_panel

    def _tab_changed(self) -> None:
        self.view.look_mode = self.look_tab_active()
        self.view.update()
        self._ensure_analysis()
        self._schedule_preview()

    def _forget_analysis(self) -> None:
        if self._analysis_worker is not None:
            self._retire(self._analysis_worker)
            self._analysis_worker = None
        self._crops = self._analysis = self._suggestions = self._renderer = None
        self._analysed_version = -1
        self.view.set_preview(-1, None)
        self.look_panel.set_analysis_text("Noch nicht analysiert – erst die Fläche vollständig verfolgen.", suggestions=False)
        self.look_panel.set_critical_frames([])

    def _load_look_settings(self) -> None:
        """Einstellungen aus dem Projekt in den Tab; ohne Projekt-Einstellungen die Standardwerte."""
        try:
            spec = TextSpec.from_dict(self.model.sections.get("text"))
            look = Look.from_dict(self.model.sections.get("look"))
        except (TypeError, ValueError) as exc:
            self.statusBar().showMessage(f"Text-/Look-Einstellungen im Projekt ungültig, Standardwerte: {exc}", 8000)
            spec, look = TextSpec(), Look()
        self.look_panel.set_settings(spec, look)
        self.look_panel.set_sample(self.model.preview_text)
        self.splash_panel.sample_text.set_sample(self.model.preview_text)
        self.view.zone = spec.area

    def analysis_running(self) -> bool:
        return self._analysis_timer.isActive() or (
            self._analysis_worker is not None and self._analysis_worker.isRunning()
        )

    def _ensure_analysis(self, *, force: bool = False) -> None:
        """Fläche messen, sobald der Tab offen ist und die Fläche sich geändert hat."""
        if self.model.frames is None or not (self.look_tab_active() or force):
            return
        if not force and self._analysed_version == self.model.surface_version:
            return
        self._analysis_timer.start()

    def _start_analysis(self) -> None:
        model = self.model
        if self.tracking_running():
            return                        # nach dem Tracking geht es von selbst weiter
        try:
            project = model.to_project()
        except ValueError as exc:
            self.look_panel.set_analysis_text(f"Noch nicht möglich: {exc}", suggestions=False)
            return
        if self._analysis_worker is not None:
            self._retire(self._analysis_worker)
        self._analysis_gen += 1
        worker = AnalysisWorker(self._analysis_gen, model.media_path, project)
        worker.progress.connect(self._on_progress)
        worker.done.connect(lambda g, c, a, sug, v=model.surface_version: self._on_analysed(g, c, a, sug, v))
        worker.failed.connect(self._on_analysis_failed)
        worker.finished.connect(lambda: self.progress.setVisible(self.tracking_running()))
        self._analysis_worker = worker
        self.look_panel.set_analysis_text("Fläche wird gemessen …", suggestions=False)
        self.progress.setVisible(True)
        worker.start()

    def _on_analysis_failed(self, generation: int, message: str) -> None:
        if generation == self._analysis_gen:
            self.look_panel.set_analysis_text(f"Analyse fehlgeschlagen: {message}", suggestions=False)

    def _on_analysed(self, generation: int, crops, analysis, suggestions, version: int) -> None:  # noqa: ANN001
        if generation != self._analysis_gen:
            return
        self._crops, self._analysis, self._suggestions = crops, analysis, suggestions
        self._analysed_version = version
        self._renderer = None
        a, sug = analysis, suggestions
        lines = [
            f"{sug.material} · Seitenverhältnis {a.aspect:.2f} · Glanz {a.gloss:.2f}",
            f"Unschärfe {a.blur_equivalent.min():.1f}–{a.blur_equivalent.max():.1f} px · Verschluss {a.shutter:.2f}"
            f" · Rauschen bis {a.noise.max() * 255:.1f}/255",
            f"Vorschlag: {TECHNIQUES[sug.technique]}, Farbe {sug.color}, Schrift {sug.font}, Licht von {sug.light_from:.0f}°",
            *(f"Hinweis: {note}" for note in sug.notes),
        ]
        self.look_panel.set_analysis_text("\n".join(lines), suggestions=True)
        self.look_panel.set_critical_frames(critical_frame_reasons(analysis))
        if "look" not in self.model.sections and "text" not in self.model.sections:
            self.apply_suggestions()     # noch nichts eingestellt: mit den Vorschlägen beginnen
        self._schedule_preview()

    def apply_suggestions(self) -> None:
        if self._suggestions is None:
            return
        spec, look = suggested_settings(self._suggestions)
        self.look_panel.set_settings(spec, look)
        self._settings_edited()

    def _settings_edited(self) -> None:
        try:
            spec, look = self.look_panel.spec(), self.look_panel.look()
        except ValueError as exc:
            self.look_panel.set_check_text(f"Ungültige Einstellung: {exc}")
            return
        self.model.set_section("text", spec.to_dict())
        self.model.set_section("look", look.to_dict())
        self.view.zone = spec.area
        self.view.update()
        self._schedule_preview()

    def _content_edited(self, source: SampleText) -> None:
        """Text in einem Tab geändert: im anderen nachziehen, Vorschau neu."""
        sample = source.sample()
        for target in (self.look_panel.sample_text, self.splash_panel.sample_text):
            if target is not source:
                target.set_sample(sample)
        self.model.set_preview_text(sample)
        self._schedule_preview()

    def current_content(self) -> TextContent:
        """Der Text, den Vorschau und Testlauf einbrennen (mit dem Versions-Format des Splash).

        :raises ValueError: Versions-Format kaputt.
        """
        return self.splash_panel.content()

    def _toggle_preview(self, on: bool) -> None:
        self.view.show_preview = on
        self.view.update()
        self._schedule_preview()

    def _schedule_preview(self) -> None:
        if self._analysis is not None and self.preview_check.isChecked():
            self._preview_timer.start()

    def preview_running(self) -> bool:
        return self._preview_timer.isActive() or (self._preview_worker is not None and self._preview_worker.isRunning())

    def _start_preview(self) -> None:
        if self._analysis is None or self._crops is None or self.model.frames is None:
            return
        try:
            spec, look, content = self.look_panel.spec(), self.look_panel.look(), self.current_content()
        except ValueError as exc:
            self.look_panel.set_check_text(f"Ungültige Einstellung: {exc}")
            return
        if self._preview_worker is not None and self._preview_worker.isRunning():
            self._preview_timer.start()   # erst den laufenden Frame fertig rechnen lassen
            return
        frame = self.model.current
        self._preview_gen += 1
        worker = PreviewWorker(self._preview_gen, self._crops[frame], self._analysis,
                               content, spec, look, self._renderer)
        worker.done.connect(lambda g, r, ren, f=frame: self._on_preview(g, r, ren, f))
        worker.failed.connect(lambda g, m: self.look_panel.set_check_text(f"Vorschau fehlgeschlagen: {m}"))
        self._preview_worker = worker
        worker.start()

    def _on_preview(self, generation: int, rendered, renderer, frame: int) -> None:  # noqa: ANN001
        self._renderer = renderer
        if generation != self._preview_gen:
            return
        self.view.set_preview(frame, rendered.rgba, rendered.origin)
        smallest, worst = legibility(renderer.layout, self._analysis, renderer.size[1])
        notes = [f"Kleinste Versalhöhe {smallest:.1f} px (Frame {worst})"
                 + (" – zu klein, größer oder weniger Zeilen" if smallest < MIN_LEGIBLE_PX else "")]
        if not renderer.layout.fits:
            notes.append("Der Text passt selbst in kleinster Schrift nicht in die Zone")
        if renderer.look.occlusion:
            notes.append(f"In Frame {frame} verdeckt: {rendered.occluded:.0%}")
        if self._analysed_version != self.model.surface_version:
            notes.append("Fläche seit der Messung geändert – wird neu gemessen")
        self.look_panel.set_check_text("\n".join(notes))

    def wait_for_preview(self, timeout_ms: int = 30_000) -> bool:
        """Für Tests: wartet auf Analyse und Vorschau."""
        from PyQt6.QtWidgets import QApplication

        deadline = time.monotonic() + timeout_ms / 1000
        quiet = 0                         # mehrmals nacheinander ruhig: Signale zwischen den Schritten abwarten
        while quiet < 5 and time.monotonic() < deadline:
            QApplication.processEvents()
            busy = self.analysis_running() or self.preview_running() or self.tracking_running()
            quiet = 0 if busy else quiet + 1
            time.sleep(0.01)
        return quiet >= 5

    # ------------------------------------------------------ Splash testen

    def work_dir(self, media: Path) -> Path:
        """Arbeitsordner für Testläufe dieses Mediums; das Overlay darin dient zugleich als Cache."""
        digest = hashlib.sha1(str(media).lower().encode()).hexdigest()[:8]
        return self.work_root / f"{media.stem}-{digest}"

    def _write_work_project(self, project) -> Path:  # noqa: ANN001 – SplashProject
        """Aktuellen (auch ungespeicherten) Stand als Projekt in den Arbeitsordner schreiben."""
        media = self.model.media_path
        folder = self.work_dir(media)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / project_path(media).name
        save_project(project, path)
        return path

    def _runtime_text_info(self) -> str:
        """Wohin der Laufzeit-Text gehört – für die Medien-Infos im Tab „Splash“."""
        model = self.model
        if model.frames is None:
            return "–"
        if model.quads() is not None:
            return f"folgt der Fläche, Anker {anchor_text(model.anchor)}"
        if model.legacy_track is not None:
            return f"folgt dem Punkt aus {sidecar_path(model.media_path).name} (noch keine Fläche)"
        return "fest an text_position (keine Fläche)"

    def show_splash(self) -> None:
        """F5: wie beim Start aus dem Quellcode – Laufzeit-Text, folgt dem aktuellen Stand der Fläche."""
        panel = self.splash_panel
        media = self.model.media_path
        tracking = None
        if media is not None and not panel.no_media.isChecked():
            if self.tracking_running():
                self.wait_for_tracking()
            try:
                tracking = self._write_work_project(self.model.to_project())
            except InvalidSurface as exc:
                panel.log(f"Fläche ungültig, der Text folgt ihr nicht: {exc}")
            except ValueError:
                pass                      # noch keine Fläche: wie im Programm (Projekt/.track.json daneben)
        panel.show_splash(media, tracking=tracking, label="Laufzeit-Text")

    def bake_running(self) -> bool:
        return self._bake_worker is not None and self._bake_worker.isRunning()

    def test_run(self) -> None:
        """F6: Overlay mit dem Text des Tabs rechnen wie der Build, dann den Splash damit zeigen."""
        panel = self.splash_panel
        if self.bake_running():
            panel.log("Testlauf läuft schon …")
            return
        media = self.model.media_path
        if media is None:
            panel.log("Testlauf: erst ein Medium öffnen")
            return
        if self.tracking_running():
            self.wait_for_tracking()
        try:
            project = self.model.to_project()
        except ValueError as exc:
            panel.log(f"Testlauf nicht möglich: {exc}")
            return
        if "text" not in project.sections or "look" not in project.sections:
            panel.log("Testlauf nicht möglich: Schrift und Look fehlen – im Tab „Text & Look“ einstellen")
            return
        try:
            content = self.current_content()
            panel.current_config()
            panel.current_link(content.link_text)
        except ValueError as exc:
            panel.log(f"Ungültige Einstellung: {exc}")
            return
        project_file = self._write_work_project(project)
        worker = BakeWorker(project_file, media, content, project_file.parent)
        worker.progress.connect(self._on_bake_progress)
        worker.done.connect(lambda result, m=media, p=project_file, c=content: self._on_baked(result, m, p, c))
        worker.failed.connect(self._on_bake_failed)
        worker.finished.connect(self._on_bake_finished)
        self._bake_worker = worker
        panel.test_btn.setEnabled(False)
        self.progress.setVisible(True)
        panel.log(f"Testlauf: Overlay für „{content.program_name}“ in {project_file.parent}")
        worker.start()

    def _on_bake_progress(self, stage: str, done: int, total: int) -> None:
        self.progress.setMaximum(max(total, 1))
        self.progress.setValue(done)
        self.statusBar().showMessage(f"Testlauf: {stage}" + (f" {done}/{total}" if total > 1 else " …"))

    def _on_baked(self, result, media: Path, project_file: Path, content: TextContent) -> None:  # noqa: ANN001
        panel = self.splash_panel
        source = "aus dem Cache" if result.cached else f"gerechnet in {result.seconds:.1f} s"
        size = result.overlay.stat().st_size / 1e6
        panel.log(f"Overlay {result.overlay.name}: {result.frames} Frames, {result.box[0]}×{result.box[1]} px, "
                  f"{size:.1f} MB, {source}")
        self.statusBar().showMessage(f"Testlauf: Overlay {source}", 6000)
        if media != self.model.media_path:
            return                        # inzwischen ein anderes Medium offen
        if not panel.use_overlay.isChecked():
            panel.log("use_overlay ist aus – der Splash zeichnet den Text zur Laufzeit")
        panel.show_splash(media, tracking=project_file, overlay=result.metadata, content=content,
                          label="wie AUTOBUILD")

    def _on_bake_failed(self, message: str) -> None:
        self.splash_panel.log(f"Testlauf fehlgeschlagen: {message}")
        self.statusBar().showMessage(f"Testlauf fehlgeschlagen: {message}", 8000)

    def _on_bake_finished(self) -> None:
        self._bake_worker = None
        self.splash_panel.test_btn.setEnabled(True)
        self.progress.setVisible(self.tracking_running() or self.analysis_running())

    def wait_for_bake(self, timeout_ms: int = 60_000) -> bool:
        """Für Tests: wartet, bis der Testlauf fertig gerechnet ist."""
        from PyQt6.QtWidgets import QApplication

        deadline = time.monotonic() + timeout_ms / 1000
        while self._bake_worker is not None and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        QApplication.processEvents()
        return self._bake_worker is None

    # ---------------------------------------------------------- Bedienung

    def start_new_quad(self) -> None:
        """Die nächsten vier Klicks setzen im aktuellen Frame eine neue Fläche (Esc bricht ab)."""
        if self.model.frames is None:
            return
        self.model.start_collecting()
        self.view.setFocus()
        self.statusBar().showMessage("Vier Ecken anklicken: oben links, oben rechts, unten rechts, unten links – Esc bricht ab", 8000)

    def delete_keyframe(self) -> None:
        if self.model.remove_keyframe(self.model.current):
            self.statusBar().showMessage(f"Keyframe in Frame {self.model.current} gelöscht", 4000)

    def _clear_keyframes(self) -> None:
        if self.model.keyframes and QMessageBox.question(self, TITLE, "Alle Keyframes löschen?") == QMessageBox.StandardButton.Yes:
            self._stop_tracking()
            self.model.clear_keyframes()

    def _jump_keyframe(self, direction: int) -> None:
        keys = sorted(self.model.keyframes)
        current = self.model.current
        target = [k for k in keys if (k > current if direction > 0 else k < current)]
        if target:
            self.model.set_frame(target[0] if direction > 0 else target[-1])

    def jump_to_unsure(self) -> None:
        unsure = self.model.low_confidence_frames()
        later = [f for f in unsure if f > self.model.current]
        if unsure:
            self.model.set_frame((later or unsure)[0])

    def _toggle_play(self, playing: bool) -> None:
        self.play_btn.setText("⏸" if playing else "▶")
        if playing and self.model.frames is not None:
            delays = [d for d in self.model.frames.delays_ms if d > 0]
            self._play_timer.start(int(sum(delays) / len(delays)) if delays else 33)
        else:
            self._play_timer.stop()

    def _play_tick(self) -> None:
        if self.model.frame_count:
            self.model.set_frame((self.model.current + 1) % self.model.frame_count)

    # ------------------------------------------------------------- Speichern

    def save(self) -> bool:
        path = self.model.project_file()
        if path is None:
            return False
        if self.tracking_running():
            self.wait_for_tracking()
        try:
            project = self.model.to_project()
        except InvalidSurface as exc:
            self.model.set_frame(exc.frames[0])
            QMessageBox.information(self, TITLE, str(exc))
            return False
        except ValueError as exc:
            QMessageBox.information(self, TITLE, str(exc))
            return False
        save_project(project, path)
        self.model.mark_saved()
        self.statusBar().showMessage(f"Gespeichert: {path}", 6000)
        self._refresh()
        return True

    def _confirm_discard(self) -> bool:
        if not self.model.dirty:
            return True
        answer = QMessageBox.question(
            self, TITLE, "Ungespeicherte Änderungen an der Fläche speichern?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self.save()
        return answer == QMessageBox.StandardButton.Discard

    # --------------------------------------------------------------- Anzeige

    def _update_title(self) -> None:
        name = self.model.media_path.name if self.model.media_path is not None else "kein Medium"
        self.setWindowTitle(f"{TITLE} – {name}{' *' if self.model.dirty else ''}")

    def _refresh(self) -> None:
        model = self.model
        loaded = model.frames is not None
        self.frame_label.setText(f"Frame {model.current} / {model.frame_count - 1}" if loaded else "–")
        if loaded:
            w, h = model.source_size
            self.media_info.setText(f"{model.media_path.name}\n{model.frame_count} Frames · {w}×{h} px")
        keys = sorted(model.keyframes)
        self.keys_label.setText(
            f"{len(keys)} Keyframe(s): {', '.join(map(str, keys[:12]))}{' …' if len(keys) > 12 else ''}" if keys
            else "noch keine – vier Ecken anklicken"
        )
        self.delete_btn.setEnabled(model.current in model.keyframes)
        self.smooth_label.setText(f"±{model.smoothing}")
        for spin, value in ((self.radius_spin, model.radius), (self.search_spin, model.search)):
            spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(False)
        unsure = model.low_confidence_frames()
        if self.tracking_running():
            state = "wird verfolgt …"
        elif model.result is not None:
            worst = float(model.result.confidence.min())
            state = f"alle Frames verfolgt, schlechtester Treffer {worst:.2f}"
            state += f" · {len(unsure)} unsicher" if unsure else " · alles sicher"
        elif model.stored is not None:
            state = "aus der Projektdatei"
        else:
            state = "–"
        self.track_state.setText(state)
        self.next_unsure_btn.setEnabled(bool(unsure))
        self.anchor_label.setText(
            f"Anker: {anchor_text(model.anchor)} · Umschalt + Ziehen im Bild verschiebt ihn. "
            "Nur für den Start ohne Build; mit gerechnetem Overlay steht der Text auf der Fläche."
        )
        path = model.project_file()
        if path is None:
            self.project_label.setText("–")
        else:
            exists = "vorhanden" if path.is_file() else "neu"
            self.project_label.setText(f"{path.name} ({exists})\nweitere Abschnitte: {sections_summary(model.sections)}")
        self.splash_panel.set_text_info(self._runtime_text_info())
        self._update_title()

    # ---------------------------------------------------------------- Events

    def dragEnterEvent(self, event: QDragEnterEvent | None) -> None:
        if event is not None and event.mimeData() is not None and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent | None) -> None:
        if event is None or event.mimeData() is None:
            return
        paths = [absolute(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            self.open_media(paths[0])

    def closeEvent(self, event: QCloseEvent | None) -> None:
        if not self._confirm_discard():
            if event is not None:
                event.ignore()
            return
        self._play_timer.stop()
        self._stop_tracking()
        self._analysis_timer.stop()
        self._preview_timer.stop()
        self.splash_panel.shutdown()
        for worker in [self._load_worker, self._track_worker, self._analysis_worker, self._preview_worker,
                       self._bake_worker, *self._old_workers]:
            if worker is not None:
                worker.requestInterruption()
                worker.wait()
        super().closeEvent(event)
