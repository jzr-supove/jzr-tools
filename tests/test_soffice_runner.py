"""Tests of ``jzr_tools.core.soffice``: finding LibreOffice and running it, without a real one.

Process behaviour is checked against ``tests/fake_soffice.py``, which parses the
real argument list, logs it, and writes a PDF, nothing, or a broken result, or
sleeps with a child process (see that file for the scenarios).
"""

from __future__ import annotations

import contextlib
import fnmatch
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

from pypdf import PdfReader

from jzr_tools.core import soffice
from tests import office_fixtures as of

FAKE = Path(__file__).with_name("fake_soffice.py")
SCRIPTING = "/org.openoffice.Office.Common/Security/Scripting"
PDFA_OPTIONS = ':{"SelectPdfVersion":{"type":"long","value":"2"}}'
PREFIX = "LibreOffice is needed for this command: "
# The filter after --convert-to for each format that is not PDF, and the family it is written from.
FILTERS = {
    "docx": "docx:MS Word 2007 XML",
    "doc": "doc:MS Word 97",
    "odt": "odt:writer8",
    "rtf": "rtf:Rich Text Format",
    "pptx": "pptx:Impress MS PowerPoint 2007 XML",
    "ppt": "ppt:MS PowerPoint 97",
    "odp": "odp:impress8",
}
FAMILY = {"docx": "word", "doc": "word", "odt": "word", "rtf": "word"}
FAMILY |= {"pptx": "slides", "ppt": "slides", "odp": "slides"}

APT = (
    "sudo apt install libreoffice-writer libreoffice-impress "
    "fonts-crosextra-carlito fonts-crosextra-caladea"
)
DNF = "sudo dnf install libreoffice-writer libreoffice-impress"
PACMAN = "sudo pacman -S libreoffice-fresh"
ZYPPER = "sudo zypper install libreoffice-writer libreoffice-impress"
APK = "sudo apk add libreoffice"
GENERIC = "your package manager's LibreOffice package"
WINGET = "winget install TheDocumentFoundation.LibreOffice"
BREW = "brew install --cask libreoffice"

# Trimmed copies of what each distribution ships in /etc/os-release.
OS_RELEASES = {
    "debian": (
        'PRETTY_NAME="Debian GNU/Linux 12 (bookworm)"\nNAME="Debian GNU/Linux"\nID=debian\n',
        APT,
    ),
    "ubuntu": ('NAME="Ubuntu"\nVERSION_ID="24.04"\nID=ubuntu\nID_LIKE=debian\n', APT),
    "mint": ('NAME="Linux Mint"\nID=linuxmint\nID_LIKE="ubuntu debian"\n', APT),
    "fedora": ('NAME="Fedora Linux"\nVERSION_ID=45\nID=fedora\n', DNF),
    "rhel": ('NAME="Red Hat Enterprise Linux"\nID="rhel"\nID_LIKE="fedora"\n', DNF),
    "centos": ('NAME="CentOS Stream"\nID="centos"\nID_LIKE="rhel fedora"\n', DNF),
    "arch": ('NAME="Arch Linux"\nID=arch\n', PACMAN),
    "manjaro": ('NAME="Manjaro Linux"\nID=manjaro\nID_LIKE=arch\n', PACMAN),
    "opensuse": ('NAME="openSUSE Leap"\nID="opensuse-leap"\nID_LIKE="suse opensuse"\n', ZYPPER),
    "alpine": ('NAME="Alpine Linux"\nID=alpine\n', APK),
    "unknown": ('NAME="Something New"\nID=somethingnew\n', GENERIC),
    "no id": ('NAME="Nameless"\n', GENERIC),
    "comments": ("# a comment\n\nID=fedora\n", DNF),
    "id before id_like": ('ID=odd\nID_LIKE="arch debian"\n', PACMAN),
}


def which_finding(found: dict[str, str]):  # noqa: ANN201
    def which(name: str, *args: object, **kwargs: object) -> str | None:
        return found.get(name)

    return which


def seeded_values(text: str) -> dict[tuple[str, str], str]:
    """``registrymodifications.xcu`` as {(path, property): value}."""
    values: dict[tuple[str, str], str] = {}
    for item in ET.fromstring(text).iter():
        if item.tag.rsplit("}", 1)[-1] != "item":
            continue
        path = next((v for k, v in item.attrib.items() if k.endswith("}path")), "")
        for prop in item.iter():
            if prop.tag.rsplit("}", 1)[-1] != "prop":
                continue
            name = next((v for k, v in prop.attrib.items() if k.endswith("}name")), "")
            value = next((child.text for child in prop if child.tag.endswith("value")), "")
            values[(path, name)] = (value or "").strip()
    return values


class FolderCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="jzr-soffice-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()

    def touch(self, name: str, data: bytes = b"x") -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path


# ---- locate


