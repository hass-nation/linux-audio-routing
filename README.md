# Linux audio mixer

The Qt 6 mixer shows running playback streams, lets you change their volume or mute state, and routes individual streams to another output. It refreshes while open as apps, audio devices, and volume settings change.

## Open the mixer

On Fedora 44, download the RPM from the [latest release](https://github.com/hass-nation/linux-audio-routing/releases/latest), then install it and open **Audio Mixer** from the application menu:

```sh
sudo dnf install ./linux-audio-routing-*.rpm
linux-audio-routing
```

The release includes a short GIF of a live routing preset. The Fedora package is verified in a clean container with virtual audio outputs. The installed tray icon and menu are exercised in a virtual KDE Plasma 6 session on Wayland; a physical desktop and physical audio hardware are not part of that check.

Install PySide6 and the PipeWire and WirePlumber command-line tools. On Ubuntu 26.04:

```sh
sudo apt install python3-pyside6.qtwidgets pipewire-bin wireplumber
/usr/bin/python3 mixer.py
```

On other distros, use the distro's PySide6 bindings or install `PySide6` in a Python virtual environment. Run the mixer with that interpreter. The system commands `pw-dump`, `pw-metadata`, and `wpctl` must be on `PATH`. The window follows graph changes through `pactl subscribe`, from `pulseaudio-utils` and PipeWire's PulseAudio compatibility service; when that subscription cannot run it checks once a second instead.

On KDE Plasma, click the tray icon to show or hide the window. Use its menu to quit. The window works on its own when a tray is unavailable. Apps with several playback streams can appear more than once. Volume sliders set 0–100%, and the label can display higher values set by another app.

## Routing presets

1. Start playback in the apps you want to assign. Click **New**, name the preset, and select an output for each app you want it to affect.
2. Choose the preset in the mixer and click **Apply**. It affects current playback only. The mixer reports apps with no active playback and outputs that are unavailable, and applies the other assignments.
3. Click **Edit** to rename the preset, change outputs, or choose **Leave as is** to remove an app's assignment. Existing assignments are available to edit when the app or output is disconnected.

Presets are saved under `$XDG_CONFIG_HOME/linux-audio-routing/presets.json`, with `~/.config` as the default. They resolve app identities and PipeWire output names on each apply, so they survive changing session IDs. An output renamed by a device or profile change can be selected again in the editor.

### Automatic routing

Choose a preset in **Automatic routing** to apply it to currently playing apps, newly started playback streams, and outputs that reconnect. The mixer continues checking while it is running in the tray. The setting is **Off** by default and remembers your choice after a restart. Manually moving a stream takes precedence until playback restarts, the preset's output reconnects, or you change the automatic preset.

## Routing CLI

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

The smoke test starts a private PipeWire session with virtual outputs and silent playback streams. It verifies that volume and mute affect only the selected stream, then moves that stream between outputs and back, checking after each move that the other streams and the default output stay put. It also exercises automatic routing: playback that starts after the setting is enabled, manual overrides surviving ordinary scans, and an assigned output that disconnects and reconnects. GitHub Actions also exercises the Qt widgets offscreen with `QT_QPA_PLATFORM=offscreen python3 -m unittest -v check_mixer`. Physical audio hardware and a running desktop are unnecessary for these tests.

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
