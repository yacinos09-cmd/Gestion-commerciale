# -*- mode: python ; coding: utf-8 -*-
# Construction : pyinstaller RegieMedia.spec  →  dist/RegieMedia(.exe)
from PyInstaller.utils.hooks import collect_submodules

hidden = (collect_submodules("uvicorn") + collect_submodules("websockets") + collect_submodules("multipart")
          + collect_submodules("python_multipart") + ["app.main"])

a = Analysis(
    ["run.py"],
    pathex=["."],
    datas=[("app/static", "app/static")],
    hiddenimports=hidden,
    excludes=["tkinter", "matplotlib", "numpy", "pandas", "PIL", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="RegieMedia",
    debug=False,
    strip=False,
    upx=False,
    console=True,  # la fenêtre affiche les adresses réseau et permet d'arrêter le serveur
)
