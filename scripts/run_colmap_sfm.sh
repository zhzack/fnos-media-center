#!/usr/bin/env bash
set -euo pipefail

if [ $# -lt 1 ]; then
  echo "Usage: $0 <dataset_path> [exhaustive|sequential]"
  exit 1
fi

if ! command -v colmap >/dev/null 2>&1; then
  echo "Error: colmap not found in PATH."
  exit 1
fi

DATASET_PATH="$(cd "$1" && pwd)"
MATCHER="${2:-exhaustive}"
IMAGES_DIR="$DATASET_PATH/images"
DB_PATH="$DATASET_PATH/database.db"
SPARSE_DIR="$DATASET_PATH/sparse"
DENSE_DIR="$DATASET_PATH/dense"

if [ ! -d "$IMAGES_DIR" ]; then
  echo "Error: images directory not found: $IMAGES_DIR"
  exit 1
fi

mkdir -p "$SPARSE_DIR" "$DENSE_DIR"

echo "[1/4] Extracting features..."
colmap feature_extractor \
  --database_path "$DB_PATH" \
  --image_path "$IMAGES_DIR" \
  --ImageReader.single_camera 1 \
  --SiftExtraction.use_gpu 0

echo "[2/4] Matching features ($MATCHER)..."
if [ "$MATCHER" = "sequential" ]; then
  colmap sequential_matcher --database_path "$DB_PATH" --SiftMatching.use_gpu 0
else
  colmap exhaustive_matcher --database_path "$DB_PATH" --SiftMatching.use_gpu 0
fi

echo "[3/4] Running sparse SfM mapper..."
colmap mapper \
  --database_path "$DB_PATH" \
  --image_path "$IMAGES_DIR" \
  --output_path "$SPARSE_DIR"

if [ ! -d "$SPARSE_DIR/0" ]; then
  echo "Error: COLMAP mapper did not produce sparse/0."
  exit 1
fi

echo "[4/4] Undistorting images for Brush / 3DGS / OpenMVS..."
colmap image_undistorter \
  --image_path "$IMAGES_DIR" \
  --input_path "$SPARSE_DIR/0" \
  --output_path "$DENSE_DIR" \
  --output_type COLMAP

if [ ! -d "$DENSE_DIR/sparse/0" ]; then
  mkdir -p "$DENSE_DIR/sparse/0"
  cp "$DENSE_DIR/sparse/"*.bin "$DENSE_DIR/sparse/0/"
fi

echo "Done! Ready for Brush:"
echo "  brush \"$DENSE_DIR\" --with-viewer --export-every 5000"
