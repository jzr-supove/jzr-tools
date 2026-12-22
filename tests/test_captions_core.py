"""`jzr_tools.core.captions`: which track is chosen, how it is read and how it is written.

The behaviour is docs/features/transcript/spec.md. The shapes of the information
and of the caption files are the ones yt-dlp gets from YouTube. The module is
imported inside each test, so that each one reports for itself.
"""

from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

SRC_PATH = Path(__file__).resolve().parents[1] / "src"
NO_CAPTIONS = "the video has no captions"
EMPTY = "the captions are empty"
PLAYLIST = "this is a playlist; give the URL of one video"

# What YouTube's automatic captions look like as vtt: each caption repeats the
# line before, with 10 ms captions in between. The lines of one space are part of
# their caption; only a truly empty line ends one.
ROLLED_VTT = "\n".join(
    [
        "WEBVTT",
        "Kind: captions",
        "Language: en",
        "",
        "00:00:04.280 --> 00:00:06.830 align:start position:0%",
        " ",
        "This<00:00:04.760><c> is</c><00:00:04.960><c> a</c><00:00:05.000><c> three.</c>",
        "",
        "00:00:06.830 --> 00:00:06.840 align:start position:0%",
        "This is a three.",
        " ",
        "",
        "00:00:06.840 --> 00:00:08.350 align:start position:0%",
        "This is a three.",
        "and<00:00:07.040><c> rendered</c>",
        "",
        "00:00:08.350 --> 00:00:08.360 align:start position:0%",
        "and rendered",
        " ",
        "",
        "00:00:08.360 --> 00:00:10.000 align:start position:0%",
        "and rendered",
        "at<00:00:08.500><c> a</c><00:00:08.700><c> low</c><00:00:08.900><c> resolution</c>",
        "",
    ]
)


def captions():  # noqa: ANN201
    return importlib.import_module("jzr_tools.core.captions")


def formats(*extensions: str) -> list[dict[str, str]]:
    extensions = extensions or ("json3", "srv1", "srv2", "srv3", "ttml", "srt", "vtt")
    return [{"ext": ext, "url": f"https://example.test/timedtext?fmt={ext}"} for ext in extensions]


def video(
    language: str | None = None, subs: tuple[str, ...] = (), auto: tuple[str, ...] = ()
) -> dict[str, object]:
    """yt-dlp's information of one video, with every format for every key."""
    return {
        "id": "abc123",
        "title": "Clip abc123",
        "language": language,
        "subtitles": {key: formats() for key in subs},
        "automatic_captions": {key: formats() for key in auto},
    }


def json3(*events: tuple[int, int, str]) -> bytes:
    """json3 from (start ms, duration ms, text)."""
    found = [
        {"tStartMs": start, "dDurationMs": duration, "segs": [{"utf8": text}]}
        for start, duration, text in events
    ]
    return json.dumps({"events": found}, ensure_ascii=False).encode("utf-8")


class ChooseCase(unittest.TestCase):
    def choose(self, info: dict[str, object], lang: str | None = None):  # noqa: ANN201
        return captions().choose(info, lang)

    def assert_key(
        self, info: dict[str, object], key: str, automatic: bool, lang: str | None = None
    ):  # noqa: ANN201
        choice = self.choose(info, lang)
        self.assertEqual((choice.track.key, choice.track.automatic), (key, automatic), choice)
        return choice

    def assert_failure(
        self, info: dict[str, object], message: str, lang: str | None = None
    ) -> None:
        module = captions()
        with self.assertRaises(module.CaptionError) as caught:
            module.choose(info, lang)
        self.assertEqual(str(caught.exception), message)


