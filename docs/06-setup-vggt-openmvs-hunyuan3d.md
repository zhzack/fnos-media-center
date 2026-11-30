# 06. 方案 4 / 5 / 6 进阶部署手册：VGGT、OpenMVS 与 Hunyuan3D-2

当你体验完前三种最顺手的方案后，可以通过以下三套进阶工具深入探索“秒级几何大模型”、“工业级开源网格”以及“超少图 AI 生成式 3D”。

---

## 一、方案 4：VGGT / `vggt-mps`（秒级多图相机位姿与点云）

* **适合场景**：不想等 COLMAP 慢吞吞做特征匹配，希望几秒钟内直接从几张到几十张照片算出相机位置与稠密三维点云。
* **Mac mini M4 / MacBook M1 部署（强烈建议用社区优化版）**：
  * 仓库：`https://github.com/jmanhype/vggt-mps`
  * 优化点：解决了原生代码在 Apple Metal 下的 `float32` 兼容性问题，并加入了**稀疏注意力（Sparse Attention）**，把内存复杂度从 $O(n^2)$ 降到 $O(n)$，16GB 统一内存就能跑数十张图。
  ```bash
  git clone https://github.com/jmanhype/vggt-mps.git
  cd vggt-mps
  pip install -r requirements.txt
  # 详情按仓库 README 启动 CLI 或 Gradio 本地 UI，输出 .ply / .glb / .obj
  ```
* **Win 台式机（9800X3D + RX 9070 XT ROCm）部署**：
  * 仓库：`https://github.com/facebookresearch/vggt`
  * 保持已有 ROCm PyTorch 不被覆盖，安装其余依赖后运行 `python demo_gradio.py`。
  * 若需要商用，前往 Hugging Face 申请 Meta 的 **`VGGT-1B-Commercial`** 权重。

---

## 二、方案 5：COLMAP + OpenMVS（全开源工业级网格重建）

* **适合场景**：纯开源、免费可商用、要求导出可进 Blender / 3D 打印的高精度三角网格（`.obj` / `.ply`）。
* **Windows（9800X3D + 32GB RAM）实战策略**：
  * 避开官方 **Meshroom**（DepthMap 节点硬编码依赖 N 卡 CUDA）。
  * 用 **COLMAP** 跑完稀疏重建与去畸变（`.\scripts\run_colmap_sfm.ps1`）。
  * 下载 **OpenMVS**（`DensifyPointCloud` -> `ReconstructMesh` -> `RefineMesh` -> `TextureMesh`），利用 **9800X3D 多核 CPU + 32GB 内存**完成稠密点云与贴图网格生成。
* **Ubuntu Linux + ROCm 7.2+ 进阶玩法（释放 9070 XT 算力）**：
  * 如果你在台式机装了 Ubuntu 双系统，主流 COLMAP 已支持 HIP 后端：编译时传入 `-DCUDA_ENABLED=OFF -DHIP_ENABLED=ON`，即可让 RX 9070 XT 直接加速 COLMAP 稠密立体匹配。

---

## 三、方案 6：InstantMesh / Hunyuan3D-2（1～4 张图 AI 生成完整 3D 模型）

* **适合场景**：手里只有 1～4 张照片（如正/反/侧面图），想让 AI 脑补生成一个完整封闭、带贴图的游戏/手办级 `.glb` 模型。
* **硬件门槛**：推荐 **Win 9800X3D + RX 9070 XT（16GB 显存）**，Mac 16GB 跑完整管线较吃力。

### 1. InstantMesh（纯 PyTorch，相对好配）
* 仓库：`https://github.com/TencentARC/InstantMesh`
* 单图约 10 秒生成网格；在配置好 ROCm PyTorch 的环境下，注意不要被 `requirements.txt` 里的 `torch`/`xformers` 覆盖掉现有环境即可尝试。

### 2. Hunyuan3D-2（几何与 PBR 贴图极强，但 AMD 9070 XT 必须注意两大坑！）
* 仓库：`https://github.com/Tencent-Hunyuan/Hunyuan3D-2`
* **坑点 A：CUDA 专属光栅化扩展 `custom_rasterizer`**
  * 形状生成阶段可直接跑；但进入上色贴图阶段（`hy3dpaint`）时，原版需要编译 `custom_rasterizer` 的 `.cu` 内核，在 AMD 显卡上会编译失败。
  * **解法**：不要直接跑原版 `setup.py` 编译 CUDA 扩展，改用纯 PyTorch / AMD 社区适配版光栅化层（如社区整理的 ROCm 替代包）。
* **坑点 B：RDNA 4（RX 9070 XT / `gfx1201`）大矩阵 FP32 计算 Bug**
  * 在 ROCm 下运行超过 **524,288 行** 的 FP32 矩阵乘法（`matmul` / `Linear`）时，RDNA 4 会产生数值异常导致贴图颜色错乱。
  * **解法**：在启动推理脚本最顶部引入本项目提供的分块补丁 [`scripts/rdna4_gemm_patch.py`](../scripts/rdna4_gemm_patch.py)：
    ```python
    import sys
    sys.path.append("/path/to/spatial-3d-lab/scripts")
    from rdna4_gemm_patch import apply_rdna4_gemm_patch

    apply_rdna4_gemm_patch()  # 自动将超大 FP32 矩阵乘按行切片规避硬件 Bug
    ```
* **体验建议**：如果你发现 Windows 下调试过多自定义扩展太耗时，直接在台式机分一个 **Ubuntu 24.04 双系统** 跑 ROCm + 开源 3D 生成项目，成功率与稳定性会大幅提升。
