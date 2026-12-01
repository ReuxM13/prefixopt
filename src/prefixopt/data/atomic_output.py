"""UTF-8 output staged beside its destination for atomic same-volume replace."""
import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path


def application_directory() -> Path:
    """Frozen executable, checkout root, or installed launcher directory.

    Used for portable logging and on-demand comparison spill. Explicit
    exports stage beside their chosen destination instead.
    """
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    for parent in Path(__file__).resolve().parents:
        if (parent / 'pyproject.toml').is_file():
            return parent
    return Path(sys.argv[0]).resolve().parent


@contextmanager
def atomic_text_writer(destination):
    """Commit only a fully written file, without crossing filesystems.

    The destination directory must already exist and be writable. No system
    temp or program-directory write permission is needed. Errors preserve the
    original destination. Existing symlinks are replaced, not followed.
    """
    destination = Path(destination).absolute()
    fd, name = tempfile.mkstemp(prefix='.prefixopt-output-', suffix='.tmp', dir=destination.parent)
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
        os.replace(stage, destination)
    finally:
        stage.unlink(missing_ok=True)
