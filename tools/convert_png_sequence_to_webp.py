"""
convert_png_sequence_to_webp.py

Konvertiert eine PNG-Sequenz (mit Alpha-Kanal) in eine einzige animated WebP-Datei.
Behält Transparenz, dramatisch kleinere Dateigröße.

Voraussetzung:  pip install Pillow PyQt6
"""

from __future__ import annotations

import math
import os
import re
import sys
import time
from collections import deque
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image
from PyQt6.QtCore import QThread, QTimer, Qt, pyqtSignal as Signal
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)


# ───────────── Default-Config ──────────────────────────────────────────────
SRC_FOLDER  = r"C:\Users\silence\Desktop\png_export"
DST_FILE    = r"assets\splashvid\splash_ChristinaRicci2.webp"

FPS         = 30      # Wiedergabe-FPS  (Frame-Delay = 1000/FPS ms)
QUALITY     = 80      # 0–100  (85–92 ist meist optisch verlustfrei für UI-Animationen)
LOSSLESS    = True    # True = verlustfrei (größer, aber pixelgenau)
METHOD      = 6       # 0–6  (6 = langsam aber beste Kompression)
LOOP        = 0       # 0 = Endlosschleife
# ──────────────────────────────────────────────────────────────────────────────

ETA_WINDOW      = 40   # Restzeit aus der mittleren Dauer der letzten N Frames
# Restzeit erst nach einer vollen Keyframe-Periode zeigen (Pillow lossless: kmin 9,
# kmax 17). Davor encodiert WebP nur „billige“ Frames, gemessen lag die Schätzung
# dann bis zu 30 % zu niedrig; ab Frame 18 innerhalb von etwa ±7 %.
ETA_MIN_FRAMES  = 18
REFRESH_MS      = 500  # Anzeige zwischen zwei Frames weiterzählen
LOG_STEPS       = 10   # Fortschritt beim Encodieren alle 10 % ins Log


class ConversionCancelled(Exception):
    """convert() wurde über should_cancel abgebrochen."""


def _natural_sort_key(p: Path) -> list:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)]


def _load_frame(path: Path) -> Image.Image:
    return Image.open(path).convert("RGBA")


def _worker_count() -> int:
    return os.cpu_count() or 4


