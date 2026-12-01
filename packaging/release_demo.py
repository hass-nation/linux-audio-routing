"""Record two frames from the real mixer during the release smoke test."""

import os
from pathlib import Path

from PIL import Image
from PySide6.QtWidgets import QApplication

from mixer import Mixer
import mixer_audio


def capture(store, frame, message):
    directory = Path(os.environ["AUDIO_ROUTING_DEMO_DIR"])
    app = QApplication.instance() or QApplication([])
    window = Mixer(app, store)
    window.poller.stop()
    window.resize(440, 400)
    window.render_rows(*mixer_audio.snapshot())
    window.status.setText(message)
    window.show()
    app.processEvents()
    path = directory / f"{frame}.png"
    if not window.grab().save(str(path)):
        raise OSError(f"Could not write {path}")
    window.close()

    if frame == "after":
        with Image.open(directory / "before.png") as before, Image.open(path) as after:
            before.save(directory / "routing-presets-demo.gif", save_all=True,
                        append_images=[after], duration=[1900, 3200], loop=0)
