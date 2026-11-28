"""Full-result UTF-8 export with app-local staging and a safe atomic commit."""
from pathlib import Path

from ..core.operations.coverage import ComparisonCancelled
from .comparison import _commit_export
from .comparison_store import application_directory, local_tempfile


def save_text(text, destination, cancelled=None):
    stage = local_tempfile(application_directory())
    path = Path(stage.name)
    try:
        stage.close()
        with path.open('w', encoding='utf-8', newline='') as stream:
            for offset in range(0, len(text), 256 * 1024):
                if cancelled and cancelled():
                    raise ComparisonCancelled()
                stream.write(text[offset:offset + 256 * 1024])
            stream.flush()
            import os
            os.fsync(stream.fileno())
        if cancelled and cancelled():
            raise ComparisonCancelled()
        _commit_export(path, Path(destination))
        return str(destination)
    finally:
        path.unlink(missing_ok=True)