class WantedLanguageTests(ChooseCase):
    def test_the_uploaders_plain_language_wins_over_automatic_captions(self) -> None:
        info = video("en-US", subs=("en",), auto=("en", "en-orig", "de"))
        choice = self.choose(info)
        track = captions().Track(
            key="en", lang="en", ext="json3", automatic=False, translated=False
        )
        self.assertEqual(choice.track, track)
        self.assertEqual(choice.notes, ())

    def test_the_orig_track_is_the_spoken_language_of_the_automatic_captions(self) -> None:
        choice = self.choose(video("en-US", auto=("de", "en-orig")))
        track = captions().Track(
            key="en-orig", lang="en", ext="json3", automatic=True, translated=False
        )
        self.assertEqual(choice.track, track)
        self.assertEqual(choice.notes, ("automatic captions (en)",))

    def test_orig_is_preferred_to_the_plain_code_beside_it(self) -> None:
        # The plain "en" is listed first; next to en-orig it counts as a translation.
        for auto in (("en", "en-orig", "de"), ("de", "en-orig", "en")):
            with self.subTest(auto=auto):
                choice = self.assert_key(video("en", auto=auto), "en-orig", True)
                self.assertFalse(choice.track.translated)

    def test_another_code_than_orig_is_a_machine_translation(self) -> None:
        choice = self.choose(video("en", auto=("en-orig", "de")), "de")
        track = captions().Track(key="de", lang="de", ext="json3", automatic=True, translated=True)
        self.assertEqual(choice.track, track)
        self.assertEqual(choice.notes, ("automatic captions, machine-translated (de)",))

    def test_without_an_orig_key_no_automatic_track_is_a_translation(self) -> None:
        choice = self.choose(video("de", auto=("de",)))
        self.assertFalse(choice.track.translated)
        self.assertTrue(choice.track.automatic)
        self.assertEqual(choice.notes, ("automatic captions (de)",))

    def test_the_videos_language_comes_before_the_orig_key(self) -> None:
        self.assert_key(video("de", subs=("en", "de"), auto=("en-orig",)), "de", False)

    def test_the_orig_key_gives_the_language_when_the_video_names_none(self) -> None:
        choice = self.assert_key(
            video(None, subs=("de", "en"), auto=("de-orig", "en")), "de", False
        )
        self.assertEqual(choice.notes, ())

    def test_lang_comes_before_the_videos_language(self) -> None:
        choice = self.assert_key(video("en", subs=("en", "de")), "de", False, "de")
        self.assertEqual(choice.notes, ())

    def test_uploader_in_another_region_wins_over_automatic_captions(self) -> None:
        choice = self.assert_key(video("en", subs=("en-GB",), auto=("en-orig",)), "en-GB", False)
        self.assertEqual(choice.track.lang, "en-GB")
        self.assertEqual(choice.notes, ())

    def test_the_same_code_beats_the_plain_language_and_another_region(self) -> None:
        self.assert_key(video("en-US", subs=("en-GB", "en", "en-US")), "en-US", False)

    def test_the_plain_language_beats_another_region(self) -> None:
        self.assert_key(video("en-US", subs=("en-GB", "en")), "en", False)

    def test_another_region_of_the_videos_language_is_taken(self) -> None:
        for language, key in (("en-US", "en-GB"), ("pt-BR", "pt-PT"), ("en", "en-GB")):
            with self.subTest(language=language, key=key):
                choice = self.assert_key(video(language, subs=("fr", key)), key, False)
                self.assertEqual(choice.notes, ())

    def test_lang_without_a_region_takes_any_region(self) -> None:
        choice = self.assert_key(video("fr", subs=("fr", "en-GB")), "en-GB", False, "en")
        self.assertEqual(choice.notes, ())

    def test_lang_with_a_region_never_gives_another_region(self) -> None:
        self.assert_failure(
            video("pt-BR", subs=("pt-PT",)), "no captions in pt-BR (uploader: pt-PT)", "pt-BR"
        )
        self.assert_failure(
            video("en", subs=("en-GB",)), "no captions in en-US (uploader: en-GB)", "en-US"
        )

    def test_lang_with_a_region_takes_the_plain_language(self) -> None:
        self.assert_key(video("en", subs=("en", "pt")), "pt", False, "pt-BR")

    def test_lang_with_a_region_skips_the_other_region_for_the_automatic_one(self) -> None:
        info = video("en", subs=("pt-PT",), auto=("en-orig", "pt-BR"))
        choice = self.assert_key(info, "pt-BR", True, "pt-BR")
        self.assertEqual(choice.notes, ("automatic captions, machine-translated (pt-BR)",))

    def test_codes_match_without_regard_to_case(self) -> None:
        self.assert_key(video("fr", subs=("fr", "pt-BR")), "pt-BR", False, "PT-br")
        self.assert_key(video("EN-us", subs=("fr", "en-US")), "en-US", False)

    def test_orig_counts_as_its_language_for_lang(self) -> None:
        choice = self.assert_key(video("de", auto=("en-orig",)), "en-orig", True, "en")
        self.assertEqual(choice.track.lang, "en")
        self.assertEqual(choice.notes, ("automatic captions (en)",))

    def test_lang_never_falls_back_to_another_language(self) -> None:
        self.assert_failure(
            video("en", subs=("en",), auto=("en-orig",)),
            "no captions in ja (uploader: en; automatic: en)",
            "ja",
        )


