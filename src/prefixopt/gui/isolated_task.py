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
                         store.export_state()))


def _adopt(payload):
    kind, value = payload
    if kind != 'coverage':
        return value
    from .comparison import CoverageReport
    from .comparison_store import SegmentStore
    names, volumes, common, different, state = value
    store = SegmentStore.adopt_state(state)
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
                store.release_ownership()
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


# Workers use an authenticated loopback channel, not stdin/stdout: Windows
# windowed executables have no usable standard streams. No user data is staged.
WORKER_FLAG = '--prefixopt-worker'
CANCEL_GRACE_SECONDS = 1.0
SHUTDOWN_SECONDS = 2.0
STARTUP_SECONDS = 30.0
_TOKEN_ENV = 'PREFIXOPT_WORKER_TOKEN'


class _ChildChannel:
    def __init__(self, stream, accepted, cancelled):
        self.stream = stream
        self.accepted, self.cancelled = accepted, cancelled

    def send(self, value):
        import pickle
        pickle.dump(value, self.stream, protocol=5)
        self.stream.flush()

    def recv(self):
        self.accepted.wait()
        return 'accepted' if not self.cancelled.is_set() else 'cancelled'

    def close(self):
        pass


def _entry(port):
    import os
    import pickle
    import socket
    import threading
    token = bytes.fromhex(os.environ.pop(_TOKEN_ENV))
    with socket.create_connection(('127.0.0.1', int(port)), timeout=STARTUP_SECONDS) as connection:
        connection.settimeout(None)
        connection.sendall(token)
        # No read-ahead: the control reader takes over the same socket after
        # the exact request has been deserialized.
        source = connection.makefile('rb', buffering=0)
        import io
        request = io.BufferedReader(source, buffer_size=1)
        module, name, args, kwargs = pickle.load(request)
        cancelled, accepted = threading.Event(), threading.Event()

        def control():
            try:
                while True:
                    command = connection.recv(1)
                    if command == b'A':
                        accepted.set()
                    elif command == b'C':
                        cancelled.set()
                    elif not command:
                        break
            except OSError:
                pass
            finally:
                cancelled.set()
                accepted.set()

        threading.Thread(target=control, daemon=True).start()
        with connection.makefile('wb') as output:
            _child(_ChildChannel(output, accepted, cancelled), cancelled, module, name, args, kwargs)


def worker_command(port):
    """Dispatch supported both by Python and our frozen GUI entry point."""
    import os
    import sys
    from pathlib import Path
    executable = sys.executable
    if getattr(sys, 'frozen', False):
        return [executable, WORKER_FLAG, str(port)]
    if os.name == 'nt' and executable.lower().endswith('pythonw.exe'):
        console_python = Path(executable).with_name('python.exe')
        if console_python.is_file():
            executable = str(console_python)
    return [executable, '-m', 'prefixopt.gui.isolated_task', WORKER_FLAG, str(port)]


def dispatch_worker(argv=None):
    import sys
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == WORKER_FLAG:
        if len(argv) != 2:
            raise ValueError('Worker requires one port')
        _entry(int(argv[1]))
        return True
    return False


