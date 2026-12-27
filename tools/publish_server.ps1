$ErrorActionPreference = 'Stop'
$releaseRoot = Split-Path $PSScriptRoot -Parent
Set-Location $releaseRoot
$releasePython = Join-Path $releaseRoot '.venv\Scripts\python.exe'
$serverTarget = 'root@47.116.33.223'
$identityPath = Join-Path $env:USERPROFILE '.ssh\阿丽哟.pem'
$sshOptions = @('-F', 'NUL', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
    '-o', 'IdentityAgent=none', '-o', 'ConnectTimeout=15', '-o', 'StrictHostKeyChecking=yes',
    '-o', 'UserKnownHostsFile=cache/update-server-known_hosts', '-i', $identityPath)

function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed (exit $LASTEXITCODE)." }
}

# Verify the signed local release before using its file name in SSH commands.
$releaseInfo = & $releasePython -c @'
import json
from pathlib import Path
from maomao.updater import verify_manifest, file_matches
config=json.loads(Path('maomao/update_config.json').read_text(encoding='utf-8'))
manifest=verify_manifest(Path('update-server/latest.json').read_bytes(), config['public_key'])
assert file_matches(Path('update-server')/manifest['filename'], manifest), 'Local installer verification failed'
print(json.dumps(manifest))
'@
if ($LASTEXITCODE -ne 0) { throw 'Local release verification failed.' }
$release = $releaseInfo | ConvertFrom-Json
if ($release.filename -cnotmatch '^MaoMaoKing-[0-9]+\.[0-9]+\.[0-9]+-Setup\.exe$' -or
    $release.sha256 -cnotmatch '^[0-9a-f]{64}$') { throw 'Invalid signed release fields.' }

$releaseFile = $release.filename
$stageName = "$releaseFile.$([guid]::NewGuid().ToString('N'))"
$remoteStage = "/opt/maomao-updates/incoming/$stageName"
Invoke-Checked ssh.exe ($sshOptions + @($serverTarget, "mkdir -p '$remoteStage' && chmod 700 '$remoteStage'"))
Invoke-Checked scp.exe ($sshOptions + @((Join-Path $releaseRoot "update-server\$releaseFile"), "${serverTarget}:$remoteStage/installer"))
Invoke-Checked scp.exe ($sshOptions + @((Join-Path $releaseRoot 'update-server\latest.json'), "${serverTarget}:$remoteStage/latest.json"))

$promote = @"
set -eu
cd '$remoteStage'
test -d /opt/maomao-updates/files
test "`$(stat -c %s installer)" = '$($release.size)'
printf '%s  %s\n' '$($release.sha256)' installer | sha256sum -c -
if test -e '/opt/maomao-updates/files/$releaseFile'; then
    printf '%s  %s\n' '$($release.sha256)' '/opt/maomao-updates/files/$releaseFile' | sha256sum -c -
else
    chmod 644 installer
    ln installer '/opt/maomao-updates/files/$releaseFile'
fi
chmod 644 latest.json
mv latest.json /opt/maomao-updates/files/latest.json
if test -f installer; then rm installer; fi
cd /opt/maomao-updates/incoming
rmdir '$stageName'
"@
$promote = $promote.Replace("`r", '')
Invoke-Checked ssh.exe ($sshOptions + @($serverTarget, $promote))
Write-Host "Server release published: $($release.version) at https://mmk.update.loneyclown.vip"
