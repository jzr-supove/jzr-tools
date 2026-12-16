# Install jzr-tools on Windows:
#
#   irm https://jzr.uz/cli | iex
#
# jzr.uz/cli redirects PowerShell to this file and curl to install.sh.
#
# Installs uv (https://docs.astral.sh/uv/) when it is missing; uv then
# downloads a suitable Python by itself, so Python does not have to be
# installed first. Running it again upgrades jzr-tools.
#
# It runs inside the caller's session (irm | iex), so it never calls `exit`
# and keeps its settings inside this script block.
& {
    # Not $ErrorActionPreference = 'Stop': Windows PowerShell 5.1 can turn a
    # native program's stderr (uv writes its progress there) into an error.
    function Fail([string] $reason) {
        throw "jzr-tools was not installed: $reason"
    }

    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        Write-Host 'Installing uv...'
        # Windows blocks scripts by default, and the uv installer stops when it
        # sees that. Allow them in this window only, and only while it runs.
        $policy = Get-ExecutionPolicy -Scope Process
        $blocked = (Get-ExecutionPolicy).ToString() -notin @('Unrestricted', 'RemoteSigned', 'Bypass')
        try {
            if ($blocked) {
                Set-ExecutionPolicy Bypass -Scope Process -Force -ErrorAction Stop
            }
            Invoke-RestMethod https://astral.sh/uv/install.ps1 -ErrorAction Stop | Invoke-Expression
        } catch {
            Fail "the uv installer failed: $($_.Exception.Message)"
        } finally {
            if ($blocked) {
                Set-ExecutionPolicy $policy -Scope Process -Force -ErrorAction SilentlyContinue
            }
        }
        # This session has not picked up the new PATH yet.
        $candidates = @($env:UV_INSTALL_DIR, $env:XDG_BIN_HOME, (Join-Path $HOME '.local\bin')) |
            Where-Object { $_ }
        foreach ($dir in $candidates) {
            if (Test-Path (Join-Path $dir 'uv.exe')) {
                $env:Path = "$dir;$env:Path"
                break
            }
        }
        if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
            Fail 'uv was installed but cannot be found; open a new terminal and run this again'
        }
    }

    Write-Host 'Installing jzr-tools...'
    & uv tool install --upgrade jzr-tools
    if ($LASTEXITCODE -ne 0) {
        Fail 'uv tool install failed (see above)'
    }
    # Make sure the folder with the jzr command is on PATH for new terminals.
    & uv tool update-shell 2>&1 | Out-Null
    # And on this one's, so that jzr works without opening a new window.
    $bin = & uv tool dir --bin
    if ($bin -and ($env:Path -split ';') -notcontains $bin) {
        $env:Path = "$bin;$env:Path"
    }

    Write-Output ''
    Write-Output 'Done. Run: jzr --help (if jzr is not found, open a new terminal first)'
    Write-Output 'Video and audio commands need ffmpeg; jzr offers to download it the first time.'
}
