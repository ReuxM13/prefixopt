"""Compact text-only staging for validated stdout; no temporary disk files."""
from io import BytesIO, TextIOWrapper


def text_spool():
    """UTF-8 RAM stream (including exact round trips of surrogate characters)."""
    return TextIOWrapper(BytesIO(), encoding='utf-8', errors='surrogatepass', newline='')


def copy_text(source, destination):
    """Publish only after the caller has completely validated its input."""
    source.seek(0)
    while True:
        chunk = source.read(64 * 1024)
        if not chunk:
            break
        destination.write(chunk)
