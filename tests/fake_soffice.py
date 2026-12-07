"""A stand-in for LibreOffice's ``soffice``, run by jzr through ``JZR_SOFFICE`` (a ``.py`` file).

It reads the argument list jzr builds (``-env:UserInstallation=URI``,
``--convert-to FILTER``, ``--outdir DIR``, the source last) and appends one
JSON object per start to the file named by ``FAKE_SOFFICE_LOG``:

``argv``           the arguments after the program
``pid``            this process
``child``          a second process it started (the ``sleep`` scenario), else null
``scenario``       what it was asked to do
``profile``        the folder ``-env:UserInstallation`` names, else null
``profile_exists`` whether that folder existed when the program started
``registry``       the text of ``<profile>/user/registrymodifications.xcu``, else null
``outdir_exists``  whether ``--outdir`` existed when the program started

The output is named after the format before the colon in the ``--convert-to``
filter (``pdf:writer_pdf_Export`` -> ``<source stem>.pdf``, ``docx:MS Word 2007
XML`` -> ``<source stem>.docx``). For a format other than pdf the file is a few
bytes that ``office.check`` takes for a document of that format
(``office_fixtures.document``); ``FAKE_SOFFICE_TESTS`` names the folder that holds
``office_fixtures.py`` (default: the folder of this file).

``FAKE_SOFFICE_SCENARIO`` (default ``pdf:2``) says what it does:

``pdf:N``    write ``<stem>.<format>``: for pdf a valid PDF of N pages whose title is
             the source's file name, for the other formats a valid document (N is
             ignored); exit 0
``nothing``  write nothing, exit 0
``error``    write nothing, print ``Error: source file could not be loaded`` on
             stderr, exit 1 (what LibreOffice does with a file it cannot load)
``crash``    write ``<stem>.<format>.tmp`` and ``.~lock.<stem>.<format>#`` but no
             result, exit 134 (what LibreOffice did with a text document saved as
             pptx)
``notpdf``   write ``<stem>.<format>`` holding text, exit 0
``two``      write two valid results, ``<stem>.<format>`` and ``<stem>-2.<format>``
``empty``    for pdf a valid PDF with no pages, for the others a file of 0 bytes
``wrong``    (not pdf) write ``<stem>.<format>`` holding a document of the other family
``stray``    write the valid result and, beside it, ``<stem>.<format>.tmp`` and
             ``.~lock.<stem>.<format>#``
``sleep``    start a child process that also sleeps, then sleep (60 s, or
             ``FAKE_SOFFICE_SLEEP`` seconds) without writing anything

``FAKE_SOFFICE_BY_NAME`` is comma-separated ``part=scenario`` pairs; a source
whose file name contains ``part`` gets that scenario instead.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.parse import urlparse
from urllib.request import url2pathname

DEFAULT_SCENARIO = "pdf:2"
LOAD_ERROR = "Error: source file could not be loaded"


def build_pdf(pages: int, title: str) -> bytes:
    """A valid PDF of ``pages`` blank pages titled ``title``."""
    from pypdf import PdfWriter

    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    writer.add_metadata({"/Title": title})
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _fixtures():  # noqa: ANN202
    sys.path.insert(0, os.environ.get("FAKE_SOFFICE_TESTS") or str(Path(__file__).resolve().parent))
    import office_fixtures

    return office_fixtures


def good_document(fmt: str) -> bytes:
    return _fixtures().document(fmt)


def wrong_document(fmt: str) -> bytes:
    return _fixtures().document_of_the_other_family(fmt)


def value_after(args: list[str], flag: str) -> str | None:
    return args[args.index(flag) + 1] if flag in args else None


def scenario_for(source_name: str) -> str:
    for entry in os.environ.get("FAKE_SOFFICE_BY_NAME", "").split(","):
        part, separator, scenario = entry.partition("=")
        if separator and part and part in source_name:
            return scenario
    return os.environ.get("FAKE_SOFFICE_SCENARIO", DEFAULT_SCENARIO)


def profile_of(args: list[str]) -> Path | None:
    for argument in args:
        if argument.startswith("-env:UserInstallation="):
            uri = argument.split("=", 1)[1]
            return Path(url2pathname(urlparse(uri).path))
    return None


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    args = sys.argv[1:]
    if "--convert-to" not in args or "--outdir" not in args or not args:
        print("fake soffice: expected --convert-to FILTER --outdir DIR SOURCE", file=sys.stderr)
        return 2
    outdir = Path(value_after(args, "--outdir") or ".")
    source = Path(args[-1])
    scenario = scenario_for(source.name)

    child = None
    if scenario == "sleep":
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    profile = profile_of(args)
    registry = profile / "user" / "registrymodifications.xcu" if profile else None
    log = os.environ.get("FAKE_SOFFICE_LOG")
    if log:
        record = {
            "argv": args,
            "pid": os.getpid(),
            "child": child.pid if child else None,
            "scenario": scenario,
            "profile": str(profile) if profile else None,
            "profile_exists": bool(profile and profile.is_dir()),
            "registry": registry.read_text(encoding="utf-8")
            if registry and registry.is_file()
            else None,
            "outdir_exists": outdir.is_dir(),
        }
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")

    if scenario == "sleep":
        time.sleep(float(os.environ.get("FAKE_SOFFICE_SLEEP", "60")))
        return 0
    if scenario == "nothing":
        return 0
    if scenario == "error" or not source.is_file():
        print(LOAD_ERROR, file=sys.stderr)
        return 1

    fmt = (value_after(args, "--convert-to") or "pdf").split(":", 1)[0]
    result = outdir / f"{source.stem}.{fmt}"
    second = outdir / f"{source.stem}-2.{fmt}"
    stray = [outdir / f"{result.name}.tmp", outdir / f".~lock.{result.name}#"]
    if scenario == "crash":
        for path in stray:
            path.write_bytes(b"left behind")
        return 134
    if scenario == "notpdf":
        result.write_text("this is not a PDF\n", encoding="utf-8")
    elif scenario == "empty":
        result.write_bytes(build_pdf(0, source.name) if fmt == "pdf" else b"")
    elif scenario == "wrong" and fmt != "pdf":
        result.write_bytes(wrong_document(fmt))
    elif scenario in ("two", "stray") or scenario.startswith(("pdf:", "wrong")):
        pages = int(scenario.split(":", 1)[1]) if scenario.startswith("pdf:") else 2
        for path in (result, second) if scenario == "two" else (result,):
            path.write_bytes(build_pdf(pages, source.name) if fmt == "pdf" else good_document(fmt))
        if scenario == "stray":
            for path in stray:
                path.write_bytes(b"left behind")
    else:
        print(f"fake soffice: unknown scenario {scenario!r}", file=sys.stderr)
        return 2
    print(f"convert {source} -> {result} using filter : {value_after(args, '--convert-to')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