class LocateTests(FolderCase):
    def setUp(self) -> None:
        super().setUp()
        self.env_file = self.touch("env-soffice")
        self.path_soffice = self.touch("bin/soffice")
        self.path_libreoffice = self.touch("bin/libreoffice")
        self.path_com = self.touch("bin/soffice.com")
        self.installed = self.touch("installed/soffice")
        self.installed_later = self.touch("installed2/soffice")
        self.known = mock.patch.object(soffice, "known_paths", return_value=[])
        self.known_mock = self.known.start()
        self.addCleanup(self.known.stop)

    def locate(self, environ: dict[str, str], found: dict[str, str] | None = None, system="Linux"):  # noqa: ANN001, ANN201
        with (
            mock.patch("shutil.which", side_effect=which_finding(found or {})),
            mock.patch("platform.system", return_value=system),
        ):
            return soffice.locate(environ)

    def test_the_environment_wins_over_everything(self) -> None:
        self.known_mock.return_value = [self.installed]
        tool = self.locate({"JZR_SOFFICE": str(self.env_file)}, {"soffice": str(self.path_soffice)})
        self.assertEqual(
            tool, soffice.Tool(str(self.env_file), "environment", (str(self.env_file),))
        )

    def test_a_py_file_is_started_with_this_python(self) -> None:
        fake = self.touch("stand-in.py")
        tool = self.locate({"JZR_SOFFICE": str(fake)})
        self.assertEqual(tool.path, str(fake))
        self.assertEqual(tool.origin, "environment")
        self.assertEqual(tool.command, (sys.executable, str(fake)))

    def test_the_variable_is_read_from_the_process_environment_by_default(self) -> None:
        with (
            mock.patch.dict(os.environ, {"JZR_SOFFICE": str(self.env_file)}),
            mock.patch("shutil.which", return_value=None),
        ):
            tool = soffice.locate()
        self.assertEqual((tool.path, tool.origin), (str(self.env_file), "environment"))

    def test_the_variable_naming_a_missing_file_is_an_error_not_a_fallback(self) -> None:
        missing = str(self.root / "nope" / "soffice")
        self.known_mock.return_value = [self.installed]
        with self.assertRaises(soffice.SofficeError) as caught:
            self.locate({"JZR_SOFFICE": missing}, {"soffice": str(self.path_soffice)})
        self.assertEqual(
            str(caught.exception), f"JZR_SOFFICE is set to {missing}, which is not a file"
        )
        self.assertNotIsInstance(caught.exception, soffice.NotFoundError)

    def test_the_variable_naming_a_folder_is_the_same_error(self) -> None:
        with self.assertRaises(soffice.SofficeError) as caught:
            self.locate({"JZR_SOFFICE": str(self.root)})
        self.assertEqual(
            str(caught.exception), f"JZR_SOFFICE is set to {self.root}, which is not a file"
        )
        self.assertNotIsInstance(caught.exception, soffice.NotFoundError)

    def test_path_is_next_and_soffice_comes_before_libreoffice(self) -> None:
        self.known_mock.return_value = [self.installed]
        found = {"soffice": str(self.path_soffice), "libreoffice": str(self.path_libreoffice)}
        tool = self.locate({}, found)
        self.assertEqual(
            tool, soffice.Tool(str(self.path_soffice), "PATH", (str(self.path_soffice),))
        )

    def test_libreoffice_on_path_is_used_when_soffice_is_not(self) -> None:
        tool = self.locate({}, {"libreoffice": str(self.path_libreoffice)})
        self.assertEqual((tool.path, tool.origin), (str(self.path_libreoffice), "PATH"))
        self.assertEqual(tool.command, (str(self.path_libreoffice),))

    def test_on_windows_the_console_launcher_comes_first(self) -> None:
        found = {
            "soffice.com": str(self.path_com),
            "soffice": str(self.path_soffice),
            "libreoffice": str(self.path_libreoffice),
        }
        tool = self.locate({}, found, system="Windows")
        self.assertEqual((tool.path, tool.origin), (str(self.path_com), "PATH"))
        tool = self.locate({}, {"soffice": str(self.path_soffice)}, system="Windows")
        self.assertEqual(tool.path, str(self.path_soffice))

    def test_the_console_launcher_is_not_looked_for_elsewhere(self) -> None:
        with self.assertRaises(soffice.NotFoundError):
            self.locate({}, {"soffice.com": str(self.path_com)}, system="Linux")

    def test_the_known_folders_come_last_and_the_first_file_wins(self) -> None:
        self.known_mock.return_value = [
            self.root / "gone" / "soffice",
            self.installed,
            self.installed_later,
        ]
        environ = {"SOMETHING": "x"}
        tool = self.locate(environ, system="Darwin")
        self.assertEqual(
            tool, soffice.Tool(str(self.installed), "installed", (str(self.installed),))
        )
        self.known_mock.assert_called_once_with("Darwin", environ)

    def test_path_wins_over_the_known_folders(self) -> None:
        self.known_mock.return_value = [self.installed]
        tool = self.locate({}, {"soffice": str(self.path_soffice)})
        self.assertEqual(tool.origin, "PATH")

    def test_a_known_folder_entry_that_is_a_folder_is_not_a_file(self) -> None:
        self.known_mock.return_value = [self.root / "installed", self.installed_later]
        tool = self.locate({})
        self.assertEqual(tool.path, str(self.installed_later))

    def test_nothing_found_is_a_not_found_error_with_the_install_line(self) -> None:
        for system, route in (("Windows", WINGET), ("Darwin", BREW)):
            with self.subTest(system=system):
                with self.assertRaises(soffice.NotFoundError) as caught:
                    self.locate({}, system=system)
                self.assertEqual(str(caught.exception), PREFIX + route)
                self.assertIsInstance(caught.exception, soffice.SofficeError)

    def test_nothing_found_on_linux_names_the_distribution_package(self) -> None:
        with self.assertRaises(soffice.NotFoundError) as caught:
            self.locate({}, system="Linux")
        self.assertEqual(str(caught.exception), soffice.missing_message("Linux"))
        self.assertTrue(str(caught.exception).startswith(PREFIX))

    def test_a_py_file_found_through_the_known_folders_is_started_with_this_python(self) -> None:
        fake = self.touch("installed3/soffice.py")
        self.known_mock.return_value = [fake]
        tool = self.locate({})
        self.assertEqual(tool.command, (sys.executable, str(fake)))
        self.assertEqual(tool.origin, "installed")


