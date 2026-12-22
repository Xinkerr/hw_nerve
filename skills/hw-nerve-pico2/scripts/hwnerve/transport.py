# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""Cross-platform USB transports for HW Nerve.

Backends (same FrameClient API):
- Windows: WinUSB via ctypes (built-in, no third-party dependency, MS OS 2.0 WCID).
- Linux/macOS: libusb via optional ``pyusb`` (``pip install pyusb``; Linux needs
  access to the USB device, e.g. a udev rule).

Environment override: ``HW_NERVE_USB_BACKEND=winusb|libusb``.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import struct
import time
import uuid

from .protocol import (
    FLAG_RESPONSE, FLAG_EVENT,
    EP_CMD_OUT, EP_DATA_OUT, EP_RESP_IN, EP_STREAM_IN,
    FrameParser, encode_frame,
)

USB_VID = 0x1209
USB_PID = 0x0002
USB_SERIAL_ENV = "HW_NERVE_USB_SERIAL"

INTERFACE_GUID = "{A7E3C1D2-5B4F-4E6A-9C8D-1F2E3D4C5B6A}"
PIPE_TRANSFER_TIMEOUT = 0x03
ERROR_SEM_TIMEOUT = 121

_IS_WINDOWS = os.name == "nt"


class UnsupportedPlatformError(RuntimeError):
    pass


class DeviceNotFoundError(RuntimeError):
    pass


# ================================================================ common frame client

class FrameClient:
    """Protocol framing shared by all USB backends."""

    def __init__(self) -> None:
        self.path: str | None = None
        self._seq = 0
        self._parsers = {EP_RESP_IN: FrameParser(), EP_STREAM_IN: FrameParser()}
        self.events: list[dict] = []

    # Backends implement these:
    def write(self, ep: int, data: bytes) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    def read_some(self, ep: int, maxlen: int = 4096,
                  timeout_ms: int | None = None) -> bytes:  # pragma: no cover
        raise NotImplementedError

    def close(self) -> None:  # pragma: no cover - abstract
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def pump(self, ep: int, timeout_ms: int = 10) -> list[dict]:
        data = self.read_some(ep, 4096, timeout_ms)
        if data:
            return self._parsers[ep].feed(data)
        return []

    def send_frame(self, typ: int, payload: bytes = b"", ep: int = EP_CMD_OUT,
                   flags: int = 0, seq: int | None = None) -> int:
        if seq is None:
            self._seq = (self._seq + 1) & 0xFFFF
            seq = self._seq
        frame = encode_frame(typ, flags, seq, payload)
        self.write(ep, frame)
        return seq

    def request(self, typ: int, payload: bytes = b"", ep: int = EP_CMD_OUT,
                timeout: float = 1.0):
        """Send a request and wait for the matching response.

        Returns (status, body_without_status, frame).
        """
        seq = self.send_frame(typ, payload, ep=ep)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for f in self.pump(EP_RESP_IN, 20):
                if f["flags"] & FLAG_EVENT:
                    self.events.append(f)
                    continue
                if (f["flags"] & FLAG_RESPONSE) and f["seq"] == seq and f["type"] == typ:
                    p = f["payload"]
                    status = struct.unpack_from("<H", p, 0)[0] if len(p) >= 2 else None
                    return status, p[2:], f
                self.events.append(f)
        raise TimeoutError(f"no response for type {typ:#x} seq {seq}")

    def poll_ctrl(self, timeout_ms: int = 20) -> list[dict]:
        return self.pump(EP_RESP_IN, timeout_ms)

    def poll_stream(self, timeout_ms: int = 20) -> list[dict]:
        return self.pump(EP_STREAM_IN, timeout_ms)

    def drain_events(self, timeout: float = 0.05) -> list[dict]:
        self.poll_ctrl(max(1, int(timeout * 1000)))
        out = self.events
        self.events = []
        return out

    def enter_bootsel(self, timeout: float = 0.5):
        try:
            st, _, _ = self.request(0x05, b"", timeout=timeout)
            return st
        except TimeoutError:
            return None


