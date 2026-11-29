"""yt-dlp CLI commands.

* ``jzr ytdlp install`` downloads the official yt-dlp into jzr's own folder.
* ``jzr ytdlp status`` shows which yt-dlp ``jzr download`` would use.
* ``jzr ytdlp remove`` deletes jzr's copy.

The installer is imported inside the commands, so asking for help imports
neither it nor the network stack.
"""

from __future__ import annotations

import click


@click.group()
def app() -> None:
    """Install and check the yt-dlp jzr uses.

    `jzr ytdlp install` downloads the official yt-dlp release into jzr's own
    folder: no admin rights, and PATH is left alone. `jzr download` keeps
    that copy up to date, checking about once a week. JZR_YTDLP wins over
    it when set; without either, yt-dlp is taken from PATH.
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


@app.command()
def status() -> None:
    """Show which yt-dlp, ffmpeg and JavaScript runtime `jzr download` uses."""
    from jzr_tools.core import ffmpeg, media, ytdlp, ytdlp_install

    found = True
    try:
        tool = ytdlp.locate()
    except (ytdlp.YtDlpNotFoundError, ytdlp.YtDlpError) as error:
        click.echo("yt-dlp: not found")
        click.echo(str(error), err=True)
        found = False
    else:
        try:
            version = ytdlp.version(tool)
        except ytdlp.YtDlpError as error:
            version = f"does not run: {error}"
        click.echo(f"yt-dlp: {tool.path} ({version}, from {tool.origin})")

    copy = ytdlp_install.installed()
    if copy is None:
        click.echo(f"jzr copy: none (installs into {ytdlp_install.install_dir()})")
    else:
        click.echo(
            f"jzr copy: yt-dlp {copy.version} in {copy.path.parent}, "
            f"last checked for updates {copy.checked:%Y-%m-%d}"
        )

    try:
        tool_path = ffmpeg.locate_tool("ffmpeg").path
        click.echo(f"ffmpeg: {tool_path}")
    except media.MissingToolError:
        click.echo("ffmpeg: not found (run: jzr ffmpeg install)")

    runtimes = ytdlp.found_js_runtimes()
    click.echo(f"JavaScript runtime: {', '.join(runtimes) if runtimes else 'none (YouTube needs one; install deno)'}")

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
        click.echo(f"removed {directory}")
    else:
        click.echo(f"jzr has no yt-dlp in {directory}")
