"""Spawn-only, Qt-free computation workers; no source/result staging files.

The GUI QThread owns/join the process and transports messages through a pipe.
The child imports only computation modules. Exiting releases native/Python
allocator arenas without discarding live GUI sources or trimming working sets.
"""
import importlib
import traceback

from ..core.operations.coverage import ComparisonCancelled, cancellation_scope

SERVICE_MODULES = {'prefixopt.gui.services', 'prefixopt.gui.list_processing', 'prefixopt.gui.comparison'}


def can_isolate(fn):
    return (getattr(fn, '__module__', '') in SERVICE_MODULES and
            getattr(fn, '__name__', '').startswith('run_'))


def _prepare(value):
    from .models import (
        CheckResult,
        ExcludeResult,
        MergeResult,
        OptimizeResult,
        SelfOverlapResult,
        StatsResult,
    )
    from .output_formatter import format_prefixes
    if isinstance(value, (OptimizeResult, ExcludeResult, MergeResult)):
        value.prefixes.clear()
        value.commented_prefixes.clear()
    if isinstance(value, MergeResult) and value.audit is not None:
        from .merge_audit import PackedDuplicates
        if not isinstance(value.audit.duplicates, PackedDuplicates):
            value.audit.duplicates = PackedDuplicates(value.audit.duplicates)
    if isinstance(value, StatsResult):
        value.duplicate_count = len(value.duplicates)
        value.duplicates = value.duplicates[:500]
    elif isinstance(value, SelfOverlapResult):
        value.formatted_text = format_prefixes(value.prefixes, 'list')
        value.prefixes.clear()
    elif isinstance(value, CheckResult):
        value.containing_count = len(value.containing_networks)
        value.containing_networks = value.containing_networks[:500]
    store = getattr(value, 'store', None)
    if store is None:
        return ('value', value)
    return ('coverage', (value.names, value.volumes, value.common, value.different,
                         store.source_count, store.directory, store.path, store.count,
                         store._rows, store._limit))


def _adopt(payload):
    kind, value = payload
    if kind != 'coverage':
        return value
    from .comparison import CoverageReport
    from .comparison_store import SegmentStore
    names, volumes, common, different, sources, directory, path, count, rows, limit = value
    store = SegmentStore(sources, memory_limit=limit, directory=directory)
    store.path, store.count, store._rows, store._finished = path, count, rows, True
    return CoverageReport(names, volumes, common, different, store)


def _child(connection, cancelled, module, name, args, kwargs):
    value = None
    try:
        fn = getattr(importlib.import_module(module), name)
        if module.endswith(('list_processing', 'comparison')) or name in ('run_exclude', 'run_self_intersect'):
            kwargs['cancelled'] = cancelled.is_set
        if name == 'run_merge':
            kwargs['compact_audit'] = True
        if name == 'run_coverage':
            kwargs['status'] = lambda text: connection.send(('status', text))
        with cancellation_scope(cancelled.is_set):
            value = fn(*args, **kwargs)
        if cancelled.is_set():
            raise ComparisonCancelled()
        with cancellation_scope(cancelled.is_set):
            payload = _prepare(value)
        connection.send(('result', payload))
        # Child owns any spill until the parent has successfully adopted it.
        if connection.recv() == 'accepted':
            store = getattr(value, 'store', None)
            if store is not None:
                store.path = None
                store._rows = []
                store.closed = True
    except ComparisonCancelled:
        connection.send(('cancelled', None))
    except (BrokenPipeError, EOFError):
        pass
    except Exception:
        connection.send(('error', traceback.format_exc()))
    finally:
        store = getattr(value, 'store', None)
        if store is not None and not store.closed:
            store.close()
        connection.close()


class _ChildChannel:
    def __init__(self, accepted, cancelled):
        self.accepted, self.cancelled = accepted, cancelled

    def send(self, value):
        import pickle
        import sys
        pickle.dump(value, sys.stdout.buffer, protocol=5)
        sys.stdout.buffer.flush()

    def recv(self):
        self.accepted.wait()
        return 'accepted' if not self.cancelled.is_set() else 'cancelled'

    def close(self):
        pass