# ---- known_paths


class KnownPathsTests(FolderCase):
    def test_windows_looks_in_both_program_files_folders_console_launcher_first(self) -> None:
        files, files86 = self.root / "pf", self.root / "pf86"
        environ = {"ProgramFiles": str(files), "ProgramFiles(x86)": str(files86)}
        self.assertEqual(
            soffice.known_paths("Windows", environ),
            [
                files / "LibreOffice" / "program" / "soffice.com",
                files / "LibreOffice" / "program" / "soffice.exe",
                files86 / "LibreOffice" / "program" / "soffice.com",
                files86 / "LibreOffice" / "program" / "soffice.exe",
            ],
        )

    def test_macos_looks_in_applications_then_the_home_folders_applications(self) -> None:
        home = self.root / "home"
        tail = Path("LibreOffice.app") / "Contents" / "MacOS" / "soffice"
        with mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home)}):
            found = soffice.known_paths("Darwin", {"HOME": str(home)})
        self.assertEqual(found, [Path("/Applications") / tail, home / "Applications" / tail])

    def test_linux_looks_in_the_usual_folders_and_snap(self) -> None:
        found = soffice.known_paths("Linux", {})
        self.assertEqual(
            found[:2],
            [
                Path("/usr/lib/libreoffice/program/soffice"),
                Path("/usr/lib64/libreoffice/program/soffice"),
            ],
        )
        self.assertEqual(found[-1], Path("/snap/bin/libreoffice"))
        # Whatever /opt/libreoffice* folders this machine has, newest name first.
        middle = found[2:-1]
        for path in middle:
            self.assertTrue(
                fnmatch.fnmatch(path.as_posix(), "/opt/libreoffice*/program/soffice"), path
            )
        self.assertEqual(middle, sorted(middle, key=lambda p: p.parts[2], reverse=True))

    def test_other_systems_get_the_linux_folders(self) -> None:
        self.assertEqual(soffice.known_paths("FreeBSD", {}), soffice.known_paths("Linux", {}))

    def test_windows_folders_are_not_listed_elsewhere(self) -> None:
        environ = {"ProgramFiles": str(self.root / "pf")}
        for path in soffice.known_paths("Linux", environ):
            self.assertNotIn(str(self.root), str(path))


# ---- manual_route and missing_message


class InstallLineTests(FolderCase):
    def release(self, text: str) -> Path:
        path = self.root / "os-release"
        path.write_text(text, encoding="utf-8")
        return path

    def test_windows_and_macos(self) -> None:
        self.assertEqual(soffice.manual_route("Windows"), WINGET)
        self.assertEqual(soffice.manual_route("Darwin"), BREW)

    def test_windows_and_macos_ignore_the_os_release_file(self) -> None:
        fedora = self.release(OS_RELEASES["fedora"][0])
        self.assertEqual(soffice.manual_route("Windows", os_release=fedora), WINGET)
        self.assertEqual(soffice.manual_route("Darwin", os_release=fedora), BREW)

    def test_each_distribution_gets_its_own_line(self) -> None:
        for name, (text, route) in OS_RELEASES.items():
            with self.subTest(distribution=name):
                self.assertEqual(
                    soffice.manual_route("Linux", os_release=self.release(text)), route
                )

    def test_a_missing_or_unreadable_os_release_gives_the_generic_line(self) -> None:
        self.assertEqual(
            soffice.manual_route("Linux", os_release=self.root / "no-such-file"), GENERIC
        )
        self.assertEqual(soffice.manual_route("Linux", os_release=self.root), GENERIC)

    def test_debian_and_ubuntu_name_the_fonts_that_apt_only_recommends(self) -> None:
        for name in ("debian", "ubuntu"):
            route = soffice.manual_route("Linux", os_release=self.release(OS_RELEASES[name][0]))
            with self.subTest(distribution=name):
                for word in ("libreoffice-writer", "libreoffice-impress"):
                    self.assertIn(word, route)
                for word in ("fonts-crosextra-carlito", "fonts-crosextra-caladea"):
                    self.assertIn(word, route)

    def test_the_missing_message_is_the_line_after_a_fixed_start(self) -> None:
        self.assertEqual(soffice.missing_message("Windows"), PREFIX + WINGET)
        self.assertEqual(soffice.missing_message("Darwin"), PREFIX + BREW)
        for name, (text, route) in OS_RELEASES.items():
            with self.subTest(distribution=name):
                path = self.release(text)
                self.assertEqual(soffice.missing_message("Linux", os_release=path), PREFIX + route)


# ---- command_line


