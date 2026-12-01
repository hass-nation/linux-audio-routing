#!/bin/bash
set -euo pipefail

export XDG_RUNTIME_DIR
XDG_RUNTIME_DIR=$(mktemp -d)
export XDG_CURRENT_DESKTOP=KDE XDG_SESSION_DESKTOP=KDE XDG_SESSION_TYPE=wayland
export KDE_FULL_SESSION=true KDE_SESSION_VERSION=6
export LIBGL_ALWAYS_SOFTWARE=1 QT_QUICK_BACKEND=software
export WAYLAND_DISPLAY=plasma-test
export PYTHONPATH=/usr/share/linux-audio-routing

compositor=
shell=
audio=
cleanup() {
    for pid in "$shell" "$compositor" "$audio"; do
        if [[ -n $pid ]]; then kill "$pid" 2>/dev/null || true; fi
    done
}
trap cleanup EXIT

/usr/local/bin/kwin-ci --virtual --socket "$WAYLAND_DISPLAY" --no-lockscreen --no-global-shortcuts \
    > "$XDG_RUNTIME_DIR/kwin.log" 2>&1 &
compositor=$!
for attempt in {1..80}; do
    [[ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]] && break
    kill -0 "$compositor" 2>/dev/null || break
    sleep 0.25
done
if [[ ! -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]]; then
    cat "$XDG_RUNTIME_DIR/kwin.log" >&2
    exit 1
fi

export QT_QPA_PLATFORM=wayland
pipewire > "$XDG_RUNTIME_DIR/pipewire.log" 2>&1 &
audio=$!
plasmashell > "$XDG_RUNTIME_DIR/plasmashell.log" 2>&1 &
shell=$!

watcher=org.kde.StatusNotifierWatcher
for attempt in {1..120}; do
    if gdbus call --session --timeout 1 --dest "$watcher" --object-path /StatusNotifierWatcher \
        --method org.freedesktop.DBus.Properties.Get "$watcher" IsStatusNotifierHostRegistered 2>/dev/null |
        grep -q true; then
        echo 'Plasma is hosting StatusNotifier items.'
        if python3 /work/tests/plasma_tray.py; then exit 0; fi
        break
    fi
    kill -0 "$shell" 2>/dev/null || break
    sleep 0.25
done
for log in kwin plasmashell pipewire; do
    printf '\n--- %s ---\n' "$log" >&2
    tail -n 60 "$XDG_RUNTIME_DIR/$log.log" >&2
done
exit 1
