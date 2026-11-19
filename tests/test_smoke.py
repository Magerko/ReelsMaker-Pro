"""Every module imports, and the main window opens and closes.

ruff catches undefined names like the ones from issue #2; these catch what it
cannot see: a broken import chain, a missing resource, a crash while the
window is being built.
"""
import importlib
import os
import pkgutil

import pytest

from conftest import ROOT

PACKAGES = ("ui", "utils", "workers")


def all_modules():
    names = ["main"]
    for package in PACKAGES:
        for info in pkgutil.iter_modules([os.path.join(ROOT, package)]):
            names.append(f"{package}.{info.name}")
    return names


@pytest.mark.parametrize("name", all_modules())
def test_module_imports(name):
    importlib.import_module(name)


def test_main_window_opens_and_closes(tmp_path, monkeypatch):
    # The window writes settings and temp files to the user profile.
    monkeypatch.setenv("APPDATA", str(tmp_path))
    from PyQt5.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from ui.main_window import VideoUnicApp

    window = VideoUnicApp()
    window.show()
    app.processEvents()
    assert window.windowTitle().startswith("ReelsMaker")
    window.close()
    app.processEvents()
