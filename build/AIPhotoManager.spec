# PyInstaller spec — fully standalone AI Photo Manager (no install step, works offline).
# Build:  venv\Scripts\python.exe -m PyInstaller build\AIPhotoManager.spec --noconfirm
#         --distpath dist --workpath build\pyinstaller_work
# Output: dist\AIPhotoManager\AIPhotoManager.exe  (one folder; ship the whole folder)
#
# Needs the model files staged in build\models (see build\build_desktop.ps1).

import glob
import os

from PyInstaller.utils.hooks import collect_all, collect_data_files, copy_metadata

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

# The app's own modules. app.py is run by Streamlit as a script, so the sources
# ship as files too (Streamlit also reads function sources for its caches).
APP_MODULES = ["app_logger", "auth_gate", "backfill", "catalog_backup", "config", "database",
               "extractors", "faces", "library_ops", "library_roots", "metadata", "scanner",
               "security", "semantic", "ui_common", "ui_people", "ui_tools", "undo", "watcher"]

datas = [(os.path.join(ROOT, f"{m}.py"), ".") for m in APP_MODULES + ["app"]]
datas += [(os.path.join(ROOT, ".streamlit", "config.toml"), ".streamlit"),
          (os.path.join(ROOT, "assets", "icon.ico"), "assets"),
          (os.path.join(ROOT, "build", "models"), "models")]
binaries, hiddenimports = [], list(APP_MODULES)

for pkg in ("streamlit", "altair", "pydeck", "reverse_geocoder", "facenet_pytorch"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

# Packages that read their own (or each other's) version metadata at runtime.
for pkg in ("streamlit", "altair", "pydeck", "transformers", "tokenizers", "huggingface_hub",
            "safetensors", "torch", "torchvision", "numpy", "pandas", "pyarrow", "tqdm", "regex",
            "requests", "packaging", "filelock", "pyyaml", "pillow", "scikit-learn", "sqlalchemy",
            "imagehash", "exifread", "watchdog", "jsonschema", "protobuf", "click", "tornado"):
    try:
        datas += copy_metadata(pkg)
    except Exception:
        pass

hiddenimports += ["sklearn.cluster", "sklearn.neighbors", "sklearn.utils._typedefs",
                  "transformers.models.clip", "PIL.ImageQt"]

a = Analysis(
    [os.path.join(ROOT, "desktop_main.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["pytest", "IPython", "matplotlib", "notebook", "jupyter", "tensorflow",
              "pillow_heif", "rawpy", "gui_desktop", "PyQt5", "PySide6"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="AIPhotoManager",
    icon=os.path.join(ROOT, "assets", "icon.ico"),
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="AIPhotoManager", upx=False)
