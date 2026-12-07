"""Runs the real ``soffice`` and writes down how it was called, for the real-LibreOffice tests.

jzr is pointed at this file through ``JZR_SOFFICE``. ``SPY_SOFFICE_REAL`` holds
the real command as a JSON list and ``SPY_SOFFICE_LOG`` the file that gets one
JSON line (the argument list) per start. The real program then runs with the
same arguments in the same process group, and its exit status is passed on, so
what jzr sees is what the real LibreOffice does; the log shows which files
LibreOffice was started for and with which profile.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys


def main() -> int:
    args = sys.argv[1:]
    with open(os.environ["SPY_SOFFICE_LOG"], "a", encoding="utf-8") as handle:
        handle.write(json.dumps(args) + "\n")
    command = json.loads(os.environ["SPY_SOFFICE_REAL"])
    return subprocess.call([*command, *args])


if __name__ == "__main__":
    sys.exit(main())