class FallbackTests(ChooseCase):
    def test_first_the_uploaders_english(self) -> None:
        choice = self.assert_key(video("ja", subs=("fr", "en"), auto=("de",)), "en", False)
        self.assertEqual(choice.notes, ("no captions in ja; using en",))

    def test_then_the_uploaders_first_track(self) -> None:
        choice = self.assert_key(
            video("ja", subs=("fr", "de"), auto=("ko-orig", "en")), "fr", False
        )
        self.assertEqual(choice.notes, ("no captions in ja; using fr",))

    def test_then_the_orig_track(self) -> None:
        choice = self.assert_key(video("ja", auto=("en", "ko-orig")), "ko-orig", True)
        self.assertCountEqual(
            choice.notes, ("no captions in ja; using ko", "automatic captions (ko)")
        )

    def test_then_the_automatic_english(self) -> None:
        choice = self.assert_key(video("ja", auto=("de", "en", "fr")), "en", True)
        self.assertCountEqual(
            choice.notes, ("no captions in ja; using en", "automatic captions (en)")
        )

    def test_then_the_first_automatic_track(self) -> None:
        choice = self.assert_key(video("ja", auto=("de", "fr")), "de", True)
        self.assertCountEqual(
            choice.notes, ("no captions in ja; using de", "automatic captions (de)")
        )

    def test_with_no_known_language_there_is_nothing_to_miss(self) -> None:
        choice = self.assert_key(video(None, subs=("fr", "en")), "en", False)
        self.assertEqual(choice.notes, ())
        choice = self.assert_key(video(None, auto=("de", "fr")), "de", True)
        self.assertEqual(choice.notes, ("automatic captions (de)",))


class TrackFormatTests(ChooseCase):
    def test_the_format_is_json3_then_vtt_then_srt_whatever_the_listed_order(self) -> None:
        cases = {
            ("ttml", "srt", "vtt", "json3"): "json3",
            ("srt", "srv3", "vtt"): "vtt",
            ("ttml", "srt"): "srt",
            ("vtt", "vtt"): "vtt",
        }
        for offered, expected in cases.items():
            with self.subTest(offered=offered):
                info = video("en")
                info["subtitles"] = {"en": formats(*offered)}
                self.assertEqual(self.choose(info).track.ext, expected)

    def test_an_automatic_key_that_lists_vtt_twice_once_without_a_name(self) -> None:
        info = video("en")
        info["automatic_captions"] = {
            "en-orig": [
                {"ext": "vtt", "url": "https://example.test/a", "name": "English (Original)"},
                {"ext": "vtt", "url": "https://example.test/b"},
            ]
        }
        self.assertEqual(self.choose(info).track.ext, "vtt")

    def test_a_key_offered_in_no_known_format_is_not_a_track(self) -> None:
        info = video("en", auto=("en-orig",))
        info["subtitles"] = {"en": formats("ttml", "srv3")}
        self.assert_key(info, "en-orig", True)

    def test_a_live_chat_replay_is_not_a_track(self) -> None:
        info = video("en")
        info["subtitles"] = {"live_chat": [{"ext": "json", "url": "https://example.test/chat"}]}
        self.assert_failure(info, NO_CAPTIONS)
        self.assert_failure(info, NO_CAPTIONS, "en")


