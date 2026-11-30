# 07. HTTP 上传生成接口与在线工作台使用指南

Spatial 3D Lab 内置了基于 **FastAPI + Uvicorn** 的异步 3D 生成服务：支持通过网页 UI 或任意客户端上传单张/多张图片，选择不同的生成形式（如局域网 Mac mini M4 极速推理、本机 RX 9070 XT ROCm 推理或 `.ply` 视差预览），并通过轮询查询任务状态与下载产物。

---

## 一、启动接口服务

```powershell
cd g:\code\backend\clouldflare\spatial-3d-lab
$env:PYTHONPATH = "src"
python -m spatial_lab api --host 127.0.0.1 --port 8765
# 如需局域网其他设备访问，可使用 --host 0.0.0.0
```

启动后即可访问：
* **上传生成 + WebGL2 3D 查看器网页端**：`http://127.0.0.1:8765/`
* **交互式 Swagger API 文档**：`http://127.0.0.1:8765/docs`

---

## 二、核心接口说明

### 1. 查询当前支持与就绪的生成形式：`GET /api/methods`

返回本机与局域网 Mac mini M4 实测探测后的生成形式清单，包含每种形式所需的输入类型（`image` / `ply`）、允许文件数（`min_files`～`max_files`）、当前是否可用（`available`）及不可用原因（`unavailable_reason`）。

常见 `method` ID：
* `sharp-auto`：方案 1 智能选择（自动优先调度 ~10s 的 Mac mini M4 MPS，不可达时回退本机 RX 9070 XT）
* `sharp-mac-m4`：方案 1 · Mac mini M4 MPS（通过局域网 SSH/SCP 远程执行，~10 秒）
* `sharp-win-rocm`：方案 1 · 本机 Windows RX 9070 XT ROCm（自动加载 RDNA4 GEMM 补丁）
* `ply-preview`：上传已有 `.ply`，快速生成视差对比条、深度图、动图与结构报告
* `colmap-brush-3dgs` / `object-capture-mac` / `vggt-reconstruct`：多角度照片重建扩展接口（环境就绪后自动启用）

### 2. 上传图片并创建生成任务：`POST /api/jobs`

请求格式：`multipart/form-data`
* `files`：上传 1 个或多个文件（重复传多个 `files` 字段即可上传多图）
* `method`：生成形式 ID（默认 `sharp-auto`）
* `render_preview`：`true` / `false`（默认 `true`，同时生成视差对比条、深度图和动图）
* `max_edge`：多图重建预处理缩放上限（默认 `1600`）
* `preview_max_edge`：视差预览渲染分辨率上限（默认 `720`）

返回 `202 Accepted` 与 `job_id`。

### 3. 查询任务状态与获取下载链接：`GET /api/jobs/{job_id}`

* `status` 状态流转：`queued` → `running` → `completed` / `failed`
* 完成后 `outputs` 中直接包含可用访问/下载路径：
  * `ply_url`：生成的 3D 高斯 `.ply`
  * `strip_url`：左/中/右/深度对比图
  * `parallax_gif_url`：视差晃动 GIF
  * `depth_url`：单目深度伪彩图
  * `center_url`：中心视角渲染图
  * `metrics_url`：推理耗时与包围盒 JSON

### 4. 删除任务与释放文件：`DELETE /api/jobs/{job_id}`

---

## 三、调用示例

### `curl` 示例

```bash
# 1. 查看可用方法
curl http://127.0.0.1:8765/api/methods

# 2. 上传单张图片并指定 Mac mini M4 极速生成（或改成 sharp-win-rocm / sharp-auto）
curl -X POST http://127.0.0.1:8765/api/jobs \
  -F "method=sharp-auto" \
  -F "render_preview=true" \
  -F "files=@./samples/mug.jpg"

# 3. 查询任务状态（将 <job_id> 替换为上一步返回的 ID）
curl http://127.0.0.1:8765/api/jobs/<job_id>
```

### Python `requests` / `httpx` 示例

```python
import time
import httpx

BASE = "http://127.0.0.1:8765"

with open("samples/mug.jpg", "rb") as f:
    resp = httpx.post(
        f"{BASE}/api/jobs",
        data={"method": "sharp-auto", "render_preview": "true"},
        files=[("files", ("mug.jpg", f, "image/jpeg"))],
        timeout=30,
    )
resp.raise_for_status()
job_id = resp.json()["job"]["job_id"]

while True:
    job = httpx.get(f"{BASE}/api/jobs/{job_id}").json()["job"]
    print(job["status"], job["message"])
    if job["status"] in {"completed", "failed"}:
        print(job["outputs"])
        break
    time.sleep(1.5)
```
