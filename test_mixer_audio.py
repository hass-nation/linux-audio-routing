"""Volume and mute writes reuse the snapshot's node serial instead of pw-dump."""

import json
import unittest
from unittest.mock import patch

import mixer_audio
import routing


def node(node_id, serial, media_class, **properties):
    return {
        "id": node_id,
        "type": routing.NODE,
        "info": {"props": {"object.serial": serial, "media.class": media_class, **properties}},
    }


def graph(stream_serial=1050):
    return routing.Graph.parse(json.dumps([
        node(1, stream_serial, routing.PLAYBACK, **{"application.name": "Firefox"}),
        node(2, 2002, routing.SINK, **{"node.description": "Speakers"}),
        {"type": routing.LINK, "info": {"output-node-id": 1, "input-node-id": 2, "state": "active"}},
    ]))


class VolumeTests(unittest.TestCase):
    def setUp(self):
        mixer_audio._serials = {}

    def take_snapshot(self, stream_serial=1050):
        with patch.object(routing, "read_graph", return_value=graph(stream_serial)), \
                patch.object(routing, "run", return_value="Volume: 0.50"):
            return mixer_audio.snapshot()

    def test_set_volume_writes_once_without_reading_the_graph(self):
        _, playback = self.take_snapshot()
        with patch.object(routing, "read_graph") as read_graph, \
                patch.object(routing, "run") as run:
            mixer_audio.set_volume(playback[0].node, 42)
        read_graph.assert_not_called()
        run.assert_called_once()
        self.assertEqual(run.call_args.args[:4], ("wpctl", "set-volume", "1", "42%"))

    def test_set_mute_writes_once_without_reading_the_graph(self):
        _, playback = self.take_snapshot()
        with patch.object(routing, "read_graph") as read_graph, \
                patch.object(routing, "run") as run:
            mixer_audio.set_mute(playback[0].node, True)
        read_graph.assert_not_called()
        self.assertEqual(run.call_args.args[:4], ("wpctl", "set-mute", "1", "1"))

    def test_a_reused_id_in_a_newer_snapshot_rejects_the_write(self):
        _, playback = self.take_snapshot()
        self.take_snapshot(stream_serial=9999)  # same node ID, different stream
        with patch.object(routing, "read_graph") as read_graph, \
                patch.object(routing, "run") as run:
            with self.assertRaises(routing.RoutingError):
                mixer_audio.set_volume(playback[0].node, 42)
        read_graph.assert_not_called()
        run.assert_not_called()

    def test_without_a_snapshot_the_graph_is_read_once(self):
        live = graph()
        with patch.object(routing, "read_graph", return_value=live) as read_graph, \
                patch.object(routing, "run") as run:
            mixer_audio.set_volume(live.nodes[1], 30)
        self.assertEqual(read_graph.call_count, 1)
        self.assertEqual(run.call_args.args[:4], ("wpctl", "set-volume", "1", "30%"))

    def test_move_keeps_its_live_graph_verification(self):
        live = graph()
        stream, output = live.nodes[1], live.nodes[2]
        with patch.object(routing, "move", return_value="Moved Firefox to Speakers.") as move:
            self.assertEqual(mixer_audio.move(stream, output), "Moved Firefox to Speakers.")
        move.assert_called_once_with(stream.id, output.id,
                                     stream_serial=stream.serial, sink_serial=output.serial)


if __name__ == "__main__":
    unittest.main()