class CommandLineTests(FolderCase):
    def line(  # noqa: ANN201
        self, family: str, *, pdfa: bool = False, tool: soffice.Tool | None = None, **more: str
    ):
        return soffice.command_line(
            tool or soffice.Tool("/opt/lo/soffice", "PATH", ("/opt/lo/soffice",)),
            profile=self.root / "profile",
            outdir=self.root / "out",
            source=self.root / "in" / "My Report.docx",
            family=family,
            pdfa=pdfa,
            **more,
        )

    def expected(self, filter_name: str, *, program: tuple[str, ...] = ("/opt/lo/soffice",)):  # noqa: ANN202
        return [
            *program,
            f"-env:UserInstallation={(self.root / 'profile').as_uri()}",
            "--headless",
            "--invisible",
            "--norestore",
            "--nolockcheck",
            "--nodefault",
            "--nologo",
            "--convert-to",
            filter_name,
            "--outdir",
            str(self.root / "out"),
            str(self.root / "in" / "My Report.docx"),
        ]

    def test_a_word_document(self) -> None:
        self.assertEqual(self.line("word"), self.expected("pdf:writer_pdf_Export"))

    def test_slides(self) -> None:
        self.assertEqual(self.line("slides"), self.expected("pdf:impress_pdf_Export"))

    def test_pdf_is_the_default_target_and_can_be_named(self) -> None:
        self.assertEqual(self.line("word", to="pdf"), self.line("word"))
        self.assertEqual(self.line("slides", to="pdf"), self.line("slides"))
        self.assertEqual(self.line("word", to="pdf"), self.expected("pdf:writer_pdf_Export"))
        self.assertEqual(
            self.line("slides", to="pdf", pdfa=True),
            self.expected("pdf:impress_pdf_Export" + PDFA_OPTIONS),
        )

    def test_every_other_target_has_its_own_filter(self) -> None:
        for to, filter_name in FILTERS.items():
            with self.subTest(to=to):
                self.assertEqual(
                    self.line(FAMILY[to], to=to), self.expected(filter_name), filter_name
                )

    def test_a_filter_does_not_depend_on_the_extension_of_the_source(self) -> None:
        # The source here is "My Report.docx" and it is still written as a presentation format
        # when the family says slides: the command has checked what is in the file.
        self.assertEqual(self.line("slides", to="odp"), self.expected("odp:impress8"))

    def test_a_family_cannot_be_written_as_a_format_of_the_other(self) -> None:
        for to, family in (
            ("docx", "slides"),
            ("doc", "slides"),
            ("odt", "slides"),
            ("rtf", "slides"),
            ("pptx", "word"),
            ("ppt", "word"),
            ("odp", "word"),
        ):
            with self.subTest(to=to, family=family):
                with self.assertRaises(ValueError):
                    self.line(family, to=to)

    def test_pdfa_needs_pdf_output(self) -> None:
        for to, family in FAMILY.items():
            with self.subTest(to=to):
                with self.assertRaises(ValueError):
                    self.line(family, to=to, pdfa=True)

    def test_a_format_that_is_not_written_at_all_is_refused(self) -> None:
        for to in ("xlsx", "md", "txt"):
            with self.subTest(to=to):
                with self.assertRaises(ValueError):
                    self.line("word", to=to)

    def test_pdfa_appends_the_json_options_to_the_filter(self) -> None:
        self.assertEqual(
            self.line("word", pdfa=True), self.expected("pdf:writer_pdf_Export" + PDFA_OPTIONS)
        )
        self.assertEqual(
            self.line("slides", pdfa=True), self.expected("pdf:impress_pdf_Export" + PDFA_OPTIONS)
        )

    def test_pdfa_is_off_by_default(self) -> None:
        line = soffice.command_line(
            soffice.Tool("/opt/lo/soffice", "PATH", ("/opt/lo/soffice",)),
            profile=self.root / "profile",
            outdir=self.root / "out",
            source=self.root / "a.docx",
            family="word",
        )
        self.assertNotIn("SelectPdfVersion", " ".join(line))

    def test_the_whole_command_of_the_tool_comes_first(self) -> None:
        tool = soffice.Tool("/x/stand-in.py", "environment", (sys.executable, "/x/stand-in.py"))
        self.assertEqual(
            self.line("word", tool=tool),
            self.expected("pdf:writer_pdf_Export", program=(sys.executable, "/x/stand-in.py")),
        )

    def test_the_outdir_and_source_are_absolute_whatever_they_were_given_as(self) -> None:
        previous = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, previous)
        line = soffice.command_line(
            soffice.Tool("/opt/lo/soffice", "PATH", ("/opt/lo/soffice",)),
            profile=self.root / "profile",
            outdir=Path("relative-out"),
            source=Path("sub") / "a.docx",
            family="word",
        )
        self.assertEqual(Path(line[line.index("--outdir") + 1]), self.root / "relative-out")
        self.assertEqual(Path(line[-1]), self.root / "sub" / "a.docx")
        self.assertTrue(all(isinstance(word, str) for word in line))


# ---- Session: the throw-away profile


