"""``jzr update``: install the newest jzr from PyPI.

The logic is in :mod:`jzr_tools.core.selfupdate`, imported inside the
command, so asking for help loads neither it nor the network stack.
"""

from __future__ import annotations

from pathlib import Path

import click

from jzr_tools.terminal import echo_status


@click.command(name="update")
@click.option("--check", is_flag=True, help="Only say whether a newer version is out.")
def update_command(check: bool) -> None:
    """Update jzr to the newest release on PyPI.

    Runs `uv tool upgrade jzr-tools` or `pipx upgrade jzr-tools`, whichever
    installed jzr, so extras and version limits you installed with are kept.
    Otherwise it prints the command to run yourself.

    jzr also checks PyPI about once a day on its own and prints one line
    after a command when a newer version is out. Set JZR_NO_UPDATE_CHECK=1
    to turn that off.
    """
    import shutil
    import subprocess
    import sys

    from jzr_tools import __version__
    from jzr_tools.core import selfupdate

    try:
        latest = selfupdate.latest_version()
    except selfupdate.UpdateError as error:
        click.echo(f"Could not check for a newer jzr: {error}", err=True)
        raise click.exceptions.Exit(1) from None

    if not selfupdate.is_newer(latest, __version__):
        echo_status("ok", f"jzr {__version__} is the newest version")
        return

    install = selfupdate.current_install()
    if check:
        click.echo(f"jzr {latest} is out (installed {__version__})")
        click.echo("Run: jzr update" if install.command else install.hint)
        return

    if install.command is None:
        click.echo(f"jzr {latest} is out (installed {__version__}).", err=True)
        click.echo(install.hint, err=True)
        raise click.exceptions.Exit(1)

    by_hand = " ".join(install.command)
    program = shutil.which(install.command[0])
    if program is None:
        click.echo(
            f"{install.command[0]} was not found on PATH. Once it is, run: {by_hand}", err=True
        )
        raise click.exceptions.Exit(1)

    click.echo(f"Updating jzr {__version__} to {latest} with {install.command[0]}...", err=True)
    launcher, aside = _launcher_aside(sys.platform, sys.argv[0])
    succeeded = False
    try:
        succeeded = subprocess.run([program, *install.command[1:]], check=False).returncode == 0
    except (OSError, subprocess.SubprocessError):
        succeeded = False
    finally:
        if launcher is not None:
            selfupdate.restore_launcher(launcher, aside, succeeded=succeeded)

    if not succeeded:
        click.echo(f"The update failed. Run it yourself: {by_hand}", err=True)
        raise click.exceptions.Exit(1)
    echo_status("ok", f"jzr updated from {__version__} to {latest}")


def _launcher_aside(platform: str, argv0: str) -> tuple[Path | None, Path | None]:
    """On Windows, move the running ``jzr.exe`` aside so the upgrade can write a new one."""
    if platform != "win32":
        return None, None
    from jzr_tools.core import selfupdate

    launcher = Path(argv0)
    name = launcher.name.lower()
    if name == Path(selfupdate.LAUNCHER).stem:
        # The script inside the launcher cuts ".exe" off sys.argv[0].
        launcher = launcher.with_name(selfupdate.LAUNCHER)
    elif name != selfupdate.LAUNCHER:
        return None, None
    selfupdate.remove_old_launchers(launcher.parent)
    return launcher, selfupdate.move_launcher_aside(launcher)
