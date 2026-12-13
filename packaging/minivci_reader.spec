# PyInstaller spec - build with:  pyinstaller packaging/minivci_reader.spec
# Build with 32-bit Python so the app can load 32-bit J2534 drivers (most vendor drivers are 32-bit).
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
SRC = os.path.join(ROOT, "src")

a = Analysis(
    [os.path.join(SRC, "obdread_gui.py")],
    pathex=[SRC],
    datas=[
        (os.path.join(ROOT, "drivers", "mvci", "bin", "mvci32.dll"), "mvci"),
        (os.path.join(ROOT, "drivers", "mvci", "bin", "mvci64.dll"), "mvci"),
        (os.path.join(ROOT, "drivers", "mvci", "LICENSE"), "mvci"),
        (os.path.join(ROOT, "packaging", "app.ico"), "."),
        (os.path.join(ROOT, "LICENSE"), "."),
    ],
    hiddenimports=["serial.tools.list_ports_windows", "winsound"],
    excludes=["numpy", "matplotlib", "PIL"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="MiniVCI Simple Reader",
    icon=os.path.join(ROOT, "packaging", "app.ico"),
    console=False,
    upx=False,
    version=os.path.join(ROOT, "packaging", "version_info.txt") if os.path.exists(
        os.path.join(ROOT, "packaging", "version_info.txt")) else None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="MiniVCI Simple Reader", upx=False)
