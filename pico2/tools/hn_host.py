# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""Minimal Windows WinUSB host client for HW Nerve protocol testing.

Uses WinUSB via ctypes (no third-party drivers/libraries beyond Windows).
Frames follow docs/protocol.md (v1.0 = 0x10).
"""
import ctypes
import ctypes.wintypes as wt
import struct
import time
import uuid

# ---------------------------------------------------------------- protocol

PROTO_VER = 0x11
MAGIC = b"\xA5\x5A"
FLAG_RESPONSE = 0x01
FLAG_EVENT = 0x02
MAX_PAYLOAD = 512

EP_CMD_OUT = 0x01
EP_DATA_OUT = 0x02
EP_RESP_IN = 0x81
EP_STREAM_IN = 0x82

STATUS = {
    0: "OK", 1: "EINVAL", 2: "EBUSY", 3: "ENOTENABLED", 4: "EUNSUPPORTED",
    5: "EOVERFLOW", 6: "ETIMEDOUT", 7: "ECRC", 8: "EVER", 9: "EAGAIN",
    10: "EIO", 11: "EPERM",
}

HELLO, GET_BOARD, GET_STATUS, RESET, BOOTSEL, GET_COUNTERS = 0x01, 0x02, 0x03, 0x04, 0x05, 0x09
SET_PIN, GET_PIN_STATE, GPIO_WRITE, OUT_ARM = 0x10, 0x11, 0x12, 0x13
PIO_IN_CFG, PIO_IN_CTRL = 0x20, 0x21
PIO_OUT_CFG, PIO_OUT_DATA, PIO_OUT_CTRL = 0x22, 0x23, 0x24
UART_CFG, UART_CTRL = 0x30, 0x31
ADC_READ = 0x40
STREAM_SAMPLE, STREAM_END = 0x82, 0x84
EVT_TRIGGER, EVT_ERROR, EVT_PLAY_DONE = 0x91, 0x92, 0x93

FUNC_GPIO, FUNC_PIO_IN, FUNC_PIO_OUT, FUNC_ADC = 0, 1, 2, 3
FUNC_UART0_TX, FUNC_UART0_RX, FUNC_UART1_TX, FUNC_UART1_RX = 4, 5, 6, 7
MODE_IN_HIZ, MODE_IN_UP, MODE_IN_DOWN = 0, 1, 2
MODE_OUT_WEAK, MODE_OUT_STRONG, MODE_OUT_OD, MODE_ANALOG = 3, 4, 5, 6


def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def encode_frame(typ, flags, seq, payload=b""):
    assert len(payload) <= MAX_PAYLOAD
    hdr = MAGIC + bytes([PROTO_VER, flags, typ]) + struct.pack("<HH", seq, len(payload))
    body = hdr + payload
    return body + struct.pack("<H", crc16(body[2:]))


class FrameParser:
    def __init__(self):
        self.buf = bytearray()

    def feed(self, data: bytes):
        self.buf.extend(data)
        out = []
        while True:
            i = self.buf.find(MAGIC)
            if i < 0:
                # keep trailing 0xA5
                if self.buf and self.buf[-1] == 0xA5:
                    del self.buf[:-1]
                else:
                    self.buf.clear()
                break
            if i > 0:
                del self.buf[:i]
            if len(self.buf) < 9:
                break
            ver, flags, typ, seq, ln = struct.unpack_from("<BBBHH", self.buf, 2)
            if ln > MAX_PAYLOAD:
                del self.buf[:1]
                continue
            total = 9 + ln + 2
            if len(self.buf) < total:
                break
            payload = bytes(self.buf[9:9 + ln])
            crc_rx = struct.unpack_from("<H", self.buf, 9 + ln)[0]
            crc_calc = crc16(bytes(self.buf[2:9 + ln]))
            if crc_rx != crc_calc:
                del self.buf[:1]
                continue
            out.append({"ver": ver, "flags": flags, "type": typ, "seq": seq,
                        "payload": payload})
            del self.buf[:total]
        return out


# ---------------------------------------------------------------- WinUSB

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
setupapi.SetupDiEnumDeviceInterfaces.argtypes = [PVOID, PVOID, ctypes.POINTER(GUID), wt.DWORD, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA)]
setupapi.SetupDiEnumDeviceInterfaces.restype = wt.BOOL
setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [PVOID, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA), PVOID, wt.DWORD, ctypes.POINTER(wt.DWORD), PVOID]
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
winusb.WinUsb_WritePipe.argtypes = [HANDLE, ctypes.c_ubyte, PVOID, wt.ULONG, ctypes.POINTER(wt.ULONG), PVOID]
winusb.WinUsb_WritePipe.restype = wt.BOOL
winusb.WinUsb_ReadPipe.argtypes = [HANDLE, ctypes.c_ubyte, PVOID, wt.ULONG, ctypes.POINTER(wt.ULONG), PVOID]
winusb.WinUsb_ReadPipe.restype = wt.BOOL
winusb.WinUsb_SetPipePolicy.argtypes = [HANDLE, ctypes.c_ubyte, wt.ULONG, wt.ULONG, PVOID]
winusb.WinUsb_SetPipePolicy.restype = wt.BOOL

INTERFACE_GUID = "{A7E3C1D2-5B4F-4E6A-9C8D-1F2E3D4C5B6A}"
PIPE_TRANSFER_TIMEOUT = 0x03
ERROR_SEM_TIMEOUT = 121


def _guid(s):
    return GUID.from_buffer_copy(uuid.UUID(s).bytes_le)


def find_interface_path(guid=INTERFACE_GUID):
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
            setupapi.SetupDiGetDeviceInterfaceDetailW(h, ctypes.byref(did), None, 0, ctypes.byref(req), None)
            buf = ctypes.create_string_buffer(req.value)
            ctypes.c_uint32.from_buffer(buf, 0).value = 8
            if setupapi.SetupDiGetDeviceInterfaceDetailW(h, ctypes.byref(did), buf, req.value, ctypes.byref(req), None):
                found = ctypes.wstring_at(ctypes.addressof(buf) + 4)
                break
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(h)
    return found


class Nerve:
    def __init__(self, path=None):
        self.path = path or find_interface_path()
        if not self.path:
            raise RuntimeError("HW Nerve WinUSB interface not found (is firmware running?)")
        # WinUsb_Initialize requires the device handle to be opened with FILE_FLAG_OVERLAPPED.
        self._file = kernel32.CreateFileW(self.path, 0xC0000000, 0x3, None, 3, 0x40000080, None)
        if self._file in (None, HANDLE(-1).value, 0xFFFFFFFFFFFFFFFF):
            raise OSError(ctypes.get_last_error(), "CreateFile failed for " + self.path)
        self._usb = HANDLE()
        if not winusb.WinUsb_Initialize(self._file, ctypes.byref(self._usb)):
            err = ctypes.get_last_error()
            kernel32.CloseHandle(self._file)
            raise OSError(err, "WinUsb_Initialize failed")
        self._seq = 0
        self._parsers = {EP_RESP_IN: FrameParser(), EP_STREAM_IN: FrameParser()}
        self.events = []
        self.stream_frames = []
        for pipe in (EP_RESP_IN, EP_STREAM_IN):
            self._set_timeout(pipe, 250)

    @staticmethod
    def list_interfaces():
        return find_interface_path()

    def close(self):
        if getattr(self, "_usb", None):
            winusb.WinUsb_Free(self._usb)
            self._usb = None
        if getattr(self, "_file", None):
            kernel32.CloseHandle(self._file)
            self._file = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def _set_timeout(self, pipe, ms):
        val = wt.ULONG(ms)
        winusb.WinUsb_SetPipePolicy(self._usb, pipe, PIPE_TRANSFER_TIMEOUT, ctypes.sizeof(val), ctypes.byref(val))

    def write(self, ep, data: bytes):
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

    def read_some(self, ep, maxlen=4096, timeout_ms=None):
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

    def pump(self, ep, timeout_ms=10):
        data = self.read_some(ep, 4096, timeout_ms)
        if data:
            return self._parsers[ep].feed(data)
        return []

    def send_frame(self, typ, payload=b"", ep=EP_CMD_OUT, flags=0, seq=None):
        if seq is None:
            self._seq = (self._seq + 1) & 0xFFFF
            seq = self._seq
        frame = encode_frame(typ, flags, seq, payload)
        self.write(ep, frame)
        return seq

    def request(self, typ, payload=b"", ep=EP_CMD_OUT, timeout=1.0):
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
                # unexpected frame: keep in queue? store
                self.events.append(f)
        raise TimeoutError(f"no response for type {typ:#x} seq {seq}")

    def poll_ctrl(self, timeout_ms=20):
        return self.pump(EP_RESP_IN, timeout_ms)

    def poll_stream(self, timeout_ms=20):
        frames = self.pump(EP_STREAM_IN, timeout_ms)
        self.stream_frames.extend(frames)
        return frames

    def drain_events(self, timeout=0.05):
        self.poll_ctrl(int(timeout * 1000))
        out = self.events
        self.events = []
        return out

    def enter_bootsel(self, timeout=0.5):
        """Stop the device and reboot it into the ROM USB bootloader (BOOTSEL)."""
        try:
            st, _, _ = self.request(BOOTSEL, b"", timeout=timeout)
            return st
        except TimeoutError:
            return None  # device may reboot before the response is read
