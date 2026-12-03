#!/bin/bash
set -euo pipefail

export XDG_RUNTIME_DIR
XDG_RUNTIME_DIR=$(mktemp -d)
export XDG_CURRENT_DESKTOP=KDE XDG_SESSION_DESKTOP=KDE XDG_SESSION_TYPE=wayland
export KDE_FULL_SESSION=true KDE_SESSION_VERSION=6
# Do not set LIBGL_ALWAYS_SOFTWARE: mesa refuses to force software rendering
# for the device KWin selects explicitly from /dev/udmabuf, and that device is
# the llvmpipe software renderer anyway.
export QT_FORCE_STDERR_LOGGING=1
export WAYLAND_DISPLAY=plasma-test
export PYTHONPATH=/usr/share/linux-audio-routing
# KWin 6.8 has no QPainter fallback: a Wayland session only starts when it can
# open an OpenGL render device. Keep its device choice in the log so a failed
# run says which device it used instead of only reporting a missing tray host.
export QT_LOGGING_RULES="kwin_core.debug=true"

compositor=
shell=
audio=
activities=
cleanup() {
    for pid in "$shell" "$activities" "$compositor" "$audio"; do
        if [[ -n $pid ]]; then kill "$pid" 2>/dev/null || true; fi
    done
}
trap cleanup EXIT

dump_logs() {
    for log in kwin activities plasmashell pipewire; do
        printf '\n--- %s ---\n' "$log" >&2
        tail -n 60 "$XDG_RUNTIME_DIR/$log.log" >&2 || true
    done
}

# KWin takes its render device from a DRM render node or /dev/udmabuf. Without
# either it quits at startup, so record what this container actually provides
# and whether the unprivileged tester account may open it.
render_sources=$(ls -1 /dev/dri/renderD* /dev/udmabuf 2>/dev/null | tr '\n' ' ' || true)
echo "PLASMA_RENDER_SOURCES=${render_sources:-none}"
for candidate in $render_sources; do
    if python3 -c 'import os, sys; os.close(os.open(sys.argv[1], os.O_RDWR))' "$candidate" 2>/dev/null; then
        echo "PLASMA_RENDER_OPEN=$candidate:ok"
    else
        echo "PLASMA_RENDER_OPEN=$candidate:denied"
    fi
done

/usr/local/libexec/audio-routing-ci/kwin_wayland --virtual --socket "$WAYLAND_DISPLAY" --no-lockscreen --no-global-shortcuts \
    > "$XDG_RUNTIME_DIR/kwin.log" 2>&1 &
compositor=$!
for attempt in {1..80}; do
    [[ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]] && break
    kill -0 "$compositor" 2>/dev/null || break
    sleep 0.25
done
if [[ ! -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]] || ! kill -0 "$compositor" 2>/dev/null; then
    echo 'PLASMA_COMPOSITOR=exited' >&2
    if grep -q 'Found no render device' "$XDG_RUNTIME_DIR/kwin.log"; then
        echo 'PLASMA_COMPOSITOR_REASON=no-render-device' >&2
    else
        echo 'PLASMA_COMPOSITOR_REASON=no-wayland-socket' >&2
    fi
    echo 'The virtual KWin session did not start, so the tray cannot be tested.' >&2
    dump_logs
    exit 1
fi

# KWin creates its socket and accepts clients before it starts compositing, and
# a session that never composites only survives until KWin notices. Wait for the
# compositing backend itself so a session Plasma cannot use is never announced.
for attempt in {1..40}; do
    kill -0 "$compositor" 2>/dev/null || break
    grep -q 'OpenGL compositing has been successfully initialized' "$XDG_RUNTIME_DIR/kwin.log" && break
    sleep 0.25
done
if ! kill -0 "$compositor" 2>/dev/null; then
    echo 'PLASMA_COMPOSITOR=exited' >&2
    echo 'PLASMA_COMPOSITOR_REASON=compositing-failed' >&2
    echo 'The virtual KWin session quit before it could composite a Wayland session.' >&2
    dump_logs
    exit 1
