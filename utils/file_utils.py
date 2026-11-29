import logging
import os
import mimetypes
import re
import shutil
import stat
import tempfile
import time
from typing import List, Optional
from .constants import VIDEO_EXTENSIONS, GIF_EXTENSIONS

mimetypes.init()
logger = logging.getLogger(__name__)

TEMP_PREFIX = "reelsmaker_"
# Exactly what mkdtemp makes of my prefixes: eight random characters at the end.
TEMP_NAME_RE = re.compile(r"(?:reelsmaker_(?:subs_|style_)?|reels_maker_)[a-z0-9_]{8}")
TEMP_MARKER = ".reelsmaker-temp"
STALE_SECONDS = 24 * 3600
# Unfinished renders, see partial_path_for; the short form is from older builds.
PARTIAL_RE = re.compile(r".*_(?:processed|reels)(?:_output)?(?:_\d+)?(?:\.[0-9a-f]{8})?\.part\.mp4", re.IGNORECASE)


def make_temp_dir(prefix: str = TEMP_PREFIX) -> str:
    """Временная папка с меткой, по которой программа потом узнаёт её как свою."""
    path = tempfile.mkdtemp(prefix=prefix)
    mark_temp_dir(path)
    return path


def mark_temp_dir(path: str):
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, TEMP_MARKER), "a", encoding="ascii"):
        pass


def _is_real_dir(entry: os.DirEntry) -> bool:
    # DirEntry.is_junction appeared in Python 3.12, so I ask for the attribute.
    attributes = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    return entry.is_dir(follow_symlinks=False) and not attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT


def _newest_mtime(entry: os.DirEntry) -> float:
    newest = entry.stat(follow_symlinks=False).st_mtime
    if _is_real_dir(entry):
        with os.scandir(entry.path) as items:
            newest = max([newest] + [_newest_mtime(item) for item in items])
    return newest


def remove_stale_temp_dirs(base_dir: Optional[str] = None):
    """Убирает временные папки, оставшиеся от прошлых падений программы."""
    try:
        entries = list(os.scandir(base_dir or tempfile.gettempdir()))
    except OSError as error:
        logger.warning("Cannot look for stale temp folders: %s", error)
        return
    for entry in entries:
        try:
            if (not TEMP_NAME_RE.fullmatch(entry.name) or not _is_real_dir(entry)
                    or not os.path.isfile(os.path.join(entry.path, TEMP_MARKER))):
                continue
            # Another running copy may own the folder: go by the newest thing in it.
            if time.time() - _newest_mtime(entry) <= STALE_SECONDS:
                continue
            shutil.rmtree(entry.path, ignore_errors=True)
            if not os.path.exists(entry.path):
                logger.info("Removed stale temp folder %s", entry.path)
            else:
                # The marker may be gone already; I put it back to try again later.
                logger.warning("Could not remove the whole stale temp folder %s", entry.path)
                mark_temp_dir(entry.path)
        except OSError as error:
            logger.warning("Cannot check temp folder %s: %s", entry.path, error)


def rename_new(source: str, target: str):
    """Переименовывает, но никогда не перезаписывает: FileExistsError, если имя занято."""
    if os.name == "nt":
        os.rename(source, target)
        return
    # POSIX rename overwrites silently. I take the name first: of two programs
    # only one can create it, and replacing my own empty file harms nobody.
    os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666))
    try:
        os.replace(source, target)
    except OSError:
        os.remove(target)
        raise


def is_video_file(path: str) -> bool:
    if not os.path.isfile(path):
        return False
    ext = os.path.splitext(path)[1].lower()
    if ext in VIDEO_EXTENSIONS:
        return True
    try:
        mime_type, _ = mimetypes.guess_type(path)
        return mime_type is not None and mime_type.startswith("video")
    except Exception as e:
        print(f"Warning: Could not guess mime type for {path}: {e}")
        return False


def is_gif_file(path: str) -> bool:
    if not os.path.isfile(path):
        return False
    ext = os.path.splitext(path)[1].lower()
    return ext in GIF_EXTENSIONS


def is_partial_file(path: str) -> bool:
    return PARTIAL_RE.fullmatch(os.path.basename(path)) is not None


def find_videos_in_folder(folder: str, include_gifs: bool = False) -> List[str]:
    found = []
    if include_gifs:
        valid_extensions = VIDEO_EXTENSIONS + GIF_EXTENSIONS
    else:
        valid_extensions = VIDEO_EXTENSIONS

    if not os.path.isdir(folder):
        print(f"Error: Folder not found: {folder}")
        return found

    try:
        for root, dirs, files in os.walk(folder):
            for name in files:
                fp = os.path.join(root, name)
                ext = os.path.splitext(name)[1].lower()
                if ext in valid_extensions and not is_partial_file(name):
                    try:
                        if os.access(fp, os.R_OK):
                            found.append(fp)
                        else:
                            print(f"Warning: No read access to file: {fp}")
                    except Exception as e:
                        print(f"Warning: Could not access file {fp}: {e}")

    except Exception as e:
        print(f"Error walking directory {folder}: {e}")

    return found
