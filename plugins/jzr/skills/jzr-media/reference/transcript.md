# jzr transcript

## jzr transcript

```text
Usage: jzr transcript [OPTIONS] URL

  Print the words of a video from its captions (yt-dlp).

  Works for YouTube and other sites, and downloads no video. The uploader's subtitles
  are used when there are any in the language, else the site's automatic captions, with
  a note on stderr. A video without captions fails: jzr does not recognise speech.

Options:
  --lang LANG                     Captions in this language: en, pt-BR.  [default: the
                                  one spoken]
  --timestamps                    One line per caption: [1:05] text.
  --to [txt|srt]                  Plain text or SRT subtitles.  [default: txt]
  -o, --output FILE               Write to this .txt or .srt file instead of stdout.
  --overwrite                     Replace an existing output file.
  --cookies-from-browser BROWSER  Use this browser's cookies (chrome, firefox, edge...)
                                  for sign-in or age checks.
  --no-update                     Do not update jzr's yt-dlp copy this run.
```

Examples:

- `jzr transcript https://youtu.be/VIDEO_ID` - prints what is said, in paragraphs
- `jzr transcript URL --timestamps` - one line per caption: [1:05] text
- `jzr transcript URL --lang de -o talk.srt` - German subtitles into an SRT file
