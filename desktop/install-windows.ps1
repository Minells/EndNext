param(
    [string]$InstallDirectory = (Join-Path $env:LOCALAPPDATA 'Programs\EndNext'),
    [switch]$NoRegistration
)
$ErrorActionPreference = 'Stop'
$payload = Join-Path $PSScriptRoot 'EndNextService'
if (-not (Test-Path -LiteralPath (Join-Path $payload 'EndNext.exe'))) {
    throw 'Extract the whole EndNext archive before installing.'
}
$InstallDirectory = [IO.Path]::GetFullPath($InstallDirectory)
$parent = Split-Path -Parent $InstallDirectory
New-Item -ItemType Directory -Force -Path $parent | Out-Null
$installed = Join-Path $InstallDirectory 'EndNext.exe'
if ((Test-Path -LiteralPath $InstallDirectory) -and -not (Test-Path -LiteralPath (Join-Path $InstallDirectory '.endnext-install'))) {
    throw 'Choose a new folder or an existing EndNext installation.'
}
if (Test-Path -LiteralPath $installed) {
    # Start-Process uses ShellExecute, which waits on the security prompt for downloaded files.
    $start = New-Object Diagnostics.ProcessStartInfo $installed, '--quit'
    $start.UseShellExecute = $false
    $quit = [Diagnostics.Process]::Start($start)
    if (-not $quit.WaitForExit(15000) -or $quit.ExitCode -ne 0) {
        throw 'Close EndNext before replacing the installation.'
    }
}
$nonce = [Guid]::NewGuid().ToString('N')
$stage = Join-Path $parent ".endnext-staging-$nonce"
$previous = Join-Path $parent ".endnext-previous-$nonce"
try {
    New-Item -ItemType Directory -Path $stage | Out-Null
    Get-ChildItem -LiteralPath $payload | Copy-Item -Destination $stage -Recurse
    New-Item -ItemType File -Path (Join-Path $stage '.endnext-install') | Out-Null
    if (Test-Path -LiteralPath $InstallDirectory) {
        Move-Item -LiteralPath $InstallDirectory -Destination $previous
    }
    Move-Item -LiteralPath $stage -Destination $InstallDirectory
} catch {
    if ((Test-Path -LiteralPath $previous) -and -not (Test-Path -LiteralPath $InstallDirectory)) {
        Move-Item -LiteralPath $previous -Destination $InstallDirectory
    }
    throw
} finally {
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
}
if (Test-Path -LiteralPath $previous) { Remove-Item -LiteralPath $previous -Recurse -Force }
if (-not $NoRegistration) {
    $programs = [Environment]::GetFolderPath('Programs')
    $shell = New-Object -ComObject WScript.Shell
    foreach ($name in 'EndNext', 'Quit EndNext') {
        $shortcut = $shell.CreateShortcut((Join-Path $programs "$name.lnk"))
        $shortcut.TargetPath = $installed
        $shortcut.WorkingDirectory = $InstallDirectory
        if ($name -eq 'Quit EndNext') { $shortcut.Arguments = '--quit' }
        $shortcut.Save()
    }
    $protocol = 'HKCU:\Software\Classes\endnext'
    New-Item -Path $protocol -Force -Value 'URL:EndNext result' | Out-Null
    New-ItemProperty -Path $protocol -Name 'URL Protocol' -Value '' -Force | Out-Null
    New-Item -Path "$protocol\shell\open\command" -Force -Value ('"{0}" --open-result "%1"' -f $installed) | Out-Null
}
$installed