def format_duration(seconds: float) -> str:
    """Sekunden als m:ss bzw. h:mm:ss (abgerundet)."""
    total = max(0, int(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _decimal(value: float, digits: int = 2) -> str:
    """Zahl mit deutschem Dezimalkomma."""
    return f"{value:.{digits}f}".replace(".", ",")


def _short_seconds(seconds: float) -> str:
    """Kurze Dauer: unter einer Minute mit Zehntelsekunden, sonst m:ss."""
    if seconds < 60:
        return f"{_decimal(max(0.0, seconds), 1)} s"
    return format_duration(seconds)


def _speed_text(seconds_per_frame: float) -> str:
    frames_per_second = 1 / seconds_per_frame if seconds_per_frame > 0 else 0.0
    return f"{_decimal(seconds_per_frame)} s/Frame · {_decimal(frames_per_second)} Frames/s"


def _clock_after(seconds: float) -> str:
    """Uhrzeit in `seconds` Sekunden, mit Datum falls nicht mehr heute."""
    now = datetime.now()
    end = now + timedelta(seconds=seconds)
    if end.date() != now.date():
        return end.strftime("%d.%m. %H:%M:%S")
    return end.strftime("%H:%M:%S")


class EtaEstimator:
    """Schätzt die Restzeit aus den Zeitpunkten, zu denen Frames fertig wurden.

    Grundlage ist die mittlere Dauer der letzten `window` Frames. Das gleicht den
    Rhythmus des WebP-Encoders aus (zwischen zwei Keyframes werden einige Frames
    doppelt encodiert und dauern länger) und passt sich trotzdem an, wenn spätere
    Frames aufwendiger sind als die ersten.
    """

    def __init__(
        self,
        total: int,
        start: float,
        window: int = ETA_WINDOW,
        min_frames: int = ETA_MIN_FRAMES,
    ) -> None:
        self.total = total
        self.start = start
        self.done = 0
        self.min_frames = min(min_frames, total)
        self._stamps: deque[tuple[int, float]] = deque([(0, start)], maxlen=window + 1)

    def update(self, done: int, now: float) -> None:
        if done > self.done:
            self.done = done
            self._stamps.append((done, now))

    @property
    def last_update(self) -> float:
        """Zeitpunkt, zu dem zuletzt ein Frame fertig wurde (bzw. Start)."""
        return self._stamps[-1][1]

    @property
    def window_frames(self) -> int:
        """Über wie viele Frames seconds_per_frame() gemittelt ist."""
        return self._stamps[-1][0] - self._stamps[0][0]

    def frames_until_estimate(self) -> int:
        return max(0, self.min_frames - self.done)

    def seconds_per_frame(self) -> float | None:
        """Mittlere Dauer pro Frame im gleitenden Fenster."""
        first_done, first_time = self._stamps[0]
        last_done, last_time = self._stamps[-1]
        if last_done == first_done:
            return None
        return (last_time - first_time) / (last_done - first_done)

    def average_seconds_per_frame(self) -> float | None:
        """Mittlere Dauer pro Frame seit Beginn."""
        if self.done == 0:
            return None
        return (self.last_update - self.start) / self.done

    def last_frame_seconds(self) -> float | None:
        """Dauer des zuletzt fertig gewordenen Frames."""
        if len(self._stamps) < 2:
            return None
        (done_before, time_before), (done_last, time_last) = self._stamps[-2], self._stamps[-1]
        return (time_last - time_before) / (done_last - done_before)

    def remaining(self, now: float) -> float | None:
        """Restzeit in Sekunden, None solange noch zu wenige Frames fertig sind.

        Zwischen zwei Frames zählt sie weiter herunter; dauert der laufende Frame
        länger als üblich, bleibt sie bei der Zeit für die übrigen Frames stehen.
        """
        left = self.total - self.done
        if left <= 0:
            return 0.0
        per_frame = self.seconds_per_frame()
        if per_frame is None or self.done < self.min_frames:
            return None
        since_last = now - self.last_update
        return per_frame * (left - 1) + max(0.0, per_frame - since_last)


def _encode_log_line(eta: EtaEstimator, now: float) -> str:
    width = len(str(eta.total))
    percent = eta.done * 100 // max(eta.total, 1)
    parts = [
        f"  Encodiert {eta.done:>{width}}/{eta.total} Frames ({percent:3d} %)",
        f"vergangen {format_duration(now - eta.start)}",
    ]
    per_frame = eta.seconds_per_frame()
    if per_frame is not None:
        parts.append(_speed_text(per_frame))
    remaining = eta.remaining(now)
    if remaining is not None and eta.done < eta.total:
        parts.append(f"noch ~{format_duration(math.ceil(remaining))}")
        parts.append(f"fertig ca. {_clock_after(remaining)}")
    return " · ".join(parts)


def _hook_frame_seek(frames: Sequence[Image.Image], on_frame: Callable[[int], None]) -> None:
    """Ruft on_frame(index) auf, sobald Pillow einen Frame an den WebP-Encoder gibt.

    Pillow ruft beim Speichern einer Animation vor jedem Frame dessen seek() auf
    und encodiert ihn gleich danach (geprüft mit Pillow 12.1, abgesichert durch
    tests/test_convert_png_sequence_to_webp.py). Der Aufruf für Frame i bedeutet:
    Frames 0 … i-1 sind fertig encodiert. Ruft eine spätere Pillow-Version seek()
    nicht mehr auf, bleibt nur der Balken stehen, die Konvertierung läuft normal.
    """
    for index, frame in enumerate(frames):
        original_seek = frame.seek

        def seek(idx: int, _index: int = index, _original=original_seek) -> None:
            on_frame(_index)
            _original(idx)

        frame.seek = seek  # type: ignore[method-assign]


def _unhook_frame_seek(frames: Sequence[Image.Image]) -> None:
    # Hook wieder entfernen: er verweist auf den Frame selbst (Zyklus), so wird
    # der Speicher der Frames sofort frei statt erst beim nächsten GC-Lauf.
    for frame in frames:
        frame.__dict__.pop("seek", None)


def convert(
    src_folder: str,
    dst_file: str,
    fps: int = FPS,
    quality: int = QUALITY,
    lossless: bool = LOSSLESS,
    method: int = METHOD,
    loop: int = LOOP,
    log: Callable[[str], None] = print,
    progress: Callable[[str, int, int], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> None:
    """progress(phase, current, total) wird optional aufgerufen:
    phase="loading"  → current/total = geladene/gesamte Frames
    phase="encoding" → current/total = encodierte/gesamte Frames
    phase="done"     → current=total=1

    should_cancel() wird nach jedem geladenen und jedem encodierten Frame abgefragt.
    Liefert es True, bricht convert() mit ConversionCancelled ab. Geschrieben wird
    zuerst in eine Temp-Datei neben dem Ziel; die Ziel-Datei wird erst ersetzt, wenn
    das WebP komplett ist, und bleibt bei Abbruch oder Fehler unverändert.
    """

    def check_cancel() -> None:
        if should_cancel is not None and should_cancel():
            raise ConversionCancelled

    folder = Path(src_folder)
    if not folder.is_dir():
        raise FileNotFoundError(f"Ordner nicht gefunden: {folder}")

    files = sorted(folder.glob("*.png"), key=_natural_sort_key)
    if not files:
        raise FileNotFoundError(f"Keine PNG-Dateien in: {folder}")

    total = len(files)
    workers = _worker_count()
    run_start = time.monotonic()
    log(f"Lade {total} Frames aus {folder} (parallel, {workers} Threads) …")

    results: dict[int, Image.Image] = {}
    done = 0
    if progress:
        progress("loading", 0, total)

    with ThreadPoolExecutor(max_workers=workers) as executor:
        future_to_index = {executor.submit(_load_frame, f): i for i, f in enumerate(files)}
        try:
            for future in as_completed(future_to_index):
                index = future_to_index[future]
                results[index] = future.result()
                done += 1
                if progress:
                    progress("loading", done, total)
                check_cancel()
        except BaseException:
            # Noch nicht gestartete Ladevorgänge verwerfen statt sie abzuwarten
            executor.shutdown(wait=False, cancel_futures=True)
            raise

    frames = [results[i] for i in range(total)]

    load_seconds = time.monotonic() - run_start
    width, height = frames[0].size
    ram_mb = sum(f.width * f.height * 4 for f in frames) / 1024 / 1024
    log(
        f"{total} Frames geladen in {_short_seconds(load_seconds)} · "
        f"{width}×{height} px · ca. {ram_mb:.0f} MB im RAM"
    )

    duration_ms = int(round(1000 / fps))
    dst = Path(dst_file)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")

    mode = "lossless" if lossless else f"quality={quality}"
    loop_text = "endlos" if loop == 0 else str(loop)
    log(
        f"Encodiere → {dst}  ({mode}, method={method}, fps={fps} "
        f"= {duration_ms} ms/Frame, loop={loop_text})"
    )
    log(f"  Zwischendatei: {tmp.name}, ersetzt die Ziel-Datei erst wenn alles fertig ist")

    encode_eta = EtaEstimator(total, time.monotonic())
    log_every = max(1, total // LOG_STEPS)
    encoded = 0

    def on_frame(index: int) -> None:
        nonlocal encoded
        if index <= encoded:
            return  # erster Frame, oder Pillows abschließendes seek() auf Frame 0
        encoded = index
        now = time.monotonic()
        encode_eta.update(encoded, now)
        if progress:
            progress("encoding", encoded, total)
        if encoded % log_every == 0:
            log(_encode_log_line(encode_eta, now))
        check_cancel()

    if progress:
        progress("encoding", 0, total)
    _hook_frame_seek(frames, on_frame)
    try:
        frames[0].save(
            tmp,
            save_all=True,
            append_images=frames[1:],
            format="WEBP",
            duration=duration_ms,
            loop=loop,
            quality=quality,
            lossless=lossless,
            method=method,
            allow_mixed=False,
        )
        os.replace(tmp, dst)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    finally:
        _unhook_frame_seek(frames)

    finished = time.monotonic()
    encode_eta.update(total, finished)
    if progress:
        progress("encoding", total, total)
        progress("done", 1, 1)

    encode_seconds = finished - encode_eta.start
    log(f"Encodiert in {format_duration(encode_seconds)} ({_speed_text(encode_seconds / total)})")

    # Größen- und Zeitvergleich ausgeben
    src_bytes = sum(f.stat().st_size for f in files)
    dst_bytes = dst.stat().st_size
    log("")
    log(f"PNG-Sequenz : {src_bytes / 1024 / 1024:8.2f} MB")
    log(f"WebP        : {dst_bytes / 1024 / 1024:8.2f} MB")
    log(f"Reduktion   : {(1 - dst_bytes / src_bytes) * 100:8.2f} %")
    log("")
    log(f"Laden       : {format_duration(load_seconds):>8}")
    log(f"Encodieren  : {format_duration(encode_seconds):>8}")
    log(f"Gesamt      : {format_duration(finished - run_start):>8}")


class ConvertWorker(QThread):
    log_line = Signal(str)
    progress = Signal(str, int, int)
    finished_ok = Signal()
    cancelled = Signal()
    failed = Signal(str)

    def __init__(self, src_folder, dst_file, fps, quality, lossless, method, loop):
        super().__init__()
        self.src_folder = src_folder
        self.dst_file = dst_file
        self.fps = fps
        self.quality = quality
        self.lossless = lossless
        self.method = method
        self.loop = loop

    def run(self) -> None:
        try:
            convert(
                self.src_folder,
                self.dst_file,
                fps=self.fps,
                quality=self.quality,
                lossless=self.lossless,
                method=self.method,
                loop=self.loop,
                log=self.log_line.emit,
                progress=self.progress.emit,
                should_cancel=self.isInterruptionRequested,
            )
            self.finished_ok.emit()
        except ConversionCancelled:
            self.cancelled.emit()
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


WINDOW_TITLE = "PNG-Sequenz → animiertes WebP"

# Zeilen der Status-Box: (Schlüssel, Beschriftung)
STATUS_ROWS = [
    ("phase", "Phase:"),
    ("progress", "Fortschritt:"),
    ("frame", "Aktueller Frame:"),
    ("speed", "Tempo:"),
    ("elapsed", "Vergangen:"),
    ("remaining", "Restzeit:"),
    ("finish", "Fertig um:"),
    ("completed", "Abgeschlossen:"),
]


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(WINDOW_TITLE)
        self.resize(720, 760)

        self.worker: ConvertWorker | None = None
        self._phase: str | None = None
        self._eta: EtaEstimator | None = None
        self._started_at = 0.0
        self._settings_text = ""
        self._completed: list[str] = []
        self._cancel_requested = False

        # Zählt Restzeit und vergangene Zeit auch weiter, während ein Frame dauert
        self._tick = QTimer(self)
        self._tick.setInterval(REFRESH_MS)
        self._tick.timeout.connect(self._refresh_status)

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)

        # ── Pfade ──
        paths_box = QGroupBox("Pfade")
        paths_layout = QFormLayout(paths_box)

        self.src_edit = QLineEdit(SRC_FOLDER)
        src_row = QHBoxLayout()
        src_browse = QPushButton("Durchsuchen …")
        src_browse.clicked.connect(self._browse_src)
        src_row.addWidget(self.src_edit)
        src_row.addWidget(src_browse)
        paths_layout.addRow("Quellordner (PNGs):", src_row)

        self.dst_edit = QLineEdit(DST_FILE)
        dst_row = QHBoxLayout()
        dst_browse = QPushButton("Speichern unter …")
        dst_browse.clicked.connect(self._browse_dst)
        dst_row.addWidget(self.dst_edit)
        dst_row.addWidget(dst_browse)
        paths_layout.addRow("Ziel-Datei (.webp):", dst_row)

        root.addWidget(paths_box)

        # ── Optionen ──
        opts_box = QGroupBox("Optionen")
        opts_layout = QFormLayout(opts_box)

        self.fps_spin = QSpinBox()
        self.fps_spin.setRange(1, 240)
        self.fps_spin.setValue(FPS)
        opts_layout.addRow("FPS:", self.fps_spin)

        self.quality_spin = QSpinBox()
        self.quality_spin.setRange(0, 100)
        self.quality_spin.setValue(QUALITY)
        opts_layout.addRow("Quality (0–100):", self.quality_spin)

        self.lossless_check = QCheckBox("Verlustfrei (lossless)")
        self.lossless_check.setChecked(LOSSLESS)
        self.lossless_check.toggled.connect(
            lambda checked: self.quality_spin.setEnabled(not checked)
        )
        self.quality_spin.setEnabled(not LOSSLESS)
        opts_layout.addRow("", self.lossless_check)

        self.method_spin = QSpinBox()
        self.method_spin.setRange(0, 6)
        self.method_spin.setValue(METHOD)
        opts_layout.addRow("Method (0–6, 6=beste Kompression):", self.method_spin)

        self.loop_spin = QSpinBox()
        self.loop_spin.setRange(0, 999)
        self.loop_spin.setValue(LOOP)
        self.loop_spin.setSpecialValueText("Endlos (0)")
        opts_layout.addRow("Loop (0=endlos):", self.loop_spin)

        root.addWidget(opts_box)

        # ── Start/Abbrechen ──
        buttons_row = QHBoxLayout()
        self.convert_btn = QPushButton("Konvertieren")
        self.convert_btn.clicked.connect(self._start_conversion)
        self.cancel_btn = QPushButton("Abbrechen")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._cancel_conversion)
        buttons_row.addWidget(self.convert_btn, 1)
        buttons_row.addWidget(self.cancel_btn)
        root.addLayout(buttons_row)

        # ── Fortschritt ──
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("")
        root.addWidget(self.progress_bar)

        # ── Status (Details zum Fortschritt) ──
        status_box = QGroupBox("Status")
        status_layout = QFormLayout(status_box)
        self._status: dict[str, QLabel] = {}
        for key, caption in STATUS_ROWS:
            value = QLabel("–")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            status_layout.addRow(caption, value)
            self._status[key] = value
        root.addWidget(status_box)

        # ── Log ──
        root.addWidget(QLabel("Log:"))
        self.log_edit = QPlainTextEdit()
        self.log_edit.setReadOnly(True)
        root.addWidget(self.log_edit)

    def _browse_src(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Quellordner wählen", self.src_edit.text()
        )
        if folder:
            self.src_edit.setText(folder)

    def _browse_dst(self) -> None:
        file, _ = QFileDialog.getSaveFileName(
            self, "Ziel-Datei wählen", self.dst_edit.text(), "WebP-Dateien (*.webp)"
        )
        if file:
            self.dst_edit.setText(file)

    def _start_conversion(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            return

        self.log_edit.clear()
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("")
        self._phase = None
        self._eta = None
        self._started_at = time.monotonic()
        self._completed = []
        self._cancel_requested = False
        mode = "verlustfrei" if self.lossless_check.isChecked() else f"Quality {self.quality_spin.value()}"
        loop = self.loop_spin.value()
        self._settings_text = (
            f"{mode}, Method {self.method_spin.value()}, {self.fps_spin.value()} fps, "
            f"Loop {'endlos' if loop == 0 else loop}"
        )
        for value in self._status.values():
            value.setText("–")
        self._status["phase"].setText("Starte …")
        self._set_running(True)

        self.worker = ConvertWorker(
            src_folder=self.src_edit.text(),
            dst_file=self.dst_edit.text(),
            fps=self.fps_spin.value(),
            quality=self.quality_spin.value(),
            lossless=self.lossless_check.isChecked(),
            method=self.method_spin.value(),
            loop=self.loop_spin.value(),
        )
        self.worker.log_line.connect(self._append_log)
        self.worker.progress.connect(self._on_progress)
        self.worker.finished_ok.connect(self._on_finished_ok)
        self.worker.cancelled.connect(self._on_cancelled)
        self.worker.failed.connect(self._on_failed)
        self.worker.start()

    def _cancel_conversion(self) -> None:
        if self.worker is None or not self.worker.isRunning():
            return
        self.worker.requestInterruption()
        self._cancel_requested = True
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.setText("Breche ab …")
        self._append_log("Abbruch angefordert, der laufende Frame wird noch fertig encodiert …")
        self._refresh_status()

    def _set_running(self, running: bool) -> None:
        self.convert_btn.setEnabled(not running)
        self.convert_btn.setText("Konvertiere …" if running else "Konvertieren")
        self.cancel_btn.setEnabled(running)
        self.cancel_btn.setText("Abbrechen")
        if running:
            self._tick.start()
        else:
            self._tick.stop()
            self._phase = None
            self._eta = None
            self.setWindowTitle(WINDOW_TITLE)

    def _append_log(self, line: str) -> None:
        self.log_edit.appendPlainText(line)

    def _set_status(self, **texts: str) -> None:
        for key, text in texts.items():
            self._status[key].setText(text)

    def _on_progress(self, phase: str, current: int, total: int) -> None:
        now = time.monotonic()
        if phase in ("loading", "encoding"):
            if phase != self._phase:
                self._finish_phase()
                self._phase = phase
                self._eta = EtaEstimator(total, now)
                self.progress_bar.setRange(0, max(total, 1))
            assert self._eta is not None
            self._eta.update(current, now)
            self.progress_bar.setValue(current)
            self._refresh_status()
        elif phase == "done":
            eta = self._eta
            self._finish_phase()
            self._phase = None
            self._eta = None
            self.progress_bar.setRange(0, 1)
            self.progress_bar.setValue(1)
            self.progress_bar.setFormat("Fertig")
            self._show_done(eta, now)

    def _finish_phase(self) -> None:
        """Hängt eine Zusammenfassung der gerade beendeten Phase an „Abgeschlossen“ an."""
        eta = self._eta
        if eta is None or self._phase is None or eta.done == 0:
            return
        seconds = eta.last_update - eta.start
        if self._phase == "loading":
            rate = f" ({_decimal(eta.done / seconds, 1)} Frames/s)" if seconds > 0 else ""
            summary = f"Laden: {eta.done} Frames in {_short_seconds(seconds)}{rate}"
        else:
            summary = (
                f"Encodieren: {eta.done} Frames in {format_duration(seconds)} "
                f"({_speed_text(seconds / eta.done)})"
            )
        self._completed.append(summary)
        self._status["completed"].setText("\n".join(self._completed))

    def _refresh_status(self) -> None:
        eta = self._eta
        if eta is None:
            return
        now = time.monotonic()
        if self._phase == "loading":
            self._show_loading(eta, now)
        else:
            self._show_encoding(eta, now)
        if self._cancel_requested:
            self._status["phase"].setText(
                self._status["phase"].text() + "\nAbbruch angefordert, wartet auf den laufenden Frame …"
            )

    @staticmethod
    def _rest_short(eta: EtaEstimator, remaining: float | None) -> str:
        if remaining is None:
            return f"Restzeit ab Frame {eta.min_frames} …"
        return f"noch ~{format_duration(math.ceil(remaining))}"

    def _show_loading(self, eta: EtaEstimator, now: float) -> None:
        percent = eta.done * 100 // max(eta.total, 1)
        remaining = eta.remaining(now)
        elapsed = format_duration(now - eta.start)
        # Eigener Text statt %p/%v/%m: QProgressBar ersetzt nur diese Platzhalter,
        # ein einzelnes "%" bleibt stehen.
        self.progress_bar.setFormat(
            f"Schritt 1/2 · Lade {eta.done}/{eta.total} Frames · {percent} % · "
            f"{self._rest_short(eta, remaining)} · vergangen {elapsed}"
        )
        self.setWindowTitle(f"Laden {percent} % – {WINDOW_TITLE}")
        self._set_status(
            phase=f"1/2 · PNGs laden ({_worker_count()} Threads parallel)",
            progress=f"{eta.done} von {eta.total} Frames geladen ({percent} %)",
            frame="–",
            speed="–",
            elapsed=f"Laden {elapsed} · gesamt {format_duration(now - self._started_at)}",
            remaining="wird berechnet …" if remaining is None else
            f"Laden ~{format_duration(math.ceil(remaining))}, danach folgt das Encodieren",
            finish="wird beim Encodieren geschätzt",
        )

    def _show_encoding(self, eta: EtaEstimator, now: float) -> None:
        done, total = eta.done, eta.total
        left = total - done
        percent_exact = done * 100 / max(total, 1)
        percent = int(percent_exact)
        remaining = eta.remaining(now)
        phase_elapsed = now - eta.start
        elapsed = format_duration(phase_elapsed)
        rest = self._rest_short(eta, remaining)

        self.progress_bar.setFormat(
            f"Schritt 2/2 · Encodiere {done}/{total} Frames · {percent} % · {rest} · vergangen {elapsed}"
        )
        title_rest = f" · {rest}" if remaining is not None else ""
        self.setWindowTitle(f"{percent} %{title_rest} · Encodiere – {WINDOW_TITLE}")

        if left > 0:
            frame = f"Frame {done + 1} von {total} wird encodiert, seit {_short_seconds(now - eta.last_update)}"
            last = eta.last_frame_seconds()
            if last is not None:
                frame += f" · letzter Frame brauchte {_short_seconds(last)}"
        else:
            frame = "Alle Frames encodiert, WebP wird zusammengesetzt und geschrieben …"

        window = eta.seconds_per_frame()
        average = eta.average_seconds_per_frame()
        if window is None or average is None:
            speed = "wird ab dem ersten fertigen Frame gemessen"
        else:
            speed = (
                f"{_speed_text(window)} (Mittel der letzten {eta.window_frames} Frames) · "
                f"seit Start {_decimal(average)} s/Frame"
            )

        if remaining is None:
            remaining_text = (
                f"wird ab Frame {eta.min_frames} geschätzt (noch {eta.frames_until_estimate()} Frames). "
                "Die ersten Frames nach einem Keyframe encodiert WebP schneller als den Rest, "
                "eine frühere Schätzung wäre zu niedrig."
            )
            finish = "–"
        else:
            remaining_text = (
                f"~{format_duration(math.ceil(remaining))} für {left} Frames · Encodieren dauert "
                f"insgesamt ~{format_duration(phase_elapsed + remaining)}"
            )
            finish = f"ca. {_clock_after(remaining)} Uhr"

        self._set_status(
            phase=f"2/2 · Encodieren als animiertes WebP ({self._settings_text})",
            progress=f"{done} von {total} Frames encodiert ({_decimal(percent_exact, 1)} %) · {left} übrig",
            frame=frame,
            speed=speed,
            elapsed=f"Encodieren {elapsed} · gesamt {format_duration(now - self._started_at)}",
            remaining=remaining_text,
            finish=finish,
        )

    def _show_done(self, eta: EtaEstimator | None, now: float) -> None:
        average = eta.average_seconds_per_frame() if eta is not None else None
        self._set_status(
            phase="Fertig, WebP geschrieben",
            progress=f"{eta.total} von {eta.total} Frames encodiert (100 %)" if eta else "–",
            frame="–",
            speed=f"{_speed_text(average)} im Mittel" if average else "–",
            elapsed=f"gesamt {format_duration(now - self._started_at)}",
            remaining="–",
            finish=f"{datetime.now():%H:%M:%S} Uhr",
        )

    def _on_finished_ok(self) -> None:
        self._set_running(False)
        total = format_duration(time.monotonic() - self._started_at)
        self.progress_bar.setFormat(f"Fertig · Gesamtdauer {total}")
        QMessageBox.information(self, "Fertig", "Konvertierung erfolgreich abgeschlossen.")

    def _on_cancelled(self) -> None:
        self._set_running(False)
        self.progress_bar.setFormat("Abgebrochen")
        self._set_status(
            phase="Abgebrochen, die Ziel-Datei wurde nicht verändert",
            frame="–",
            remaining="–",
            finish="–",
        )
        self._append_log("Abgebrochen, die Ziel-Datei wurde nicht verändert.")

    def _on_failed(self, message: str) -> None:
        self._set_running(False)
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("Fehler")
        self._set_status(phase=f"Fehler: {message}", frame="–", remaining="–", finish="–")
        self._append_log(f"FEHLER: {message}")
        QMessageBox.critical(self, "Fehler", message)

    def closeEvent(self, event: QCloseEvent | None) -> None:
        if self.worker is not None and self.worker.isRunning():
            answer = QMessageBox.question(
                self,
                "Konvertierung läuft",
                "Die Konvertierung läuft noch. Abbrechen und schließen?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                if event is not None:
                    event.ignore()
                return
            # Wartet höchstens, bis der laufende Frame fertig encodiert ist
            self.worker.requestInterruption()
            self.worker.wait()
        super().closeEvent(event)


def main() -> None:
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
