# jzr download

## jzr download

```text
Usage: jzr download [OPTIONS] URL...

  Download video or audio from YouTube and other sites (yt-dlp).

  By default each URL becomes an MP4 with H.264 video and AAC audio, which plays
  everywhere; --best takes the highest resolution in any codec. --to picks another
  format: a video container, an audio format (the audio is extracted) or gif (jzr makes
  it from the download). Files are named "<title> [<id>].<ext>"; playlist items go into
  a folder named after the playlist. An existing file is skipped unless --overwrite.

  yt-dlp comes from JZR_YTDLP, jzr's own copy (`jzr ytdlp install`) or PATH; the last
  two are updated about once a week. ffmpeg is found as for the video commands.

Options:
  --to FORMAT                     mp4 (default), mov, mkv, webm, mp3, m4a, opus, ogg,
                                  flac, wav or gif.
  --best                          Highest resolution in any codec, not plays-everywhere
                                  MP4.
  --max-height N                  No video taller than N (720 or 720p).
  --start TIME                    Download from this time on.
  --end TIME                      Download up to this time.
  --playlist                      Download the whole playlist a video URL belongs to.
  --subs LANGS                    Embed these subtitles: en, en,de or all.
  --no-metadata                   Do not embed title, chapters and thumbnail.
  --cookies-from-browser BROWSER  Use this browser's cookies (chrome, firefox, edge...)
                                  for sign-in or age checks.
  --width N                       GIF only: widest it may be.  [default: 480]  [x>=2]
  --fps N                         GIF only: highest frame rate.  [default: 15]  [x>0]
  -o, --output FILE               Name the file (one URL).
  --outdir DIR                    Folder to download into.  [default: current folder]
  --overwrite                     Download again and replace an existing file.
  --no-update                     Do not update yt-dlp this run.
  --dry-run                       Print the yt-dlp command and download nothing.
```

Examples:

- `jzr download https://youtu.be/VIDEO_ID` - writes '<title> [<id>].mp4' that plays everywhere
- `jzr download URL --to mp3 --outdir music` - extracts the audio as MP3
- `jzr download URL --best --max-height 1080` - highest quality in any codec, at most 1080p
- `jzr download URL --to gif --start 1:05 --end 1:10` - makes a GIF of five seconds
