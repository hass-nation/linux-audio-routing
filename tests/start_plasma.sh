#!/bin/bash
set -euo pipefail

export XDG_RUNTIME_DIR
XDG_RUNTIME_DIR=$(mktemp -d)
export XDG_CURRENT_DESKTOP=KDE XDG_SESSION_DESKTOP=KDE XDG_SESSION_TYPE=wayland
export KDE_FULL_SESSION=true KDE_SESSION_VERSION=6
export LIBGL_ALWAYS_SOFTWARE=1 QT_FORCE_STDERR_LOGGING=1
export WAYLAND_DISPLAY=plasma-test
export PYTHONPATH=/usr/share/linux-audio-routing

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

/usr/local/libexec/audio-routing-ci/kwin_wayland --virtual --socket "$WAYLAND_DISPLAY" --no-lockscreen --no-global-shortcuts \
    > "$XDG_RUNTIME_DIR/kwin.log" 2>&1 &
compositor=$!
for attempt in {1..80}; do
    [[ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]] && break
    kill -0 "$compositor" 2>/dev/null || break
    sleep 0.25
done
sleep 1
if [[ ! -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]] || ! kill -0 "$compositor" 2>/dev/null; then
    cat "$XDG_RUNTIME_DIR/kwin.log" >&2
    echo 'WARNING: virtual KWin unavailable. Falling back to Xvfb: this run is the X11 tray protocol check, not Wayland.' >&2
    unset WAYLAND_DISPLAY
    export XDG_SESSION_TYPE=x11 QT_QPA_PLATFORM=xcb DISPLAY=:66
    Xvfb "$DISPLAY" -screen 0 1280x800x24 -nolisten tcp > "$XDG_RUNTIME_DIR/xvfb.log" 2>&1 &
    compositor=$!
    for attempt in {1..40}; do
        [[ -S /tmp/.X11-unix/X66 ]] && break
        kill -0 "$compositor" 2>/dev/null || break
        sleep 0.25
    done
    if [[ ! -S /tmp/.X11-unix/X66 ]]; then
        cat "$XDG_RUNTIME_DIR/xvfb.log" >&2
        exit 1
    fi
else
    export QT_QPA_PLATFORM=wayland
fi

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
for attempt in {1..120}; do
    if gdbus call --session --timeout 1 --dest "$watcher" --object-path /StatusNotifierWatcher \
        --method org.freedesktop.DBus.Properties.Get "$watcher" IsStatusNotifierHostRegistered 2>/dev/null |
        grep -q true; then
        echo 'PLASMA_TRAY_HOST=registered'
        echo 'Plasma is hosting StatusNotifier items.'
        if python3 /work/tests/plasma_tray.py; then exit 0; fi
        break
    fi
    kill -0 "$shell" 2>/dev/null || break
    sleep 0.25
done
for log in kwin activities plasmashell pipewire; do
    printf '\n--- %s ---\n' "$log" >&2
    tail -n 60 "$XDG_RUNTIME_DIR/$log.log" >&2
done
exit 1