class FakeCase(FolderCase):
    """A temporary folder and the fake soffice, started the way jzr starts a ``.py`` tool."""

    def setUp(self) -> None:
        super().setUp()
        self.log = self.root / "fake.log"
        clean = {k: v for k, v in os.environ.items() if not k.startswith("FAKE_SOFFICE_")}
        patch = mock.patch.dict(
            os.environ, {**clean, "FAKE_SOFFICE_LOG": str(self.log)}, clear=True
        )
        patch.start()
        self.addCleanup(patch.stop)
        self.tool = soffice.Tool(str(FAKE), "environment", (sys.executable, str(FAKE)))
        self.work = self.root / "work"
        self.work.mkdir()

    def scenario(self, text: str) -> None:
        os.environ["FAKE_SOFFICE_SCENARIO"] = text

    def calls(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def source(self, name: str = "report.docx") -> Path:
        return self.touch(f"work/{name}", b"stand-in document")

    def names(self, folder: Path) -> list[str]:
        return sorted(entry.name for entry in folder.iterdir())

    def assertNoHiddenFolders(self, folder: Path) -> None:
        self.assertEqual([n for n in self.names(folder) if n.startswith(".jzr-office-")], [])


class SessionProfileTests(FakeCase):
    def test_the_profile_exists_inside_the_block_and_is_gone_after_it(self) -> None:
        with soffice.Session(self.tool) as session:
            profile = session.profile
            self.assertIsInstance(profile, Path)
            self.assertTrue(profile.is_dir())
        self.assertFalse(profile.exists())

    def test_the_profile_is_under_the_system_temporary_folder(self) -> None:
        base = self.root / "tmp"
        base.mkdir()
        with mock.patch.object(tempfile, "tempdir", str(base)):
            with soffice.Session(self.tool) as session:
                self.assertIn(base, session.profile.resolve().parents)

    def test_the_profile_is_seeded_with_the_three_security_values(self) -> None:
        with soffice.Session(self.tool) as session:
            registry = session.profile / "user" / "registrymodifications.xcu"
            values = seeded_values(registry.read_text(encoding="utf-8"))
        self.assertEqual(values[(SCRIPTING, "MacroSecurityLevel")], "3")
        self.assertEqual(values[(SCRIPTING, "DisableMacrosExecution")], "true")
        self.assertEqual(values[(SCRIPTING, "BlockUntrustedRefererLinks")], "true")

    def test_the_profile_is_removed_after_an_exception_too(self) -> None:
        with self.assertRaises(ValueError):
            with soffice.Session(self.tool) as session:
                profile = session.profile
                raise ValueError("boom")
        self.assertFalse(profile.exists())

    def test_every_session_has_its_own_profile(self) -> None:
        with soffice.Session(self.tool) as first:
            with soffice.Session(self.tool) as second:
                self.assertNotEqual(first.profile, second.profile)
                self.assertTrue(first.profile.is_dir() and second.profile.is_dir())

    def test_a_conversion_sees_the_seeded_profile_and_it_is_removed_afterwards(self) -> None:
        with soffice.Session(self.tool) as session:
            session.convert(self.source(), self.root / "out" / "a.pdf", "word")
            profile = session.profile
        (call,) = self.calls()
        self.assertEqual(Path(call["profile"]), profile)
        self.assertTrue(call["profile_exists"])
        values = seeded_values(call["registry"])
        self.assertEqual(values[(SCRIPTING, "MacroSecurityLevel")], "3")
        self.assertEqual(values[(SCRIPTING, "DisableMacrosExecution")], "true")
        self.assertEqual(values[(SCRIPTING, "BlockUntrustedRefererLinks")], "true")
        self.assertFalse(profile.exists())

    def test_the_profile_is_passed_as_a_file_uri_and_shared_by_the_files_of_a_run(self) -> None:
        with soffice.Session(self.tool) as session:
            session.convert(self.source("a.docx"), self.root / "out" / "a.pdf", "word")
            session.convert(self.source("b.docx"), self.root / "out" / "b.pdf", "word")
            profile = session.profile
        first, second = self.calls()
        argument = f"-env:UserInstallation={profile.as_uri()}"
        self.assertIn(argument, first["argv"])
        self.assertIn(argument, second["argv"])
        self.assertNotEqual(first["pid"], second["pid"])


# ---- Session.convert with the fake


class ConvertTests(FakeCase):
    def convert(  # noqa: ANN201
        self, target: Path, name: str = "report.docx", *, family="word", pdfa=False, **more
    ):  # noqa: ANN001, ANN003
        with soffice.Session(self.tool) as session:
            return session.convert(self.source(name), target, family, pdfa=pdfa, **more)

    def test_success_moves_the_pdf_to_the_target_and_returns_its_pages(self) -> None:
        self.scenario("pdf:3")
        target = self.root / "out" / "result.pdf"
        pages = self.convert(target)
        self.assertEqual(pages, 3)
        self.assertIsInstance(pages, int)
        reader = PdfReader(target)
        self.assertEqual(len(reader.pages), 3)
        # The PDF the fake wrote for this source, under another name.
        self.assertEqual(reader.metadata.title if reader.metadata else None, "report.docx")

    def test_the_target_has_its_own_name_not_the_one_libreoffice_gave_the_pdf(self) -> None:
        self.scenario("pdf:1")
        target = self.root / "out" / "CV 2026 (final).pdf"
        self.assertEqual(self.convert(target), 1)
        self.assertEqual(self.names(self.root / "out"), ["CV 2026 (final).pdf"])

    def test_the_targets_folder_is_made_when_it_is_missing(self) -> None:
        target = self.root / "a" / "b" / "c" / "result.pdf"
        self.convert(target)
        self.assertTrue(target.is_file())

    def test_an_existing_target_is_replaced(self) -> None:
        self.scenario("pdf:2")
        target = self.touch("out/result.pdf", b"OLD")
        self.assertEqual(self.convert(target), 2)
        self.assertEqual(len(PdfReader(target).pages), 2)

    def test_nothing_but_the_target_is_left_in_its_folder(self) -> None:
        target = self.root / "out" / "result.pdf"
        self.convert(target)
        self.assertEqual(self.names(target.parent), ["result.pdf"])

    def test_the_output_goes_to_a_hidden_folder_beside_the_target_that_is_gone_afterwards(
        self,
    ) -> None:
        target = self.root / "out" / "result.pdf"
        self.convert(target)
        (call,) = self.calls()
        outdir = Path(call["argv"][call["argv"].index("--outdir") + 1])
        self.assertTrue(outdir.name.startswith(".jzr-office-"), outdir)
        self.assertEqual(outdir.parent.resolve(), target.parent.resolve())
        self.assertTrue(call["outdir_exists"])
        self.assertFalse(outdir.exists())

    def test_libreoffice_gets_the_absolute_source_and_the_filter_of_the_family(self) -> None:
        source = self.source("deck.pptx")
        with soffice.Session(self.tool) as session:
            session.convert(source, self.root / "a.pdf", "slides")
            session.convert(source, self.root / "b.pdf", "word")
        slides, word = self.calls()
        self.assertEqual(slides["argv"][-1], str(source))
        self.assertEqual(
            slides["argv"][slides["argv"].index("--convert-to") + 1], "pdf:impress_pdf_Export"
        )
        self.assertEqual(
            word["argv"][word["argv"].index("--convert-to") + 1], "pdf:writer_pdf_Export"
        )

    def test_pdfa_reaches_the_filter(self) -> None:
        self.convert(self.root / "plain.pdf")
        self.convert(self.root / "archive.pdf", pdfa=True)
        plain, archive = self.calls()
        self.assertNotIn("SelectPdfVersion", " ".join(plain["argv"]))
        self.assertEqual(
            archive["argv"][archive["argv"].index("--convert-to") + 1],
            "pdf:writer_pdf_Export" + PDFA_OPTIONS,
        )

    def test_a_relative_source_is_passed_as_an_absolute_path(self) -> None:
        self.source()
        previous = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, previous)
        with soffice.Session(self.tool) as session:
            session.convert(Path("work") / "report.docx", self.root / "r.pdf", "word")
        (call,) = self.calls()
        self.assertEqual(Path(call["argv"][-1]), self.root / "work" / "report.docx")

    def test_each_failure_raises_the_could_not_convert_error_and_leaves_no_trace(self) -> None:
        for scenario in ("nothing", "error", "notpdf", "two", "empty"):
            with self.subTest(scenario=scenario):
                self.scenario(scenario)
                target = self.root / f"out-{scenario}" / "result.pdf"
                with self.assertRaises(soffice.SofficeError) as caught:
                    self.convert(target)
                self.assertEqual(str(caught.exception), of.FAILED)
                self.assertNotIsInstance(caught.exception, soffice.NotFoundError)
                self.assertFalse(target.exists())
                self.assertEqual(self.names(target.parent), [])

    def test_a_broken_pdf_is_reported_without_noise_from_the_pdf_reader(self) -> None:
        self.scenario("notpdf")
        captured = io.StringIO()
        with contextlib.redirect_stderr(captured), contextlib.redirect_stdout(captured):
            with self.assertRaises(soffice.SofficeError):
                self.convert(self.root / "out" / "result.pdf")
        self.assertEqual(captured.getvalue(), "")

    def test_a_failure_leaves_an_existing_target_as_it_was(self) -> None:
        for scenario in ("nothing", "error", "notpdf", "two", "empty"):
            with self.subTest(scenario=scenario):
                self.scenario(scenario)
                target = self.touch(f"keep-{scenario}/result.pdf", b"OLD BYTES")
                with self.assertRaises(soffice.SofficeError):
                    self.convert(target)
                self.assertEqual(target.read_bytes(), b"OLD BYTES")
                self.assertEqual(self.names(target.parent), ["result.pdf"])

    def test_the_session_still_works_after_a_failed_file(self) -> None:
        with soffice.Session(self.tool) as session:
            self.scenario("error")
            with self.assertRaises(soffice.SofficeError):
                session.convert(self.source("bad.docx"), self.root / "bad.pdf", "word")
            self.scenario("pdf:4")
            self.assertEqual(session.convert(self.source(), self.root / "good.pdf", "word"), 4)
        self.assertFalse((self.root / "bad.pdf").exists())
        self.assertEqual(len(PdfReader(self.root / "good.pdf").pages), 4)

    def test_a_pdf_with_a_different_stem_than_the_source_is_not_mistaken_for_missing(self) -> None:
        # The fake names its output after the source; a source with dots and spaces in its name.
        self.scenario("pdf:2")
        self.assertEqual(self.convert(self.root / "x.pdf", "my.report v2.docx"), 2)

    # -- a format other than pdf

    def test_every_other_format_is_moved_to_the_target_and_returns_none(self) -> None:
        for to, family in FAMILY.items():
            with self.subTest(to=to):
                target = self.root / f"out-{to}" / f"result.{to}"
                self.assertIsNone(self.convert(target, family=family, to=to))
                # What the stand-in wrote for this format, under the target's name.
                self.assertEqual(target.read_bytes(), of.document(to))
                self.assertEqual(self.names(target.parent), [f"result.{to}"])

    def test_the_filter_of_the_format_reaches_libreoffice(self) -> None:
        for to, family in FAMILY.items():
            with self.subTest(to=to):
                self.convert(self.root / f"o{to}" / f"r.{to}", family=family, to=to)
                filters = [c["argv"][c["argv"].index("--convert-to") + 1] for c in self.calls()]
                self.assertEqual(filters[-1], FILTERS[to])

    def test_the_hidden_folder_is_gone_after_a_conversion_to_another_format(self) -> None:
        target = self.root / "out" / "result.odt"
        self.convert(target, to="odt")
        (call,) = self.calls()
        outdir = Path(call["argv"][call["argv"].index("--outdir") + 1])
        self.assertTrue(outdir.name.startswith(".jzr-office-"), outdir)
        self.assertEqual(outdir.parent.resolve(), target.parent.resolve())
        self.assertFalse(outdir.exists())

    def test_an_existing_target_of_another_format_is_replaced(self) -> None:
        target = self.touch("out/result.docx", b"OLD")
        self.assertIsNone(self.convert(target, to="docx"))
        self.assertEqual(target.read_bytes(), of.document("docx"))

    def test_the_result_is_named_after_the_format_not_after_the_target(self) -> None:
        # The stand-in names its file <source stem>.<format>; the target has another name.
        target = self.root / "out" / "Final (v2).odp"
        self.convert(target, "My Deck.pptx", family="slides", to="odp")
        self.assertEqual(target.read_bytes(), of.document("odp"))

    def test_other_files_beside_the_result_are_ignored_and_go_with_the_folder(self) -> None:
        self.scenario("stray")
        for to in ("docx", "pptx", "rtf"):
            with self.subTest(to=to):
                target = self.root / f"out-{to}" / f"result.{to}"
                self.assertIsNone(self.convert(target, family=FAMILY[to], to=to))
                self.assertEqual(target.read_bytes(), of.document(to))
                self.assertEqual(self.names(target.parent), [f"result.{to}"])

    def test_other_files_beside_a_pdf_are_ignored_too(self) -> None:
        self.scenario("stray")
        target = self.root / "out" / "result.pdf"
        self.assertEqual(self.convert(target), 2)
        self.assertEqual(self.names(target.parent), ["result.pdf"])

    def test_each_failure_to_write_another_format_is_the_could_not_convert_error(self) -> None:
        # nothing: no file; error: exit 1; crash: exit 134 with a .tmp and a lock file;
        # empty: 0 bytes; notpdf: text; wrong: a document of the other family; two: two results.
        scenarios = ("nothing", "error", "crash", "empty", "notpdf", "wrong", "two")
        for to in ("docx", "pptx"):
            for scenario in scenarios:
                with self.subTest(to=to, scenario=scenario):
                    self.scenario(scenario)
                    target = self.root / f"out-{to}-{scenario}" / f"result.{to}"
                    with self.assertRaises(soffice.SofficeError) as caught:
                        self.convert(target, family=FAMILY[to], to=to)
                    self.assertEqual(str(caught.exception), of.FAILED)
                    self.assertFalse(target.exists())
                    self.assertEqual(self.names(target.parent), [])

    def test_a_failure_to_write_another_format_leaves_an_existing_target_as_it_was(self) -> None:
        for scenario in ("nothing", "error", "crash", "empty", "notpdf", "wrong", "two"):
            with self.subTest(scenario=scenario):
                self.scenario(scenario)
                target = self.touch(f"keep-{scenario}/result.odt", b"OLD BYTES")
                with self.assertRaises(soffice.SofficeError):
                    self.convert(target, to="odt")
                self.assertEqual(target.read_bytes(), b"OLD BYTES")
                self.assertEqual(self.names(target.parent), ["result.odt"])

    def test_a_result_of_the_wrong_family_is_judged_by_its_content(self) -> None:
        # The file is called .rtf and is a Word document by its name; inside it is a presentation.
        self.scenario("wrong")
        with self.assertRaises(soffice.SofficeError) as caught:
            self.convert(self.root / "o" / "r.rtf", to="rtf")
        self.assertEqual(str(caught.exception), of.FAILED)

    def test_a_pdf_run_that_crashes_without_a_result_fails_the_same_way(self) -> None:
        self.scenario("crash")
        target = self.touch("out/result.pdf", b"OLD BYTES")
        with self.assertRaises(soffice.SofficeError) as caught:
            self.convert(target)
        self.assertEqual(str(caught.exception), of.FAILED)
        self.assertEqual(self.names(target.parent), ["result.pdf"])
        self.assertEqual(target.read_bytes(), b"OLD BYTES")

    def test_a_family_that_cannot_be_written_as_the_format_is_refused_before_anything_runs(
        self,
    ) -> None:
        for family, to in (("slides", "docx"), ("word", "pptx"), ("slides", "rtf")):
            with self.subTest(family=family, to=to):
                target = self.root / "out" / f"result.{to}"
                with self.assertRaises(ValueError):
                    self.convert(target, family=family, to=to)
                self.assertFalse(target.exists())
        self.assertEqual(self.calls(), [])

    def test_pdfa_with_another_format_is_refused_before_anything_runs(self) -> None:
        with self.assertRaises(ValueError):
            self.convert(self.root / "out" / "result.docx", to="docx", pdfa=True)
        self.assertEqual(self.calls(), [])

    def test_the_timeout_applies_to_other_formats_too(self) -> None:
        self.scenario("sleep")
        target = self.touch("out/result.docx", b"OLD BYTES")
        with mock.patch.object(soffice, "TIMEOUT", 1.5):
            with self.assertRaises(soffice.SofficeError) as caught:
                self.convert(target, to="docx")
        self.assertEqual(str(caught.exception), "took longer than 1.5 s")
        self.assertEqual(target.read_bytes(), b"OLD BYTES")
        self.assertEqual(self.names(target.parent), ["result.docx"])
        (call,) = self.calls()
        self.assertEqual(of.wait_until_gone([call["pid"], call["child"]]), [])

    def test_the_timeout_stops_the_whole_process_tree_and_cleans_up(self) -> None:
        self.scenario("sleep")
        target = self.touch("out/result.pdf", b"OLD BYTES")
        started = time.monotonic()
        with mock.patch.object(soffice, "TIMEOUT", 1.5):
            with self.assertRaises(soffice.SofficeError) as caught:
                self.convert(target)
        elapsed = time.monotonic() - started
        self.assertEqual(str(caught.exception), "took longer than 1.5 s")
        self.assertLess(elapsed, 15)
        self.assertEqual(target.read_bytes(), b"OLD BYTES")
        self.assertEqual(self.names(target.parent), ["result.pdf"])
        (call,) = self.calls()
        self.assertIsNotNone(call["child"], "the fake did not get as far as starting its child")
        self.assertEqual(of.wait_until_gone([call["pid"], call["child"]]), [])
        # The hidden folder was there while it ran and is not any more.
        self.assertTrue(call["outdir_exists"])

    def test_the_timeout_is_read_when_convert_runs(self) -> None:
        self.scenario("sleep")
        with soffice.Session(self.tool) as session:
            with mock.patch.object(soffice, "TIMEOUT", 1.25):
                with self.assertRaises(soffice.SofficeError) as caught:
                    session.convert(self.source(), self.root / "a.pdf", "word")
        self.assertEqual(str(caught.exception), "took longer than 1.25 s")

    def test_the_default_timeout_is_120_seconds(self) -> None:
        self.assertEqual(soffice.TIMEOUT, 120.0)

    def test_the_session_goes_on_after_a_timeout(self) -> None:
        with soffice.Session(self.tool) as session:
            self.scenario("sleep")
            with mock.patch.object(soffice, "TIMEOUT", 1.5):
                with self.assertRaises(soffice.SofficeError):
                    session.convert(self.source("slow.docx"), self.root / "slow.pdf", "word")
            self.scenario("pdf:2")
            self.assertEqual(session.convert(self.source(), self.root / "fast.pdf", "word"), 2)
        self.assertEqual(self.names(self.root / "work"), ["report.docx", "slow.docx"])

    @unittest.skipIf(os.name == "nt", "sends SIGINT to this process")
    def test_ctrl_c_stops_the_whole_process_tree_cleans_up_and_goes_on(self) -> None:
        self.scenario("sleep")
        target = self.touch("out/result.pdf", b"OLD BYTES")

        def started() -> bool:
            try:
                return any(call["child"] for call in self.calls())
            except ValueError:  # the fake is in the middle of writing its line
                return False

        with mock.patch.object(soffice, "TIMEOUT", 30.0):
            with self.assertRaises(KeyboardInterrupt):
                with of.interrupt_when(started) as sent:
                    self.convert(target)
        self.assertTrue(sent.is_set())
        self.assertEqual(target.read_bytes(), b"OLD BYTES")
        self.assertEqual(self.names(target.parent), ["result.pdf"])
        (call,) = self.calls()
        self.assertEqual(of.wait_until_gone([call["pid"], call["child"]]), [])
        self.assertFalse(Path(call["profile"]).exists())


