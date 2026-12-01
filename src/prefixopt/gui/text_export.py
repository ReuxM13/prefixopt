"""Full-result UTF-8 export with destination-local atomic staging."""
from ..core.operations.coverage import check_cancelled
from ..data.atomic_output import atomic_text_writer


def save_text(text, destination, cancelled=None):
    with atomic_text_writer(destination) as stream:
        for offset in range(0, len(text), 256 * 1024):
            check_cancelled(cancelled)
            stream.write(text[offset:offset + 256 * 1024])
        check_cancelled(cancelled)
    return str(destination)