# ================================================================ Windows WinUSB

if _IS_WINDOWS:
    setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    winusb = ctypes.WinDLL("winusb", use_last_error=True)

    HANDLE = ctypes.c_void_p
    PVOID = ctypes.c_void_p

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD),
                    ("Data4", ctypes.c_ubyte * 8)]

    class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("InterfaceClassGuid", GUID),
                    ("Flags", wt.DWORD), ("Reserved", PVOID)]

    setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), wt.LPCWSTR, wt.HWND, wt.DWORD]
    setupapi.SetupDiGetClassDevsW.restype = PVOID
    setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
        PVOID, PVOID, ctypes.POINTER(GUID), wt.DWORD, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA)]
    setupapi.SetupDiEnumDeviceInterfaces.restype = wt.BOOL
    setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
        PVOID, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA), PVOID, wt.DWORD,
        ctypes.POINTER(wt.DWORD), PVOID]
    setupapi.SetupDiGetDeviceInterfaceDetailW.restype = wt.BOOL
    setupapi.SetupDiDestroyDeviceInfoList.argtypes = [PVOID]

    kernel32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, PVOID, wt.DWORD, wt.DWORD, HANDLE]
    kernel32.CreateFileW.restype = HANDLE
    kernel32.CloseHandle.argtypes = [HANDLE]
    kernel32.CloseHandle.restype = wt.BOOL

    winusb.WinUsb_Initialize.argtypes = [HANDLE, ctypes.POINTER(HANDLE)]
    winusb.WinUsb_Initialize.restype = wt.BOOL
    winusb.WinUsb_Free.argtypes = [HANDLE]
    winusb.WinUsb_Free.restype = wt.BOOL
    winusb.WinUsb_WritePipe.argtypes = [
        HANDLE, ctypes.c_ubyte, PVOID, wt.ULONG, ctypes.POINTER(wt.ULONG), PVOID]
    winusb.WinUsb_WritePipe.restype = wt.BOOL
    winusb.WinUsb_ReadPipe.argtypes = [
        HANDLE, ctypes.c_ubyte, PVOID, wt.ULONG, ctypes.POINTER(wt.ULONG), PVOID]
    winusb.WinUsb_ReadPipe.restype = wt.BOOL
    winusb.WinUsb_SetPipePolicy.argtypes = [HANDLE, ctypes.c_ubyte, wt.ULONG, wt.ULONG, PVOID]
    winusb.WinUsb_SetPipePolicy.restype = wt.BOOL


def _guid(s: str):
    return GUID.from_buffer_copy(uuid.UUID(s).bytes_le)


def find_windows_interface_path(guid: str = INTERFACE_GUID):
    if not _IS_WINDOWS:
        return None
    g = _guid(guid)
    h = setupapi.SetupDiGetClassDevsW(ctypes.byref(g), None, None, 0x12)
    if not h or h == ctypes.c_void_p(-1).value:
        return None
    found = None
    try:
        i = 0
        while True:
            did = SP_DEVICE_INTERFACE_DATA()
            did.cbSize = ctypes.sizeof(did)
            if not setupapi.SetupDiEnumDeviceInterfaces(h, None, ctypes.byref(g), i, ctypes.byref(did)):
                break
            i += 1
            req = wt.DWORD(0)
            setupapi.SetupDiGetDeviceInterfaceDetailW(
                h, ctypes.byref(did), None, 0, ctypes.byref(req), None)
            buf = ctypes.create_string_buffer(req.value)
            ctypes.c_uint32.from_buffer(buf, 0).value = 8
            if setupapi.SetupDiGetDeviceInterfaceDetailW(
                    h, ctypes.byref(did), buf, req.value, ctypes.byref(req), None):
                found = ctypes.wstring_at(ctypes.addressof(buf) + 4)
                break
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(h)
    return found


