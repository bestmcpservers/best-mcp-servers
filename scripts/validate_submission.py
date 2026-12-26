#!/usr/bin/env python3
"""Compatibility wrapper around the dedicated listing validator.

The GitHub Action calls scripts/validate_listing.py. This file remains so older
docs or local commands that invoke validate_submission.py still run the same checks.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from validate_listing import main  # noqa: E402


if __name__ == "__main__":
    sys.exit(main())
