# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

import struct

def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc

def frame(typ, flags, seq, payload):
    hdr = b"\xA5\x5A" + bytes([0x10, flags, typ]) + struct.pack("<HH", seq, len(payload))
    body = hdr + payload
    return body + struct.pack("<H", crc16(body[2:]))

def hx(b):
    return " ".join(f"{x:02X}" for x in b)

def block(b):
    out = []
    for i in range(0, len(b), 16):
        out.append("  " + " ".join(f"{x:02X}" for x in b[i:i + 16]))
    return "\n".join(out)

def u8(x): return bytes([x & 0xFF])
def u16(x): return struct.pack("<H", x & 0xFFFF)
def u32(x): return struct.pack("<I", x & 0xFFFFFFFF)
def u64(x): return struct.pack("<Q", x & 0xFFFFFFFFFFFFFFFF)

OK = u16(0)

examples = [
    # (section, title, typ, seq, req, resp, fields_req, fields_resp, note)
    ("系统", "HELLO", 0x01, 1, u8(0x10),
     OK + u8(0x10) + u32(512),
     "host_proto_ver = 0x10 (v1.0)",
     "status=OK, proto_ver=0x10, max_payload=512",
     "主版本不匹配时 status=EVER(8)。"),

    ("系统", "GET_BOARD", 0x02, 2, b"",
     OK + u16(0x0001) + u32(0x00010000),
     "无负载",
     "status=OK, board_id=0x0001 (Pico 2), fw_version=1.0.0",
     "主机按 board_id 查本地能力表。"),

    ("系统", "GET_STATUS", 0x03, 3, b"",
     OK + u8(0) + u32(9) + u32(0),
     "无负载",
     "status=OK, flags=0 (未武装/未运行), free_sm=9, buffer=0",
     "flags: bit0 已武装, bit1 采集运行, bit2 输出播放。"),

    ("系统", "RESET", 0x04, 4, b"", OK,
     "无负载", "status=OK", "设备随后立即复位，主机可能收不到响应。"),

    ("系统", "GET_COUNTERS", 0x09, 7, b"",
     OK + u32(0) + u32(0) + u32(0) + u32(0) + u16(0),
     "无负载",
     "crc_errors=0, resyncs=0, samples_dropped=0, usb_overflows=0, last_error=0",
     ""),

    ("引脚", "SET_PIN", 0x10, 8,
     u32(1 << 2) + u8(1) + u8(1) + u8(0),
     OK,
     "pin_mask=GP2, enable=1, function=PIO_IN, mode=高阻",
     "status=OK",
     "任一脚冲突则整批失败，返回 EBUSY。"),

    ("引脚", "GET_PIN_STATE", 0x11, 9, b"",
     OK + u32(0x24) + u32(0x3C),
     "无负载",
     "levels=0x24 (GP2/GP5 高), claimed_mask=0x3C (GP2–GP5)",
     ""),

    ("引脚", "GPIO_WRITE", 0x12, 10,
     u32(1 << 6) + u32(1 << 6),
     OK,
     "pin_mask=GP6, values=GP6 高",
     "status=OK",
     "前置：function=GPIO、输出模式、已 OUT_ARM(enable=1)。"),

    ("引脚", "OUT_ARM", 0x13, 11,
     u8(1),
     OK,
     "enable=1 (武装)",
     "status=OK",
     "enable=0 为解除武装，引脚回 Hi-Z。"),

    ("PIO 输入", "PIO_IN_CFG", 0x20, 13,
     u8(4) + bytes([2, 3, 4, 5]) + u8(2) + u8(5) + u32(200) + u32(20000) + u32(10_000_000),
     OK + u32(10_000_000),
     "in_pins=[2,3,4,5] (SCK/MOSI/MISO/CS), 下降沿触发 GP5, 预触发 200us, 最长 20ms, 10MS/s",
     "actual_rate=10MS/s",
     "窗口 base=2, width=4；每样本 bit0=GP2 ... bit3=GP5。"),

    ("PIO 输入", "PIO_IN_CTRL", 0x21, 14,
     u8(1),
     OK,
     "action=1 (开始)",
     "status=OK",
     "开始后先填预触发缓冲。"),

    ("PIO 输出", "PIO_OUT_CFG", 0x22, 15,
     u8(1) + u8(6) + u32(1),
     OK,
     "n_pins=1, out_pins=[6], n_records=1",
     "status=OK",
     ""),

    ("PIO 输出", "PIO_OUT_DATA", 0x23, 16,
     u32(0) + u16(1) + u32(0) + u32(18_000_000),
     OK,
     "offset=0, n_records=1, record=[pins_levels=0 (整排输出低), duration=18000000 ticks (120ms)]",
     "status=OK",
     "数据通过端点 0x02 发送。"),

    ("PIO 输出", "PIO_OUT_CTRL", 0x24, 17,
     u8(1),
     OK,
     "action=1 (开始)",
     "status=OK",
     "自然播完上报 EVT_PLAY_DONE；手动停止不上报。"),

    ("UART", "UART_CFG", 0x30, 18,
     u8(0) + u8(8) + u8(0) + u8(1) + u32(115200),
     OK + u32(115200),
     "port=0, 8 数据位, 无校验, 1 停止位, 115200",
     "actual_baud=115200",
     "CDC SET_LINE_CODING 与 UART_CFG 最后写入者生效。"),

    ("UART", "UART_CTRL", 0x31, 19,
     u8(0) + u8(1),
     OK,
     "port=0, enable=1",
     "status=OK",
     ""),

    ("ADC", "ADC_READ", 0x40, 20,
     u8(0) + u8(4) + u16(10),
     OK + u16(3300) + u8(4) + u16(2048) + u16(2049) + u16(2050) + u16(2051),
     "ch=0, n_samples=4, interval=10us",
     "vref=3300mV, 4 个样本: 2048,2049,2050,2051",
     ""),
]

