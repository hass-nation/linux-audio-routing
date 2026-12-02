"""Run a routing smoke test against a private Linux PipeWire session."""

from contextlib import ExitStack
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Event
import time
import wave

import mixer_audio
import presets
import routing


def wait_for(probe, description, timeout=10):
    deadline = time.monotonic() + timeout
    last_error = None
    while time.monotonic() < deadline:
        try:
            result = probe()
            if result:
                return result
        except routing.RoutingError as exc:
            last_error = exc
        time.sleep(0.1)
    detail = f" Last error: {last_error}" if last_error else ""
    raise routing.RoutingError(f"Timed out waiting for {description}.{detail}")


def stop_process(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def find_node(graph, label, media_class):
    matches = [node for node in graph.nodes.values()
               if node.label == label and node.media_class == media_class]
    if len(matches) > 1:
        raise routing.RoutingError(f"Multiple nodes use the test label {label}.")
    return matches[0] if matches else None


def smoke(root):
    # Override explicit socket variables as well as the default runtime directory.
    os.environ.update({
        "XDG_RUNTIME_DIR": str(root),
        "PIPEWIRE_RUNTIME_DIR": str(root),
        "PIPEWIRE_CORE": "pipewire-0",
        "PIPEWIRE_REMOTE": "pipewire-0",
        "PULSE_RUNTIME_PATH": str(root),
        "PULSE_SERVER": f"unix:{root / 'native'}",
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_STATE_HOME": str(root / "state"),
    })
    audio = root / "silence.wav"
    with wave.open(str(audio), "wb") as output:
        output.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
        # Three minutes of silence keep every stream live through the reconnection checks.
        for _ in range(180):
            output.writeframesraw(bytes(48000 * 4))

    with ExitStack() as resources:
        def start(name, *args):
            log = resources.enter_context((root / f"{name}.log").open("wb"))
            process = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT)
            resources.callback(stop_process, process)

        start("pipewire", "pipewire")
        wait_for(lambda: (root / "pipewire-0").exists(), "the PipeWire socket")
        start("wireplumber", "wireplumber")
        start("pulse", "pipewire-pulse")
        wait_for(lambda: routing.run("pactl", "info", timeout=2), "PipeWire PulseAudio compatibility")

        for name in ("A", "B"):
            routing.run("pactl", "load-module", "module-null-sink",
                        f"sink_name=smoke_{name}", f"sink_properties=device.description=Smoke-{name}")
            start(f"playback-{name}", "paplay", "--device=smoke_A",
                  f"--client-name=Smoke-Playback-{name}", str(audio))

        def initial_routes():
            graph = routing.read_graph(timeout=2)
            speaker = find_node(graph, "Smoke-A", routing.SINK)
            headset = find_node(graph, "Smoke-B", routing.SINK)
            first = find_node(graph, "Smoke-Playback-A", routing.PLAYBACK)
            second = find_node(graph, "Smoke-Playback-B", routing.PLAYBACK)
            if not all((speaker, headset, first, second)):
                return None
            expected = {speaker.id}
            if graph.connections.get(first.id) == graph.connections.get(second.id) == expected:
                return speaker, headset, first, second
            return None

        speaker, headset, first, second = wait_for(initial_routes, "both streams on the first output")
        second_level = mixer_audio.volume_status(second.id)
        mixer_audio.set_volume(first, 37)
        mixer_audio.set_mute(first, True)
        wait_for(lambda: mixer_audio.volume_status(first.id) == (37, True), "the first stream at 37% and muted")
        mixer_audio.set_mute(first, False)
        wait_for(lambda: mixer_audio.volume_status(first.id) == (37, False), "the first stream unmuted")
        if mixer_audio.volume_status(second.id) != second_level:
            raise routing.RoutingError("The second stream's volume or mute state changed.")
        print("PASS: volume and mute changed only for the selected stream.")

        default = routing.run("pactl", "get-default-sink").strip()
        cli = Path(routing.__file__)
        for target in (headset, speaker):
            print(routing.run(sys.executable, str(cli), "move", str(first.id), str(target.id), timeout=12).strip())
            graph = routing.read_graph()
            if graph.connections.get(first.id) != {target.id}:
                raise routing.RoutingError("The selected stream did not reach the expected output.")
            if graph.connections.get(second.id) != {speaker.id}:
                raise routing.RoutingError("The second stream changed outputs.")
            if routing.run("pactl", "get-default-sink").strip() != default:
                raise routing.RoutingError("The system default output changed.")

        store = presets.PresetStore(root / "presets.json")
        preset = presets.Preset("Headphones", (
            presets.Assignment(first.key, first.label, headset.key, headset.label),
            presets.Assignment(second.key, second.label, "node.name:missing", "Unplugged"),
            presets.Assignment("application.name:closed", "Closed app", headset.key, headset.label),
        ))
        store.save(preset)
        if os.environ.get("AUDIO_ROUTING_DEMO_DIR"):
            from release_demo import capture
            capture(store, "before", "Before applying Headphones")
        report = presets.apply(store.load()[0])
        print(report)
        if "output disconnected" not in report or "no active playback" not in report:
            raise routing.RoutingError("Preset did not report the skipped routes.")
        graph = routing.read_graph()
        if graph.connections.get(first.id) != {headset.id} or graph.connections.get(second.id) != {speaker.id}:
            raise routing.RoutingError("The saved preset did not route only the eligible stream.")
        if routing.run("pactl", "get-default-sink").strip() != default:
            raise routing.RoutingError("Applying a preset changed the system default output.")
        print("PASS: the preset survived reload, moved the eligible stream, and reported skipped routes.")
        if os.environ.get("AUDIO_ROUTING_DEMO_DIR"):
            capture(store, "after", report)

        # The same watcher used by the mixer should act once and permit a manual override.
        mixer_audio.move(first, speaker)
        watcher, policy = presets.AutoRouter(), Event()
        watcher.scan(preset, policy)
        if routing.read_graph().connections.get(first.id) != {headset.id}:
            raise routing.RoutingError("Automatic routing did not move the eligible stream.")
        mixer_audio.move(first, speaker)
        watcher.scan(preset, policy)
        if routing.read_graph().connections.get(first.id) != {speaker.id}:
            raise routing.RoutingError("Automatic routing overrode a manual route on the next scan.")
        print("PASS: automatic routing moved the selected stream and preserved a manual override.")

        def live_route(label):
            graph = routing.read_graph(timeout=2)
            node = find_node(graph, label, routing.PLAYBACK)
            return (node, frozenset(graph.connections.get(node.id, ()))) if node else None

        def find_sink(label):
            return find_node(routing.read_graph(timeout=2), label, routing.SINK)

        def routed_to(label, target):
            route = live_route(label)
            return route is not None and route[1] == frozenset({target.id})

        def assert_bystanders(description):
            if not routed_to("Smoke-Playback-A", speaker):
                raise routing.RoutingError(f"The first stream left its manual override {description}.")
            if not routed_to("Smoke-Playback-B", speaker):
                raise routing.RoutingError(f"The unrelated stream changed outputs {description}.")
            if routing.run("pactl", "get-default-sink").strip() != default:
                raise routing.RoutingError(f"The system default output changed {description}.")

        # Playback that only starts after automatic routing is switched on must be caught too.
        aux_module = routing.run(
            "pactl", "load-module", "module-null-sink", "sink_name=smoke_C",
            "sink_properties=device.description=Smoke-C",
        ).strip()
        aux = wait_for(lambda: find_sink("Smoke-C"), "the third output")
        late = presets.Preset("Late playback", (
            presets.Assignment("application.name:Smoke-Playback-C", "Smoke-Playback-C",
                               aux.key, aux.label),
        ))
        watcher, policy = presets.AutoRouter(), Event()
        if watcher.scan(late, policy):
            raise routing.RoutingError("Automatic routing acted before its stream started.")
        start("playback-C", "paplay", "--device=smoke_A", "--client-name=Smoke-Playback-C", str(audio))
        late_node = wait_for(lambda: (live_route("Smoke-Playback-C") or (None, None))[0],
                             "the playback that started after automatic routing")
        if late_node.key != late.assignments[0].app_key:
            raise routing.RoutingError(
                f"The late stream is keyed {late_node.key!r}, not {late.assignments[0].app_key!r}."
            )
        if not routed_to("Smoke-Playback-C", speaker):
            raise routing.RoutingError("The new stream did not start on the system default output.")
        if not watcher.scan(late, policy):
            raise routing.RoutingError("Automatic routing ignored playback that started after it was enabled.")
        wait_for(lambda: routed_to("Smoke-Playback-C", aux), "the new stream on its assigned output")
        assert_bystanders("after routing playback that started later")
        print("PASS: automatic routing caught playback that started after it was enabled.")

        # Ordinary scans must leave a route the user set by hand alone.
        late_node, _ = live_route("Smoke-Playback-C")
        mixer_audio.move(late_node, speaker)
        watcher.scan(late, policy)
        watcher.scan(late, policy)
        if not routed_to("Smoke-Playback-C", speaker):
            raise routing.RoutingError("An ordinary scan overrode the manual route for the new stream.")
        assert_bystanders("after a manual override")
        print("PASS: ordinary scans preserved the manual override for the new stream.")

        # The assigned output leaves and returns; the watcher should wait, then reapply.
        routing.run("pactl", "unload-module", aux_module)
        wait_for(lambda: find_sink("Smoke-C") is None, "the assigned output to disconnect")
        wait_for(lambda: routed_to("Smoke-Playback-C", speaker), "the stream back on the default output")
        watcher.scan(late, policy)
        if not routed_to("Smoke-Playback-C", speaker):
            raise routing.RoutingError("Automatic routing moved the stream while its output was disconnected.")
        assert_bystanders("after its assigned output disconnected")
        print("PASS: automatic routing left the stream alone while its assigned output was disconnected.")

        routing.run("pactl", "load-module", "module-null-sink", "sink_name=smoke_C",
                    "sink_properties=device.description=Smoke-C")
        aux = wait_for(lambda: find_sink("Smoke-C"), "the assigned output to reconnect")
        if not watcher.scan(late, policy):
            raise routing.RoutingError("Automatic routing did not report the reconnected output.")
        wait_for(lambda: routed_to("Smoke-Playback-C", aux), "the stream on the reconnected output")
        assert_bystanders("after its assigned output reconnected")
        print("PASS: automatic routing moved the stream again after its assigned output reconnected.")


def main():
    if sys.platform != "linux" or not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        print("Run on Linux with: dbus-run-session -- python3 smoke_pipewire.py", file=sys.stderr)
        return 2
    missing = [name for name in ("pipewire", "wireplumber", "pipewire-pulse", "pw-dump",
                                "pw-metadata", "pactl", "paplay") if not shutil.which(name)]
    if missing:
        print(f"Missing commands: {', '.join(missing)}", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="audio-routing-") as directory:
        root = Path(directory)
        try:
            smoke(root)
        except (OSError, routing.RoutingError) as exc:
            print(f"Smoke test failed: {exc}", file=sys.stderr)
            for log in sorted(root.glob("*.log")):
                contents = log.read_text(encoding="utf-8", errors="replace").strip()
                if contents:
                    print(f"--- {log.name} ---\n{contents[-2000:]}", file=sys.stderr)
            return 1
    print("PASS: the selected stream moved both ways, the second stream and default output stayed in place.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
