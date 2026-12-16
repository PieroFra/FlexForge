param(
    [string]$Blender = '',
    [string]$OutputDir = 'dist'
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)

. (Join-Path $PSScriptRoot 'find_blender.ps1')
$exe = (Get-BlenderInstall -HintExe $Blender).BlenderExe
if (-not $exe -or -not (Test-Path -LiteralPath $exe)) {
    throw "Blender non trovato: $exe"
}

$manifestPath = Join-Path $root 'flexforge\blender_manifest.toml'
$manifestText = Get-Content -LiteralPath $manifestPath -Raw
$m = [regex]::Match($manifestText, '(?m)^version\s*=\s*"([^"]+)"')
if (-not $m.Success) {
    throw "Versione non trovata in $manifestPath"
}
$version = $m.Groups[1].Value

$outDirPath = if ([IO.Path]::IsPathRooted($OutputDir)) { $OutputDir } else { Join-Path $root $OutputDir }
New-Item -ItemType Directory -Path $outDirPath -Force | Out-Null
$outZip = Join-Path $outDirPath ("flexforge-$version.zip")

$stage = Join-Path $env:TEMP ("flexforge_stage_" + [guid]::NewGuid().ToString('N'))
try {
    New-Item -ItemType Directory -Path $stage -Force | Out-Null
    $srcDir = Join-Path $root 'flexforge'
    Get-ChildItem -LiteralPath $srcDir -Recurse -File | ForEach-Object {
        $rel = $_.FullName.Substring($srcDir.Length).TrimStart('\', '/')
        $parts = $rel.Replace('\', '/').Split('/')
        if ($parts | Where-Object { $_ -in @('__pycache__', 'tests', '.git') }) { return }
        if ($_.Extension -in @('.pyc', '.pyo')) { return }
        $dest = Join-Path $stage $rel
        New-Item -ItemType Directory -Path (Split-Path -Parent $dest) -Force | Out-Null
        Copy-Item -LiteralPath $_.FullName -Destination $dest -Force
    }

    & $exe --command extension build --source-dir $stage --output-filepath $outZip
    if ($LASTEXITCODE -ne 0) {
        throw "extension build failed (exit $LASTEXITCODE)"
    }
    & $exe --command extension validate $outZip
    if ($LASTEXITCODE -ne 0) {
        throw "extension validate failed (exit $LASTEXITCODE)"
    }
    Write-Output "PACKAGE_OK | zip=$outZip | version=$version"
} finally {
    if (Test-Path -LiteralPath $stage) {
        Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    }
}
