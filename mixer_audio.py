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
    graph = routing.read_graph()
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
    current = routing.read_graph().require_node(node.id, routing.PLAYBACK, "playback stream")
    if current.serial != node.serial:
        raise routing.RoutingError("The playback stream changed. Select it again from the refreshed list.")
    wpctl(operation, node.id, value)


def set_volume(node, percent):
    control(node, "set-volume", f"{percent}%")


def set_mute(node, muted):
    control(node, "set-mute", "1" if muted else "0")


def move(node, output):
    return routing.move(node.id, output.id, stream_serial=node.serial, sink_serial=output.serial)