class NothingToChooseTests(ChooseCase):
    def test_missing_null_and_empty_lists_are_no_captions(self) -> None:
        cases = {
            "missing": {"id": "abc123"},
            "null": {"language": None, "subtitles": None, "automatic_captions": None},
            "empty": {"language": "en", "subtitles": {}, "automatic_captions": {}},
            "no formats": {"language": "en", "subtitles": {"en": []}},
        }
        for name, info in cases.items():
            for lang in (None, "de"):
                with self.subTest(name, lang=lang):
                    self.assert_failure(info, NO_CAPTIONS, lang)

    def test_one_missing_dictionary_does_not_hide_the_other(self) -> None:
        only_auto = {"subtitles": None, "automatic_captions": {"de": formats()}}
        self.assert_key(only_auto, "de", True)
        only_subs = {"subtitles": {"de": formats()}}
        self.assert_key(only_subs, "de", False)

    def test_a_playlist_is_refused(self) -> None:
        info = {"_type": "playlist", "id": "PL1", "entries": [{"id": "a"}]}
        self.assert_failure(info, PLAYLIST)
        self.assert_failure(info, PLAYLIST, "en")

    def test_the_failure_lists_the_uploaders_and_the_spoken_automatic_language(self) -> None:
        info = video("en", subs=("de", "en"), auto=("en-orig", "de", "fr"))
        self.assert_failure(
            info, "no captions in ja (uploader: de, en; automatic: en and 2 translations)", "ja"
        )

    def test_an_empty_part_is_left_out_of_the_failure(self) -> None:
        self.assert_failure(
            video("en", auto=("en-orig", "de", "fr")),
            "no captions in ja (automatic: en and 2 translations)",
            "ja",
        )
        self.assert_failure(
            video("en", subs=("de", "en")), "no captions in ja (uploader: de, en)", "ja"
        )

    def test_without_an_orig_key_every_automatic_language_is_listed(self) -> None:
        self.assert_failure(
            video("en", auto=("de", "en")), "no captions in ja (automatic: de, en)", "ja"
        )

    def test_an_orig_key_alone_has_no_translations_to_count(self) -> None:
        self.assert_failure(
            video("en", auto=("en-orig",)), "no captions in ja (automatic: en)", "ja"
        )


class ParseCase(unittest.TestCase):
    def parse(self, data: bytes | str, ext: str, *, automatic: bool = False) -> list[tuple]:
        if isinstance(data, str):
            data = data.encode("utf-8")
        cues = captions().parse(data, ext, automatic=automatic)
        return [(round(cue.start, 3), round(cue.end, 3), cue.text) for cue in cues]

    def assert_empty(self, data: bytes | str, ext: str) -> None:
        module = captions()
        if isinstance(data, str):
            data = data.encode("utf-8")
        with self.assertRaises(module.CaptionError) as caught:
            module.parse(data, ext)
        self.assertEqual(str(caught.exception), EMPTY)


