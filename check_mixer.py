"""Exercise the mixer widgets without a desktop or sound server."""

import sys
import time
import unittest
from pathlib import Path
from threading import Event, Thread
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

import mixer_audio
from graph_watch import GraphWatch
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
        window = Mixer(self.app, watch=False)
        window.render_rows((self.speakers,), [mixer_audio.Playback(self.app_node, frozenset({2}), 20)])
        row = window.rows[self.app_node]
        window.render_rows((self.headset,), [mixer_audio.Playback(self.app_node, frozenset({3}), 50, True)])
        self.assertIs(window.rows[self.app_node], row)
        self.assertEqual(row.output.currentText(), "Headset")
        self.assertEqual(row.slider.value(), 50)
        self.assertEqual(row.mute.text(), "Unmute")
        window.render_rows((), [])
        self.assertEqual(window.rows, {})

    def test_shutdown_waits_for_a_job_that_is_still_running(self):
        window = Mixer(self.app)
        started, finished, draining = Event(), Event(), Event()
        release = Event()

        def blocking_job():
            started.set()
            try:
                release.wait(5)
            finally:
                finished.set()

        # Watch for the moment shutdown starts draining instead of racing it
        # with a sleep, so the release below cannot happen too early.
        wait_for_done = window.pool.waitForDone

        def record_drain(*args):
            draining.set()
            return wait_for_done(*args)

        window.pool.waitForDone = record_drain

        def release_once_draining():
            draining.wait(5)  # Bounded, so a broken shutdown cannot hang the run.
            release.set()

        window.submit(blocking_job, read_snapshot=False)
        self.assertTrue(started.wait(5), "the queued job did not start")
        releaser = Thread(target=release_once_draining, daemon=True)
        releaser.start()
        try:
            self.assertFalse(finished.is_set(), "the worker finished before shutdown started")
            window.shutdown()
            self.assertTrue(draining.is_set(), "shutdown never waited for the pool")
            self.assertTrue(finished.is_set(), "shutdown returned before the running job finished")
        finally:
            release.set()
            releaser.join(5)
        self.assertFalse(window.watch.active)
        self.assertFalse(window.watch.polling)
        self.assertEqual(window.pool.activeThreadCount(), 0)

    def test_editor_keeps_disconnected_assignment_and_mixer_applies_selection(self):
        original = Preset("Work", (Assignment("app:game", "Game", "node.name:usb", "Headset"),))
        with TemporaryDirectory() as temporary:
            store = PresetStore(Path(temporary) / "presets.json")
            store.save(original)
            window = Mixer(self.app, store, watch=False)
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
            window = Mixer(self.app, store, settings, watch=False)
            window.submit = Mock()
            window.refresh()
            window.submit.assert_not_called()
            self.assertEqual(window.auto_preset.currentText(), "Off")

            window.auto_preset.setCurrentIndex(1)
            task, read_snapshot = window.submit.call_args.args
            self.assertEqual(task.args[0], preset)
            self.assertFalse(read_snapshot)
            settings.sync()
            reopened = Mixer(self.app, store, QSettings(settings.fileName(), QSettings.Format.IniFormat),
                             watch=False)
            self.assertEqual(reopened.auto_preset.currentData(), preset)

            window.auto_preset.setCurrentIndex(0)
            self.assertTrue(task.args[1].is_set())
            self.assertEqual(settings.value("autoPreset"), "")

    def settle(self, predicate, timeout=2000):
        """Process Qt events until predicate() holds or the timeout expires."""
        deadline = time.monotonic() + timeout / 1000
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return True
            time.sleep(0.005)
        return predicate()

    def test_graph_watch_coalesces_a_burst_into_one_change_and_stops(self):
        script = ("import time\n"
                  "for _ in range(4):\n"
                  "    print('Event', flush=True)\n"
                  "    time.sleep(0.01)\n"
                  "time.sleep(30)\n")
        watch = GraphWatch(None, (sys.executable, "-c", script), interval=60,
                           fallback=900, start_timeout=900, restart=60000)
        changes = []
        watch.changed.connect(lambda: changes.append(time.monotonic()))
        watch.start()
        self.assertTrue(self.settle(lambda: watch.active))
        self.assertTrue(self.settle(lambda: len(changes) == 1))
        self.settle(lambda: False, 300)
        self.assertEqual(len(changes), 1)
        started = time.monotonic()
        watch.stop()
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertFalse(watch.active)
        self.assertFalse(watch.polling)

    def test_graph_watch_does_not_starve_a_steady_stream_of_events(self):
        script = ("import time\n"
                  "for _ in range(60):\n"
                  "    print('Event', flush=True)\n"
                  "    time.sleep(0.02)\n"
                  "time.sleep(30)\n")
        watch = GraphWatch(None, (sys.executable, "-c", script), interval=60,
                           fallback=900, start_timeout=900, restart=60000)
        changes = []
        watch.changed.connect(lambda: changes.append(time.monotonic()))
        watch.start()
        self.assertTrue(self.settle(lambda: len(changes) >= 3, 1500))
        watch.stop()

    def test_graph_watch_polls_when_the_subscription_is_missing(self):
        watch = GraphWatch(None, ("/nonexistent/audio-routing-subscribe",),
                           interval=60, fallback=40, start_timeout=500, restart=60000)
        changes = []
        watch.changed.connect(lambda: changes.append(time.monotonic()))
        watch.start()
        self.assertTrue(self.settle(lambda: watch.polling))
        self.assertFalse(watch.active)
        self.assertTrue(self.settle(lambda: len(changes) >= 3))
        watch.stop()
        settled = len(changes)
        self.settle(lambda: False, 200)
        self.assertEqual(len(changes), settled)
        self.assertFalse(watch.polling)

    def test_a_change_during_a_refresh_is_applied_after_it_finishes(self):
        with TemporaryDirectory() as temporary:
            window = Mixer(self.app, PresetStore(Path(temporary) / "presets.json"), watch=False)
            window.show()
            window.submit = Mock(side_effect=lambda *_: setattr(window, "pending", window.pending + 1))
            window.refresh()
            self.assertEqual(window.submit.call_count, 1)

            # A stream starts while that snapshot job is still running.
            window.watch.changed.emit()
            self.assertEqual(window.submit.call_count, 1)

            window.apply_result(((), []), "", False)
            self.assertEqual(window.submit.call_count, 2)
            window.apply_result(((), []), "", False)
            self.assertEqual(window.submit.call_count, 2)
            window.close()

    def test_mixer_refreshes_when_the_watch_reports_a_change(self):
        with TemporaryDirectory() as temporary:
            window = Mixer(self.app, PresetStore(Path(temporary) / "presets.json"), watch=False)
            window.submit = Mock()
            window.show()
            window.watch.changed.emit()
            self.assertEqual(window.submit.call_count, 1)
            window.close()


if __name__ == "__main__":
    unittest.main()
