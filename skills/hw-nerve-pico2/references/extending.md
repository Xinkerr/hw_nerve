# 扩展指南（数据驱动 / 不改核心代码）

中文 | [English](extending.en.md)

CLI 核心不硬编码具体协议列表、期望类型或探针引脚默认值；它们都通过注册表 / profile 配置扩展。

## 1. 新增协议解码器

在 `scripts/hwnerve/decode.py` 中加两项即可（无需改 `plan.py` / `cli.py`）：

1. 在 `_DECODE_SCHEMAS` 增加协议 schema：
   - `aliases`：别名（可选）
   - `required` / `any_of`：必填字段 / 至少给一个的字段组
   - `pin_fields`：引脚字段（会通过 `parse_pin` 或 plan 的信号别名解析）
   - `defaults`：默认值
   - `parsers`：字段解析器（`parse_rate` / `parse_level` / `int` 等）
   - `validate`：标准化后的整体校验函数（可选）
2. 用 `@register_decoder("协议名")` 注册一个 `(capture, spec) -> dict` 运行函数。

CLI 的 `--protocol` 选项来自 `supported_protocols()`，计划里的 `decode.protocol` 校验来自同一 schema，会自动生效。

## 2. 新增测试计划期望类型

在 `scripts/hwnerve/plan.py` 中定义函数并加装饰器：

```python
@register_expectation("my_check", "alias_name")
def _exp_my_check(spec, name, ctx):
    cap = _need_capture(ctx)          # ctx: capture / decodes / device / signals / idx / typ
    passed = ...
    return check(name, passed, expected=..., actual=..., message=...)
```

- 参数 `spec` 是期望条目（含 `type` 及自定义字段），`name` 是检查名，`ctx` 提供采集结果、解码结果列表、设备会话和信号表。
- 多个名字注册同一函数即别名（参考 `decoded_clean` / `no_framing_errors`）。
- 错误信息里的支持列表来自 `supported_expectations()`。

## 3. 自定义硬件 profile

不需要改代码：复制 `templates/profile.json`，修改 `adc_pins` / `uart_defaults` / `gpio_count` / 安全上限等，然后用：

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" --config my_profile.json scan
# 或
set HW_NERVE_PROFILE=my_profile.json     # PowerShell: $env:HW_NERVE_PROFILE="my_profile.json"
```

命令行显式参数（`--pin` / `--tx-pin` / `--rx-pin` / `--max-ms` 等）优先级高于 profile。

## 4. 新增 USB 传输后端

`scripts/hwnerve/transport.py` 中所有后端继承 `FrameClient`，只需实现：

- `write(ep, data)`：向端点写完整帧
- `read_some(ep, maxlen, timeout_ms)`：读一批字节，超时返回 `b""`
- `close()`

帧编解码、请求/响应、流/事件解析都在 `FrameClient` 中共享。在 `open_client()` 里按平台/环境变量选择后端即可（现有实现：Windows `WinUsbClient`，Linux/macOS `LibusbClient`）。
