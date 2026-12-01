# Linux audio routing prototype

This command-line prototype lists playback streams and outputs and moves one stream at a time. It uses Python 3.10 or newer and the `pw-dump` and `pw-metadata` tools. Run it as your regular user inside a Linux desktop session running PipeWire and WirePlumber.

```sh
python3 routing.py list
python3 routing.py move 50 71  # Substitute a stream ID and output ID from list.
python3 routing.py list
```

A move writes `target.object` for the selected playback stream and checks the live PipeWire graph for a direct link to the target. Node IDs are specific to the current session. If the stream or output reappears with a different identity during verification, the CLI reports failure. The prototype verifies direct connections. Routes through a separate effects or mixing node need a graph traversal and are outside this milestone.

## Run the tests

```sh
python3 -m unittest -v
```

These tests simulate PipeWire snapshots and do not need audio hardware. They check what the CLI reads, which metadata command it sends, and how it reports a verified or unconfirmed move.

## Automated Linux smoke test

Install PipeWire, WirePlumber, PipeWire's PulseAudio compatibility service, `pactl`, `paplay`, and `dbus-run-session`. Run as your regular Linux user:

```sh
dbus-run-session -- python3 smoke_pipewire.py
```

The smoke test starts a private PipeWire session with two virtual outputs and two silent playback streams. It moves one stream to the second output and back, checking after each move that both the other stream and the default output stay put. The private session is cleaned up when the test exits. Physical audio hardware and a running desktop are unnecessary for this test.

## Manual desktop check

1. Start playback in two apps. Run `python3 routing.py list` and record their routes.
2. If you only have one output, create two temporary virtual outputs. This step requires `pactl` and PipeWire's PulseAudio compatibility service.

   ```sh
   test_speakers=$(pactl load-module module-null-sink sink_name=routing_test_speakers)
   test_headphones=$(pactl load-module module-null-sink sink_name=routing_test_headphones)
   ```

3. Run `python3 routing.py list` again. Move the first playback stream to one test output, then the other. Confirm the second app's route stays the same and the target route appears in the live graph after each move. Virtual outputs discard audio, so use physical outputs for an audible check.
4. Move the first stream back to its original output, then remove any virtual outputs you created.

   ```sh
   pactl unload-module "$test_headphones"
   pactl unload-module "$test_speakers"
   ```

References: [PipeWire graph dump](https://docs.pipewire.org/page_man_pw-dump_1.html), [metadata utility](https://docs.pipewire.org/page_man_pw-metadata_1.html), and [WirePlumber linking policy](https://pipewire.pages.freedesktop.org/wireplumber/policies/linking.html).
