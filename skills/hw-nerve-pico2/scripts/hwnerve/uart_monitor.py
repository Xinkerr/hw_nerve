# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""Background UART CDC monitor: continuous read, log file, and local control."""
from __future__ import annotations

import json
import os
import queue
import signal
import socket
import threading
import time

from .device import DeviceSession, UART_DEFAULT_PINS, find_uart_com
from .protocol import parse_pin
from .result import CliError, check, make_result

# 监测循环读串口超时（秒）。3 Mbaud 时 512 字节 CDC 缓冲约 1.707 ms 填满。
MONITOR_READ_TIMEOUT_S = 0.001
# 本机控制通道绑定地址，仅接受本机 CLI 请求。
CONTROL_HOST = "127.0.0.1"
# 控制请求等待监测进程应答的默认超时（秒）。
CONTROL_TIMEOUT_S = 2.0
# monitor-stop 等待监测进程退出的超时（秒）。
STOP_WAIT_S = 5.0
# 停止时若 Vendor 正被其它命令占用，重试释放 UART 的次数。
DISABLE_RETRY_COUNT = 10
# 停止时重试释放 UART 的间隔（秒）。
DISABLE_RETRY_INTERVAL_S = 0.2


def default_log_path(port: int) -> str:
    """Return the default log file name for a UART port."""
    return f"uart{int(port)}.log"


def default_status_path(port: int) -> str:
    """Return the default monitor status file path in the current working directory."""
    return os.path.abspath(f"uart{int(port)}.monitor.json")


def pid_alive(pid: int) -> bool:
    """Return True if the given process id is still running."""
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        kernel32 = ctypes.windll.kernel32
        process_query_limited_information = 0x1000
        handle = kernel32.OpenProcess(process_query_limited_information, False, int(pid))
        if handle:
            kernel32.CloseHandle(handle)
            return True
        return False
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def load_status(port: int, *, strict: bool = True) -> dict | None:
    """Load the monitor status file for a UART port, or None if it does not exist."""
    path = default_status_path(port)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as e:
        if strict:
            raise CliError("EIO", f"cannot read monitor status {path}: {e}",
                           {"status_path": path}) from e
        return {"_corrupt": True, "status_path": path}
    if not isinstance(data, dict):
        if strict:
            raise CliError("EPROTOCOL", f"invalid monitor status file: {path}",
                           {"status_path": path})
        return {"_corrupt": True, "status_path": path}
    return data


def write_status(path: str, data: dict) -> None:
    """Atomically write the monitor status JSON file."""
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp_path, path)


