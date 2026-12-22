# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""Structured JSON result helpers and CLI error type."""
from __future__ import annotations

import json


class CliError(Exception):
    """Error mapped to a structured JSON error result and exit code 2."""

    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


def check(name: str, passed: bool, *, expected=None, actual=None, message: str = "") -> dict:
    out = {"name": name, "pass": bool(passed)}
    if expected is not None:
        out["expected"] = expected
    if actual is not None:
        out["actual"] = actual
    if message:
        out["message"] = message
    return out


def make_result(command: str, *, data: dict | None = None, checks: list[dict] | None = None,
                decoded=None, artifacts: list[str] | None = None,
                warnings: list[str] | None = None) -> dict:
    checks = list(checks or [])
    all_pass = all(c.get("pass", False) for c in checks)
    result = {
        "ok": True,
        "verdict": "pass" if all_pass else "fail",
        "command": command,
        "checks": checks,
        "decoded": decoded,
        "artifacts": list(artifacts or []),
        "data": data or {},
    }
    if warnings:
        result["warnings"] = list(warnings)
    return result


def error_result(command: str, code: str, message: str, details: dict | None = None) -> dict:
    err = {"code": code, "message": message}
    if details:
        err["details"] = details
    return {
        "ok": False,
        "verdict": "error",
        "command": command,
        "error": err,
        "checks": [],
        "decoded": None,
        "artifacts": [],
    }


def emit(result: dict, compact: bool = False) -> None:
    if compact:
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))


def exit_code(result: dict) -> int:
    if not result.get("ok"):
        return 2
    return 0 if result.get("verdict") == "pass" else 1
