# jzr ytdlp

## jzr ytdlp install

```text
Usage: jzr ytdlp install [OPTIONS]

  Download yt-dlp into jzr's own folder, or update it.

  The download is checked against the SHA-256 checksums of its release and the new copy
  is run once before it replaces an older one.

Options:
  -y, --yes   Download without asking first.
```

Examples:

- `jzr ytdlp install` - asks, then downloads yt-dlp

## jzr ytdlp remove

```text
Usage: jzr ytdlp remove [OPTIONS]

  Delete the yt-dlp that `jzr ytdlp install` downloaded.
```

Examples:

- `jzr ytdlp remove` - deletes the downloaded copy

## jzr ytdlp status

```text
Usage: jzr ytdlp status [OPTIONS]

  Show which yt-dlp, ffmpeg and JavaScript runtime `jzr download` uses.
```

Examples:

- `jzr ytdlp status` - shows which yt-dlp, ffmpeg and JavaScript runtime are used
