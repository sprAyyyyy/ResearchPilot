# ResearchPilot 0.5 Windows personal desktop preview

The current build and audit default to Windows x64. Earlier Mac archives
are separate and are not updated in this iteration. The installer shows
its own version and creates a new directory per install. Open the new
shortcut to use that version. There is no background update service.

For Windows, share the installer and short guide. Never copy a running installation, a user profile,
developer tools, or saved reviews. No signing or notarization was performed.

## Inputs for the local build

Use the project Python 3.12 virtual environment synced from uv.lock. Build
from the workspace containing ResearchPilot. The following are build inputs
outside the repository. Keep downloads, test results and releases out of Git.

- Under `.tools/bundle-runtimes`, use uv 0.13.9 with
  `python install --no-bin --no-registry --install-dir .tools/bundle-runtimes`
  and the target names `cpython-3.12.16-windows-x86_64-none`,
  `cpython-3.12.16-macos-aarch64-none` and `cpython-3.12.16-macos-x86_64-none`.
  These point to python-build-standalone 20261110. The packager copies
  selected runtime components and the Python license. It uses the real
  Python executable on macOS without relying on cross-platform symlinks.
- Store the published npm archives from
  `https://registry.npmjs.org/@openai/codex/-/codex-0.180.0-<target>.tgz`
  as `.tools/rp-payload/<target>.tgz` for win32-x64, darwin-arm64 and darwin-x64.
  The builder checks the pinned SHA-512 and includes the CLI alone.
  Place LICENSE and NOTICE from OpenAI's codex tag rust-v0.180.0 alongside
  these files as Codex-LICENSE.txt and Codex-NOTICE.txt.
- Eight runtime Python packages including pypdf come from the locked environment. Read
  their original license files in the bundled package metadata.

## Build and verify on Windows

From the parent of the ResearchPilot checkout, run

```powershell
& .\ResearchPilot\.venv\Scripts\python.exe -B ResearchPilot/distribution/build.py
$p = (Resolve-Path .tools/rp-payload).Path
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /optimize+ /platform:x64 /target:winexe /codepage:65001 /r:System.IO.Compression.dll /r:System.Windows.Forms.dll /r:System.Drawing.dll "/resource:$p\payload.zip,payload.zip" "/win32icon:$p\icon.ico" /out:ResearchPilot-Windows-v0.5/ResearchPilot-Setup-Windows-x64.exe ResearchPilot/distribution/Setup.cs
$dst = Join-Path (Get-Location) ('.tools\check-' + [guid]::NewGuid())
$proc = Start-Process -FilePath .\ResearchPilot-Windows-v0.5\ResearchPilot-Setup-Windows-x64.exe -ArgumentList @('--test-install',('"'+$dst+'"')) -WindowStyle Hidden -PassThru -Wait
if ($proc.ExitCode -ne 0) {throw "Test install failed"}
& .\ResearchPilot\.venv\Scripts\python.exe -B ResearchPilot/distribution/check_packages.py $dst
```

The test switch runs the same extraction and Unicode shortcut creation
without writing to the user's desktop. For a real startup check run the
installed runtime/python.exe with `-I -B start.py --no-open` inside the
test directory. Use an empty, temporary LOCALAPPDATA plus
`--private-profile` to test the signed-out screen without logging out.
The controller binds a random loopback port. It reuses a local ChatGPT
login if present. Otherwise a dedicated per-user profile handles sign-in.
A live submission uses the signed-in account. Downloads should be saved
before exit. On an actual Mac, independently test launch, login, run,
downloads and exit. File checks alone cannot certify Gatekeeper acceptance.