class Json3Tests(ParseCase):
    def test_an_event_becomes_a_caption_with_times_in_seconds(self) -> None:
        data = json3((4220, 1180, "This is a 3."), (3723004, 996, "Later."))
        self.assertEqual(
            self.parse(data, "json3"),
            [(4.22, 5.4, "This is a 3."), (3723.004, 3724.0, "Later.")],
        )

    def test_automatic_events_words_windows_and_appended_newlines(self) -> None:
        data = {
            "events": [
                {"tStartMs": 0, "dDurationMs": 90000, "id": 1, "wpWinPosId": 1},
                {
                    "tStartMs": 4280,
                    "dDurationMs": 4000,
                    "segs": [
                        {"utf8": "This"},
                        {"utf8": " is", "tOffsetMs": 480},
                        {"utf8": " a", "tOffsetMs": 680},
                        {"utf8": " three.", "tOffsetMs": 720},
                    ],
                },
                {"tStartMs": 6830, "dDurationMs": 1450, "aAppend": 1, "segs": [{"utf8": "\n"}]},
                {"tStartMs": 6840, "dDurationMs": 1510, "segs": [{"utf8": "and rendered"}]},
            ]
        }
        self.assertEqual(
            self.parse(json.dumps(data), "json3", automatic=True),
            # 4280 + 4000 overlaps the next caption, so it ends where that one starts.
            [(4.28, 6.84, "This is a three."), (6.84, 8.35, "and rendered")],
        )

    def test_an_automatic_caption_that_ends_in_time_keeps_its_end(self) -> None:
        data = json3((1000, 1000, "one"), (5000, 1000, "two"))
        self.assertEqual(
            self.parse(data, "json3", automatic=True), [(1.0, 2.0, "one"), (5.0, 6.0, "two")]
        )

    def test_the_uploaders_overlapping_times_are_kept(self) -> None:
        data = json3((1000, 5000, "one"), (3000, 1000, "two"))
        self.assertEqual(self.parse(data, "json3"), [(1.0, 6.0, "one"), (3.0, 4.0, "two")])

    def test_repeated_captions_are_not_rolled_up_in_json3(self) -> None:
        data = json3((1000, 1000, "no"), (2000, 1000, "no"))
        for automatic in (False, True):
            with self.subTest(automatic=automatic):
                self.assertEqual(
                    [text for *_, text in self.parse(data, "json3", automatic=automatic)],
                    ["no", "no"],
                )

    def test_white_space_collapses_and_the_captions_line_breaks_stay(self) -> None:
        data = json3((0, 1000, "  Hello \t  there\u00a0 \n   world  "))
        self.assertEqual(self.parse(data, "json3"), [(0.0, 1.0, "Hello there\nworld")])

    def test_zero_width_characters_go(self) -> None:
        data = json3((0, 1000, "\u200bze\u200bro\ufeff wi\u2060dth\u200b"))
        self.assertEqual(self.parse(data, "json3"), [(0.0, 1.0, "zero width")])

    def test_brackets_and_ampersands_are_not_markup_in_json3(self) -> None:
        data = json3((0, 1000, "if a < b and b > c &amp; so on"))
        self.assertEqual(self.parse(data, "json3")[0][2], "if a < b and b > c &amp; so on")

    def test_empty_captions_are_dropped(self) -> None:
        data = json3((0, 1000, "\n"), (1000, 1000, " \u200b "), (2000, 1000, "kept"))
        self.assertEqual(self.parse(data, "json3"), [(2.0, 3.0, "kept")])

    def test_text_outside_ascii_is_read_as_utf_8(self) -> None:
        data = json3((0, 1000, "Привет, こんにちは 😀"))
        self.assertEqual(self.parse(data, "json3")[0][2], "Привет, こんにちは 😀")

    def test_nothing_left_is_an_error(self) -> None:
        for name, data in {
            "no events": b'{"events": []}',
            "only a window": b'{"events": [{"tStartMs": 0, "dDurationMs": 5}]}',
            "only blanks": json3((0, 1000, "\n"), (1000, 1000, "  ")),
        }.items():
            with self.subTest(name):
                self.assert_empty(data, "json3")


