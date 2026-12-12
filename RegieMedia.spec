# -*- mode: python ; coding: utf-8 -*-
# Construction : pyinstaller RegieMedia.spec  →  dist/STC(.exe)  (STC 3.0 — Service Technico-Commercial)
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

hidden = (collect_submodules("uvicorn") + collect_submodules("websockets") + collect_submodules("multipart")
          + collect_submodules("python_multipart") + collect_submodules("reportlab") + ["app.main"])

a = Analysis(
    ["run.py"],
    pathex=["."],
    datas=[("app/static", "app/static")] + collect_data_files("reportlab"),
    hiddenimports=hidden,
    excludes=["tkinter", "matplotlib", "numpy", "pandas", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="STC",
    debug=False,
    strip=False,
    upx=False,
    console=True,  # la fenêtre affiche les adresses réseau et permet d'arrêter le serveur
)