class WinUsbClient(FrameClient):
    """Windows WinUSB backend (built-in ctypes, no third-party dependency)."""

    def __init__(self, path: str | None = None):
        if not _IS_WINDOWS:
            raise UnsupportedPlatformError("WinUSB backend is only available on Windows")
        super().__init__()
        self.path = path or find_windows_interface_path()
        if not self.path:
            raise DeviceNotFoundError(
                "HW Nerve WinUSB interface not found (is firmware running?)")
        # WinUsb_Initialize requires FILE_FLAG_OVERLAPPED.
        self._file = kernel32.CreateFileW(self.path, 0xC0000000, 0x3, None, 3, 0x40000080, None)
        if self._file in (None, HANDLE(-1).value, 0xFFFFFFFFFFFFFFFF):
            raise OSError(ctypes.get_last_error(), "CreateFile failed for " + self.path)
        self._usb = HANDLE()
        if not winusb.WinUsb_Initialize(self._file, ctypes.byref(self._usb)):
            err = ctypes.get_last_error()
            kernel32.CloseHandle(self._file)
            raise OSError(err, "WinUsb_Initialize failed")
        self._timeouts: dict[int, int] = {}
        for pipe in (EP_RESP_IN, EP_STREAM_IN):
            self._set_timeout(pipe, 250)

    def close(self) -> None:
        if getattr(self, "_usb", None):
            winusb.WinUsb_Free(self._usb)
            self._usb = None
        if getattr(self, "_file", None):
            kernel32.CloseHandle(self._file)
            self._file = None

    def _set_timeout(self, pipe: int, ms: int) -> None:
        ms = max(1, int(ms))
        if self._timeouts.get(pipe) == ms:
            return
        val = wt.ULONG(ms)
        winusb.WinUsb_SetPipePolicy(
            self._usb, pipe, PIPE_TRANSFER_TIMEOUT, ctypes.sizeof(val), ctypes.byref(val))
        self._timeouts[pipe] = ms

    def write(self, ep: int, data: bytes) -> None:
        if ep in (EP_CMD_OUT, EP_DATA_OUT):
            self._set_timeout(ep, 1000)
        buf = ctypes.create_string_buffer(data, len(data))
        off = 0
        while off < len(data):
            n = wt.ULONG(0)
            chunk = ctypes.cast(ctypes.byref(buf, off), PVOID)
            ok = winusb.WinUsb_WritePipe(self._usb, ep, chunk, len(data) - off, ctypes.byref(n), None)
            if not ok:
                raise OSError(ctypes.get_last_error(), f"WinUsb_WritePipe({ep:#x}) failed")
            if n.value == 0:
                raise OSError("WinUsb_WritePipe wrote 0 bytes")
            off += n.value

    def read_some(self, ep: int, maxlen: int = 4096, timeout_ms: int | None = None) -> bytes:
        if timeout_ms is not None:
            self._set_timeout(ep, timeout_ms)
        buf = ctypes.create_string_buffer(maxlen)
        n = wt.ULONG(0)
        ok = winusb.WinUsb_ReadPipe(self._usb, ep, buf, maxlen, ctypes.byref(n), None)
        if not ok:
            err = ctypes.get_last_error()
            if err == ERROR_SEM_TIMEOUT:
                return b""
            raise OSError(err, f"WinUsb_ReadPipe({ep:#x}) failed")
        return buf.raw[:n.value]


# ================================================================ Linux/macOS libusb (pyusb)