def _entry():
    import io
    import os
    import pickle
    import sys
    import threading
    # Pickle requires exact-size reads (a raw pipe can return short reads).
    # A one-byte buffer supplies those reads without prefetching a Cancel
    # beyond the request. The control thread itself uses only raw os.read.
    source = io.BufferedReader(os.fdopen(os.dup(sys.stdin.fileno()), 'rb', buffering=0), buffer_size=1)
    module, name, args, kwargs = pickle.load(source)
    cancelled, accepted = threading.Event(), threading.Event()
    def control():
        while True:
            # Raw descriptor I/O holds no BufferedReader lock at shutdown.
            command = os.read(source.fileno(), 1)
            if command == b'A':
                accepted.set()
            elif command == b'C':
                cancelled.set()
            elif not command:
                cancelled.set()
                accepted.set()
                return
    threading.Thread(target=control, daemon=True).start()
    _child(_ChildChannel(accepted, cancelled), cancelled, module, name, args, kwargs)


def execute(fn, args, kwargs, is_cancelled, status):
    import os
    import pickle
    import queue
    import subprocess
    import sys
    import threading
    from collections import deque

    options = {k: v for k, v in kwargs.items() if k not in ('cancelled', 'status')}
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    executable = sys.executable
    if os.name == 'nt' and executable.lower().endswith('pythonw.exe'):
        from pathlib import Path
        console_python = Path(executable).with_name('python.exe')
        if console_python.is_file():
            executable = str(console_python)
    process = subprocess.Popen(
        [executable, '-m', __name__], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags,
    )
    messages = queue.Queue()
    errors = deque(maxlen=16)
    def read_output():
        try:
            while True:
                messages.put(pickle.load(process.stdout))
        except EOFError:
            pass
        except Exception:
            messages.put(('error', traceback.format_exc()))
        finally:
            messages.put(('end', None))
    def read_errors():
        while True:
            chunk = process.stderr.read(4096)
            if not chunk:
                return
            errors.append(chunk)
    output_thread = threading.Thread(target=read_output, daemon=True)
    error_thread = threading.Thread(target=read_errors, daemon=True)
    output_thread.start(); error_thread.start()
    result, error, completed, cancel_sent = None, None, False, False
    try:
        pickle.dump((fn.__module__, fn.__name__, args, options), process.stdin, protocol=5)
        process.stdin.flush()
        while True:
            if is_cancelled() and not cancel_sent:
                process.stdin.write(b'C'); process.stdin.flush(); cancel_sent = True
            try:
                kind, payload = messages.get(timeout=.025)
            except queue.Empty:
                continue
            if kind == 'end':
                break
            if kind == 'status':
                status(payload)
            elif kind == 'result':
                result = _adopt(payload)
                process.stdin.write(b'A'); process.stdin.flush()
                completed = True
            elif kind == 'cancelled':
                cancel_sent = True
            elif kind == 'error':
                error = payload
        process.wait()
        if is_cancelled() or cancel_sent:
            raise ComparisonCancelled()
        if error:
            raise RuntimeError(error)
        if not completed or process.returncode:
            detail = b''.join(errors).decode('utf-8', errors='replace')
            raise RuntimeError(f'Computation process exited without a result (code {process.returncode}): {detail}')
        return result
    except BaseException:
        # EOF wakes the control thread, which cooperatively cancels the task
        # and unblocks a child awaiting the adoption acknowledgment.
        process.stdin.close()
        process.stdout.close()
        process.wait()
        store = getattr(result, 'store', None)
        if store is not None:
            store.close()
        raise
    finally:
        process.stdin.close()
        process.wait()
        output_thread.join(); error_thread.join()
        process.stdout.close(); process.stderr.close()


if __name__ == '__main__':
    _entry()
