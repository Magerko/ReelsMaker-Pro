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


def make_dir(parent, name, old=True):
    folder = parent / name
    folder.mkdir()
    (folder / "audio.wav").write_bytes(b"x")
    if old:
        os.utime(folder / "audio.wav", (DAY_AGO, DAY_AGO))
        os.utime(folder, (DAY_AGO, DAY_AGO))
    return folder


def test_only_old_folders_of_ours_are_removed(tmp_path):
    for name, old in (("reelsmaker_old", True), ("reels_maker_old", True), ("reelsmaker_new", False),
                      ("reelsmaker_busy", True), ("other_old", True)):
        make_dir(tmp_path, name, old)
    os.utime(tmp_path / "reelsmaker_busy" / "audio.wav")
    (tmp_path / "reelsmaker_file").write_bytes(b"x")
    os.utime(tmp_path / "reelsmaker_file", (DAY_AGO, DAY_AGO))
    remove_stale_temp_dirs(str(tmp_path))
    assert sorted(os.listdir(tmp_path)) == ["other_old", "reelsmaker_busy", "reelsmaker_file", "reelsmaker_new"]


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
    link = temp / "reelsmaker_junction"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(victim)], check=True, capture_output=True)
    remove_stale_temp_dirs(str(temp))
    assert os.listdir(victim) == ["precious.txt"] and os.path.lexists(link)


def test_exception_in_a_slot_is_logged_and_the_program_lives(tmp_path):
    code = """
import sys
sys.path.insert(0, sys.argv[1])
import main
from PyQt5.QtCore import QTimer
import PyQt5.QtWidgets as qt
def boom():
    raise ValueError("slot failed")
main.VideoUnicApp.show = lambda self: (QTimer.singleShot(100, boom), QTimer.singleShot(400, qt.QApplication.quit))
main.main()
"""
    env = dict(os.environ, APPDATA=str(tmp_path), TEMP=str(tmp_path), TMP=str(tmp_path), QT_QPA_PLATFORM="offscreen")
    result = subprocess.run([sys.executable, "-c", code, ROOT], env=env, capture_output=True, timeout=60)
    log = (tmp_path / "ReelsMakerPro" / "app.log").read_text(encoding="utf-8")
    assert result.returncode == 0, log
    assert "Unhandled exception" in log and "ValueError: slot failed" in log
