import contextlib
import io
import json
import sys
import unittest
from unittest.mock import patch

import routing


def node(node_id, serial, media_class, **properties):
    return {
        "id": node_id,
        "type": routing.NODE,
        "info": {"props": {"object.serial": serial, "media.class": media_class, **properties}},
    }


def link(source, target, state="active"):
    return {
        "type": routing.LINK,
        "info": {"output-node-id": source, "input-node-id": target, "state": state},
    }


def graph(*links, stream_serial=1050):
    return routing.Graph.parse(json.dumps([
        node(50, stream_serial, routing.PLAYBACK, **{"application.name": "Firefox"}),
        node(51, 1051, routing.PLAYBACK, **{"application.name": "Discord"}),
        node(70, 1070, routing.SINK, **{"node.description": "Speakers"}),
        node(71, 1071, routing.SINK, **{"node.description": "Headphones"}),
        node(72, 1072, "Audio/Source"),
        *links,
    ]))


class RoutingTests(unittest.TestCase):
    def test_graph_ignores_capture_nodes_and_deduplicates_stereo_links(self):
        snapshot = graph(link(50, 70), link(50, 70, "paused"), link(50, 71, "error"))
        self.assertEqual(set(snapshot.nodes), {50, 51, 70, 71})
        self.assertEqual(snapshot.connections, {50: {70}})

    def test_list_shows_each_apps_live_route(self):
        with patch.object(routing, "read_graph", return_value=graph(link(50, 70))), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(routing.main(["list"]), 0)
        self.assertIn("Firefox -> Speakers", output.getvalue())
        self.assertIn("Discord -> (unlinked)", output.getvalue())

    def test_move_waits_for_old_links_to_disappear_and_targets_one_stream(self):
        before = graph(link(50, 70), link(51, 70))
        transition = graph(link(50, 70), link(50, 71), link(51, 70))
        after = graph(link(50, 71), link(51, 70))
        with patch.object(routing, "read_graph", side_effect=[before, transition, after]) as read, \
                patch.object(routing, "run") as run, patch.object(routing.time, "sleep"):
            self.assertEqual(routing.move(50, 71), "Moved Firefox to Headphones.")
        self.assertEqual(read.call_count, 3)
        run.assert_called_once_with("pw-metadata", "-n", "default", "50", "target.object", "1071", "Spa:Id")

    def test_already_routed_is_a_noop(self):
        with patch.object(routing, "read_graph", return_value=graph(link(50, 71))), \
                patch.object(routing, "run") as run:
            self.assertIn("already routed", routing.move(50, 71))
        run.assert_not_called()

    def test_rejects_wrong_node_type_without_writing_metadata(self):
        with patch.object(routing, "read_graph", return_value=graph()), \
                patch.object(routing, "run") as run:
            with self.assertRaisesRegex(routing.RoutingError, "live audio output"):
                routing.move(50, 51)
        run.assert_not_called()

    def test_reused_stream_id_is_not_a_successful_move(self):
        before = graph(link(50, 70))
        after = graph(link(50, 71), stream_serial=9850)
        with patch.object(routing, "read_graph", side_effect=[before, after]), \
                patch.object(routing, "run"):
            with self.assertRaisesRegex(routing.RoutingError, "ID was reused"):
                routing.move(50, 71)

    def test_unconfirmed_request_returns_failure(self):
        with patch.object(routing, "read_graph", return_value=graph(link(50, 70))), \
                patch.object(routing, "run"), \
                patch.object(routing.time, "monotonic", side_effect=[0, 4]), \
                contextlib.redirect_stderr(io.StringIO()) as error:
            self.assertEqual(routing.main(["move", "50", "71"]), 1)
        self.assertIn("was not confirmed", error.getvalue())

    def test_non_utf8_command_output_is_decoded_instead_of_crashing(self):
        script = "import sys; sys.stdout.buffer.write(b'\\xff')"
        self.assertEqual(routing.run(sys.executable, "-c", script), "\ufffd")

    def test_malformed_graph_has_a_readable_error(self):
        with self.assertRaisesRegex(routing.RoutingError, "Invalid PipeWire graph"):
            routing.Graph.parse("{}")


if __name__ == "__main__":
    unittest.main()