fi
if ! grep -q 'OpenGL compositing has been successfully initialized' "$XDG_RUNTIME_DIR/kwin.log"; then
    echo 'PLASMA_COMPOSITOR=no-compositing' >&2
    if grep -q 'Found no render device' "$XDG_RUNTIME_DIR/kwin.log"; then
        echo 'PLASMA_COMPOSITOR_REASON=no-render-device' >&2
    else
        echo 'PLASMA_COMPOSITOR_REASON=compositing-not-ready' >&2
    fi
    echo 'The virtual KWin session is not compositing, so Plasma cannot host the tray.' >&2
    dump_logs
    exit 1
fi
echo 'PLASMA_COMPOSITOR_GL=initialized'
export QT_QPA_PLATFORM=wayland

# A compositor that cannot serve a client cannot host Plasma either.
if ! python3 - <<'PY'
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

app = QApplication([])
print(f"PLASMA_CLIENT_PLATFORM={app.platformName()}", flush=True)
QTimer.singleShot(0, app.quit)
sys.exit(app.exec())
PY
then
    echo 'PLASMA_COMPOSITOR=unusable' >&2
    echo 'A Wayland client could not connect to the virtual KWin session.' >&2
    dump_logs
    exit 1
fi
echo 'PLASMA_COMPOSITOR=wayland'

echo "PLASMA_TEST_SESSION=$XDG_SESSION_TYPE PLASMA_TEST_QPA=$QT_QPA_PLATFORM"
echo "Testing Plasma on $XDG_SESSION_TYPE."
export QT_QUICK_BACKEND=software
dbus-update-activation-environment --all
/usr/libexec/kactivitymanagerd > "$XDG_RUNTIME_DIR/activities.log" 2>&1 &
activities=$!
for attempt in {1..60}; do
    if gdbus call --session --timeout 1 --dest org.freedesktop.DBus --object-path /org/freedesktop/DBus \
        --method org.freedesktop.DBus.NameHasOwner org.kde.ActivityManager | grep -q true; then
        break
    fi
    sleep 0.25
done
pipewire > "$XDG_RUNTIME_DIR/pipewire.log" 2>&1 &
audio=$!
plasmashell > "$XDG_RUNTIME_DIR/plasmashell.log" 2>&1 &
shell=$!

watcher=org.kde.StatusNotifierWatcher
tray_reason=tray-host-not-registered
for attempt in {1..120}; do
    if gdbus call --session --timeout 1 --dest "$watcher" --object-path /StatusNotifierWatcher \
        --method org.freedesktop.DBus.Properties.Get "$watcher" IsStatusNotifierHostRegistered 2>/dev/null |
        grep -q true; then
        echo 'PLASMA_TRAY_HOST=registered'
        echo 'Plasma is hosting StatusNotifier items.'
        if python3 /work/tests/plasma_tray.py; then exit 0; fi
        echo 'PLASMA_TRAY_RUN=failed' >&2
        echo 'Plasma hosted the tray item, but the tray checks failed.' >&2
        dump_logs
        exit 1
    fi
    if ! kill -0 "$compositor" 2>/dev/null; then
        echo 'PLASMA_COMPOSITOR=exited' >&2
        echo 'PLASMA_COMPOSITOR_REASON=died-during-startup' >&2
        tray_reason=compositor-exited
        break
    fi
    if ! kill -0 "$shell" 2>/dev/null; then
        echo 'PLASMA_SHELL=exited' >&2
        tray_reason=plasmashell-exited
        break
    fi
    sleep 0.25
done
echo "PLASMA_TRAY_HOST=not-registered ($tray_reason)" >&2
echo 'Plasma never reported a registered StatusNotifier host.' >&2
dump_logs
exit 1

