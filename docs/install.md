# Install

[← jzr-tools](../README.md) · [Install](install.md) · [Images](images.md) · [Video and audio](video-audio.md) · [PDF](pdf.md) · [Text and data](text-and-data.md) · [Files](files.md) · [Ports and host](system.md) · [Settings](settings.md) · [Shortcuts](shortcuts.md) · [Completion](completion.md) · [AI agents](ai-agents.md)


No Python needed. The installer sets up [uv](https://docs.astral.sh/uv/),
which downloads a suitable Python by itself, and then installs the `jzr`
command.

Windows (PowerShell):

```powershell
irm https://jzr.uz/cli | iex
```

macOS and Linux:

```bash
curl -LsSf https://jzr.uz/cli | sh
```

`jzr.uz/cli` redirects PowerShell to
[install.ps1](https://github.com/jzr-supove/jzr-tools/blob/main/install.ps1) and curl or
wget to [install.sh](https://github.com/jzr-supove/jzr-tools/blob/main/install.sh); a
browser gets the tools page. From `cmd`, or to fetch the script from GitHub directly:

```bat
powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/jzr-supove/jzr-tools/main/install.ps1 | iex"
```

Then run `jzr --help`, in a new terminal if `jzr` is not found. To upgrade, run
`jzr update` (or the same line again).

If you already have uv or pipx:

```bash
uv tool install jzr-tools      # upgrade: uv tool upgrade jzr-tools
pipx install jzr-tools         # needs Python 3.11 or newer; upgrade: pipx upgrade jzr-tools
```

To try it without installing anything: `uvx --from jzr-tools jzr --help`.

The video and audio commands use ffmpeg. If there is none, the first one you run
in a terminal offers to download it into jzr's own folder and then carries on;
`jzr ffmpeg install` does the same download by itself. `jzr download`
also needs yt-dlp, which `jzr ytdlp install` fetches the same way;
`jzr transcript` needs only yt-dlp.

`jzr doc convert` (Word and PowerPoint files to PDF or to each other) uses
LibreOffice, which jzr does not download. Without it the command prints the
install command for your system, such as `winget install TheDocumentFoundation.LibreOffice`,
`brew install --cask libreoffice` or
`sudo apt install libreoffice-writer libreoffice-impress`.

## Updates

`jzr update` installs the newest release from PyPI with whichever of uv and
pipx installed jzr, so the extras and version limits you installed with are
kept. `jzr update --check` only says whether a newer one is out. When jzr was
installed some other way (pip, uvx, a source checkout), it prints what to run
instead.

About once a day jzr also asks PyPI in the background, and when a newer
release is out it prints one line on stderr after a command:

```
jzr 0.6.0 is out (you have 0.5.0). Run: jzr update
```

The line shows at most once a day, only on a terminal, and never in CI (`CI`
set) or for a source checkout. `JZR_NO_UPDATE_CHECK=1` turns the check
off, and `jzr config set updates.check false` does so for good.

## Colours and plain output

On a terminal, jzr marks results with symbols and colour (`✓` done, `↷`
skipped, `✗` failed), shortens paths inside the current folder and draws
reports in frames. Piped to a file, a script or an AI agent, it prints plain
lines with full paths instead, so the output is easy to read back.

- `NO_COLOR=1` keeps the layout and drops the colour.
- `FORCE_COLOR=1` styles output that is not a terminal, for example
  `jzr image convert *.png --to webp | less -R`.
- `JZR_PLAIN=1` prints the plain lines on a terminal too;
  `jzr config set output.plain true` does so for good.

A variable counts when it is set to anything but empty or `0`. Where the
terminal's encoding cannot show the symbols, `+`, `-`, `x` and `->` take their
place. `--json` output is never styled, and `jzr text diff` colours its output
by its own `--color` option.

## Install from source

For global usage with `pipx`, from a clone of the repository:

```bash
pipx install .
jzr --help
```

For development with `uv`:

```bash
uv sync
uv run jzr --help
uv run python -m unittest discover -s tests
```

You can also run the package directly:

```bash
python -m jzr_tools --help
```
