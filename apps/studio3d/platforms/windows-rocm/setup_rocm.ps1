$ErrorActionPreference = "Stop"

Write-Host "Checking existing PyTorch ROCm environment..."
python -c "import torch; print('torch:', torch.__version__, 'gpu:', torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'none')"

Write-Host "Installing lightweight SHARP dependencies without touching torch+rocmsdk or gsplat..."
python -m pip install --no-deps timm plyfile pillow-heif imageio
python -m pip install huggingface-hub safetensors scipy matplotlib click --upgrade-strategy only-if-needed

Write-Host "Windows ROCm SHARP setup complete."
