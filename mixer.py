"""Desktop playback controls for PipeWire and WirePlumber."""

from functools import partial
import sys
from threading import Event

from PySide6.QtCore import QRunnable, QSettings, QSignalBlocker, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QMenu, QPushButton,
    QScrollArea, QSlider, QStyle, QSystemTrayIcon, QVBoxLayout, QWidget,
)

import graph_watch
import mixer_audio
import presets
import routing


class AudioJob(QRunnable):
    def __init__(self, operation, completed, read_snapshot):
        super().__init__()
        self.operation = operation
        self.completed = completed
        self.read_snapshot = read_snapshot

    def run(self):
        try:
            message = self.operation() if self.operation else None
            data = mixer_audio.snapshot() if self.read_snapshot else None
        except (routing.RoutingError, OSError) as exc:
            self.completed.emit(None, str(exc), self.operation is not None)
        except Exception as exc:  # Keep the watcher running even if a command misbehaves.
            self.completed.emit(None, f"Unexpected error: {exc}", self.operation is not None)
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
            self.volume_text.setText("—" if playback.volume is None else f"{playback.volume}%")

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


class PresetEditor(QDialog):
    def __init__(self, parent, store, playback, outputs, original):
        super().__init__(parent)
        self.setWindowTitle("Edit routing preset" if original else "New routing preset")
        self.resize(440, 350)
        self.store, self.original = store, original
        self.saved = None
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(original.name if original else "")
        self.name.setPlaceholderText("e.g. Headphones")
        form.addRow("Name", self.name)
        layout.addLayout(form)

        area = QScrollArea(widgetResizable=True)
        content = QWidget()
        routes = QFormLayout(content)
        area.setWidget(content)
        layout.addWidget(area)

        existing = {row.app_key: row for row in original.assignments} if original else {}
        active = {}
        for stream in playback:
            if stream.node.key:
                active.setdefault(stream.node.key, stream.node.label)
        available = {**{key: row.app_label for key, row in existing.items()}, **active}
        self.choices = {}
        for key, label in sorted(available.items(), key=lambda item: item[1].casefold()):
            combo = QComboBox()
            combo.addItem("Leave as is")
            for output in outputs:
                if output.key:
                    combo.addItem(output.label, (output.key, output.label))
            old = existing.get(key)
            selected = 0
            if old:
                selected = next((index for index in range(1, combo.count())
                                 if combo.itemData(index)[0] == old.output_key), 0)
                if not selected:
                    combo.addItem(f"{old.output_label} (disconnected)", (old.output_key, old.output_label))
                    selected = combo.count() - 1
            combo.setCurrentIndex(selected)
            display = QLabel(label if key in active else f"{label} (inactive)", textFormat=Qt.TextFormat.PlainText)
            display.setBuddy(combo)
            routes.addRow(display, combo)
            self.choices[key] = (label, combo)
        if not available:
            routes.addRow(QLabel("Play audio in an app to add a route."))

        self.error = QLabel(wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save_preset)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def save_preset(self):
        name = self.name.text().strip()
        assignments = tuple(presets.Assignment(key, label, *combo.currentData())
                            for key, (label, combo) in self.choices.items() if combo.currentData() is not None)
        if not name or not assignments:
            self.error.setText("Enter a name and assign at least one app to an output.")
            return
        try:
            self.saved = self.store.save(presets.Preset(name, assignments), self.original)
        except routing.RoutingError as exc:
            self.error.setText(str(exc))
            return
        self.accept()