class FakeStandInTests(FakeCase):
    """The stand-in itself: the tests above rest on what it writes and logs."""

    def run_fake(self, *args: str):  # noqa: ANN201
        import subprocess

        return subprocess.run(
            [sys.executable, str(FAKE), *args], capture_output=True, text=True, check=False
        )

    def test_it_writes_a_pdf_named_after_the_source_with_the_asked_pages(self) -> None:
        self.scenario("pdf:5")
        source = self.source("My Doc.odt")
        out = self.root / "o"
        out.mkdir()
        done = self.run_fake("--convert-to", "pdf", "--outdir", str(out), str(source))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.names(out), ["My Doc.pdf"])
        self.assertEqual(len(PdfReader(out / "My Doc.pdf").pages), 5)

    def test_it_names_its_output_after_the_format_of_the_filter(self) -> None:
        self.scenario("pdf:2")
        for to, filter_name in FILTERS.items():
            with self.subTest(to=to):
                out = self.root / f"o-{to}"
                out.mkdir()
                done = self.run_fake(
                    "--convert-to", filter_name, "--outdir", str(out), str(self.source("A b.odt"))
                )
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(self.names(out), [f"A b.{to}"])
                self.assertEqual((out / f"A b.{to}").read_bytes(), of.document(to))

    def test_the_stray_two_and_crash_scenarios(self) -> None:
        source = self.source("A.docx")
        cases = {
            "stray": (0, [".~lock.A.docx#", "A.docx", "A.docx.tmp"]),
            "two": (0, ["A-2.docx", "A.docx"]),
            "crash": (134, [".~lock.A.docx#", "A.docx.tmp"]),
            "nothing": (0, []),
            "empty": (0, ["A.docx"]),
        }
        for scenario, (code, names) in cases.items():
            with self.subTest(scenario=scenario):
                os.environ["FAKE_SOFFICE_SCENARIO"] = scenario
                out = self.root / f"s-{scenario}"
                out.mkdir()
                done = self.run_fake(
                    "--convert-to", FILTERS["docx"], "--outdir", str(out), str(source)
                )
                self.assertEqual(done.returncode, code, done.stderr)
                self.assertEqual(self.names(out), names)
        self.assertEqual((self.root / "s-empty" / "A.docx").read_bytes(), b"")

    def test_by_name_overrides_the_scenario(self) -> None:
        os.environ["FAKE_SOFFICE_BY_NAME"] = "bad=error,two=pdf:7"
        out = self.root / "o"
        out.mkdir()
        bad = self.run_fake(
            "--convert-to", "pdf", "--outdir", str(out), str(self.source("bad.docx"))
        )
        self.assertEqual(
            (bad.returncode, bad.stderr.strip()), (1, "Error: source file could not be loaded")
        )
        good = self.run_fake(
            "--convert-to", "pdf", "--outdir", str(out), str(self.source("two.docx"))
        )
        self.assertEqual(good.returncode, 0)
        self.assertEqual(len(PdfReader(out / "two.pdf").pages), 7)


if __name__ == "__main__":
    unittest.main()
