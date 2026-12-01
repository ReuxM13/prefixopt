"""Spawn-only, Qt-free computation workers; no source/result staging files.

The GUI QThread owns/join the process and transports messages through an authenticated local socket.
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
            # Final protocol record confirms adoption/ownership handoff. Never
            # use socket EOF as a completion signal (Windows may report RST).
            connection.send(('done', None))
        else:
            raise ComparisonCancelled()
    except ComparisonCancelled:
        connection.send(('cancelled', None))
    except (BrokenPipeError, ConnectionResetError, EOFError):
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


def _read_control(connection, accepted, cancelled):
    """One terminal command: ACK means computation/handoff is already over.

    Never wait for another recv after ACK. In particular, Windows shutdown
    need not interrupt a recv running in another thread promptly.
    """
    try:
        command = connection.recv(1)
    except OSError:
        command = b''
    if command != b'A':
        cancelled.set()
    accepted.set()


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

        controller = threading.Thread(target=_read_control,
                                      args=(connection, accepted, cancelled), daemon=True)
        controller.start()
        try:
            with connection.makefile('wb') as output:
                _child(_ChildChannel(output, accepted, cancelled), cancelled, module, name, args, kwargs)
        finally:
            # Do not let interpreter teardown close a socket while the daemon
            # control thread is still blocked in recv (notably on Windows).
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            controller.join(timeout=SHUTDOWN_SECONDS)
            request.close()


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
    import threading
    import time

    if is_cancelled():
        raise ComparisonCancelled()
    options = {k: v for k, v in kwargs.items() if k not in ('cancelled', 'status')}
    task_directory = None
    # Reserve only a NAME. The child creates the private directory lazily,
    # only when its SegmentStore actually exceeds the in-memory limit.
    # Parent knows the path in advance so a killed child cannot orphan a spill.
    if fn.__name__ == 'run_coverage':
        from pathlib import Path
        from ..data.storage import comparison_directory
        base = options.get('directory')
        base = Path(base) if base is not None else comparison_directory(create=False)
        task_directory = base / ('.prefixopt-task-' + secrets.token_hex(16))
        options['directory'] = task_directory
    token = secrets.token_bytes(32)
    environment = os.environ.copy()
    environment[_TOKEN_ENV] = token.hex()
    environment['PYTHONIOENCODING'] = 'utf-8'
    messages = queue.Queue()
    sent = threading.Event()
    process = connection = None
    streams, threads = [], []
    stderr_tail = bytearray()
    stderr_lock = threading.Lock()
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

    def capture_stderr():
        try:
            while True:
                chunk = process.stderr.read(4096)
                if not chunk:
                    break
                with stderr_lock:
                    stderr_tail.extend(chunk)
                    del stderr_tail[:-65_536]
        except OSError:
            pass

    def worker_failure(message, detail=''):
        # Give a disconnecting process a short, bounded chance to expose its
        # real exit code. Keep only a bounded in-RAM stderr tail; no log/temp
        # file and no risk of a child blocked on a full stderr pipe.
        try:
            process.wait(timeout=.2)
        except subprocess.TimeoutExpired:
            pass
        if process.poll() is not None:
            stderr_reader.join(timeout=.2)
        with stderr_lock:
            diagnostics = bytes(stderr_tail).decode('utf-8', errors='replace').strip()
        text = f'{message} (worker exit code: {process.poll()}).'
        if detail:
            text += '\n' + detail
        if diagnostics:
            text += '\nWorker stderr (last 64 KiB):\n' + diagnostics
        return RuntimeError(text)

    def send_control(command):
        try:
            connection.sendall(command)
        except OSError:
            if is_cancelled() or cancel_at is not None:
                raise ComparisonCancelled() from None
            raise worker_failure('Worker disconnected before acknowledging completion',
                                 traceback.format_exc()) from None

    try:
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen(1)
            listener.settimeout(.05)
            flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
            process = subprocess.Popen(worker_command(listener.getsockname()[1]),
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.PIPE, creationflags=flags, env=environment,
                                       start_new_session=os.name != 'nt')
            streams.append(process.stderr)
            stderr_reader = threading.Thread(target=capture_stderr, daemon=True)
            stderr_reader.start()
            threads.append(stderr_reader)
            started = time.monotonic()
            while connection is None:
                check_cancel()
                if process.poll() is not None:
                    raise worker_failure('Worker exited during startup')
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
                    kind, payload = pickle.load(incoming)
                    if kind not in ('status', 'result', 'done', 'cancelled', 'error'):
                        raise ValueError(f'Unknown worker message: {kind!r}')
                    messages.put((kind, payload))
                    if kind in ('done', 'cancelled', 'error'):
                        # A terminal record, not socket EOF, ends the stream.
                        # Never issue another recv after successful completion.
                        return
            except Exception:
                messages.put(('transport_error', traceback.format_exc()))
            finally:
                messages.put(('end', None))

        def write_request():
            try:
                pickle.dump((fn.__module__, fn.__name__, args, options), outgoing, protocol=5)
                outgoing.flush()
            except Exception:
                messages.put(('transport_error', traceback.format_exc()))
            finally:
                sent.set()

        for target in (read_output, write_request):
            thread = threading.Thread(target=target, daemon=True)
            thread.start()
            threads.append(thread)
        completed = finished = cancel_sent = False
        while True:
            cancelling = check_cancel()
            # Never interleave a control byte with a serialized request. If
            # writing is blocked, the grace deadline still terminates the child.
            if cancelling and sent.is_set() and not cancel_sent:
                send_control(b'C')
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
                if completed:
                    raise RuntimeError('Worker sent a duplicate result')
                result = _adopt(payload)
                if task_directory is not None:
                    result.store.own_directory(task_directory)
                send_control(b'A')
                completed = True
            elif kind == 'done':
                if not completed:
                    raise RuntimeError('Worker completed without transferring a result')
                finished = True
                break
            elif kind == 'cancelled':
                raise ComparisonCancelled()
            elif kind == 'transport_error':
                if is_cancelled() or cancel_at is not None:
                    raise ComparisonCancelled()
                raise worker_failure('Worker connection failed before confirmed completion; no result accepted', payload)
            elif kind == 'error':
                raise RuntimeError(payload)
        if is_cancelled() or cancel_at is not None:
            raise ComparisonCancelled()
        if not completed or not finished:
            raise worker_failure('Computation process exited without confirmed completion')
        try:
            process.wait(timeout=SHUTDOWN_SECONDS)
        except subprocess.TimeoutExpired:
            # done is sent only AFTER computation, full serialization and the
            # child's release of spill ownership. A stuck interpreter/onefile
            # teardown must not discard that already adopted result. finally
            # still stops and joins the owned process tree before we return.
            import logging
            logging.getLogger(__name__).warning(
                'Worker %s confirmed its result but delayed exit; stopping owned process tree', process.pid)
        else:
            if process.returncode:
                raise worker_failure('Computation process exited abnormally after completion')
        if is_cancelled() or cancel_at is not None:
            raise ComparisonCancelled()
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
                try:
                    shutil.rmtree(task_directory)
                except (FileNotFoundError, NotADirectoryError):
                    pass  # RAM-only task, or store.close() already removed it.


if __name__ == '__main__':
    if not dispatch_worker():
        raise SystemExit('Use the worker dispatch flag')
