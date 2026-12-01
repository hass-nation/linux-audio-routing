from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

import presets
import routing


class PresetTests(unittest.TestCase):
    def setUp(self):
        self.browser = presets.Assignment("application.name:Browser", "Browser", "node.name:headset", "Headset")

    def test_persistence_rename_and_duplicate_guard(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "audio" / "presets.json"
            store = presets.PresetStore(path)
            original = presets.Preset("Headphones", (self.browser,))
            renamed = presets.Preset("Headset", (self.browser,))
            self.assertEqual(store.load(), [])
            store.save(original)
            with self.assertRaisesRegex(routing.RoutingError, "already exists"):
                store.save(presets.Preset("headphones", (self.browser,)))
            store.save(renamed, original)
            self.assertEqual(presets.PresetStore(path).load(), [renamed])
            with self.assertRaisesRegex(routing.RoutingError, "changed on disk"):
                store.save(renamed, original)

    def test_invalid_storage_is_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "presets.json"
            path.write_text("invalid file", encoding="utf-8")
            with self.assertRaisesRegex(routing.RoutingError, "Could not read saved presets"):
                presets.PresetStore(path).save(presets.Preset("Headphones", (self.browser,)))
            self.assertEqual(path.read_text(encoding="utf-8"), "invalid file")

    def test_applies_all_matching_streams_and_continues_after_failure(self):
        first = routing.Node(1, 100, routing.PLAYBACK, "Browser", self.browser.app_key)
        second = routing.Node(2, 101, routing.PLAYBACK, "Browser", self.browser.app_key)
        game = routing.Node(3, 102, routing.PLAYBACK, "Game", "application.name:Game")
        headset = routing.Node(4, 200, routing.SINK, "Headset", self.browser.output_key)
        graph = routing.Graph({node.id: node for node in (first, second, game, headset)}, {})
        entries = (
            self.browser,
            presets.Assignment("application.name:Game", "Game", "node.name:missing", "Speakers"),
            presets.Assignment("application.name:Closed", "Closed", self.browser.output_key, "Headset"),
        )
        with patch.object(routing, "read_graph", return_value=graph), patch.object(
            presets.mixer_audio, "move", side_effect=[routing.RoutingError("stream disappeared"), ""]
        ) as move:
            report = presets.apply(presets.Preset("Work", entries))
        self.assertEqual([call.args for call in move.call_args_list], [(first, headset), (second, headset)])
        for message in ("1/2 streams", "stream disappeared", "output disconnected", "no active playback"):
            self.assertIn(message, report)

    def test_auto_route_follows_new_streams_and_reconnections_without_fighting_manual_routes(self):
        browser = routing.Node(1, 100, routing.PLAYBACK, "Browser", self.browser.app_key)
        restarted = routing.Node(1, 101, routing.PLAYBACK, "Browser", self.browser.app_key)
        headset = routing.Node(4, 200, routing.SINK, "Headset", self.browser.output_key)

        def graph(*nodes, connected=False):
            return routing.Graph({node.id: node for node in nodes}, {1: {4}} if connected else {})

        preset = presets.Preset("Headphones", (self.browser,))
        watcher = presets.AutoRouter()
        policy = Event()
        states = [graph(browser, headset, connected=True), graph(browser, headset),
                  graph(browser), graph(browser, headset), graph(restarted, headset)]
        with patch.object(routing, "read_graph", side_effect=states) as read, patch.object(
            presets.mixer_audio, "move", return_value="Moved"
        ) as move:
            self.assertEqual([watcher.scan(preset, policy) for _ in states], ["", "", "", "Moved", "Moved"])
            policy.set()
            self.assertEqual(watcher.scan(preset, policy), "")
            self.assertEqual(read.call_count, len(states))
        self.assertEqual([call.args for call in move.call_args_list], [(browser, headset), (restarted, headset)])
