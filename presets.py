"""Persist named output assignments and apply them to the current session."""

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import mixer_audio
import routing


@dataclass(frozen=True)
class Assignment:
    app_key: str
    app_label: str
    output_key: str
    output_label: str


@dataclass(frozen=True)
class Preset:
    name: str
    assignments: tuple[Assignment, ...]


def default_path():
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return config / "linux-audio-routing" / "presets.json"


class PresetStore:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else default_path()

    def load(self):
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if raw["version"] != 1 or not isinstance(raw["presets"], list):
                raise ValueError("unsupported file format")
            presets = []
            for entry in raw["presets"]:
                name = entry["name"]
                assignments = tuple(Assignment(**item) for item in entry["assignments"])
                if not isinstance(name, str) or not name.strip() or not assignments:
                    raise ValueError("missing preset name or assignments")
                if any(not isinstance(value, str) or not value for row in assignments for value in asdict(row).values()):
                    raise ValueError("invalid assignment")
                if len({row.app_key for row in assignments}) != len(assignments):
                    raise ValueError("duplicate application assignment")
                presets.append(Preset(name, assignments))
            if len({item.name.casefold() for item in presets}) != len(presets):
                raise ValueError("duplicate preset name")
            return presets
        except FileNotFoundError:
            return []
        except (OSError, KeyError, TypeError, ValueError) as exc:
            raise routing.RoutingError(f"Could not read saved presets: {exc}") from exc

    def save(self, preset, original=None):
        saved = self.load()
        if original is not None and original not in saved:
            raise routing.RoutingError("This preset changed on disk. Reopen it before editing.")
        if any(item != original and item.name.casefold() == preset.name.casefold() for item in saved):
            raise routing.RoutingError(f"A preset named {preset.name} already exists.")
        saved = [preset if item == original else item for item in saved]
        if original is None:
            saved.append(preset)
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent, delete=False) as output:
                temporary = Path(output.name)
                json.dump({"version": 1, "presets": [asdict(item) for item in saved]}, output,
                          ensure_ascii=False, indent=2)
                output.write("\n")
            temporary.replace(self.path)
        except OSError as exc:
            raise routing.RoutingError(f"Could not save presets: {exc}") from exc
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return saved


def apply(preset):
    graph = routing.read_graph()
    messages = [preset.name]
    for row in preset.assignments:
        streams = [node for node in graph.nodes.values() if node.media_class == routing.PLAYBACK
                   and node.key == row.app_key]
        outputs = [node for node in graph.nodes.values() if node.media_class == routing.SINK
                   and node.key == row.output_key]
        if not streams:
            messages.append(f"{row.app_label}: skipped, no active playback")
            continue
        if len(outputs) != 1:
            reason = "output disconnected" if not outputs else "multiple matching outputs"
            messages.append(f"{row.app_label}: skipped, {row.output_label} ({reason})")
            continue
        failures = []
        for stream in streams:
            try:
                mixer_audio.move(stream, outputs[0])
            except routing.RoutingError as exc:
                failures.append(str(exc))
        count = len(streams) - len(failures)
        if count:
            messages.append(f"{row.app_label} → {outputs[0].label} ({count}/{len(streams)} streams)")
        for error in failures:
            messages.append(f"{row.app_label}: {error}")
    return "\n".join(messages)


class AutoRouter:
    """Apply each assignment once per stream and connected output instance."""

    def __init__(self):
        self.policy = None
        self.seen = set()

    def scan(self, preset, policy):
        if policy is not self.policy:
            self.policy = policy
            self.seen.clear()
        if policy.is_set():
            return ""

        try:
            graph = routing.read_graph()
        except routing.RoutingError:
            self.seen.clear()
            raise

        previous, self.seen = self.seen, set()
        messages = []
        for assignment in preset.assignments:
            outputs = [node for node in graph.nodes.values()
                       if node.media_class == routing.SINK and node.key == assignment.output_key]
            if len(outputs) != 1:
                continue
            output = outputs[0]
            for stream in graph.nodes.values():
                if stream.media_class != routing.PLAYBACK or stream.key != assignment.app_key:
                    continue
                if policy.is_set():
                    return ""
                pair = (stream.id, stream.serial, output.id, output.serial)
                self.seen.add(pair)
                if pair in previous or graph.connections.get(stream.id) == {output.id}:
                    continue
                try:
                    messages.append(mixer_audio.move(stream, output))
                except routing.RoutingError as exc:
                    messages.append(f"{assignment.app_label}: {exc}")
        return "\n".join(messages)
