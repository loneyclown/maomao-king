"""Exercise the actual resource probe through the Windows shell used by build.cmd."""
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import unittest


class BuildPowerShellTests(unittest.TestCase):
    def test_ssl_resource_probe_survives_windows_powershell_51_argument_passing(self):
        root = Path(__file__).resolve().parents[1]
        probe = next(line for line in (root / 'build.ps1').read_text(encoding='utf-8-sig').splitlines()
                     if line.startswith('$sslResourcePath ='))
        python = sys.executable.replace("'", "''")
        script = ("$ErrorActionPreference = 'Stop'\n"
                  "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()\n"
                  f"$python = '{python}'\n{probe}\n"
                  "if ($LASTEXITCODE -ne 0) { throw 'SSL resource probe failed' }\n"
                  "Write-Output $sslResourcePath\n")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'probe.ps1'
            path.write_text(script, encoding='utf-8-sig')
            result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy',
                                     'Bypass', '-File', str(path)], capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))
        resource = Path(ssl.__file__).with_name('codex-rejected-cas.pem')
        self.assertEqual(result.stdout.decode('utf-8-sig').strip(), str(resource) if resource.is_file() else '')


if __name__ == '__main__':
    unittest.main()
