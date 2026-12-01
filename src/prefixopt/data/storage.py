"""Portable, on-demand spill location for comparison results.

Small results do not create directories or files. By default spill stays next
to the program (checkout root when running source), never in AppData/system temp.
PREFIXOPT_SPILL_DIRECTORY is an explicit opt-in override for read-only installs.
"""
import os
from pathlib import Path

from .atomic_output import application_directory


def comparison_directory(*, create=True):
    configured = os.environ.get('PREFIXOPT_SPILL_DIRECTORY')
    directory = (Path(configured).expanduser().absolute()
                 if configured else application_directory())
    if create:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    return directory
