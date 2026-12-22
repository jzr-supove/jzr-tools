"""yt-dlp CLI commands.

* ``jzr ytdlp install`` downloads the official yt-dlp into jzr's own folder.
* ``jzr ytdlp status`` shows which yt-dlp ``jzr download`` would use.
* ``jzr ytdlp remove`` deletes jzr's copy.

The installer is imported inside the commands, so asking for help imports
neither it nor the network stack.
"""

from __future__ import annotations

import click

from jzr_tools.terminal import KeyValueReport, echo_status


@click.group()
def app() -> None:
    """Install and check the yt-dlp jzr uses.

    `jzr ytdlp install` downloads the official yt-dlp release into jzr's own
    folder: no admin rights, and PATH is left alone. JZR_YTDLP wins over
    it when set; without either, yt-dlp is taken from PATH. `jzr config set
    tools.yt-dlp` picks one for good. `jzr download` and `jzr transcript`
    keep jzr's copy and the one on PATH up to date, checking about once a
    week.
    """


@app.command(name="install")
@click.option("-y", "--yes", "assume_yes", is_flag=True, help="Download without asking first.")
def install_command(assume_yes: bool) -> None:
    """Download yt-dlp into jzr's own folder, or update it.

    The download is checked against the SHA-256 checksums of its release
    and the new copy is run once before it replaces an older one.
    """
    from jzr_tools.commands.download import install_ytdlp

    if not install_ytdlp(assume_yes=assume_yes):
        raise click.exceptions.Exit(1)
    from jzr_tools.commands._batch import note_unused_copy

    note_unused_copy("tools.yt-dlp")


@app.command()
def status() -> None:
    """Show which yt-dlp, ffmpeg and JavaScript runtime `jzr download` uses."""
    from jzr_tools.commands.ffmpeg import report_choice
    from jzr_tools.core import ffmpeg, media, ytdlp, ytdlp_install

    report = KeyValueReport("yt-dlp")
    found = True
    tool = None
    try:
        tool = ytdlp.locate()
    except (ytdlp.YtDlpNotFoundError, ytdlp.YtDlpError) as error:
        report.row("yt-dlp", "not found")
        click.echo(str(error), err=True)
        found = False
    else:
        try:
            version = ytdlp.version(tool)
        except ytdlp.YtDlpError as error:
            version = f"does not run: {error}"
        report.row("yt-dlp", f"{tool.path} ({version}, from {tool.origin})")

    copy = ytdlp_install.installed()
    if copy is None:
        report.row("jzr copy", f"none (installs into {ytdlp_install.install_dir()})")
    else:
        report.row(
            "jzr copy",
            f"yt-dlp {copy.version} in {copy.path.parent}, "
            f"last checked for updates {copy.checked:%Y-%m-%d}",
        )
    report_choice(report, "tools.yt-dlp", "yt-dlp", tool)

    try:
        tool_path = ffmpeg.locate_tool("ffmpeg").path
        report.row("ffmpeg", str(tool_path))
    except media.MissingToolError:
        report.row("ffmpeg", "not found (run: jzr ffmpeg install)")

    runtimes = ytdlp.found_js_runtimes()
    report.row(
        "JavaScript runtime",
        ", ".join(runtimes) if runtimes else "none (YouTube needs one; install deno)",
    )
    report.close()

    if not found:
        raise click.exceptions.Exit(1)


@app.command()
def remove() -> None:
    """Delete the yt-dlp that `jzr ytdlp install` downloaded."""
    from jzr_tools.core import ytdlp_install

    directory = ytdlp_install.install_dir()
    try:
        removed = ytdlp_install.remove()
    except ytdlp_install.InstallError as error:
        click.echo(str(error), err=True)
        raise click.exceptions.Exit(1) from error
    if removed:
        echo_status("ok", f"removed {directory}")
    else:
        echo_status("info", f"jzr has no yt-dlp in {directory}")