streams = [
    ("流", "STREAM_SAMPLE", 0x82, 1,
     bytes([0x01, 0x03, 0x02, 0x06, 0x07, 0x05, 0x04, 0x00]),
     "仅样本字节（8 个样本，每样本 1B；窗口 GP2–GP5，bit0=GP2）",
     "每样本字节数 = ceil(width/8)；width = in_pins[n-1] - in_pins[0] + 1。"),

    ("流", "STREAM_END", 0x84, 2,
     u16(0) + u32(1000) + u32(0),
     "status=OK, total_samples=1000, dropped_total=0",
     ""),
]

events = [
    ("事件", "EVT_TRIGGER", 0x91, u8(5) + u32(2000),
     "trigger_pin=5, trigger_sample_index=2000"),
    ("事件", "EVT_ERROR", 0x92, u16(5) + u32(1234),
     "code=5 (EOVERFLOW), detail=1234（累计丢弃样本数）"),
    ("事件", "EVT_PLAY_DONE", 0x93, b"",
     "无负载"),
]

lines = []
lines.append("# HW Nerve — 报文示例")
lines.append("")
lines.append("> 版本 v0.4 · 2026-12-19")
lines.append("> 配套：[protocol.md](protocol.md)、[field-reference.md](field-reference.md)")
lines.append("> 所有示例的 CRC 由脚本生成，可直接用作单元测试向量。")
lines.append("")
lines.append("---")
lines.append("")
lines.append("## 0. 读法")
lines.append("")
lines.append("```")
lines.append("A5 5A | 10 | 00 | 01 | 01 00 | 02 00 | 10 00 | CRC")
lines.append("magic | ver|flg |typ | seq   | len   |payload| crc")
lines.append("```")
lines.append("")
lines.append("| 字节 | 含义 |")
lines.append("|---|---|")
lines.append("| `10` | 协议 v1.0 |")
lines.append("| `00` | 请求；`01` 响应；`02` 事件 |")
lines.append("| `01` | 消息类型 |")
lines.append("| `01 00` | 序号 1 |")
lines.append("| `02 00` | 负载长度 2 |")
lines.append("")
lines.append("---")
lines.append("")

section_order = ["系统", "引脚", "PIO 输入", "PIO 输出", "UART", "ADC"]
section_names = {"系统": "1. 系统命令", "引脚": "2. 引脚命令", "PIO 输入": "3. PIO 输入",
                 "PIO 输出": "4. PIO 输出", "UART": "5. UART", "ADC": "6. ADC"}
