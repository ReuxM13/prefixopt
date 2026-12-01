"""Writable, per-user storage for comparison results (never raw source text).

No fallback to system temp. PREFIXOPT_SPILL_DIRECTORY explicitly overrides
this policy, including portable application-local deployments.
"""
import os
from pathlib import Path
import sys


def comparison_directory():
    configured = os.environ.get('PREFIXOPT_SPILL_DIRECTORY')
    if configured:
        directory = Path(configured).expanduser().absolute()
    else:
        if os.name == 'nt':
            base = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local')
        elif sys.platform == 'darwin':
            base = Path.home() / 'Library' / 'Caches'
        else:
            configured_cache = os.environ.get('XDG_CACHE_HOME', '')
            base = Path(configured_cache) if Path(configured_cache).is_absolute() else Path.home() / '.cache'
        directory = base / 'prefixopt' / 'comparisons'
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    return directory
