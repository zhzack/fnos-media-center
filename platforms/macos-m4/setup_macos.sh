#!/usr/bin/env bash
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
VENV_DIR="${1:-$HOME/spatial-3d-lab/.venv}"
PYPI_INDEX="${PYPI_INDEX:-https://pypi.tuna.tsinghua.edu.cn/simple}"

echo "Creating macOS venv at $VENV_DIR using $(which python3)..."
python3 -m venv "$VENV_DIR"

echo "Installing Apple Silicon PyTorch (MPS) and lightweight SHARP dependencies (no cache)..."
"$VENV_DIR/bin/pip" install --no-cache-dir -i "$PYPI_INDEX" \
  torch torchvision timm plyfile pillow-heif scipy click matplotlib imageio

"$VENV_DIR/bin/python" -c "import torch; print('torch:', torch.__version__, 'mps:', torch.backends.mps.is_available())"
echo "macOS M4 SHARP setup complete."