current = None
for sec, title, typ, seq, req, resp, freq, fresp, note in examples:
    if sec != current:
        current = sec
        lines.append(f"## {section_names[sec]}")
        lines.append("")
    lines.append(f"### {title}（`0x{typ:02X}`）")
    lines.append("")
    rf = frame(typ, 0, seq, req)
    lines.append(f"**请求**（host → device，seq={seq}）")
    lines.append("")
    if req:
        lines.append(f"负载 {len(req)} B：`{hx(req)}`")
        lines.append("")
        lines.append(f"字段：{freq}")
        lines.append("")
        lines.append(f"完整帧 {len(rf)} B：")
        lines.append("```")
        lines.append(block(rf))
        lines.append("```")
    else:
        lines.append("无负载。")
        lines.append("")
        lines.append(f"完整帧 {len(rf)} B：")
        lines.append("```")
        lines.append(block(rf))
        lines.append("```")
    lines.append("")
    pf = frame(typ, 1, seq, resp)
    lines.append(f"**响应**（device → host，seq={seq}）")
    lines.append("")
    lines.append(f"负载 {len(resp)} B：`{hx(resp)}`")
    lines.append("")
    lines.append(f"字段：{fresp}")
    lines.append("")
    lines.append(f"完整帧 {len(pf)} B：")
    lines.append("```")
    lines.append(block(pf))
    lines.append("```")
    if note:
        lines.append("")
        lines.append(f"> {note}")
    lines.append("")

lines.append("## 7. 数据流")
lines.append("")
for sec, title, typ, seq, payload, desc, note in streams:
    pf = frame(typ, 0, seq, payload)
    lines.append(f"### {title}（`0x{typ:02X}`）")
    lines.append("")
    lines.append(f"负载 {len(payload)} B：`{hx(payload)}`")
    lines.append("")
    lines.append(f"字段：{desc}")
    lines.append("")
    lines.append(f"完整帧 {len(pf)} B：")
    lines.append("```")
    lines.append(block(pf))
    lines.append("```")
    if note:
        lines.append("")
        lines.append(f"> {note}")
    lines.append("")

lines.append("## 8. 事件")
lines.append("")
for sec, title, typ, payload, desc in events:
    pf = frame(typ, 2, 0, payload)
    lines.append(f"### {title}（`0x{typ:02X}`）")
    lines.append("")
    lines.append(f"负载 {len(payload)} B：`{hx(payload)}`")
    lines.append("")
    lines.append(f"字段：{desc}")
    lines.append("")
    lines.append(f"完整帧 {len(pf)} B（FLAGS=0x02，SEQ=0）：")
    lines.append("```")
    lines.append(block(pf))
    lines.append("```")
    lines.append("")

lines.append("## 9. 快速索引")
lines.append("")
lines.append("| 类型 | 名称 | 请求负载 | 响应负载 |")
lines.append("|---|---|---|---|")
for sec, title, typ, seq, req, resp, *_ in examples:
    lines.append(f"| `0x{typ:02X}` | `{title}` | {len(req)} B | {len(resp)} B |")
for sec, title, typ, seq, payload, *_ in streams:
    lines.append(f"| `0x{typ:02X}` | `{title}` | — | {len(payload)} B |")
for sec, title, typ, payload, *_ in events:
    lines.append(f"| `0x{typ:02X}` | `{title}` | {len(payload)} B | — |")
lines.append("")

with open("docs/message-examples.md", "w", encoding="utf-8") as f:
    f.write("\n".join(lines))

# Compact index of every frame
idx = []
idx.append("# 报文帧一览")
idx.append("")
idx.append("| 类型 | 名称 | 方向 | 完整帧（含 CRC） |")
idx.append("|---|---|---|---|")
for sec, title, typ, seq, req, resp, *_ in examples:
    idx.append(f"| `0x{typ:02X}` | {title} | 请求 | `{hx(frame(typ, 0, seq, req))}` |")
    idx.append(f"| `0x{typ:02X}` | {title} | 响应 | `{hx(frame(typ, 1, seq, resp))}` |")
for sec, title, typ, seq, payload, *_ in streams:
    idx.append(f"| `0x{typ:02X}` | {title} | 设备→主机 | `{hx(frame(typ, 0, seq, payload))}` |")
for sec, title, typ, payload, *_ in events:
    idx.append(f"| `0x{typ:02X}` | {title} | 设备→主机 | `{hx(frame(typ, 2, 0, payload))}` |")
idx.append("")
with open("docs/message-frames-index.md", "w", encoding="utf-8") as f:
    f.write("\n".join(idx))

print("wrote docs/message-examples.md and docs/message-frames-index.md")
print("example HELLO req:", hx(frame(0x01, 0, 1, u8(0x10))))
print("example SET_PIN req:", hx(frame(0x10, 0, 8, u32(1 << 2) + u8(1) + u8(1) + u8(0))))
