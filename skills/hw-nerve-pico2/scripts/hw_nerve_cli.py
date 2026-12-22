#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""Entry point for the HW Nerve skill CLI.

Usage:
    python scripts/hw_nerve_cli.py scan
    python scripts/hw_nerve_cli.py capture --pins GP19 --rate 10M --window-ms 10 --save cap.nrv
    python scripts/hw_nerve_cli.py decode cap.nrv --protocol uart --baud 115200
    python scripts/hw_nerve_cli.py run plan.yaml
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from hwnerve.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
