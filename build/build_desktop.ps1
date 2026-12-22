<#
  Builds the standalone app: dist\AIPhotoManager\AIPhotoManager.exe (one folder, ~1.6 GB).
  Everything is inside — Python, Streamlit, Torch and the AI models — so it runs
  offline on a PC with nothing installed. Then, optionally, the MSIX:

    .\build\build_desktop.ps1
    .\build\build_msix.ps1 -Publisher "CN=..." -CertThumbprint <thumbprint>

  The AI models are copied from this PC's caches, so run the app from source once
  first (search and face scan) to download them.
#>
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$py   = Join-Path $root "venv\Scripts\python.exe"
$models = Join-Path $PSScriptRoot "models"

$clipSnaps = Join-Path $env:USERPROFILE ".cache\huggingface\hub\models--openai--clip-vit-base-patch32\snapshots"
$facenet   = Join-Path $env:USERPROFILE ".cache\torch\checkpoints\20180402-114759-vggface2.pt"
$clipFiles = "config.json", "merges.txt", "preprocessor_config.json", "special_tokens_map.json",
             "tokenizer.json", "tokenizer_config.json", "vocab.json", "model.safetensors"

Write-Host "Staging AI models..."
New-Item -ItemType Directory -Force (Join-Path $models "clip"), (Join-Path $models "torch\checkpoints") | Out-Null
foreach ($f in $clipFiles) {
    $src = Get-ChildItem $clipSnaps -Recurse -Filter $f -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $src) { throw "CLIP file $f not found under $clipSnaps - run the app once from source so it downloads the model." }
    Copy-Item $src.FullName (Join-Path $models "clip\$f") -Force
}
if (-not (Test-Path $facenet)) { throw "FaceNet weights not found ($facenet) - run a face scan once from source." }
Copy-Item $facenet (Join-Path $models "torch\checkpoints") -Force

Write-Host "Building with PyInstaller (about 10 minutes)..."
& $py -m PyInstaller (Join-Path $PSScriptRoot "AIPhotoManager.spec") --noconfirm `
    --distpath (Join-Path $root "dist") --workpath (Join-Path $PSScriptRoot "pyinstaller_work\aipm")
if ($LASTEXITCODE) { throw "PyInstaller failed ($LASTEXITCODE)" }
Write-Host "Done: $(Join-Path $root 'dist\AIPhotoManager\AIPhotoManager.exe')"
