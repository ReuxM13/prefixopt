"""Application-local staging, UTF-8 output, atomic replace; no Qt dependency."""
import errno
import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path


def application_directory() -> Path:
    """Frozen executable, checkout root, or installed launcher directory.

    Never silently fall back to the working directory or system temp.
    """
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    for parent in Path(__file__).resolve().parents:
        if (parent / 'pyproject.toml').is_file():
            return parent
    return Path(sys.argv[0]).resolve().parent


@contextmanager
def atomic_text_writer(destination):
    """Never open the destination for writing before the complete commit.

    Staging stays beside the application by policy. Cross-filesystem atomic
    saves are refused, not emulated with a destructive copy.
    """
    fd, name = tempfile.mkstemp(prefix='.prefixopt-output-', suffix='.tmp', dir=application_directory())
    stage = Path(name)
    try:
        try:
            stream = os.fdopen(fd, 'w', encoding='utf-8', newline='')
        except BaseException:
            os.close(fd)
            raise
        with stream:
            yield stream
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.replace(stage, Path(destination))
        except OSError as exc:
            if exc.errno == errno.EXDEV:
                raise OSError('Atomic save across filesystems is unavailable with application-local staging. Save on the program drive, then move the file. Existing destination unchanged.') from exc
            raise
    finally:
        stage.unlink(missing_ok=True)
