# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller recipe for the Windows raster-only widget."""
from pathlib import Path
import sys

root = Path(SPECPATH).parent
license_file = Path(sys.base_prefix) / "LICENSE.txt"
data_files = [(str(license_file), "licenses/python")] if license_file.exists() else []

a = Analysis(
    [str(root / "main.py")],
    pathex=[str(root)],
    datas=data_files,
    excludes=["tkinter", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtOpenGLWidgets"],
)

# All surfaces use raster QPainter. SSL for the optional API comes from Python's
# http.client and stdlib ssl. QtNetwork is only used for the local instance pipe.
skip = {"opengl32sw.dll", "qopensslbackend.dll", "qdirect2d.dll", "qminimal.dll",
        "qoffscreen.dll", "qtuiotouchplugin.dll"}
a.binaries = [row for row in a.binaries if Path(row[0]).name.lower() not in skip]
a.datas = [row for row in a.datas if not row[0].endswith(".qm")
           or Path(row[0]).name.endswith(("_zh_CN.qm", "_en.qm"))]

pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="QuotaDashboard",
          console=False, upx=False, icon=str(root / "build" / "quota.ico"))
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="QuotaDashboard")
