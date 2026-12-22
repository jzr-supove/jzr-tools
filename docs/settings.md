# Settings: `jzr config`

[← jzr-tools](../README.md) · [Install](install.md) · [Images](images.md) · [Video and audio](video-audio.md) · [PDF](pdf.md) · [Text and data](text-and-data.md) · [Files](files.md) · [Ports and host](system.md) · [Settings](settings.md) · [Shortcuts](shortcuts.md) · [Completion](completion.md) · [AI agents](ai-agents.md)

jzr works without any settings. When you want it to use another ffmpeg, stop
updating yt-dlp or print plain lines, change a setting once and it stays:

```bash
jzr config                              # every setting, its value and where it comes from
jzr config set tools.ffmpeg system      # use the ffmpeg you installed, never jzr's own
jzr config unset tools.ffmpeg           # back to the default
jzr config edit                         # open the file in your editor
jzr config path                         # where the file is
```

| Setting | Values | Default | What it does | Wins over it |
|---|---|---|---|---|
| `tools.ffmpeg` | `auto`, `system`, `jzr`, a path | `auto` | Which ffmpeg and ffprobe to run | `JZR_FFMPEG`, `JZR_FFPROBE` |
| `tools.yt-dlp` | `auto`, `system`, `jzr`, a path | `auto` | Which yt-dlp to run | `JZR_YTDLP` |
| `tools.libreoffice` | `auto`, a path | `auto` | Which LibreOffice `jzr doc convert` runs | `JZR_SOFFICE` |
| `updates.check` | `true`, `false` | `true` | Say when a newer jzr is out | `JZR_NO_UPDATE_CHECK` |
| `updates.yt-dlp` | `true`, `false` | `true` | Update yt-dlp about once a week | `--no-update` |
| `output.plain` | `true`, `false` | `false` | Plain lines on a terminal too | `JZR_PLAIN` |

## Which ffmpeg or yt-dlp

- `auto`: the copy jzr installed, then the one on your `PATH`. When there is
  neither, jzr offers to download its own.
- `system`: only the one on your `PATH`. jzr offers nothing.
- `jzr`: only the copy jzr installed, even when your system has one.
- A path: exactly that program. It is a full path or starts with `~`. For
  ffmpeg it is the program or its folder, with ffprobe beside it. A yt-dlp
  given by path is never updated.

With `auto`, jzr also offers its own copy when yours cannot do the job: an
ffmpeg without the encoder a file needs, or a yt-dlp that is too old and cannot
update itself. "Yes" installs jzr's copy and goes on with the same job. "No"
saves `system`, so you are not asked again. jzr only asks when you are at a
terminal, and once per run.

`jzr ffmpeg status` and `jzr ytdlp status` show which one is used and why.

## The file

The settings are in `config.toml` in jzr's config folder: `~/.config/jzr` (or
`$XDG_CONFIG_HOME/jzr`), `%APPDATA%\jzr` on Windows, or wherever
`JZR_CONFIG_DIR` points. It is made when you first change something:

```toml
[tools]
ffmpeg = "system"
yt-dlp = "~/bin/yt-dlp"

[updates]
check = false
```

- `jzr config set` checks the name and value first, and keeps your comments and
  the order of the file.
- A command's own option wins over an environment variable, which wins over the
  file, which wins over the default.
- A file that is not valid TOML, or a value that does not fit, gives one note,
  and the default is used. `jzr config` also names settings it does not know.
- Only this file is read, never one in the folder you are in.
- `jzr config --json` prints the settings for scripts.
