"""Exercise the installed mixer through Plasma's StatusNotifier protocol."""

import os
import re
import subprocess
import sys
import time

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from mixer import Mixer


WATCHER = "org.kde.StatusNotifierWatcher"
ITEM = "org.kde.StatusNotifierItem"


def dbus(destination, path, method, *args):
    return ["gdbus", "call", "--session", "--timeout", "4", "--dest", destination,
            "--object-path", path, "--method", method, *args]


def read_property(destination, path, interface, name):
    return dbus(destination, path, "org.freedesktop.DBus.Properties.Get", interface, name)


def check_tray(app, mixer):
    def wait_for(probe, description):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            app.processEvents()
            value = probe()
            if value:
                return value
            time.sleep(0.05)
        raise RuntimeError(f"Timed out waiting for {description}")

    def call(command):
        # The mixer owns the exported item, so dispatch Qt events during a D-Bus call.
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as call_process:
            wait_for(lambda: call_process.poll() is not None, "the D-Bus response")
            stdout, stderr = call_process.communicate()
        if call_process.returncode:
            method = command[command.index("--method") + 1]
            raise RuntimeError(f"{method}: {stderr.strip()}")
        return stdout.strip()

    watcher_items = read_property(WATCHER, "/StatusNotifierWatcher", WATCHER, "RegisteredStatusNotifierItems")
    # Find this mixer by its D-Bus tooltip, ignoring icons from Plasma and other services.
    def find_item():
        for address in re.findall(r"'([^']+)'", call(watcher_items)):
            destination, _, path = address.partition("/")
            path = f"/{path}" if path else "/StatusNotifierItem"
            try:
                tooltip = call(read_property(destination, path, ITEM, "ToolTip"))
            except RuntimeError:
                continue
            if "Audio Mixer" in tooltip:
                return destination, path
        return None

    destination, path = wait_for(find_item, "Plasma to register the mixer tray item")
    print("PASS: Plasma registered the mixer's StatusNotifier item.", flush=True)

    mixer.show()
    if not mixer.isVisible() or not mixer.tray.isVisible():
        raise RuntimeError("The window or tray icon did not start")
    activate = dbus(destination, path, f"{ITEM}.Activate", "0", "0")
    call(activate)
    wait_for(lambda: not mixer.isVisible(), "activation to hide the mixer")
    call(activate)
    wait_for(mixer.isVisible, "activation to reopen the mixer")
    print("PASS: tray activation hid and reopened the mixer.", flush=True)
    mixer.close()
    wait_for(lambda: not mixer.isVisible() and mixer.tray.isVisible(), "closing to hide the window")
    call(activate)
    wait_for(mixer.isVisible, "the tray to reopen the closed window")
    print("PASS: closing the window kept the tray item and tray activation reopened it.", flush=True)

    menu = call(read_property(destination, path, ITEM, "Menu"))
    menu_path = re.search(r"'(/[^']+)'", menu)
    if not menu_path:
        raise RuntimeError(f"The tray did not expose a menu: {menu}")
    interface = "com.canonical.dbusmenu"
    layout = call(dbus(destination, menu_path[1], f"{interface}.GetLayout", "0", "1", "[]"))
    quit_item = re.search(r"\((\d+), \{[^{}]*'label': <'Quit'>", layout)
    if not quit_item:
        raise RuntimeError(f"The tray menu did not expose Quit: {layout}")
    call(dbus(destination, menu_path[1], f"{interface}.Event", quit_item[1], "clicked", "<0>", "0"))


def main():
    app = QApplication([])
    app.setApplicationName("Audio Mixer")
    # Record the Qt platform actually used, so CI logs show whether this ran on Wayland.
    print(f"MIXER_QPA_PLATFORM={app.platformName()} XDG_SESSION_TYPE={os.environ.get('XDG_SESSION_TYPE')}",
          flush=True)
    mixer = Mixer(app)
    # The tray export must be exercised while Qt is dispatching desktop events.
    state = {"quit_requested": False, "quit_seen": False}

    def start():
        try:
            check_tray(app, mixer)
        except (OSError, RuntimeError) as exc:
            print(f"KDE tray test failed: {exc}", file=sys.stderr)
            app.exit(1)
        else:
            state["quit_requested"] = True
            QTimer.singleShot(4000, lambda: app.exit(1))

    def about_to_quit():
        state["quit_seen"] = True

    app.aboutToQuit.connect(about_to_quit)
    QTimer.singleShot(0, start)
    result = app.exec()
    if result or not state["quit_requested"] or not state["quit_seen"]:
        print("The mixer did not exit successfully via the tray Quit action.", file=sys.stderr)
        return 1
    print("PASS: the registered tray menu's Quit action exited the mixer.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

