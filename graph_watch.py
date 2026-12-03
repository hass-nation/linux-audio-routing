"""Coalesced PipeWire graph change notifications for the mixer window."""

from PySide6.QtCore import QCoreApplication, QObject, QProcess, QTimer, Signal

COMMAND = ("pactl", "subscribe")


class GraphWatch(QObject):
    """Report when the audio graph may have changed, without polling pw-dump.

    `pactl subscribe` reports every sink, source, sink-input and client change;
    a burst (a slider drag, an app starting with several streams) is coalesced
    into one changed() after a short quiet period. While the subscription is
    not running - the tool is missing, the sound server is down, or it is
    between restarts - a fallback poll keeps the window updating at the previous
    one-second rate instead of going silent.
    """

    changed = Signal()

    def __init__(self, parent=None, command=COMMAND, *, interval=250,
                 fallback=1000, start_timeout=3000, restart=5000):
        super().__init__(parent)
        self.command = tuple(command)
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.process.readyReadStandardOutput.connect(self.read_events)
        self.process.started.connect(self.subscribed)
        self.process.errorOccurred.connect(self.failed)
        self.process.finished.connect(self.ended)
        self.coalesce = QTimer(self, singleShot=True, interval=interval)
        self.coalesce.timeout.connect(self.changed)
        self.poll = QTimer(self, interval=fallback)
        self.poll.timeout.connect(self.changed)
        self.start_timer = QTimer(self, singleShot=True, interval=start_timeout)
        self.start_timer.timeout.connect(self.failed)
        self.restart_timer = QTimer(self, singleShot=True, interval=restart)
        self.restart_timer.timeout.connect(self.start)
        self.stopping = False
        application = QCoreApplication.instance()
        if application is not None:
            application.aboutToQuit.connect(self.stop)

    @property
    def active(self):
        return self.process.state() == QProcess.ProcessState.Running

    @property
    def polling(self):
        return self.poll.isActive()

    def start(self):
        self.stopping = False
        self.start_timer.start()
        self.process.start(self.command[0], list(self.command[1:]))

    def read_events(self):
        # A fixed window, not a restarted one: a stream of events still yields a
        # change every interval instead of postponing it forever.
        if bytes(self.process.readAllStandardOutput()).strip() and not self.coalesce.isActive():
            self.coalesce.start()

    def subscribed(self):
        self.start_timer.stop()
        self.restart_timer.stop()
        self.poll.stop()

    def failed(self, *_):
        """Fall back to polling when the subscription cannot run."""
        self.start_timer.stop()
        if self.stopping:
            return
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
        self.poll.start()
        self.restart_timer.start()

    def ended(self, *_):
        if self.stopping:
            return
        self.poll.start()
        self.restart_timer.start()

    def stop(self):
        """Stop the subscription and every timer, bounded to a couple of seconds."""
        self.stopping = True
        for timer in (self.coalesce, self.poll, self.start_timer, self.restart_timer):
            timer.stop()
        if self.process.state() == QProcess.ProcessState.NotRunning:
            return
        self.process.terminate()
        if not self.process.waitForFinished(1000):
            self.process.kill()
            self.process.waitForFinished(1000)
