<#
  Packages dist\AIPhotoManager (the PyInstaller build) as an MSIX.

    .\build\build_msix.ps1                                  # unsigned package
    .\build\build_msix.ps1 -CertThumbprint <thumbprint>     # signed with a certificate from your store

  -Publisher must equal the signing certificate's subject exactly (e.g. "CN=Contoso").
  Windows only installs signed packages, from a publisher this PC trusts.
#>
param(
    [string]$Publisher = "CN=AI Photo Manager",
    [string]$Version = "1.5.1.0",
    [string]$CertThumbprint = ""
)
$ErrorActionPreference = "Stop"
$root  = Split-Path $PSScriptRoot -Parent
$app   = Join-Path $root "dist\AIPhotoManager"
$stage = Join-Path $root "build\msix_stage"
$out   = Join-Path $root "dist\AIPhotoManager-$Version.msix"

$sdk = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\makeappx.exe" |
       Sort-Object FullName -Descending | Select-Object -First 1
if (-not $sdk) { throw "makeappx.exe not found - install the Windows 10/11 SDK." }
$makeappx = $sdk.FullName
$signtool = Join-Path $sdk.DirectoryName "signtool.exe"
if (-not (Test-Path (Join-Path $app "AIPhotoManager.exe"))) { throw "Build the app first: $app is missing." }

Write-Host "Staging package layout..."
if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
New-Item -ItemType Directory $stage | Out-Null
Copy-Item "$app\*" $stage -Recurse
Copy-Item (Join-Path $PSScriptRoot "msix\Assets") $stage -Recurse
(Get-Content (Join-Path $PSScriptRoot "msix\AppxManifest.xml") -Raw).
    Replace("__PUBLISHER__", [Security.SecurityElement]::Escape($Publisher)).
    Replace("__VERSION__", $Version) | Set-Content (Join-Path $stage "AppxManifest.xml") -Encoding utf8

Write-Host "Packing $out ..."
if (Test-Path $out) { Remove-Item $out -Force }
& $makeappx pack /d $stage /p $out /o
if ($LASTEXITCODE) { throw "makeappx failed ($LASTEXITCODE)" }

if ($CertThumbprint) {
    Write-Host "Signing..."
    & $signtool sign /fd SHA256 /sha1 $CertThumbprint $out
    if ($LASTEXITCODE) { throw "signtool failed ($LASTEXITCODE)" }
} else {
    Write-Warning "The package is not signed, so Windows will not install it yet. Sign it with -CertThumbprint."
}
Remove-Item $stage -Recurse -Force
Write-Host "Done: $out"
