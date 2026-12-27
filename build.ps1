$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed (exit $LASTEXITCODE)." }
}

$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (!(Test-Path $python)) {
    if (Get-Command py.exe -ErrorAction SilentlyContinue) {
        Invoke-Checked py.exe @('-3.12', '-m', 'venv', '.venv')
    } else {
        $bootstrap = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
        if (!(Test-Path $bootstrap)) { $bootstrap = 'python.exe' }
        Invoke-Checked $bootstrap @('-m', 'venv', '.venv')
    }
}
Invoke-Checked $python @('-c', 'import sys, platform; assert sys.version_info[:2] == (3, 12) and platform.machine() == ''AMD64'', ''Build requires Python 3.12 x64''')
Invoke-Checked $python @('-m', 'pip', 'install', '-r', 'requirements-build.txt')

# Keep the compiler local to this checkout, without registering an installation.
$tools = Join-Path $PSScriptRoot 'build\tools'
$iscc = Join-Path $tools 'inno\ISCC.exe'
if (!(Test-Path $iscc)) {
    New-Item -ItemType Directory -Force $tools | Out-Null
    $download = Join-Path $tools 'innosetup-6.7.4.exe'
    Invoke-WebRequest 'https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe' -OutFile $download -UseBasicParsing
    $signature = Get-AuthenticodeSignature -LiteralPath $download
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'Pyrsys B\.V\.') {
        throw 'Inno Setup signature verification failed.'
    }
    $install = Start-Process -FilePath $download -ArgumentList @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/CURRENTUSER', '/PORTABLE=1', ('/DIR="' + (Join-Path $tools 'inno') + '"')) -WindowStyle Hidden -Wait -PassThru
    if ($install.ExitCode -ne 0 -or !(Test-Path $iscc)) { throw 'Inno Setup bootstrap failed.' }
}

# This runtime's ssl.py loads an adjacent CA policy file when creating SSLContext.
$sslResourcePath = & $python -c 'import ssl; from pathlib import Path; resource = Path(ssl.__file__).with_name(''codex-rejected-cas.pem''); print(resource if resource.is_file() else '''')'
if ($LASTEXITCODE -ne 0) { throw 'Unable to inspect SSL runtime resources.' }
$sslResourceArguments = @()
if ($sslResourcePath) { $sslResourceArguments = @('--add-data', ($sslResourcePath + ':.')) }

Invoke-Checked $python (@(
    '-m', 'PyInstaller', '--noconfirm', '--clean', '--onedir', '--windowed',
    '--name', 'MaoMaoKing', '--distpath', 'build\app', '--workpath', 'build\pyinstaller', '--specpath', 'build',
    '--icon', (Join-Path $PSScriptRoot 'maomao\assets\maomao.ico'),
    '--add-data', ((Join-Path $PSScriptRoot 'maomao\assets\maomao.ico') + ':maomao/assets'),
    '--add-data', ((Join-Path $PSScriptRoot 'maomao\ui') + ':maomao/ui'),
    '--add-data', ((Join-Path $PSScriptRoot 'maomao\update_config.json') + ':maomao'),
    '--add-data', ((Join-Path $PSScriptRoot 'maomao\actions\defaults.json') + ':maomao/actions'),
    '--add-data', ((Join-Path $PSScriptRoot 'maomao\attributes\defaults.json') + ':maomao/attributes'),
    '--add-data', ((Join-Path $PSScriptRoot 'maomao\attributes\familiar-options.json') + ':maomao/attributes'),
    '--add-data', ((Join-Path $PSScriptRoot 'maomao\trade\presets.json') + ':maomao/trade'),
    '--add-data', ((Join-Path $PSScriptRoot 'maomao\trade\assets') + ':maomao/trade/assets'),
    '--add-data', ((Join-Path $PSScriptRoot 'maomao\chaos\assets') + ':maomao/chaos/assets'),
    '--add-data', ((Join-Path $PSScriptRoot 'maomao\party\assets') + ':maomao/party/assets'),
    '--collect-data', 'onnxocr', '--collect-data', 'webview', '--collect-all', 'opencc',
    '--recursive-copy-metadata', 'onnxocr-ppocrv5', '--recursive-copy-metadata', 'onnxruntime',
    '--recursive-copy-metadata', 'pywebview', '--recursive-copy-metadata', 'PyAutoGUI',
    '--recursive-copy-metadata', 'pywinauto', '--recursive-copy-metadata', 'pywin32',
    '--recursive-copy-metadata', 'psutil', '--recursive-copy-metadata', 'opencv-python',
    '--recursive-copy-metadata', 'regex',
    '--hidden-import', 'onnxocr.onnx_paddleocr', '--hidden-import', 'webview.platforms.edgechromium',
    '--exclude-module', 'onnxocr.ocr_images_pdfs'
) + $sslResourceArguments + @('app.py'))

$app = Join-Path $PSScriptRoot 'build\app\MaoMaoKing'
# Run the frozen interpreter, native libraries, OCR models and resource checks before publishing.
$check = Join-Path $PSScriptRoot 'build\self-check.txt'
Remove-Item -LiteralPath $check -Force -ErrorAction SilentlyContinue
$process = Start-Process -FilePath (Join-Path $app 'MaoMaoKing.exe') -ArgumentList @('--self-check', ('"' + $check + '"')) -WorkingDirectory $app -WindowStyle Hidden -PassThru
if (!$process.WaitForExit(180000)) {
    $process.Kill()
    throw 'Packaged application self-check timed out.'
}
if ($process.ExitCode -ne 0 -or !(Test-Path $check) -or (Get-Content $check -Raw) -ne 'OK') {
    throw "Packaged application self-check failed. See $check."
}

New-Item -ItemType Directory -Force 'dist' | Out-Null
Copy-Item README.md (Join-Path $app 'README.md')
Invoke-Checked $python @('-c', 'import shutil; shutil.make_archive(''dist/MaoMaoKing-portable'', ''zip'', ''build/app'', ''MaoMaoKing'')')
$appVersion = & $python -c 'from maomao.version import VERSION; print(VERSION)'
if ($LASTEXITCODE -ne 0) { throw 'Unable to read application version.' }
Invoke-Checked $iscc @("/DMyAppVersion=$appVersion", 'installer.iss')
Get-ChildItem dist\MaoMaoKing-portable.zip, dist\MaoMaoKing-Setup.exe | Select-Object Name, Length
Write-Host 'Build complete: dist\MaoMaoKing-portable.zip and dist\MaoMaoKing-Setup.exe'
