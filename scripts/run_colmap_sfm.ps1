param(
    [Parameter(Mandatory = $true)]
    [string]$DatasetPath,

    [ValidateSet("exhaustive", "sequential")]
    [string]$Matcher = "exhaustive",

    [switch]$UseGpuSift
)

$ErrorActionPreference = "Stop"

if (-not (Get-Command colmap -ErrorAction SilentlyContinue)) {
    throw "colmap executable not found in PATH. Download COLMAP and add its bin folder to PATH."
}

$Root = (Resolve-Path $DatasetPath).Path
$ImagesDir = Join-Path $Root "images"
$DbPath = Join-Path $Root "database.db"
$SparseDir = Join-Path $Root "sparse"
$DenseDir = Join-Path $Root "dense"

if (-not (Test-Path $ImagesDir)) {
    throw "Images directory does not exist: $ImagesDir"
}

New-Item -ItemType Directory -Force -Path $SparseDir, $DenseDir | Out-Null

$GpuFlag = if ($UseGpuSift) { "1" } else { "0" }

Write-Host "[1/4] Extracting features..."
colmap feature_extractor `
    --database_path $DbPath `
    --image_path $ImagesDir `
    --ImageReader.single_camera 1 `
    --SiftExtraction.use_gpu $GpuFlag

Write-Host "[2/4] Matching features ($Matcher)..."
if ($Matcher -eq "sequential") {
    colmap sequential_matcher --database_path $DbPath --SiftMatching.use_gpu $GpuFlag
} else {
    colmap exhaustive_matcher --database_path $DbPath --SiftMatching.use_gpu $GpuFlag
}

Write-Host "[3/4] Running sparse SfM mapper..."
colmap mapper `
    --database_path $DbPath `
    --image_path $ImagesDir `
    --output_path $SparseDir

$Model0 = Join-Path $SparseDir "0"
if (-not (Test-Path $Model0)) {
    throw "COLMAP mapper did not produce sparse/0. Check image overlap and texture quality."
}

Write-Host "[4/4] Undistorting images for Brush / 3DGS / OpenMVS..."
colmap image_undistorter `
    --image_path $ImagesDir `
    --input_path $Model0 `
    --output_path $DenseDir `
    --output_type COLMAP

# Ensure dense/sparse/0 exists for tools expecting sparse/0 layout
$DenseSparse0 = Join-Path $DenseDir "sparse\0"
if (-not (Test-Path $DenseSparse0)) {
    New-Item -ItemType Directory -Force -Path $DenseSparse0 | Out-Null
    Copy-Item (Join-Path $DenseDir "sparse\*.bin") $DenseSparse0 -Force
}

Write-Host "Done! Ready for Brush:"
Write-Host "  brush `"$DenseDir`" --with-viewer --export-every 5000"
