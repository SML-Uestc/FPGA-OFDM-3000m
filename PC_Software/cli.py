# -*- coding: utf-8 -*-
"""Dedicated console entry. Preserve Chinese text and superscripts in redirected logs."""
import sys

from app import main


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and not stream.isatty() and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if "--cli" not in sys.argv[1:]:
        sys.argv.insert(1, "--cli")
    main()
