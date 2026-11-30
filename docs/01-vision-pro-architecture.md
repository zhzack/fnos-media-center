# 01. Apple Vision Pro 单张图片 3D 视角效果技术原理

Apple Vision Pro 从单张普通 2D 照片生成 3D 视角效果，核心技术属于计算机视觉中的 **单目视图合成（Single-image View Synthesis）**：用深度学习从单视角平面像素中推断出场景的三维几何与深度，补全被前景遮挡的背景像素，再结合头显的 6DoF 头部追踪实时渲染双目立体视差。

---

## 一、两代产品能力演进

| 代际 | 系统版本 | 功能名称 | 核心效果与技术特点 |
| :--- | :--- | :--- | :--- |
| 第一代 | **visionOS 2** (2024) | **2D 转空间照片 (Spatial Photos)** | 从单张 2D 照片生成“左眼 + 右眼”立体图像对（Stereo Pair，封装于 Spatial HEIC）。侧重固定视角下的双目立体景深感。 |
| 第二代 | **visionOS 26** (2025) | **空间场景 (Spatial Scenes)** | 结合**生成式 AI + 计算深度**，输出具备多视角视差（Multiple Perspectives）的 3D 场景。用户左右晃头或凑近时，前景与背景会产生真实透视位移，可微微“窥视”主体背后。 |

*(注：在后续 visionOS 27 的 RealityKit 中，苹果进一步引入了原生的 `GaussianSplatComponent`，直接在底层渲染管线支持 3D 高斯泼溅。)*

---

## 二、核心技术流水线拆解

虽然苹果未完全开源 visionOS 端侧内部黑盒管线，但结合官方 WWDC/文档披露以及 Apple Machine Learning Research 公开论文（**Depth Pro**、**SHARP**），其完整处理链路包含以下 4 个核心步骤：

### 1. 单目深度估计与语义分层（Monocular Depth Estimation）
* 利用端侧神经网络解析单张 RGB 图片中的语义、透视线条、遮挡关系、光影及镜头景深虚化等视觉线索。
* 输出高分辨率**稠密深度图（Dense Depth Map）**，区分前景主体、中景与远景。
* **关键难点**：人物发丝、树叶、肩膀边缘的深度必须极度锐利，否则 3D 化时前景边缘会把背景拉扯变形（俗称“飞边/拉丝”）。苹果开源的 **Depth Pro** 正是专门针对“零样本 + 高边缘锐度 + 绝对真实尺度（Metric Scale）”的单目深度模型。

### 2. 3D 几何表达与视角重投影
有了深度信息后，需将平面像素投影到三维空间：
* **双目偏移（Warping）**：根据深度对像素做水平视差偏移，近大远小，合成左右眼图像（第一代思路）。
* **分层深度图（LDI）/ 位移网格（Mesh）**：按深度将图像拆层或映射到网格上，端侧轻量高效，但大视角偏转时边缘易出现拉伸撕裂。
* **3D 高斯泼溅（3D Gaussian Splatting, 3DGS）**：用大量半透明、带空间位置/旋转/缩放/球谐颜色参数的 3D 椭球体表达场景，能细腻还原发丝、半透明边缘与连续视角变化。
  * Apple ML Research 发表的 **SHARP**（*Sharp Monocular View Synthesis in Less Than a Second*, arXiv:2512.10685）展示了这条路线的极速能力：神经网络单次前向推理在 GPU 上 **1 秒内** 即可将单图回归为带真实物理尺度的 3D 高斯场景，并支持 100+ FPS 实时新视角渲染。

### 3. 遮挡区域补全（Disocclusion Inpainting）
* 当头部左右移动时，前景物体发生相对位移，原图中被前景遮挡的背景区域会露出来形成空洞（Disocclusion）。
* 传统方案只能拉伸前景边缘像素，会产生明显涂抹感；visionOS 26 的 Spatial Scenes 引入了**深度感知的生成式 AI 补全**，结合周边纹理、光影和语义自动“脑补”缺失的背景像素。
* 因单图本质缺乏背面真实数据，系统会将舒适观察范围限制在合理的立体视窗内。

### 4. 低延迟双目渲染与头动绑定
* 结合 Vision Pro 低延迟 6DoF 追踪，实时计算用户左、右眼在虚拟空间中的精确位置。
* RealityKit 根据当前双眼视角动态渲染微差画面并投射到双屏，形成极具沉浸感的立体视窗（Diorama）。

---

## 三、visionOS 开发者 API 接入方式

在 visionOS 26+ 中，苹果通过 RealityKit 的 **`ImagePresentationComponent`** 与 **`Spatial3DImage`** 向开发者开放了单图转 3D 空间场景的能力（Photos 相册和 Safari 均集成该管线）：

```swift
import RealityKit

guard let url = Bundle.main.url(forResource: "myFlatPhoto", withExtension: "jpg") else { return }
let spatial3DImage = ImagePresentationComponent.Spatial3DImage(contentsOf: url)

// 异步触发端侧深度计算与生成式 3D 场景构建（需真机运行）
try await spatial3DImage.generate()

var component = ImagePresentationComponent(spatial3DImage: spatial3DImage)
if component.availableViewingModes.contains(.spatial3D) {
    component.desiredViewingMode = .spatial3D // 或 .spatial3DImmersive
}

let entity = Entity()
entity.components.set(component)
```
