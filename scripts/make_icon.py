"""Build an ICO directly from the dashboard's tray artwork without Pillow."""

import struct
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtWidgets import QApplication

from ui.art import app_icon


def main():
    app = QApplication([])
    icon = app_icon()
    sizes = icon.availableSizes()
    directory = bytearray(struct.pack("<HHH", 0, 1, len(sizes)))
    images = bytearray()
    offset = len(directory) + len(sizes) * 16
    for size in sizes:
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        pixmap = icon.pixmap(size, 1.0)
        if not pixmap.save(buf, "PNG"):
            raise RuntimeError("Could not render the Windows application icon")
        data = bytes(buf.data())
        # ICO stores 256px dimensions as zero and allows PNG image payloads.
        directory.extend(struct.pack(
            "<BBBBHHII", pixmap.width() % 256, pixmap.height() % 256,
            0, 0, 1, 32, len(data), offset + len(images)
        ))
        images.extend(data)
    output = Path("build/quota.ico")
    output.parent.mkdir(exist_ok=True)
    output.write_bytes(directory + images)


if __name__ == "__main__":
    main()