class Mixer(QWidget):
    completed = Signal(object, str, bool)

    def __init__(self, app, store=None, settings=None, *, watch=True):
        super().__init__()
        self.setWindowTitle("Audio Mixer")
        self.resize(360, 460)
        self.setMinimumWidth(300)
        self.rows = {}
        self.outputs, self.playback = (), []
        self.store = store if store is not None else presets.PresetStore()
        self.settings = settings if settings is not None else QSettings("linux-audio-routing", "mixer")
        self.auto_router = presets.AutoRouter()
        self.auto_policy = Event()
        self.action_message = ""
        self.pending = 0
        self.refresh_pending = False
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.completed.connect(self.apply_result, Qt.ConnectionType.QueuedConnection)

        layout = QVBoxLayout(self)
        preset_bar = QHBoxLayout()
        self.preset = QComboBox()
        self.preset.setAccessibleName("Routing preset")
        self.preset.setPlaceholderText("Routing presets")
        self.preset.currentIndexChanged.connect(self.update_preset_buttons)
        self.apply_button = QPushButton("Apply")
        self.apply_button.clicked.connect(self.apply_preset)
        self.edit_button = QPushButton("Edit")
        self.edit_button.clicked.connect(lambda: self.edit_preset(self.preset.currentData()))
        self.new_button = QPushButton("New")
        self.new_button.clicked.connect(lambda: self.edit_preset(None))
        for widget in (self.preset, self.apply_button, self.edit_button, self.new_button):
            preset_bar.addWidget(widget)
        preset_bar.setStretch(0, 1)
        layout.addLayout(preset_bar)
        automatic = QHBoxLayout()
        auto_label = QLabel("Automatic routing")
        self.auto_preset = QComboBox()
        self.auto_preset.setAccessibleName("Automatic routing preset")
        auto_label.setBuddy(self.auto_preset)
        self.auto_preset.currentIndexChanged.connect(self.auto_selection_changed)
        automatic.addWidget(auto_label)
        automatic.addWidget(self.auto_preset, 1)
        layout.addLayout(automatic)
        self.preset_error = QLabel(wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        self.preset_error.hide()
        layout.addWidget(self.preset_error)
        self.load_presets()
        self.status = QLabel("Connecting to PipeWire…", wordWrap=True, textFormat=Qt.TextFormat.PlainText)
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

        self.watch = graph_watch.GraphWatch(self)
        self.watch.changed.connect(self.refresh)
        if watch:
            self.watch.start()
        app.aboutToQuit.connect(self.shutdown)

    def load_presets(self):
        try:
            saved = self.store.load()
        except routing.RoutingError as exc:
            self.preset_error.setText(str(exc))
            self.preset_error.show()
            self.new_button.setEnabled(False)
            saved = []
        self.show_presets(saved)

    def show_presets(self, saved, selected=None):
        with QSignalBlocker(self.preset):
            self.preset.clear()
            for preset in saved:
                self.preset.addItem(preset.name, preset)
            index = self.preset.findText(selected) if selected else 0
            self.preset.setCurrentIndex(index)
        self.update_preset_buttons()
        auto_name = self.settings.value("autoPreset", "", type=str)
        with QSignalBlocker(self.auto_preset):
            self.auto_preset.clear()
            self.auto_preset.addItem("Off")
            for preset in saved:
                self.auto_preset.addItem(preset.name, preset)
            index = next((i for i, item in enumerate(saved, 1) if item.name == auto_name), 0)
            self.auto_preset.setCurrentIndex(index)
        self.auto_preset.setEnabled(bool(saved))

    def auto_selection_changed(self):
        selected = self.auto_preset.currentData()
        self.settings.setValue("autoPreset", selected.name if selected else "")
        self.auto_policy.set()
        self.auto_policy = Event()
        self.refresh()

    def update_preset_buttons(self):
        enabled = self.preset.currentData() is not None
        self.apply_button.setEnabled(enabled)
        self.edit_button.setEnabled(enabled)

    def apply_preset(self):
        selected = self.preset.currentData()
        if selected is not None:
            self.submit(partial(presets.apply, selected))

    def edit_preset(self, original):
        editor = PresetEditor(self, self.store, self.playback, self.outputs, original)
        if editor.exec() == QDialog.DialogCode.Accepted:
            new_name = editor.name.text().strip()
            was_automatic = original is not None and original == self.auto_preset.currentData()
            if was_automatic:
                self.settings.setValue("autoPreset", new_name)
            self.show_presets(editor.saved, new_name)
            if was_automatic:
                self.auto_selection_changed()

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
            self.watch.stop()
            event.accept()

    def shutdown(self):
        """Finish background work before Qt deletes the window the jobs report to.

        Quitting from the tray calls QApplication.quit() and never passes through
        closeEvent, so a job still running in the pool would emit its completion
        into an already destroyed receiver.
        """
        self.watch.stop()
        for row in self.rows.values():
            row.volume_timer.stop()
        self.pool.clear()
        self.pool.waitForDone()

    def refresh(self):
        if self.pending:
            # The running job may predate the change that triggered this call;
            # remember it so the next snapshot is taken after that job finishes.
            self.refresh_pending = True
            return
        preset = self.auto_preset.currentData()
        if preset is not None:
            self.submit(partial(self.auto_router.scan, preset, self.auto_policy), self.isVisible())
        elif self.isVisible():
            self.submit()

    def submit(self, operation=None, read_snapshot=True):
        self.pending += 1
        self.pool.start(AudioJob(operation, self.completed, read_snapshot))

    def apply_result(self, data, message, mutated):
        self.pending -= 1
        self.show_result(data, message, mutated)
        if self.refresh_pending and not self.pending:
            self.refresh_pending = False
            self.refresh()

    def show_result(self, data, message, mutated):
        if data is None:
            if not message:
                return
            self.action_message = message if mutated else ""
            self.status.setText(message)
            self.status.show()
            if not mutated:
                self.render_rows((), ())
            return
        outputs, playback = data
        self.render_rows(outputs, playback)
        if mutated and message:
            self.action_message = message
        unavailable = playback and all(item.volume is None for item in playback)
        fallback = "Volume controls unavailable" if unavailable else "No apps are playing audio"
        self.status.setText(self.action_message or (fallback if not playback or unavailable else ""))
        self.status.setVisible(bool(self.status.text()))

    def render_rows(self, outputs, playback):
        self.outputs, self.playback = outputs, playback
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