class LibusbClient(FrameClient):
    """Linux/macOS backend using pyusb (libusb-1.0) on vendor interface 0."""

    def __init__(self, serial: str | None = None):
        try:
            import usb.core
            import usb.util
        except Exception as e:
            raise UnsupportedPlatformError(
                "pyusb is required on Linux/macOS (pip install pyusb); "
                "on Linux also grant access to VID 1209 PID 0002") from e
        super().__init__()
        self._core = usb.core
        self._util = usb.util
        found = list(usb.core.find(find_all=True, idVendor=USB_VID, idProduct=USB_PID) or [])
        serial = serial or os.environ.get(USB_SERIAL_ENV) or None
        if serial:
            found = [d for d in found if str(getattr(d, "serial_number", "") or "") == serial]
        if not found:
            raise DeviceNotFoundError(
                f"HW Nerve USB device {USB_VID:04x}:{USB_PID:04x} not found"
                + (f" (serial {serial})" if serial else ""))
        dev = found[0]
        self._dev = dev
        self.path = (f"usb:{USB_VID:04x}:{USB_PID:04x}"
                     f"@{getattr(dev, 'bus', '?')}:{getattr(dev, 'address', '?')}")
        if getattr(dev, "is_kernel_driver_active", None):
            try:
                if dev.is_kernel_driver_active(0):
                    dev.detach_kernel_driver(0)
            except Exception:
                pass
        try:
            try:
                dev.set_configuration()
            except Exception:
                pass  # already configured
            self._util.claim_interface(dev, 0)
        except Exception as e:
            raise RuntimeError(f"failed to claim HW Nerve vendor interface: {e}") from e

    def close(self) -> None:
        dev = getattr(self, "_dev", None)
        if dev is None:
            return
        self._dev = None
        try:
            self._util.release_interface(dev, 0)
        except Exception:
            pass
        try:
            self._util.dispose_resources(dev)
        except Exception:
            pass

    @staticmethod
    def _is_timeout_error(e: Exception) -> bool:
        if "timeout" in type(e).__name__.lower():
            return True
        if getattr(e, "errno", None) in (60, 110, 10060):
            return True
        msg = str(e).lower()
        return "timed out" in msg or "timeout" in msg

    def write(self, ep: int, data: bytes) -> None:
        dev = self._dev
        if dev is None:
            raise OSError("USB device is closed")
        off = 0
        while off < len(data):
            try:
                written = dev.write(ep, data[off:], timeout=1000)
            except Exception as e:
                raise OSError(f"USB write(0x{ep:02x}) failed: {e}") from e
            if not written:
                raise OSError(f"USB write(0x{ep:02x}) wrote 0 bytes")
            off += int(written)

    def read_some(self, ep: int, maxlen: int = 4096, timeout_ms: int | None = None) -> bytes:
        dev = self._dev
        if dev is None:
            raise OSError("USB device is closed")
        timeout = max(1, int(timeout_ms if timeout_ms is not None else 250))
        try:
            data = dev.read(ep, maxlen, timeout=timeout)
            return bytes(data)
        except Exception as e:
            if self._is_timeout_error(e):
                return b""
            raise OSError(f"USB read(0x{ep:02x}) failed: {e}") from e


# ================================================================ factory / discovery

def open_client(path: str | None = None) -> FrameClient:
    """Open the best available transport for the current platform."""
    backend = os.environ.get("HW_NERVE_USB_BACKEND", "").strip().lower()
    if backend == "libusb":
        return LibusbClient()
    if backend == "winusb":
        if not _IS_WINDOWS:
            raise UnsupportedPlatformError("WinUSB backend is only available on Windows")
        return WinUsbClient(path)
    if _IS_WINDOWS:
        return WinUsbClient(path)
    return LibusbClient()


def list_interfaces() -> list[str]:
    """List accessible HW Nerve vendor interfaces (platform specific)."""
    if _IS_WINDOWS:
        p = find_windows_interface_path()
        return [p] if p else []
    try:
        import usb.core
    except Exception:
        return []
    try:
        devs = list(usb.core.find(find_all=True, idVendor=USB_VID, idProduct=USB_PID) or [])
    except Exception:
        return []
    return [f"usb:{USB_VID:04x}:{USB_PID:04x}@{getattr(d, 'bus', '?')}:{getattr(d, 'address', '?')}"
            for d in devs]
