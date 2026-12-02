"""Explore and verify direct playback routing in a PipeWire session."""

import argparse
from dataclasses import dataclass
import json
import subprocess
import sys
import time


NODE = "PipeWire:Interface:Node"
LINK = "PipeWire:Interface:Link"
PLAYBACK = "Stream/Output/Audio"
SINK = "Audio/Sink"


class RoutingError(Exception):
    pass


@dataclass(frozen=True)
class Node:
    id: int
    serial: int
    media_class: str
    label: str
    key: str | None = None


@dataclass(frozen=True)
class Graph:
    nodes: dict[int, Node]
    connections: dict[int, set[int]]

    @classmethod
    def parse(cls, raw: str):
        try:
            objects = json.loads(raw)
            if not isinstance(objects, list):
                raise ValueError("expected an array of PipeWire objects")
            nodes = {}
            connections = {}
            for obj in objects:
                info = obj.get("info") or {}
                props = info.get("props") or {}
                if obj["type"] == NODE and props.get("media.class") in (PLAYBACK, SINK):
                    node_id = int(obj["id"])
                    if "object.serial" not in props:
                        continue
                    label = (
                        props.get("application.name")
                        or props.get("node.description")
                        or props.get("node.name")
                        or str(node_id)
                    )
                    media_class = props["media.class"]
                    fields = ("node.name",) if media_class == SINK else (
                        "application.id", "application.name", "application.process.binary",
                    )
                    key = next((f"{field}:{props[field]}" for field in fields if props.get(field)), None)
                    nodes[node_id] = Node(node_id, int(props["object.serial"]), media_class, label, key)
                elif obj["type"] == LINK and info.get("state") in ("active", "paused"):
                    source = int(info["output-node-id"])
                    target = int(info["input-node-id"])
                    connections.setdefault(source, set()).add(target)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise RoutingError(f"Invalid PipeWire graph: {exc}") from exc
        return cls(nodes, connections)

    def require_node(self, node_id: int, media_class: str, role: str) -> Node:
        node = self.nodes.get(node_id)
        if node is None or node.media_class != media_class:
            raise RoutingError(f"ID {node_id} is not a live {role}. Run list for current IDs.")
        return node


def run(*command: str, timeout: float = 5.0, env=None) -> str:
    try:
        result = subprocess.run(
            command, check=True, capture_output=True, encoding="utf-8", errors="replace",
            timeout=timeout, env=env
        )
    except FileNotFoundError as exc:
        raise RoutingError(f"{command[0]} is missing. Check the required packages in the README.") from exc
    except subprocess.TimeoutExpired as exc:
        raise RoutingError(f"{command[0]} timed out. Check your PipeWire session.") from exc
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip()
        raise RoutingError(f"{command[0]} exited with status {exc.returncode}: {detail}") from exc
    return result.stdout


def read_graph(timeout: float = 5.0) -> Graph:
    return Graph.parse(run("pw-dump", timeout=timeout))


def move(stream_id: int, sink_id: int, *, stream_serial=None, sink_serial=None) -> str:
    before = read_graph()
    stream = before.require_node(stream_id, PLAYBACK, "playback stream")
    sink = before.require_node(sink_id, SINK, "audio output")
    if stream_serial is not None and stream.serial != stream_serial:
        raise RoutingError("The playback stream changed. Select it again from the refreshed list.")
    if sink_serial is not None and sink.serial != sink_serial:
        raise RoutingError("The audio output changed. Select it again from the refreshed list.")
    if before.connections.get(stream_id) == {sink_id}:
        return f"{stream.label} is already routed to {sink.label}."

    run("pw-metadata", "-n", "default", str(stream.id), "target.object", str(sink.serial), "Spa:Id")
    deadline = time.monotonic() + 3.0
    while (remaining := deadline - time.monotonic()) > 0:
        after = read_graph(timeout=remaining)
        current_stream = after.nodes.get(stream_id)
        current_sink = after.nodes.get(sink_id)
        if current_stream is None or current_stream.serial != stream.serial:
            raise RoutingError("The playback stream disappeared or its ID was reused during the move.")
        if current_sink is None or current_sink.serial != sink.serial:
            raise RoutingError("The audio output disappeared or its ID was reused during the move.")
        if after.connections.get(stream_id) == {sink_id}:
            return f"Moved {stream.label} to {sink.label}."
        time.sleep(min(0.1, max(0, deadline - time.monotonic())))
    raise RoutingError("The routing request was sent, but the requested direct link was not confirmed.")


def list_nodes(graph: Graph) -> None:
    print("Outputs")
    for node in sorted(graph.nodes.values(), key=lambda item: item.id):
        if node.media_class == SINK:
            print(f"  {node.id:>4}  {node.label}")

    print("Playback streams")
    for node in sorted(graph.nodes.values(), key=lambda item: item.id):
        if node.media_class == PLAYBACK:
            endpoints = sorted(graph.connections.get(node.id, ()))
            routes = [graph.nodes[target].label if target in graph.nodes else f"node {target}"
                      for target in endpoints]
            print(f"  {node.id:>4}  {node.label} -> {', '.join(routes) or '(unlinked)'}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list outputs, playback streams and live routes")
    move_parser = commands.add_parser("move", help="move one playback stream to an output")
    move_parser.add_argument("stream_id", type=int)
    move_parser.add_argument("sink_id", type=int)
    args = parser.parse_args(argv)
    try:
        if args.command == "list":
            list_nodes(read_graph())
        else:
            print(move(args.stream_id, args.sink_id))
    except RoutingError as exc:
        print(f"routing: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
