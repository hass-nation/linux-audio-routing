"""Exercise the mixer widgets without a desktop or sound server."""

import unittest
from pathlib import Path
from threading import Event
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

import mixer_audio
from mixer import Mixer, PresetEditor, StreamRow
from presets import Assignment, Preset, PresetStore
from routing import Node, PLAYBACK, SINK


class MixerChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.app_node = Node(1, 11, PLAYBACK, "Browser")
        self.speakers = Node(2, 22, SINK, "Speakers")
        self.headset = Node(3, 33, SINK, "Headset")

    def test_controls_dispatch_for_the_selected_stream(self):
        dispatch = Mock()
        row = StreamRow(self.app_node, dispatch)
        row.update_state(mixer_audio.Playback(self.app_node, frozenset({2}), 42), (self.speakers, self.headset))
        self.assertEqual(row.output.currentText(), "Speakers")
        self.assertEqual(row.slider.value(), 42)
        dispatch.assert_not_called()

        row.mute.click()
        self.assertEqual(dispatch.call_args.args[0].args, (self.app_node, True))
        row.slider.setValue(72)
        row.send_volume()
        self.assertEqual(dispatch.call_args.args[0].args, (self.app_node, 72))
        row.output.activated.emit(2)
        self.assertEqual(dispatch.call_args.args[0].args, (self.app_node, self.headset))

    def test_mixer_updates_existing_widgets_and_removes_gone_streams(self):
        window = Mixer(self.app)
        window.render_rows((self.speakers,), [mixer_audio.Playback(self.app_node, frozenset({2}), 20)])
        row = window.rows[self.app_node]
        window.render_rows((self.headset,), [mixer_audio.Playback(self.app_node, frozenset({3}), 50, True)])
        self.assertIs(window.rows[self.app_node], row)
        self.assertEqual(row.output.currentText(), "Headset")
        self.assertEqual(row.slider.value(), 50)
        self.assertEqual(row.mute.text(), "Unmute")
        window.render_rows((), [])
        self.assertEqual(window.rows, {})

    def test_shutdown_stops_the_poller_and_finishes_running_jobs(self):
        window = Mixer(self.app)
        started, release = Event(), Event()

        def blocking_job():
            started.set()
            release.wait(5)
            return "done"

        window.submit(blocking_job, read_snapshot=False)
        self.assertTrue(started.wait(5), "the queued job did not start")
        release.set()
        window.shutdown()
        self.assertFalse(window.poller.isActive())
        self.assertEqual(window.pool.activeThreadCount(), 0)

    def test_editor_keeps_disconnected_assignment_and_mixer_applies_selection(self):
        original = Preset("Work", (Assignment("app:game", "Game", "node.name:usb", "Headset"),))
        with TemporaryDirectory() as temporary:
            store = PresetStore(Path(temporary) / "presets.json")
            store.save(original)
            window = Mixer(self.app, store)
            editor = PresetEditor(window, store, [], (), original)
            self.assertEqual(editor.choices["app:game"][1].currentText(), "Headset (disconnected)")
            editor.name.setText("Headphones")
            editor.save_preset()
            window.show_presets(editor.saved, "Headphones")
            window.submit = Mock()
            window.apply_button.click()
            self.assertEqual(window.submit.call_args.args[0].args, (Preset("Headphones", original.assignments),))

    def test_automatic_preset_is_opt_in_persistent_and_active_with_window_hidden(self):
        preset = Preset("Work", (Assignment("app:game", "Game", "node.name:usb", "Headset"),))
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = PresetStore(root / "presets.json")
            store.save(preset)
            settings = QSettings(str(root / "mixer.ini"), QSettings.Format.IniFormat)
            window = Mixer(self.app, store, settings)
            window.submit = Mock()
            window.refresh()
            window.submit.assert_not_called()
            self.assertEqual(window.auto_preset.currentText(), "Off")

            window.auto_preset.setCurrentIndex(1)
            task, read_snapshot = window.submit.call_args.args
            self.assertEqual(task.args[0], preset)
            self.assertFalse(read_snapshot)
            settings.sync()
            reopened = Mixer(self.app, store, QSettings(settings.fileName(), QSettings.Format.IniFormat))
            self.assertEqual(reopened.auto_preset.currentData(), preset)

            window.auto_preset.setCurrentIndex(0)
            self.assertTrue(task.args[1].is_set())
            self.assertEqual(settings.value("autoPreset"), "")


if __name__ == "__main__":
    unittest.main()