class VttTests(ParseCase):
    DOCUMENT = "\r\n".join(
        [
            "\ufeffWEBVTT - a title",
            "Kind: captions",
            "Language: en",
            "",
            "STYLE",
            "::cue {",
            "  color: yellow;",
            "}",
            "",
            "NOTE",
            "written by hand, not a caption",
            "",
            "1",
            "00:00:01.000 --> 00:00:02.500 align:start position:0%",
            "<v Roger><i>Hello</i> <c.colorE5E5E5>there</c>",
            "",
            "NOTE another comment",
            "",
            "the second cue",
            "00:03.000 --> 00:04.000",
            "{\\an8}Fish &amp; chips &lt;b&gt; &#39;now&#39;&nbsp;&nbsp;ok",
            "second <00:00:03.500>line",
            "",
            "00:00:05.000 --> 00:00:06.000",
            "<i></i>",
            "",
            "01:02:03.004 --> 01:02:04.000 line:90%",
            "last",
        ]
    )

    def test_header_blocks_identifiers_settings_tags_and_entities(self) -> None:
        self.assertEqual(
            self.parse(self.DOCUMENT, "vtt"),
            [
                (1.0, 2.5, "Hello there"),
                (3.0, 4.0, "Fish & chips <b> 'now' ok\nsecond line"),
                (3723.004, 3724.0, "last"),
            ],
        )

    def test_the_uploaders_own_repetitions_stay(self) -> None:
        document = (
            "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nGo!\n\n"
            "00:00:02.000 --> 00:00:03.000\nGo!\n\n"
            "00:00:03.000 --> 00:00:04.000\nGo!\nNow.\n"
        )
        self.assertEqual(
            [text for *_, text in self.parse(document, "vtt")], ["Go!", "Go!", "Go!\nNow."]
        )

    def test_automatic_captions_that_roll_up_are_said_once(self) -> None:
        expected = [
            (4.28, 6.83, "This is a three."),
            (6.84, 8.35, "and rendered"),
            (8.36, 10.0, "at a low resolution"),
        ]
        for name, document in (("lf", ROLLED_VTT), ("crlf", ROLLED_VTT.replace("\n", "\r\n"))):
            with self.subTest(name):
                self.assertEqual(self.parse(document, "vtt", automatic=True), expected)

    def test_the_same_file_from_the_uploader_is_left_as_it_is(self) -> None:
        texts = [text for *_, text in self.parse(ROLLED_VTT, "vtt")]
        self.assertEqual(
            texts,
            [
                "This is a three.",
                "This is a three.",
                "This is a three.\nand rendered",
                "and rendered",
                "and rendered\nat a low resolution",
            ],
        )

    def test_only_leading_lines_equal_to_the_last_lines_before_are_dropped(self) -> None:
        def document(first: str, second: str) -> str:
            return (
                f"WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n{first}\n\n"
                f"00:00:02.000 --> 00:00:03.000\n{second}\n"
            )

        cases = {
            "both lines again": ("x\ny", "x\ny\nz", "z"),
            "the last line again": ("x\ny", "y\nz", "z"),
            "not at the start": ("x", "z\nx", "z\nx"),
            "not the last line before": ("x\ny", "x\nz", "x\nz"),
        }
        for name, (first, second, left) in cases.items():
            with self.subTest(name):
                cues = self.parse(document(first, second), "vtt", automatic=True)
                self.assertEqual([text for *_, text in cues], [first, left])

    def test_an_automatic_caption_ends_where_the_next_one_starts(self) -> None:
        document = (
            "WEBVTT\n\n00:00:01.000 --> 00:00:05.000\none\n\n00:00:03.000 --> 00:00:06.000\ntwo\n"
        )
        self.assertEqual(
            self.parse(document, "vtt", automatic=True), [(1.0, 3.0, "one"), (3.0, 6.0, "two")]
        )
        self.assertEqual(self.parse(document, "vtt"), [(1.0, 5.0, "one"), (3.0, 6.0, "two")])

    def test_a_file_without_captions_is_an_error(self) -> None:
        self.assert_empty("WEBVTT\nKind: captions\n\nNOTE nothing here\n", "vtt")
        self.assert_empty("WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<c></c>\n", "vtt")


class SrtTests(ParseCase):
    DOCUMENT = "\r\n".join(
        [
            "\ufeff1",
            "00:00:01,000 --> 00:00:02,500",
            "<i>Hello</i>",
            '<font color="#ffff00">second  line</font>',
            "",
            "2",
            "00:00:03,000 --> 00:00:04,000",
            "{\\an8}Tom &amp; Jerry",
            "",
            "3",
            "00:00:05,000 --> 00:00:06,000",
            "",
            "",
            "4",
            "01:02:03,004 --> 01:02:04,000",
            "42",
        ]
    )

    def test_numbers_times_and_text(self) -> None:
        self.assertEqual(
            self.parse(self.DOCUMENT, "srt"),
            [
                (1.0, 2.5, "Hello\nsecond line"),
                (3.0, 4.0, "Tom & Jerry"),
                (3723.004, 3724.0, "42"),
            ],
        )

    def test_a_file_without_captions_is_an_error(self) -> None:
        self.assert_empty("", "srt")


class WriteCase(unittest.TestCase):
    def cues(self, *items: tuple[float, float, str]) -> list:
        cue = captions().Cue
        return [cue(start, end, text) for start, end, text in items]

    def in_a_row(self, *texts: str) -> list:
        """Captions of one second each with no pause between them."""
        return self.cues(*((n, n + 1, text) for n, text in enumerate(texts)))

    def text(self, cues: list) -> str:
        return captions().to_text(cues)