def remove_status(port: int) -> None:
    """Remove the monitor status file if it exists."""
    path = default_status_path(port)
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def control_alive(status: dict, timeout_s: float = 0.5) -> bool:
    """Return True if the monitor control port answers a status request."""
    if not status or status.get("_corrupt"):
        return False
    host = status.get("control_host") or CONTROL_HOST
    try:
        control_port = int(status.get("control_port") or 0)
    except (TypeError, ValueError):
        return False
    if control_port <= 0:
        return False
    raw = b'{"cmd":"status"}\n'
    try:
        with socket.create_connection((host, control_port), timeout=timeout_s) as sock:
            sock.settimeout(timeout_s)
            sock.sendall(raw)
            buf = bytearray()
            while b"\n" not in buf:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                buf.extend(chunk)
        reply = json.loads(buf.decode("utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return False
    return bool(isinstance(reply, dict) and reply.get("ok"))


def inspect_monitor(port: int) -> dict:
    """Inspect monitor status for a port: missing, running, or stale leftover."""
    status = load_status(port, strict=False)
    if status is None:
        return {"running": False, "stale": False, "status": None}
    if status.get("_corrupt"):
        return {"running": False, "stale": True, "status": status}
    pid = int(status.get("pid") or 0)
    if pid_alive(pid) and control_alive(status):
        return {"running": True, "stale": False, "status": status}
    return {"running": False, "stale": True, "status": status}


def require_idle_or_raise(port: int) -> None:
    """Raise if a live monitor or leftover status already exists for this port."""
    info = inspect_monitor(port)
    if info["running"]:
        raise CliError("EBUSY", f"uart monitor already running on port {port}",
                       {"port": port, "status": info["status"]})
    if info["stale"]:
        raise CliError("EBUSY",
                       f"stale uart monitor status on port {port}; run uart monitor-stop first",
                       {"port": port, "status": info["status"],
                        "hint": "上次监测异常退出后 UART 脚可能仍被占用"})


def require_running(port: int) -> dict:
    """Return live monitor status, or raise if the monitor is not running."""
    info = inspect_monitor(port)
    if info["stale"]:
        raise CliError("EBUSY",
                       f"stale uart monitor status on port {port}; run uart monitor-stop first",
                       {"port": port, "status": info["status"]})
    if not info["running"]:
        raise CliError("ENOENT", f"uart monitor is not running on port {port}",
                       {"port": port, "status_path": default_status_path(port)})
    return info["status"]


def request_monitor(port: int, payload: dict, timeout_s: float = CONTROL_TIMEOUT_S) -> dict:
    """Send one JSON control request to a running monitor and return its reply."""
    status = require_running(port)
    host = status.get("control_host") or CONTROL_HOST
    control_port = int(status.get("control_port") or 0)
    if control_port <= 0:
        raise CliError("EPROTOCOL", "monitor status missing control_port",
                       {"port": port, "status": status})
    raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
    try:
        with socket.create_connection((host, control_port), timeout=timeout_s) as sock:
            sock.settimeout(timeout_s)
            sock.sendall(raw)
            buf = bytearray()
            while b"\n" not in buf:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                buf.extend(chunk)
    except OSError as e:
        raise CliError("EIO", f"cannot talk to uart monitor on port {port}: {e}",
                       {"port": port, "control_host": host, "control_port": control_port}) from e
    if not buf:
        raise CliError("EIO", f"uart monitor on port {port} closed without a reply",
                       {"port": port})
    try:
        reply = json.loads(buf.decode("utf-8"))
    except json.JSONDecodeError as e:
        raise CliError("EPROTOCOL", f"invalid monitor reply: {e}",
                       {"port": port, "reply": buf.decode("utf-8", errors="replace")}) from e
    if not reply.get("ok"):
        raise CliError(reply.get("code") or "EIO",
                       reply.get("message") or "uart monitor request failed",
                       reply.get("details") or {"port": port})
    return reply


def _serial_module():
    """Import pyserial or raise a CLI error."""
    try:
        import serial
        return serial
    except Exception as e:
        raise CliError("EUNSUPPORTED",
                       "pyserial is required for uart monitor (pip install pyserial)",
                       {"error": str(e)}) from e


def _open_serial(com: str, uart_cfg: dict):
    """Open the CDC COM port used by the monitor."""
    serial = _serial_module()
    bytesize = {5: serial.FIVEBITS, 6: serial.SIXBITS, 7: serial.SEVENBITS, 8: serial.EIGHTBITS}[
        int(uart_cfg["data_bits"])]
    parity = {"none": serial.PARITY_NONE, "even": serial.PARITY_EVEN, "odd": serial.PARITY_ODD}[
        uart_cfg["parity"]]
    stopbits = serial.STOPBITS_ONE if int(uart_cfg["stop_bits"]) == 1 else serial.STOPBITS_TWO
    last_err = None
    for attempt in range(2):
        try:
            return serial.Serial(com, baudrate=int(uart_cfg["actual_baud"]),
                                 bytesize=bytesize, parity=parity, stopbits=stopbits,
                                 timeout=MONITOR_READ_TIMEOUT_S, write_timeout=1.0)
        except serial.SerialException as e:
            last_err = e
            if attempt == 0:
                time.sleep(0.1)
    raise CliError("EIO", f"cannot open {com}: {last_err}", {"com": com})


def _drain_serial(ser) -> None:
    """Discard unread CDC bytes currently sitting in the host serial buffer."""
    waiting = 0
    try:
        waiting = int(getattr(ser, "in_waiting", 0) or 0)
    except Exception:
        waiting = 0
    if waiting > 0:
        ser.read(waiting)
    try:
        ser.reset_input_buffer()
    except Exception:
        pass


def _disable_uart_with_retry(profile, port: int, pins: list[int]) -> None:
    """Disable UART and release pins, retrying if the vendor interface is busy."""
    last_err = None
    for _ in range(DISABLE_RETRY_COUNT):
        try:
            with DeviceSession.open(profile=profile) as sess:
                sess.disable_uart(port, pins)
            return
        except CliError as e:
            last_err = e
            time.sleep(DISABLE_RETRY_INTERVAL_S)
        except Exception as e:
            last_err = e
            time.sleep(DISABLE_RETRY_INTERVAL_S)
    if last_err is not None:
        raise CliError("EIO", f"failed to disable UART{port} after monitor stop: {last_err}",
                       {"port": port, "pins": pins})


class _PendingRequest:
    """One control request waiting for the monitor main thread."""

    def __init__(self, payload: dict):
        """Store the request payload and a reply queue for the control thread."""
        self.payload = payload
        self.done = queue.Queue()
        self.cancelled = False


class _MonitorRuntime:
    """Shared state for the monitor read loop and control thread."""

    def __init__(self, ser, log_file, log_path: str):
        self.ser = ser
        self.log_file = log_file
        self.log_path = log_path
        self.lock = threading.Lock()
        self.requests = queue.Queue()
        self.stop_event = threading.Event()
        self.bytes_written = 0

    def append_bytes(self, chunk: bytes) -> None:
        """Append received UART bytes to the log file and flush immediately."""
        if not chunk:
            return
        self.log_file.write(chunk)
        self.log_file.flush()
        self.bytes_written += len(chunk)

    def clear_log(self) -> None:
        """Drop pending CDC bytes and truncate the log file."""
        _drain_serial(self.ser)
        self.log_file.flush()
        self.log_file.seek(0)
        self.log_file.truncate(0)
        self.log_file.flush()
        self.bytes_written = 0

    def send_bytes(self, payload: bytes) -> int:
        """Write payload bytes to the CDC port."""
        written = self.ser.write(payload)
        self.ser.flush()
        return int(written or 0)


def _handle_control_request(runtime: _MonitorRuntime, payload: dict) -> dict:
    """Execute one control command against the running monitor."""
    cmd = payload.get("cmd")
    if cmd == "status":
        size = 0
        try:
            size = os.path.getsize(runtime.log_path)
        except OSError:
            size = 0
        return {"ok": True, "bytes_written": runtime.bytes_written, "log_size": size,
                "log_path": runtime.log_path}
    if cmd == "clear":
        runtime.clear_log()
        return {"ok": True, "cleared": True, "log_path": runtime.log_path}
    if cmd == "send":
        hex_text = "".join(str(payload.get("hex") or "").split())
        try:
            data = bytes.fromhex(hex_text)
        except ValueError as e:
            return {"ok": False, "code": "EINVAL", "message": f"invalid hex payload: {e}"}
        try:
            written = runtime.send_bytes(data)
        except Exception as e:
            return {"ok": False, "code": "ETIMEDOUT", "message": f"UART write failed: {e}"}
        return {"ok": True, "bytes_sent": written, "hex": data.hex()}
    if cmd == "stop":
        runtime.stop_event.set()
        return {"ok": True, "stopping": True}
    return {"ok": False, "code": "EINVAL", "message": f"unknown monitor command: {cmd!r}"}


def _control_server(runtime: _MonitorRuntime, server: socket.socket) -> None:
    """Accept local control connections and queue requests for the main loop."""
    server.settimeout(0.2)
    while not runtime.stop_event.is_set():
        try:
            conn, _addr = server.accept()
        except socket.timeout:
            continue
        except OSError:
            break
        pending = None
        try:
            conn.settimeout(CONTROL_TIMEOUT_S)
            buf = bytearray()
            while b"\n" not in buf:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                buf.extend(chunk)
            try:
                payload = json.loads(buf.decode("utf-8") or "{}")
            except json.JSONDecodeError as e:
                reply = {"ok": False, "code": "EINVAL", "message": f"invalid JSON: {e}"}
            else:
                if not isinstance(payload, dict):
                    reply = {"ok": False, "code": "EINVAL",
                             "message": "monitor request must be a JSON object"}
                else:
                    try:
                        wait_s = float(payload.get("timeout_s") or CONTROL_TIMEOUT_S)
                    except (TypeError, ValueError):
                        wait_s = CONTROL_TIMEOUT_S
                    if wait_s <= 0:
                        wait_s = CONTROL_TIMEOUT_S
                    conn.settimeout(wait_s)
                    pending = _PendingRequest(payload)
                    runtime.requests.put(pending)
                    try:
                        reply = pending.done.get(timeout=wait_s)
                    except queue.Empty:
                        pending.cancelled = True
                        reply = {"ok": False, "code": "ETIMEDOUT",
                                 "message": "monitor did not handle the request in time"}
            conn.sendall((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))
        except Exception as e:
            if pending is not None:
                pending.cancelled = True
            try:
                err = {"ok": False, "code": "EIO", "message": f"monitor control error: {e}"}
                conn.sendall((json.dumps(err, ensure_ascii=False) + "\n").encode("utf-8"))
            except Exception:
                pass
        finally:
            try:
                conn.close()
            except OSError:
                pass


def _process_pending_requests(runtime: _MonitorRuntime) -> None:
    """Handle queued control requests on the monitor main thread."""
    while True:
        try:
            pending = runtime.requests.get_nowait()
        except queue.Empty:
            return
        if pending.cancelled:
            continue
        with runtime.lock:
            reply = _handle_control_request(runtime, pending.payload)
        pending.done.put(reply)


def _read_available(runtime: _MonitorRuntime) -> None:
    """Read currently available CDC bytes and append them to the log file."""
    chunk = runtime.ser.read(1)
    if not chunk:
        return
    waiting = 0
    try:
        waiting = int(getattr(runtime.ser, "in_waiting", 0) or 0)
    except Exception:
        waiting = 0
    if waiting > 0:
        chunk += runtime.ser.read(waiting)
    runtime.append_bytes(chunk)


def run_monitor(args) -> dict:
    """Configure UART, keep CDC open, and append received bytes until stopped."""
    port = int(args.port)
    require_idle_or_raise(port)
    log_path = os.path.abspath(args.out or default_log_path(port))
    status_path = default_status_path(port)
    tx_pin = None
    rx_pin = None
    try:
        if getattr(args, "tx_pin", None):
            tx_pin = parse_pin(args.tx_pin)
        if getattr(args, "rx_pin", None):
            rx_pin = parse_pin(args.rx_pin)
    except ValueError as e:
        raise CliError("EINVAL", str(e)) from e

    sess = DeviceSession.open(profile=getattr(args, "profile", None))
    cfg = None
    pins = None
    ser = None
    log_file = None
    server = None
    control_thread = None
    runtime = None
    started = False
    try:
        cfg = sess.configure_uart(port, args.baud, data_bits=args.data_bits,
                                  parity=args.parity, stop_bits=args.stop_bits,
                                  tx_pin=tx_pin, rx_pin=rx_pin)
        pins = list(cfg.pop("pins"))
        com = args.com or find_uart_com(port)[0]
        ser = _open_serial(com, cfg)
        log_dir = os.path.dirname(log_path)
        if log_dir:
            os.makedirs(log_dir, exist_ok=True)
        log_file = open(log_path, "a+b")
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((CONTROL_HOST, 0))
        server.listen(4)
        control_port = int(server.getsockname()[1])
        runtime = _MonitorRuntime(ser, log_file, log_path)
        status = {
            "port": port,
            "pid": os.getpid(),
            "log_path": log_path,
            "status_path": status_path,
            "control_host": CONTROL_HOST,
            "control_port": control_port,
            "com": com,
            "baud": cfg.get("baud"),
            "actual_baud": cfg.get("actual_baud"),
            "tx_pin": cfg.get("tx_pin"),
            "rx_pin": cfg.get("rx_pin"),
            "pins": pins,
            "data_bits": cfg.get("data_bits"),
            "parity": cfg.get("parity"),
            "stop_bits": cfg.get("stop_bits"),
        }
        write_status(status_path, status)
        started = True
        sess.close()
        sess = None

        def _on_signal(_signum, _frame):
            runtime.stop_event.set()

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, _on_signal)
            except (ValueError, OSError):
                pass

        control_thread = threading.Thread(target=_control_server, args=(runtime, server),
                                          daemon=True)
        control_thread.start()
        while not runtime.stop_event.is_set():
            _process_pending_requests(runtime)
            with runtime.lock:
                _read_available(runtime)
        _process_pending_requests(runtime)
    finally:
        if runtime is not None:
            runtime.stop_event.set()
        if server is not None:
            try:
                server.close()
            except OSError:
                pass
        if control_thread is not None:
            control_thread.join(timeout=1.0)
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass
        if log_file is not None:
            try:
                log_file.close()
            except Exception:
                pass
        if sess is not None:
            try:
                if pins is not None:
                    sess.disable_uart(port, pins)
            finally:
                sess.close()
        elif started and pins is not None:
            _disable_uart_with_retry(getattr(args, "profile", None), port, pins)
        if started:
            remove_status(port)

    data = {"port": port, "log_path": log_path, "status_path": status_path,
            "bytes_written": 0 if runtime is None else runtime.bytes_written,
            "stopped": True}
    return make_result("uart", data=data)


def cmd_monitor_status(port: int) -> dict:
    """Return whether a UART monitor is running and where its log file is."""
    info = inspect_monitor(port)
    status = info["status"] or {}
    log_path = status.get("log_path") or os.path.abspath(default_log_path(port))
    log_size = 0
    if os.path.isfile(log_path):
        log_size = os.path.getsize(log_path)
    data = {
        "port": port,
        "running": bool(info["running"]),
        "stale": bool(info["stale"]),
        "log_path": log_path,
        "log_size": log_size,
        "status_path": default_status_path(port),
        "status": status or None,
    }
    return make_result("uart", data=data)


def cmd_monitor_clear(port: int) -> dict:
    """Ask the running monitor to discard pending bytes and truncate the log file."""
    reply = request_monitor(port, {"cmd": "clear"})
    data = {"port": port, "cleared": True, "log_path": reply.get("log_path")}
    return make_result("uart", data=data)


def cmd_monitor_stop(port: int, profile=None) -> dict:
    """Stop a live monitor, or clean leftover UART state after a crash."""
    info = inspect_monitor(port)
    if info["running"]:
        try:
            request_monitor(port, {"cmd": "stop"}, timeout_s=CONTROL_TIMEOUT_S)
        except CliError:
            leftover = inspect_monitor(port)
            if leftover["running"]:
                raise
            if leftover["stale"] or leftover["status"] is not None:
                return _cleanup_stale_monitor(port, leftover["status"], profile)
            data = {"port": port, "stopped": True, "cleaned_stale": False}
            return make_result("uart", data=data)
        deadline = time.monotonic() + STOP_WAIT_S
        while time.monotonic() < deadline:
            if not inspect_monitor(port)["running"] and not inspect_monitor(port)["stale"]:
                break
            if not pid_alive(int((info["status"] or {}).get("pid") or 0)):
                break
            time.sleep(0.05)
        leftover = inspect_monitor(port)
        if leftover["running"]:
            raise CliError("ETIMEDOUT", f"uart monitor on port {port} did not stop",
                           {"port": port, "status": leftover["status"]})
        if leftover["stale"]:
            return _cleanup_stale_monitor(port, leftover["status"], profile)
        data = {"port": port, "stopped": True, "cleaned_stale": False}
        return make_result("uart", data=data)
    if info["stale"]:
        return _cleanup_stale_monitor(port, info["status"], profile)
    raise CliError("ENOENT", f"uart monitor is not running on port {port}",
                   {"port": port, "status_path": default_status_path(port)})


def _cleanup_stale_monitor(port: int, status: dict | None, profile=None) -> dict:
    """Disable UART left enabled by a crashed monitor and remove the status file."""
    status = status or {}
    pins = None if status.get("_corrupt") else status.get("pins")
    if not pins:
        defaults = UART_DEFAULT_PINS[port]
        pins = [int(status.get("tx_pin") or defaults["tx"]),
                int(status.get("rx_pin") or defaults["rx"])]
    _disable_uart_with_retry(profile, port, [int(p) for p in pins])
    remove_status(port)
    data = {"port": port, "stopped": True, "cleaned_stale": True,
            "log_path": status.get("log_path")}
    return make_result("uart", data=data)


def send_via_monitor(port: int, payload: bytes, timeout_ms: int) -> dict:
    """Send UART bytes through the running monitor so the CDC port stays exclusive."""
    timeout_s = max(CONTROL_TIMEOUT_S, timeout_ms / 1000.0)
    reply = request_monitor(port, {"cmd": "send", "hex": payload.hex(), "timeout_s": timeout_s},
                            timeout_s=timeout_s)
    status = require_running(port)
    written = int(reply.get("bytes_sent") or 0)
    data = {
        "port": port,
        "com": status.get("com"),
        "uart": {
            "port": port,
            "tx_pin": status.get("tx_pin"),
            "rx_pin": status.get("rx_pin"),
            "actual_baud": status.get("actual_baud"),
            "baud": status.get("baud"),
            "data_bits": status.get("data_bits"),
            "parity": status.get("parity"),
            "stop_bits": status.get("stop_bits"),
        },
        "bytes_sent": written,
        "hex": payload.hex(),
        "text": payload.decode("utf-8", errors="replace"),
        "kept": True,
        "via_monitor": True,
        "log_path": status.get("log_path"),
    }
    if written != len(payload):
        checks = [check("write_complete", False, expected=len(payload), actual=written,
                        message="serial write was incomplete")]
    else:
        checks = [check("write_complete", True, expected=len(payload), actual=written)]
    return make_result("uart", data=data, checks=checks)


def reject_read_if_monitoring(port: int) -> None:
    """Reject uart read while a monitor owns the CDC port."""
    info = inspect_monitor(port)
    if info["running"]:
        status = info["status"] or {}
        raise CliError("EBUSY",
                       "uart monitor is running; read the log file instead of uart read",
                       {"port": port, "log_path": status.get("log_path"),
                        "status_path": default_status_path(port)})
    if info["stale"]:
        raise CliError("EBUSY",
                       f"stale uart monitor status on port {port}; run uart monitor-stop first",
                       {"port": port, "status": info["status"]})