def execute(fn, args, kwargs, is_cancelled, status):
    import hmac
    import os
    import pickle
    import queue
    import secrets
    import shutil
    import socket
    import subprocess
    import tempfile
    import threading
    import time

    if is_cancelled():
        raise ComparisonCancelled()
    options = {k: v for k, v in kwargs.items() if k not in ('cancelled', 'status')}
    task_directory = None
    # The parent owns this directory even if an unresponsive child is killed.
    if fn.__name__ == 'run_coverage':
        from ..data.storage import comparison_directory
        task_directory = tempfile.mkdtemp(prefix='.prefixopt-task-',
                                         dir=options.get('directory') or comparison_directory())
        options['directory'] = task_directory
    token = secrets.token_bytes(32)
    environment = os.environ.copy()
    environment[_TOKEN_ENV] = token.hex()
    messages = queue.Queue()
    sent = threading.Event()
    process = connection = None
    streams, threads = [], []
    result = None
    success = False
    cancel_at = None

    def check_cancel():
        nonlocal cancel_at
        if is_cancelled():
            if cancel_at is None:
                cancel_at = time.monotonic()
            if time.monotonic() - cancel_at >= CANCEL_GRACE_SECONDS:
                raise ComparisonCancelled()
        return cancel_at is not None

    try:
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen(1)
            listener.settimeout(.05)
            flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
            process = subprocess.Popen(worker_command(listener.getsockname()[1]),
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, creationflags=flags, env=environment,
                                       start_new_session=os.name != 'nt')
            started = time.monotonic()
            while connection is None:
                check_cancel()
                if process.poll() is not None:
                    raise RuntimeError(f'Worker exited during startup (code {process.returncode})')
                if time.monotonic() - started > STARTUP_SECONDS:
                    raise TimeoutError('Worker startup timed out')
                try:
                    candidate, _ = listener.accept()
                except socket.timeout:
                    continue
                candidate.settimeout(.2)
                try:
                    received = bytearray()
                    while len(received) < len(token):
                        part = candidate.recv(len(token) - len(received))
                        if not part:
                            break
                        received.extend(part)
                    authenticated = hmac.compare_digest(received, token)
                except OSError:
                    authenticated = False
                if not authenticated:
                    candidate.close()
                    continue
                candidate.settimeout(None)
                connection = candidate
        incoming = connection.makefile('rb')
        outgoing = connection.makefile('wb')
        streams.extend((incoming, outgoing))

        def read_output():
            try:
                while True:
                    messages.put(pickle.load(incoming))
            except EOFError:
                pass
            except Exception:
                messages.put(('error', traceback.format_exc()))
            finally:
                messages.put(('end', None))

        def write_request():
            try:
                pickle.dump((fn.__module__, fn.__name__, args, options), outgoing, protocol=5)
                outgoing.flush()
            except Exception:
                messages.put(('error', traceback.format_exc()))
            finally:
                sent.set()

        for target in (read_output, write_request):
            thread = threading.Thread(target=target, daemon=True)
            thread.start()
            threads.append(thread)
        completed = cancel_sent = False
        while True:
            cancelling = check_cancel()
            # Never interleave a control byte with a serialized request. If
            # writing is blocked, the grace deadline still terminates the child.
            if cancelling and sent.is_set() and not cancel_sent:
                connection.sendall(b'C')
                cancel_sent = True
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
                if task_directory is not None:
                    result.store.own_directory(task_directory)
                connection.sendall(b'A')
                completed = True
            elif kind == 'cancelled':
                raise ComparisonCancelled()
            elif kind == 'error':
                raise RuntimeError(payload)
        if is_cancelled() or cancel_at is not None:
            raise ComparisonCancelled()
        process.wait(timeout=SHUTDOWN_SECONDS)
        if not completed or process.returncode:
            raise RuntimeError(f'Computation process exited without a result (code {process.returncode})')
        success = True
        return result
    finally:
        if connection is not None:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        if process is not None and process.poll() is None:
            # Onefile bootloaders may have their own child process. Stop the
            # whole owned process tree, not only the outer executable.
            if os.name == 'nt':
                taskkill = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'),
                                        'System32', 'taskkill.exe')
                try:
                    subprocess.run([taskkill, '/PID', str(process.pid), '/T', '/F'],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   timeout=SHUTDOWN_SECONDS, check=False,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
                except (OSError, subprocess.TimeoutExpired):
                    process.kill()
            else:
                import signal
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            try:
                process.wait(timeout=SHUTDOWN_SECONDS)
            except subprocess.TimeoutExpired:
                if os.name != 'nt':
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    process.kill()
                process.wait(timeout=SHUTDOWN_SECONDS)
        for thread in threads:
            thread.join(timeout=SHUTDOWN_SECONDS)
        for stream in streams:
            stream.close()
        if connection is not None:
            connection.close()
        if not success:
            store = getattr(result, 'store', None)
            if store is not None:
                store.close()
            if task_directory is not None:
                shutil.rmtree(task_directory)


if __name__ == '__main__':
    if not dispatch_worker():
        raise SystemExit('Use the worker dispatch flag')
