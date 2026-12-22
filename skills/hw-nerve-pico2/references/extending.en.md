# Extension guide (data-driven / no core-code changes)

English | [中文](extending.md)

The CLI core does not hard-code the protocol list, expectation types, or probe pin defaults; they are all extended through registries / profile configuration.

## 1. Add a protocol decoder

Add two items in `scripts/hwnerve/decode.py` (no need to change `plan.py` / `cli.py`):

1. Add a protocol schema in `_DECODE_SCHEMAS`:
   - `aliases`: aliases (optional)
   - `required` / `any_of`: required fields / field groups where at least one must be provided
   - `pin_fields`: pin fields (parsed through `parse_pin` or plan signal aliases)
   - `defaults`: default values
   - `parsers`: field parsers (`parse_rate` / `parse_level` / `int`, etc.)
   - `validate`: overall validation function after normalization (optional)
2. Register a `(capture, spec) -> dict` runner with `@register_decoder("protocol-name")`.

CLI `--protocol` options come from `supported_protocols()`, and plan `decode.protocol` validation comes from the same schema, so they take effect automatically.

## 2. Add a test-plan expectation type

Define a function in `scripts/hwnerve/plan.py` and add the decorator:

```python
@register_expectation("my_check", "alias_name")
def _exp_my_check(spec, name, ctx):
    cap = _need_capture(ctx)          # ctx: capture / decodes / device / signals / idx / typ
    passed = ...
    return check(name, passed, expected=..., actual=..., message=...)
```

- Argument `spec` is the expectation entry (including `type` and custom fields), `name` is the check name, and `ctx` provides the capture result, decode result list, device session, and signal table.
- Registering the same function under multiple names creates aliases (see `decoded_clean` / `no_framing_errors`).
- The supported list in error messages comes from `supported_expectations()`.

## 3. Custom hardware profile

No code change is needed: copy `templates/profile.json`, change `adc_pins` / `uart_defaults` / `gpio_count` / safety caps, then use:

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" --config my_profile.json scan
# or
set HW_NERVE_PROFILE=my_profile.json     # PowerShell: $env:HW_NERVE_PROFILE="my_profile.json"
```

Explicit command-line arguments (`--pin` / `--tx-pin` / `--rx-pin` / `--max-ms`, etc.) take priority over the profile.

## 4. Add a USB transport backend

All backends in `scripts/hwnerve/transport.py` inherit `FrameClient` and only need to implement:

- `write(ep, data)`: write a complete frame to an endpoint
- `read_some(ep, maxlen, timeout_ms)`: read a batch of bytes; return `b""` on timeout
- `close()`

Frame encode/decode, request/response, and stream/event parsing are shared in `FrameClient`. Select the backend in `open_client()` by platform / environment variable (existing implementations: Windows `WinUsbClient`, Linux/macOS `LibusbClient`).
