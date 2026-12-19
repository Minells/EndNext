param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
$root = (Get-Location).Path
$work = Join-Path $root 'build\desktop-windows'
$output = Join-Path $root 'dist\desktop-windows'
$env:PYINSTALLER_CONFIG_DIR = Join-Path $work 'cache'
$env:PYTHONHASHSEED = '0'

& $Python -m PyInstaller --noconfirm --console --name EndNextService `
    --distpath $output --workpath $work --specpath $work `
    --paths src --collect-submodules endnext_desktop --collect-data endnext_desktop `
    --collect-data endnext --copy-metadata endnext `
    --collect-data jsonschema_specifications --collect-data openapi_spec_validator `
    --collect-data openapi_schema_validator --copy-metadata openapi-core desktop/launch.py
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed to build EndNextService.' }

$payload = Join-Path $output 'EndNextService'
$launcher = Join-Path $payload 'EndNext.exe'
$launcherSource = Join-Path $PSScriptRoot 'Launcher.cs'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
& $compiler /nologo /target:winexe /optimize+ /reference:System.Windows.Forms.dll "/out:$launcher" $launcherSource
if ($LASTEXITCODE -ne 0) { throw 'The Windows launcher did not compile.' }
Copy-Item 'desktop\install-windows.ps1' $output -Force
$archive = Join-Path $output 'EndNext-Windows-x64.zip'
Compress-Archive -Path $payload, (Join-Path $output 'install-windows.ps1') -DestinationPath $archive -Force
Get-FileHash -Algorithm SHA256 $archive
