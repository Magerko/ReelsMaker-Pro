"""What is left behind when the program crashes or is killed."""
import os
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from conftest import FFMPEG, ROOT, needs_ffmpeg
from utils import file_utils
from utils.file_utils import remove_stale_temp_dirs

CHILD = """
import sys
sys.path.insert(0, sys.argv[1])
from utils.cancel import tracked
import subprocess
child = subprocess.Popen([sys.argv[2], "-v", "quiet", "-nostdin", "-re", "-f", "lavfi", "-i",
                          "testsrc=size=64x64:rate=5:duration=120", "-f", "null", "-"])
with tracked(None, child):
    print(child.pid, flush=True)
    child.wait()
"""


def alive(pid):
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True).stdout
    return str(pid).encode() in out


@needs_ffmpeg
@pytest.mark.skipif(os.name != "nt", reason="job objects exist only on Windows")
def test_ffmpeg_dies_with_the_killed_program():
    parent = subprocess.Popen([getattr(sys, "_base_executable", sys.executable), "-c", CHILD, ROOT, FFMPEG],
                              stdout=subprocess.PIPE, text=True)
    try:
        pid = int(parent.stdout.readline())
        time.sleep(0.5)
        assert alive(pid)
    finally:
        parent.kill()
        parent.wait()
    deadline = time.monotonic() + 10
    while alive(pid) and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not alive(pid)


DAY_AGO = time.time() - 25 * 3600


def make_dir(parent, name, old=True, ours=True):
    folder = parent / name
    (folder / "sub" / "deep").mkdir(parents=True)
    for place in (folder, folder / "sub" / "deep"):
        (place / "audio.wav").write_bytes(b"x")
    if ours:
        (folder / ".reelsmaker-temp").write_bytes(b"")
    if old:
        for root, _, files in os.walk(folder):
            for path in [root] + [os.path.join(root, name) for name in files]:
                os.utime(path, (DAY_AGO, DAY_AGO))
    return folder


def test_only_old_folders_of_ours_are_removed(tmp_path):
    for name in ("reelsmaker_abcd1234", "reelsmaker_subs_abcd1234", "reelsmaker_style_ab_d1234",
                 "reels_maker_abcd1234"):
        make_dir(tmp_path, name)
    make_dir(tmp_path, "reelsmaker_new01234", old=False)
    make_dir(tmp_path, "other_abcd1234")
    # Looks like ours, but a human made it; the second one even has our length.
    make_dir(tmp_path, "reelsmaker_my_project", ours=False)
    make_dir(tmp_path, "reelsmaker_my_notes", ours=False)
    make_dir(tmp_path, "reelsmaker_my_copy_of_it")
    os.utime(make_dir(tmp_path, "reelsmaker_busy0123") / "sub" / "deep" / "audio.wav")
    (tmp_path / "reelsmaker_file0123").write_bytes(b"x")
    os.utime(tmp_path / "reelsmaker_file0123", (DAY_AGO, DAY_AGO))
    remove_stale_temp_dirs(str(tmp_path))
    assert sorted(os.listdir(tmp_path)) == [
        "other_abcd1234", "reelsmaker_busy0123", "reelsmaker_file0123", "reelsmaker_my_copy_of_it",
        "reelsmaker_my_notes", "reelsmaker_my_project", "reelsmaker_new01234"]


def test_every_temp_folder_of_the_program_can_be_recognised(tmp_path, monkeypatch):
    import re
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    prefixes = []
    for folder in ("ui", "utils", "workers"):
        for name in os.listdir(os.path.join(ROOT, folder)):
            if name.endswith(".py"):
                with open(os.path.join(ROOT, folder, name), encoding="utf-8") as handle:
                    prefixes += re.findall(r'(?<!def )make_temp_dir\("?([a-z_]*)"?\)', handle.read())
    assert len(prefixes) == 4
    for prefix in prefixes:
        path = file_utils.make_temp_dir(*filter(None, [prefix]))
        for item in (os.path.join(path, name) for name in os.listdir(path)):
            os.utime(item, (DAY_AGO, DAY_AGO))
        os.utime(path, (DAY_AGO, DAY_AGO))
    assert len(os.listdir(tmp_path)) == 4
    remove_stale_temp_dirs(str(tmp_path))
    assert os.listdir(tmp_path) == []


@pytest.mark.skipif(os.name != "nt", reason="an open file blocks removal only on Windows")
def test_folder_that_stays_is_not_logged_as_removed(tmp_path, caplog):
    folder = make_dir(tmp_path, "reelsmaker_abcd1234")
    caplog.set_level("INFO")
    with open(folder / "audio.wav"):
        remove_stale_temp_dirs(str(tmp_path))
    assert "Removed" not in caplog.text and "Could not remove" in caplog.text
    # And it is still recognised as ours the next time.
    for item in folder.iterdir():
        os.utime(item, (DAY_AGO, DAY_AGO))
    os.utime(folder, (DAY_AGO, DAY_AGO))
    remove_stale_temp_dirs(str(tmp_path))
    assert "Removed" in caplog.text and os.listdir(tmp_path) == []


class EntryOfPython310:
    def __init__(self, entry):
        self.name, self.path, self.stat, self.is_dir, self.is_symlink = (
            entry.name, entry.path, entry.stat, entry.is_dir, entry.is_symlink)


class ScanOfPython310(list):
    def __enter__(self):
        return iter(self)

    def __exit__(self, *_):
        pass


