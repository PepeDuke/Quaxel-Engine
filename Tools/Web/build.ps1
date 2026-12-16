param([string]$Builder, [string]$Manifest, [string]$Profile, [string[]]$AssetExtensions)
$ErrorActionPreference = 'Stop'
& $Builder build $Manifest --profile $Profile --target wasm64
if ($LASTEXITCODE) { exit $LASTEXITCODE }
& python (Join-Path $PSScriptRoot 'package.py') $Manifest $Profile @AssetExtensions
exit $LASTEXITCODE