class ParagraphTests(WriteCase):
    def test_captions_are_joined_with_a_space_and_end_with_one_line_break(self) -> None:
        self.assertEqual(self.text(self.in_a_row("Hello", "there\nfriend")), "Hello there friend\n")

    def test_nothing_goes_between_chinese_or_japanese_characters(self) -> None:
        for first, second in (("我们", "开始"), ("これは", "ペンです"), ("です。", "次の")):
            with self.subTest(first=first):
                self.assertEqual(self.text(self.in_a_row(first, second)), f"{first}{second}\n")

    def test_a_space_goes_between_other_scripts(self) -> None:
        for first, second in (("これは", "PDF"), ("PDF", "です"), ("안녕", "하세요")):
            with self.subTest(first=first, second=second):
                self.assertEqual(self.text(self.in_a_row(first, second)), f"{first} {second}\n")

    def test_a_pause_of_two_seconds_starts_a_paragraph(self) -> None:
        cues = self.cues((1.0, 3.0, "one"), (5.0, 6.0, "two"), (7.999, 9.0, "three"))
        self.assertEqual(self.text(cues), "one\n\ntwo three\n")

    def test_after_500_characters_a_paragraph_ends_with_the_sentence(self) -> None:
        sentence = "a" * 99 + "."
        # Four are 403 characters, five are 504.
        expected = (
            " ".join([sentence] * 5)
            + "\n\n"
            + " ".join([sentence] * 5)
            + "\n\n"
            + " ".join([sentence] * 2)
            + "\n"
        )
        self.assertEqual(self.text(self.in_a_row(*[sentence] * 12)), expected)

    def test_after_500_characters_it_waits_for_a_sentence_to_end(self) -> None:
        plain, last = "a" * 99, "b" * 99 + "."
        got = self.text(self.in_a_row(*[plain] * 6, last, plain))
        self.assertEqual(got, " ".join([plain] * 6 + [last]) + "\n\n" + plain + "\n")

    def test_what_ends_a_sentence(self) -> None:
        endings = (
            ".",
            "!",
            "?",
            "…",
            "。",
            "！",
            "？",
            '."',
            "?)",
            "!’",
            "。」",
            "！』",
            ".]",
            ".”",
        )
        for ending in endings:
            with self.subTest(ending=ending):
                first = "a" * 520 + ending
                self.assertEqual(self.text(self.in_a_row(first, "next")), f"{first}\n\nnext\n")

    def test_other_punctuation_does_not_end_a_sentence(self) -> None:
        for ending in (",", ":", ";", "、", '"', ")", ""):
            with self.subTest(ending=ending):
                first = "a" * 520 + ending
                self.assertEqual(self.text(self.in_a_row(first, "next")), f"{first} next\n")

    def test_after_1000_characters_a_paragraph_ends_in_any_case(self) -> None:
        word = "a" * 100
        # Nine are 908 characters, ten are 1009.
        got = self.text(self.in_a_row(*[word] * 12))
        self.assertEqual(got, " ".join([word] * 10) + "\n\n" + " ".join([word] * 2) + "\n")


class TimestampTests(WriteCase):
    def test_minutes_and_seconds_rounded_down_then_hours(self) -> None:
        starts = (0, 5.9, 65.999, 599, 3599.999, 3600, 36125.5)
        cues = self.cues(*((start, start + 0.5, "x") for start in starts))
        self.assertEqual(
            captions().to_timestamps(cues),
            "[0:00] x\n[0:05] x\n[1:05] x\n[9:59] x\n[59:59] x\n[1:00:00] x\n[10:02:05] x\n",
        )

    def test_each_caption_is_one_line_even_after_a_pause(self) -> None:
        cues = self.cues((1.0, 2.0, "two\nlines"), (30.0, 31.0, "later"))
        self.assertEqual(captions().to_timestamps(cues), "[0:01] two lines\n[0:30] later\n")