def test_cleaning_works_on_python_3_10(tmp_path, monkeypatch):
    make_dir(tmp_path, "reelsmaker_abcd1234")
    # Only for our own module: the standard library of 3.12 does need is_junction.
    monkeypatch.setattr(file_utils, "os", SimpleNamespace(
        **{**vars(os), "scandir": lambda path: ScanOfPython310(map(EntryOfPython310, os.scandir(path)))}))
    remove_stale_temp_dirs(str(tmp_path))
    assert os.listdir(tmp_path) == []


@pytest.mark.skipif(os.name != "nt", reason="junctions exist only on Windows")
def test_junctions_are_never_followed(tmp_path):
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "precious.txt").write_bytes(b"x")
    os.utime(victim, (DAY_AGO, DAY_AGO))
    temp = tmp_path / "temp"
    temp.mkdir()
    link = temp / "reelsmaker_junc1234"
    inside = make_dir(temp, "reelsmaker_abcd1234") / "link"
    (victim / ".reelsmaker-temp").write_bytes(b"")
    for target in (link, inside):
        subprocess.run(["cmd", "/c", "mklink", "/J", str(target), str(victim)], check=True, capture_output=True)
    stale, file_utils.STALE_SECONDS = file_utils.STALE_SECONDS, -60
    try:
        remove_stale_temp_dirs(str(temp))
    finally:
        file_utils.STALE_SECONDS = stale
    assert sorted(os.listdir(victim)) == [".reelsmaker-temp", "precious.txt"]
    assert os.listdir(temp) == ["reelsmaker_junc1234"]


def test_exception_in_a_slot_is_logged_and_the_program_lives(tmp_path):
    code = """
import sys
sys.path.insert(0, sys.argv[1])
import main
from PyQt5.QtCore import QTimer
import PyQt5.QtWidgets as qt
def boom():
    raise ValueError("slot failed")
# Any real message box crashes Qt's offscreen platform on Windows.
qt.QMessageBox.open = lambda box: None
main.VideoUnicApp.show = lambda self: (QTimer.singleShot(100, boom), QTimer.singleShot(400, qt.QApplication.quit))
main.main()
"""
    env = dict(os.environ, APPDATA=str(tmp_path), TEMP=str(tmp_path), TMP=str(tmp_path), QT_QPA_PLATFORM="offscreen")
    result = subprocess.run([sys.executable, "-c", code, ROOT], env=env, capture_output=True, timeout=60)
    log = (tmp_path / "ReelsMakerPro" / "app.log").read_text(encoding="utf-8")
    assert result.returncode == 0, log
    assert "Unhandled exception" in log and "ValueError: slot failed" in log


NOTICE = """
import sys
sys.path.insert(0, sys.argv[1])
import main
from PyQt5.QtCore import QThread, QTimer
from PyQt5.QtWidgets import QApplication, QMessageBox
from utils.i18n import tr

def log(*parts):
    print(*parts, flush=True)

def opened(box):
    log("BOX", QThread.currentThread() == QApplication.instance().thread(), repr(box.text()), box.windowTitle())

QMessageBox.open = opened

class Failing(QThread):
    def run(self):
        raise ValueError("thread failed")

def boom():
    raise ValueError("slot failed")

def state(content):
    log("STATE", content.process_button.isEnabled(), content.process_button.text() == tr("main.process"),
        content.video_list_widget.isEnabled())

def show(window):
    content = window.processing_widget
    content.set_controls_enabled(False)
    content.set_processing_state(True)
    window.failing = Failing()
    for delay, call in ((50, window.failing.start), (200, boom), (300, boom), (400, boom)):
        QTimer.singleShot(delay, call)
    QTimer.singleShot(700, lambda: (state(content), window.failing.wait(), QApplication.quit()))

main.VideoUnicApp.show = show
%s
main.main()
"""


def run_notice(tmp_path, extra=""):
    env = dict(os.environ, APPDATA=str(tmp_path), TEMP=str(tmp_path), TMP=str(tmp_path), QT_QPA_PLATFORM="offscreen",
               PYTHONIOENCODING="utf-8")
    result = subprocess.run([sys.executable, "-c", NOTICE % extra, ROOT], env=env, capture_output=True, timeout=60)
    log = (tmp_path / "ReelsMakerPro" / "app.log").read_text(encoding="utf-8")
    assert result.returncode == 0, log
    lines = result.stdout.decode("utf-8").splitlines()
    return [line for line in lines if line.startswith(("BOX", "STATE"))], log


def test_user_is_told_once_about_an_internal_error(tmp_path):
    lines, log = run_notice(tmp_path)
    boxes = [line for line in lines if line.startswith("BOX")]
    assert len(boxes) == 1 and boxes[0].startswith("BOX True"), lines
    assert "app.log" in boxes[0]
    assert log.count("Unhandled exception") == 4
    # No batch is running, so the window must not go on saying that it is.
    assert "STATE True True True" in lines


def test_failure_while_telling_does_not_repeat_itself(tmp_path):
    _, log = run_notice(tmp_path, """
def broken(*_):
    raise RuntimeError("cannot show")
QMessageBox.open = broken
import ui.main_window
ui.main_window.ProcessingWidgetContent.recover_controls = broken
""")
    assert log.count("Unhandled exception") == 4
    assert log.count("Cannot show the error") == 1
    assert log.count("Cannot restore the window") == 4
