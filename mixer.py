"""Desktop playback controls for PipeWire and WirePlumber."""

from functools import partial
import sys

from PySide6.QtCore import QRunnable, QSignalBlocker, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton,
    QScrollArea, QSlider, QStyle, QSystemTrayIcon, QVBoxLayout, QWidget,
)

import mixer_audio
import routing


class AudioJob(QRunnable):
    def __init__(self, operation, completed):
        super().__init__()
        self.operation = operation
        self.completed = completed

    def run(self):
        try:
            message = self.operation() if self.operation else None
            data = mixer_audio.snapshot()
        except (routing.RoutingError, OSError) as exc:
            self.completed.emit(None, str(exc), self.operation is not None)
        else:
            self.completed.emit(data, message or "", self.operation is not None)


class StreamRow(QFrame):
    def __init__(self, node, dispatch):
        super().__init__()
        self.node = node
        self.dispatch = dispatch
        self.output_options = None
        self.setFrameShape(QFrame.Shape.StyledPanel)
        body = QVBoxLayout(self)
        header = QHBoxLayout()
        title = QLabel(node.label, textFormat=Qt.TextFormat.PlainText)
        header.addWidget(title, 1)
        self.mute = QPushButton("Mute", checkable=True)
        self.mute.clicked.connect(lambda checked: dispatch(partial(mixer_audio.set_mute, node, checked)))
        header.addWidget(self.mute)
        body.addLayout(header)

        level = QHBoxLayout()
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setAccessibleName(f"Volume for {node.label}")
        self.slider.setRange(0, 100)
        self.volume_text = QLabel()
        self.volume_text.setMinimumWidth(45)
        level.addWidget(self.slider, 1)
        level.addWidget(self.volume_text)
        body.addLayout(level)

        self.output = QComboBox()
        self.output.setAccessibleName(f"Output for {node.label}")
        self.output.activated.connect(self.change_output)
        body.addWidget(self.output)

        self.volume_timer = QTimer(self, singleShot=True, interval=160)
        self.volume_timer.timeout.connect(self.send_volume)
        self.slider.valueChanged.connect(self.volume_changed)
        self.slider.sliderReleased.connect(self.send_volume)

    def volume_changed(self, value):
        self.volume_text.setText(f"{value}%")
        if not self.slider.isSliderDown():
            self.volume_timer.start()

    def send_volume(self):
        self.volume_timer.stop()
        self.dispatch(partial(mixer_audio.set_volume, self.node, self.slider.value()))

    def change_output(self, index):
        output = self.output.itemData(index)
        if output is not None:
            self.dispatch(partial(mixer_audio.move, self.node, output))

    def update_state(self, playback, outputs):
        self.mute.setEnabled(playback.volume is not None)
        self.mute.setChecked(playback.muted)
        self.mute.setText("Unmute" if playback.muted else "Mute")
        self.slider.setEnabled(playback.volume is not None)
        if not self.slider.isSliderDown() and not self.volume_timer.isActive():
            with QSignalBlocker(self.slider):
                self.slider.setValue(min(playback.volume or 0, 100))
            self.volume_text.setText("-" if playback.volume is None else f"{playback.volume}%")

        selected = next((device for device in outputs if playback.endpoints == {device.id}), None)
        with QSignalBlocker(self.output):
            if self.output_options != outputs:
                self.output.clear()
                self.output.addItem("Select output")
                self.output.model().item(0).setEnabled(False)
                for device in outputs:
                    self.output.addItem(device.label, device)
                self.output_options = outputs
            if self.output.count():
                if selected is None:
                    label = "No active route" if not playback.endpoints else "Other audio route"
                    self.output.setItemText(0, label)
                self.output.setCurrentIndex(outputs.index(selected) + 1 if selected is not None else 0)
            self.output.setEnabled(bool(outputs))


class Mixer(QWidget):
    completed = Signal(object, str, bool)

    def __init__(self, app):
        super().__init__()
        self.setWindowTitle("Audio Mixer")
        self.resize(360, 460)
        self.setMinimumWidth(300)
        self.rows = {}
        self.pending = 0
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.completed.connect(self.apply_result, Qt.ConnectionType.QueuedConnection)

        layout = QVBoxLayout(self)
        self.status = QLabel("Connecting to PipeWire.", wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        area = QScrollArea(widgetResizable=True, frameShape=QFrame.Shape.NoFrame)
        content = QWidget()
        self.streams = QVBoxLayout(content)
        self.streams.setContentsMargins(0, 0, 0, 0)
        self.streams.addStretch()
        area.setWidget(content)
        layout.addWidget(area)

        icon = QIcon.fromTheme("audio-volume-high", self.style().standardIcon(QStyle.StandardPixmap.SP_MediaVolume))
        self.setWindowIcon(icon)
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip("Audio Mixer")
        self.menu = QMenu(self)
        self.menu.addAction("Show mixer", self.show_mixer)
        self.menu.addAction("Quit", app.quit)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self.tray_activated)
        if self.tray.isSystemTrayAvailable():
            app.setQuitOnLastWindowClosed(False)
            self.tray.show()

        self.poller = QTimer(self, interval=1000)
        self.poller.timeout.connect(self.refresh)
        self.poller.start()

    def show_mixer(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.refresh()

    def tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.hide() if self.isVisible() else self.show_mixer()

    def closeEvent(self, event):
        if self.tray.isVisible() and self.tray.isSystemTrayAvailable():
            event.ignore()
            self.hide()
        else:
            event.accept()

    def refresh(self):
        if self.isVisible() and not self.pending:
            self.submit()

    def submit(self, operation=None):
        self.pending += 1
        self.pool.start(AudioJob(operation, self.completed))

    def apply_result(self, data, message, mutated):
        self.pending -= 1
        if data is None:
            self.status.setText(message)
            self.status.show()
            if not mutated:
                self.render_rows((), ())
            return
        outputs, playback = data
        self.render_rows(outputs, playback)
        if mutated or not self.status.text().startswith("Moved "):
            unavailable = playback and all(item.volume is None for item in playback)
            fallback = "Volume controls unavailable" if unavailable else "No apps are playing audio"
            self.status.setText(message or (fallback if not playback or unavailable else ""))
        self.status.setVisible(bool(self.status.text()))

    def render_rows(self, outputs, playback):
        current = {item.node for item in playback}
        for node in self.rows.keys() - current:
            row = self.rows.pop(node)
            row.volume_timer.stop()
            self.streams.removeWidget(row)
            row.hide()
            row.deleteLater()
        for index, item in enumerate(playback):
            row = self.rows.get(item.node)
            if row is None:
                row = StreamRow(item.node, self.submit)
                self.rows[item.node] = row
                self.streams.insertWidget(index, row)
            row.update_state(item, outputs)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Audio Mixer")
    mixer = Mixer(app)
    mixer.show()
    mixer.refresh()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
