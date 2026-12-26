param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$env:DOTNET_CLI_TELEMETRY_OPTOUT='1'
$env:DOTNET_SKIP_FIRST_TIME_EXPERIENCE='1'
$env:DOTNET_CLI_HOME=Join-Path $PSScriptRoot 'work\dotnet-home'
$env:NUGET_PACKAGES=Join-Path $PSScriptRoot 'work\nuget'
& $Python -m pip install -r requirements-build.txt
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed' }
dotnet publish native\AudioBridge\AudioBridge.csproj -c Release -o work\audio-bridge --nologo
if ($LASTEXITCODE -ne 0) { throw 'AudioBridge build failed' }
& $Python tools\prepare_runtime.py
if ($LASTEXITCODE -ne 0) { throw 'Runtime preparation failed' }
& $Python tools\prepare_speech_runtime.py
if ($LASTEXITCODE -ne 0) { throw 'speech.cpp runtime preparation failed' }
& $Python tools\prepare_ocr_runtime.py
if ($LASTEXITCODE -ne 0) { throw 'PP-OCRv5 runtime preparation failed' }
& $Python -m unittest discover -s tests -v
if ($LASTEXITCODE -ne 0) { throw 'Tests failed' }
& $Python -m PyInstaller --noconfirm --distpath work\dist --workpath work\pyinstaller VRCDesktopTranslator.spec
if ($LASTEXITCODE -ne 0) { throw 'Application build failed' }
New-Item -ItemType Directory -Force outputs\VRCDesktopTranslator | Out-Null
Copy-Item -Path work\dist\VRCDesktopTranslator\* -Destination outputs\VRCDesktopTranslator -Recurse -Force
Copy-Item README.md outputs\VRCDesktopTranslator\README.md -Force
Copy-Item モデル比較.md outputs\VRCDesktopTranslator\モデル比較.md -Force
& $Python tools\package_portable.py
if ($LASTEXITCODE -ne 0) { throw 'Portable package verification failed' }
Write-Host 'Created outputs\VRCDesktopTranslator\VRCDesktopTranslator.exe (models can be acquired in the GUI).'

