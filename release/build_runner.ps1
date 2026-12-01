$ErrorActionPreference = 'Stop'
if ($env:AUTOAPPLY_DISPOSABLE_RUNNER -ne '1' -or $env:RUNNER_OS -ne 'Windows') {
    throw 'Run only on an authorized disposable Windows build runner.'
}
$source = Split-Path -Parent $PSScriptRoot
$root = Join-Path $env:RUNNER_TEMP ('autoapply-' + [guid]::NewGuid().ToString('N').Substring(0,8))
$evidence = Join-Path $env:GITHUB_WORKSPACE 'runner-evidence'
New-Item -ItemType Directory $root,$evidence | Out-Null
function Invoke-Checked([string]$program, [string[]]$arguments) {
    & $program @arguments
    if ($LASTEXITCODE -ne 0) { throw "Build step failed ($LASTEXITCODE): $program" }
}

$env:DOTNET_CLI_HOME = Join-Path $root 'dotnet'
$env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'
$env:DOTNET_GENERATE_ASPNET_CERTIFICATE = 'false'
$env:DOTNET_ROLL_FORWARD = 'Major'
$feed = Join-Path $root 'feed'
New-Item -ItemType Directory $feed | Out-Null
$package = Join-Path $feed 'wix.6.0.2.nupkg'
Invoke-WebRequest 'https://api.nuget.org/v3-flatcontainer/wix/6.0.2/wix.6.0.2.nupkg' -OutFile $package
if ((Get-FileHash $package).Hash -ne '13CAED0AA86898C9952EB8BA82C6AC6B43D1575BB731AC848E5EDF5490A10428') {
    throw 'WiX package checksum mismatch'
}
Invoke-Checked dotnet @('nuget','verify',$package,'--all')
$config = Join-Path $feed 'NuGet.Config'
'<configuration><packageSources><clear/><add key="verified" value="."/></packageSources><config><add key="signatureValidationMode" value="require"/></config></configuration>' | Set-Content $config
Invoke-Checked dotnet @('tool','install','wix','--version','6.0.2','--tool-path',"$root/wix",'--configfile',$config,'--no-cache')
$wix = "$root/wix/wix.exe"
Invoke-Checked $wix @('--version')

Set-Location $source
Invoke-Checked python @('-m','venv',"$root/python")
$py = "$root/python/Scripts/python.exe"
$locked = Get-Content 'release/requirements-windows-py312.lock'
# Pin the freezer and its direct tooling, separate from recipient dependencies.
$locked + @('setuptools==84.2.1','pyinstaller==6.22.3','pyinstaller-hooks-contrib==2026.10','altgraph==0.17.5','pefile==2024.8.26','packaging==26.4') |
    Set-Content "$root/combined.lock" -Encoding ascii
Invoke-Checked $py @('release/runner_integrity.py','hash-requirements',"$root/combined.lock","$root/hashed.lock")
Get-Content "$root/hashed.lock" | Where-Object { $_ -match '^(pip|setuptools)==' } | Set-Content "$root/bootstrap.lock" -Encoding ascii
Invoke-Checked $py @('-m','pip','install','--index-url','https://pypi.org/simple','--require-hashes','--no-deps','-r',"$root/bootstrap.lock")
Invoke-Checked $py @('-m','pip','install','--index-url','https://pypi.org/simple','--require-hashes','--no-deps','--no-build-isolation','-r',"$root/hashed.lock")
Invoke-Checked $py @('-m','pip','check')

# Audit advisory records before freezing. Audit tooling is isolated from the bundle.
Invoke-Checked python @('-m','venv',"$root/audit")
$auditPython = "$root/audit/Scripts/python.exe"
Invoke-Checked $auditPython @('-m','pip','install','--index-url','https://pypi.org/simple','pip-audit==2.10.1')
Invoke-Checked $auditPython @('-m','pip_audit','--disable-pip','--no-deps','-r',"$root/combined.lock",'--format','json','--output',"$evidence/Python-Advisory-Audit.json")

Invoke-Checked $py @('-m','PyInstaller','--noconfirm','--workpath',"$root/freezer",'--distpath',"$root/bundle",'autoapply.spec')
$payload = "$root/bundle/AutoApply"
$env:PLAYWRIGHT_BROWSERS_PATH = "$root/browser-download"
Invoke-Checked $py @('-m','playwright','install','chromium')
$registry = Get-Content "$payload/_internal/playwright/driver/package/browsers.json" -Raw | ConvertFrom-Json
$expected = @('chromium','chromium-headless-shell','ffmpeg','winldd')
$browserBundle = "$payload/playwright-browsers"
New-Item -ItemType Directory $browserBundle | Out-Null
foreach ($name in $expected) {
    $entry = $registry.browsers | Where-Object name -eq $name
    if (!$entry.revision) { throw "No bundled revision for $name" }
    $folder = "$($name.Replace('-','_'))-$($entry.revision)"
    Copy-Item -LiteralPath "$env:PLAYWRIGHT_BROWSERS_PATH/$folder" -Destination "$browserBundle/$folder" -Recurse
}
$env:PLAYWRIGHT_BROWSERS_PATH = $browserBundle
@"
from playwright.sync_api import sync_playwright
with sync_playwright() as tool, tool.chromium.launch() as browser:
    page = browser.new_page()
    page.set_content('<label>Fixture <input></label>')
    page.get_by_label('Fixture').fill('synthetic')
    assert page.get_by_label('Fixture').input_value() == 'synthetic'
    print('Bundle browser:', browser.version)
"@ | & $py -
if ($LASTEXITCODE -ne 0) { throw 'Bundled browser smoke test failed' }
$manifest = "$evidence/Runtime-SHA256SUMS"
Invoke-Checked $py @('release/runner_integrity.py','scan-payload',$payload,$manifest)

$candidate = "$root/AutoApply-Setup-Windows.msi"
$baseline = "$root/AutoApply-Baseline.msi"
Invoke-Checked $py @('release/build_windows_msi.py',$wix,$payload,$manifest,$candidate)
Invoke-Checked $py @('release/build_windows_msi.py',$wix,$payload,$manifest,$baseline,'--fixture-version','2.4.1')
Invoke-Checked $py @('release/verify_runner_msi.py',$baseline,$candidate,"$root/lifecycle","$evidence/Runner-Verification.json")

Copy-Item -LiteralPath $candidate -Destination $evidence
$hash = (Get-FileHash -LiteralPath $candidate).Hash.ToLowerInvariant()
"$hash  AutoApply-Setup-Windows.msi" | Set-Content "$evidence/SHA256SUMS" -Encoding ascii
Invoke-Checked $py @('release/runner_integrity.py','notices',"$evidence/Dependency-Notices.md")
Copy-Item -LiteralPath 'LICENSE','release/independent-windows.md','release/release-notes.md','release/software-bill-of-materials.json' -Destination $evidence