class SubRipTests(WriteCase):
    def test_numbered_from_one_with_the_captions_own_line_breaks(self) -> None:
        cues = self.cues((4.28, 6.83, "Hello"), (3723.004, 3724.0, "a\nb"))
        self.assertEqual(
            captions().to_srt(cues),
            "1\n00:00:04,280 --> 00:00:06,830\nHello\n\n2\n01:02:03,004 --> 01:02:04,000\na\nb\n",
        )

    def test_what_is_written_reads_back_the_same(self) -> None:
        cues = self.cues((0.0, 1.001, "Привет"), (2.675, 36000.5, "a\nb"))
        module = captions()
        read = module.parse(module.to_srt(cues).encode("utf-8"), "srt")
        self.assertEqual(
            [(round(c.start, 3), round(c.end, 3), c.text) for c in read],
            [(0.0, 1.001, "Привет"), (2.675, 36000.5, "a\nb")],
        )


class ModuleHygieneTests(unittest.TestCase):
    def test_importing_the_module_does_not_import_click_or_the_network_stack(self) -> None:
        code = (
            "import sys\n"
            "import jzr_tools.core.captions\n"
            "print('click' in sys.modules, 'urllib.request' in sys.modules)\n"
        )
        done = subprocess.run(
            [sys.executable, "-c", code],
            env={**os.environ, "PYTHONPATH": str(SRC_PATH)},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), "False False")


class TranslatedSubtitlesTests(unittest.TestCase):
    """YouTube lists every uploader's track translated into every language, as `nl-en`."""

    @staticmethod
    def info(language: str | None, uploader: str, automatic: str) -> dict[str, object]:
        def listed(keys: str) -> dict[str, object]:
            return {key: [{"ext": "json3", "url": "u"}] for key in keys.split()}

        return {
            "language": language,
            "subtitles": listed(uploader),
            "automatic_captions": listed(automatic),
        }

    def test_a_translation_of_the_uploaders_subtitles_says_so_without_an_orig_key(self) -> None:
        choice = captions().choose(self.info(None, "en de", "ab-en nl-en nl-de"), "nl")
        self.assertEqual((choice.track.key, choice.track.lang), ("nl-en", "nl"))
        self.assertTrue(choice.track.translated)
        self.assertEqual(choice.notes, ("the uploader's en subtitles, machine-translated (nl)",))

    def test_it_is_made_from_the_track_a_run_without_lang_takes(self) -> None:
        info = self.info("de-DE", "ar en de", "nl-ar nl-en nl-de nl de-orig")
        self.assertEqual(captions().choose(info, "nl").track.key, "nl-de")

    def test_it_wins_over_a_translation_of_the_automatic_captions(self) -> None:
        info = self.info("en-US", "ar en", "nl-ar nl nl-en en-orig")
        self.assertEqual(captions().choose(info, "nl").track.key, "nl-en")

    def test_a_region_in_either_part_is_read_right(self) -> None:
        info = self.info("pt-BR", "pt-BR", "zh-TW-pt-BR nl-pt-BR")
        self.assertEqual(captions().choose(info, "zh-TW").track.key, "zh-TW-pt-BR")
        self.assertEqual(captions().choose(info, "zh-TW").track.lang, "zh-TW")

    def test_without_lang_the_uploaders_other_language_wins_over_a_translation(self) -> None:
        choice = captions().choose(self.info("ja", "en", "ja-en nl-en"))
        self.assertEqual((choice.track.key, choice.track.automatic), ("en", False))
        self.assertEqual(choice.notes, ("no captions in ja; using en",))

    def test_without_lang_the_recognised_language_wins_over_a_translation(self) -> None:
        choice = captions().choose(self.info("ja", "", "ja en en-orig"))
        self.assertEqual(choice.track.key, "en-orig")

    def test_translations_are_counted_by_language(self) -> None:
        info = self.info("en", "en de", "nl-en nl-de nl fr-en fr-de fr en-en de-en de-de en-orig")
        with self.assertRaises(captions().CaptionError) as caught:
            captions().choose(info, "zz")
        self.assertEqual(
            str(caught.exception),
            "no captions in zz (uploader: en, de; automatic: en and 3 translations)",
        )

    def test_only_translations_of_the_uploaders_subtitles(self) -> None:
        with self.assertRaises(captions().CaptionError) as caught:
            captions().choose(self.info(None, "en", "nl-en fr-en en-en"), "zz")
        self.assertEqual(
            str(caught.exception),
            "no captions in zz (uploader: en; automatic: 2 translations)",
        )


if __name__ == "__main__":
    unittest.main()
