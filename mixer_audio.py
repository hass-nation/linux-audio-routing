"""PipeWire routing and WirePlumber mixer controls for the desktop window."""

from dataclasses import dataclass
import os
import re

import routing


@dataclass(frozen=True)
class Playback:
    node: routing.Node
    endpoints: frozenset[int]
    volume: int | None
    muted: bool = False


# Playback node ID to object.serial, as of the most recent snapshot. Volume and
# mute writes check this instead of reading the whole graph again.
_serials: dict[int, int] = {}


def wpctl(operation, node_id, *arguments):
    return routing.run("wpctl", operation, str(node_id), *arguments,
                       timeout=2, env={**os.environ, "LC_ALL": "C"})


def volume_status(node_id):
    result = wpctl("get-volume", node_id)
    match = re.fullmatch(r"Volume:\s+(\d+(?:\.\d+)?)(\s+\[MUTED\])?", result.strip())
    if not match:
        raise routing.RoutingError(f"WirePlumber did not report volume for node {node_id}.")
    return round(float(match[1]) * 100), bool(match[2])


def snapshot():
    global _serials
    graph = routing.read_graph()
    # Rebinding one dictionary is safe to read from another thread, and the
    # worker thread that runs these jobs is the only writer.
    _serials = {node.id: node.serial for node in graph.nodes.values()
                if node.media_class == routing.PLAYBACK}
    outputs = tuple(sorted((n for n in graph.nodes.values() if n.media_class == routing.SINK),
                           key=lambda node: (node.label.casefold(), node.id)))
    streams = sorted((n for n in graph.nodes.values() if n.media_class == routing.PLAYBACK),
                     key=lambda node: (node.label.casefold(), node.id))
    playback = []
    for node in streams:
        try:
            volume, muted = volume_status(node.id)
        except routing.RoutingError:
            # Playback nodes can disappear between the graph read and the volume query.
            volume, muted = None, False
        playback.append(Playback(node, frozenset(graph.connections.get(node.id, ())), volume, muted))
    return outputs, playback


def control(node, operation, value):
    """Write to a playback node, checking the ID still names the same stream.

    The serial comes from the snapshot the caller was handed, so a slider tick
    costs one wpctl call instead of a pw-dump plus wpctl. A newer snapshot that
    saw this ID reused by another stream rejects the write, and a caller that
    never took a snapshot still gets the old strict read.
    """
    serial = _serials.get(node.id)
    if serial is None:
        serial = routing.read_graph().require_node(node.id, routing.PLAYBACK, "playback stream").serial
    if serial != node.serial:
        raise routing.RoutingError("The playback stream changed. Select it again from the refreshed list.")
    wpctl(operation, node.id, value)


def set_volume(node, percent):
    control(node, "set-volume", f"{percent}%")


def set_mute(node, muted):
    control(node, "set-mute", "1" if muted else "0")


def move(node, output):
    return routing.move(node.id, output.id, stream_serial=node.serial, sink_serial=output.serial)
