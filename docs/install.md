# Install

[← jzr-tools](../README.md) · [Install](install.md) · [Images](images.md) · [Video and audio](video-audio.md) · [PDF](pdf.md) · [Text and data](text-and-data.md) · [Files](files.md) · [Ports and host](system.md) · [Shortcuts](shortcuts.md) · [Completion](completion.md) · [AI agents](ai-agents.md)


No Python needed. The installer sets up [uv](https://docs.astral.sh/uv/),
which downloads a suitable Python by itself, and then installs the `jzr`
command.

Windows (PowerShell):

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/jzr-supove/jzr-tools/main/install.ps1 | iex"
```

macOS and Linux:

```bash
curl -LsSf https://raw.githubusercontent.com/jzr-supove/jzr-tools/main/install.sh | sh
```

Open a new terminal afterwards and run `jzr --help`. To upgrade, run
`jzr update` (or the same line again).

If you already have uv or pipx:

```bash
uv tool install jzr-tools      # upgrade: uv tool upgrade jzr-tools
pipx install jzr-tools         # needs Python 3.11 or newer; upgrade: pipx upgrade jzr-tools
```

To try it without installing anything: `uvx --from jzr-tools jzr --help`.

The video and audio commands use ffmpeg. If it is not on your `PATH`, run
`jzr ffmpeg install` once to download it into jzr's own folder. `jzr download`
also needs yt-dlp, which `jzr ytdlp install` fetches the same way.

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
set) or for a source checkout. `JZR_NO_UPDATE_CHECK=1` turns the check off.

## Colours and plain output

On a terminal, jzr marks results with symbols and colour (`✓` done, `↷`
skipped, `✗` failed), shortens paths inside the current folder and draws
reports in frames. Piped to a file, a script or an AI agent, it prints plain
lines with full paths instead, so the output is easy to read back.

- `NO_COLOR=1` keeps the layout and drops the colour.
- `FORCE_COLOR=1` styles output that is not a terminal, for example
  `jzr image convert *.png --to webp | less -R`.
- `JZR_PLAIN=1` prints the plain lines on a terminal too.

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
