# AI Color Workbench · 智能调色工作台

一套面向图像与视频的本地优先调色工作台：自然语言负责表达调色意图，受约束的 16 维参数负责承载可解释修改，确定性色彩变换将参数烘焙为可复用的 3D LUT。浏览器端以 WebGL2 提供交互预览，Python/FastAPI 负责 AI、LUT 与媒体任务，C++17/OpenGL worker 提供桌面端离屏图像渲染能力。

项目保留了可以检查和调整的参数、预设与 LUT。AI Shader 实验室另外把空间特效意图转换为可阅读、可编辑的 GLSL，支持浏览器实时预览和原生静图导出。

## 一、选题背景与项目定位

专业调色软件提供精确、可重复的色彩控制，但参数之间相互影响，初学者需要理解曝光、影调、白平衡和分离色调等概念。简单滤镜易用，却通常难以解释和逐项调整；生成式图像编辑则可能改变原图细节，也不适合要求帧间稳定的视频调色。

本项目尝试把自然语言交互与传统图形学调色结合起来：用户描述想要的色彩方向，在线模型或本地规则解析器给出有边界的参数修改，Python 调色器把参数确定性地转换为 3D LUT，浏览器进行实时预览，媒体导出沿既有 LUT/FFmpeg 路径执行。这样既降低了操作门槛，也保留参数可读、结果可复现的工作方式。

## 二、设计思路与工程权衡

### 自然语言到参数，而不是直接生成像素

在线支持 DeepSeek 和 OpenAI 兼容接口。配置视觉模型时，MiniMax-M4 可结合原图影调统计与最长边 256 px 的 JPEG 缩略图分析场景；服务不支持图像时会退回带统计信息的文本请求，在线服务不可用时可用本地规则。核心调色仍由未扩展的 `ColorParams v2` 16 维 Schema 表达。空间效果作为具边界的 `post_fx` 独立字段，由意图解析按需触发。前端列出本次参数和效果变化，用户可以继续微调或撤销。

### 以 3D LUT 连接调色数学与渲染

`baker/` 中的 `ColorParams` 和色彩变换实现构成参数与 LUT 的核心。当前浏览器预览使用 33³ LUT，导出路径支持 33³ / 65³ `.cube` LUT。浏览器的 3D 纹理采样、C++ OpenGL worker 与 FFmpeg `lut3d` 各自消费 LUT 或参数生成的 LUT，使色彩变换能跨路径复用。

浏览器预览和 C++17/OpenGL 静图导出共用标准后处理公式。合成顺序为 **色阶与 Sobel 描边 → 暖调晕光 → 径向色散 → 暗角**。色散对合成后的图像采样，在墨线附近减弱偏移，原图 Alpha 直接透传。视频与 `.cube` 导出使用逐点 3D LUT。

### 色彩变换与交互预览

调色器按代码中定义的 `sdr-srgb-v2` 流程处理 16 个有界参数，涵盖基础光影、白平衡与色彩、分离色调。静态图片预览使用 mipmap 减少缩小混叠；视频预览从 HTML video 更新纹理，并复用同尺寸离屏目标。WebGL2 工作台提供效果预览、原图查看、A/B 分屏、缩放平移、RGB 热力图、直方图和 Cb–Cr 矢量示波器。LUT 可在 17³ 点云中检查，也可按 R/G/B 轴展开为 2D 切片图集并逐纹素探测。

### AI Shader 实验室

MiniMax-M4 默认使用文字和原图影调统计生成屏幕空间特效。勾选「附带原图视觉分析」后，配置了视觉能力的服务也会收到缩略图。模型分开输出 `json` 元数据和 `glsl` 源码两个代码块，后端通过 SSE 聚合正文并兼容旧的单 JSON 结果。生成源码只包含函数定义，入口为 `applyCustomFx`，Python 和 TypeScript 各执行一次静态安检。WebGL2 编译或链接失败时，前端可把错误日志和源码发回模型修复，最多两轮。成功后可调整混合强度及 1–4 个参数，动画效果可冻结当前时间。

五个已验证的离线模板为 CRT 电视、Kuwahara 油画、漫画半调网点、红外热成像和 VHS 故障。在线失败时，面板显示网络、超时、JSON 解析、静态安检或编译修复等诊断，保留当前画布并提供重试和手动模板入口。

静图导出将当前 Shader 源码写入渲染任务目录，并通过文件路径与 uniform 值交给 C++ worker。`custom_fx_wrapper.frag` 在 OpenGL 端动态编译，应用到标准后处理结果，导出 PNG 无损编码渲染后的 RGBA8。[纯函数契约与导出协议](docs/AI_COLOR_WORKBENCH_TECHNICAL_OVERVIEW.md#36-ai-shader-合成安检与原生导出)

## 三、系统架构与目录职责

```text
浏览器：TypeScript / WebGL2 ── REST / WebSocket ── FastAPI
        ├─ 2D/3D LUT 视图、热力图、双示波器             ├─ ai/ 多模态意图与离线规则
        ├─ 标准后处理与动态 Shader 预览                ├─ baker/ 色彩变换与 .cube
        └─ 静图多遍、视频/LUT 导出                     └─ app/ 媒体与任务适配

Tkinter 桌面端 ── app/pipeline.py ── EngineClient ── C++17 / OpenGL worker
浏览器视频导出 ── API / FFmpeg lut3d ── 输出文件
```

| 目录 | 职责 |
| --- | --- |
| `frontend/` | TypeScript 工作台、Vite 配置、WebGL2 视口、3D LUT 点云与 R/G/B 2D 切片图集、热力图、双示波器、交互组件与 API 客户端。 |
| `api/` | FastAPI REST 与 WebSocket 接口、媒体索引、响应封装和导出任务编排。 |
| `ai/` | DeepSeek / MiniMax 等 OpenAI 兼容接口、图像上下文、离线调色、`post_fx` 意图解析、Shader 生成和静态安检。 |
| `baker/` | 16 维参数模型、色彩变换、LUT 烘焙、`.cube` 读写与校验。 |
| `app/` | Tkinter 桌面客户端、图像/视频 I/O、共享 pipeline、作业队列和 C++ worker 客户端。 |
| `engine/` | C++17 请求校验、LUT 与 RGBA 桥接、GLFW/OpenGL 离屏渲染。 |
| `shaders/` | 五份基础 GLSL 与动态 `custom_fx_wrapper.frag`。浏览器直接复用三份标准后处理片元着色器及自定义效果包装器。 |
| `tools/` | 基准测试、阶段验收与项目检查工具。 |
| `tests/` | Python 自动化测试，覆盖参数、LUT、AI、API、媒体、任务队列与渲染协议等。 |
| `runtime/benchmark_results/` | 已归档的原始基准数据、报告和图表。运行缓存、上传及导出文件不属于这些测评证据。 |

## 四、实际界面与核心交互

以下截图来自本地运行的浏览器工作台，均为 1440×900 实机画面。

| 空状态引导 | AI 调色与参数差异 |
| --- | --- |
| ![工作台空状态与内置示例引导](docs/screenshots/01-empty-guide.png) | ![AI 调色结果和参数差异列表](docs/screenshots/02-ai-grading-diff.png) |
| 空状态提供导入与内置示例入口。 | 示例场景运行“胶片暖调”后，右侧列出本次 14 项参数变化。 |

| Bloom 与 A/B 分屏 | 钉选色彩的 3D 映射 |
| --- | --- |
| ![75% Bloom 与 A/B 分屏预览](docs/screenshots/03-bloom-ab-split.png) | ![2D 钉选映射色及 3D 点云向量](docs/screenshots/04-3d-cube-probe.png) |
| 展示 75% 晕光设置及原图/效果图分屏。 | 在 2D 色卡钉选高饱和蓝色后，点云变暗并显示原色到映射色的向量。 |

| R 轴 2D LUT 切片 | 三渲二、晕光与矢量示波器 |
| --- | --- |
| ![R 轴 LUT 纹理切片与纹素探针](docs/screenshots/05-2d-lut-slices.png) | ![三渲二与晕光效果及 Cb-Cr 矢量示波器](docs/screenshots/06-ta-fx-vectorscope.png) |
| 以矩阵网格展开 LUT 切片，显示纹素坐标与映射值。 | 工作台展示彩色三渲二、75% 晕光及带肤色参考线的矢量示波器。 |

| AI Shader 实验室 |
| --- |
| ![AI Shader 实验室生效画面、动态参数滑杆及展开的 GLSL 源码](docs/screenshots/07-ai-shader-lab.png) |
| 中央显示实时特效，右侧显示默认关闭的原图视觉选项、模型生成的参数滑杆和展开的源码，底栏标出当前生效的自定义 GLSL。 |

## 五、五维实验与性能记录

仓库保留了五类测评的图表和原始数据：OpenGL worker 与 CPU 参考实现计时、LUT 网格精度与体积、三线性/四面体插值比较、多场景图像质量指标、离线中文意图解析结果。下列图表来自已归档测评运行；它们不是对所有设备或输入的性能承诺。

### OpenGL worker 与 CPU 参考计时

![GPU 与 CPU 计时比较](runtime/benchmark_results/fig1_gpu_vs_cpu_speedup.png)

### LUT 网格精度与数据体积

![LUT 尺寸、精度和数据量](runtime/benchmark_results/fig2_lut_size_accuracy.png)

### 三线性与四面体插值

![插值方法对比](runtime/benchmark_results/fig3_trilinear_vs_tetrahedral.png)

### 测试图像质量指标

![多场景画质指标](runtime/benchmark_results/fig4_image_quality_radar_or_bar.png)

归档运行记录于 2026-11-18 在 Windows ARM64 / Snapdragon 8cx Gen 3 环境完成，OpenGL 路径为记录中的 Mesa 软件 OpenGL。4K C++ worker 的 `render_readback_ms` 为 **45.8 ms**；以 CPU 参考实现耗时除以该回读计时得到 **242.8×**。一次完整 `EngineClient.render` 平均为 **1,393.2 ms**，包含进程和文件开销，因此上述 45.8 ms 不代表端到端延迟或浏览器实时帧率。

在 64³ RGB 探针上，33³ LUT 记录为 **60.069 dB PSNR**、平均 **0.0376 ΔE00**；LUT base64 数据为 **561.5 KiB**，三次烘焙中最佳耗时 **37.0 ms**。离线 provider 在 24 条命令评估中的方向一致率为 **100%**，记录的平均 provider 延迟为 **0.47 ms**。这些数字仅描述对应测评输入和环境。

归档测评使用一张固定样例与五类确定性合成场景，阶段七验收另有独立记录。[测评报告](runtime/benchmark_results/benchmark_report.md) · [原始数据](runtime/benchmark_results/benchmark_raw.json) · [阶段七验收](docs/STAGE7_ACCEPTANCE_REPORT.md)

2026-12-07 使用内置 1600×1000 示例图、cinematic 参数、33³ LUT 和 100% LUT 强度，对比 WebGL2 全分辨率离屏结果与 C++ PNG。五项标准特效全开时，平均 RGB 绝对差为 **0.029261/255**。再叠加现场生成的 Bayer Shader 时为 **0.035805/255**，两组的 **Alpha 最大差均为 0**。[技术底稿第 5.7 节](docs/AI_COLOR_WORKBENCH_TECHNICAL_OVERVIEW.md#57-静图后处理导出与-webgl2-像素对照)

## 六、本地运行与构建

### Python 环境与配置

在仓库根目录的 PowerShell 中执行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
Copy-Item .env.example .env
# 按需在本地 .env 配置 AI_PROVIDER / AI_BASE_URL / AI_MODEL / AI_API_KEY；不要提交该文件。
```

未配置密钥时，调色走本地规则，Shader 实验室可按关键词匹配内置模板。`AI_DIRECT_DOMAINS` 默认列出 MiniMax 中国站、其余 MiniMax 默认主机和 DeepSeek，命中时 HTTP 客户端显式禁用系统代理。`AI_BYPASS_PROXY=true` 可使全部 AI 请求直连。Shader 可用 `AI_SHADER_MODEL` 单独选模型，默认沿用 `AI_MODEL`。默认输出预算为 8192 token，推理档位为 `low`。读流空闲上限为 45 秒，`AI_SHADER_TIMEOUT_S` 默认 180 秒，包含一次后端输出校验修复。[配置示例](.env.example)

### 启动浏览器工作台

先在一个 PowerShell 窗口启动后端：

```powershell
.\.venv\Scripts\python.exe -m uvicorn api.server:app --host 127.0.0.1 --port 8765
```

再开另一个窗口启动前端：

```powershell
Set-Location frontend
npm ci
npm run dev
```

访问 <http://127.0.0.1:5173/>。Vite 将 `/api` 和 `/ws` 请求转发给本机 8765 端口。也可按项目脚本说明使用仓库根目录的 `start_web.ps1`。

### 构建 C++ worker、桌面端与验证

原生 worker 使用 CMake 3.20+、C++17、GLFW 与 GLAD，OpenGL 要求至少 3.3。Windows 配置需安装 Visual Studio 2022 C++ 工作负载、vcpkg 中的 GLFW，以及一份生成的 GLAD 头文件。按本机实际路径修改下面的工具链与 GLAD 路径：

```powershell
cmake -S . -B build-arm64 -G "Visual Studio 17 2022" -A ARM64 `
  -DCMAKE_TOOLCHAIN_FILE="C:/path/to/vcpkg/scripts/buildsystems/vcpkg.cmake" `
  -DVCPKG_TARGET_TRIPLET=arm64-windows-static-md `
  -DGLAD_INCLUDE_DIR="C:/path/to/glad/include"
cmake --build build-arm64 --config Release
```

GLAD 目录需要包含 `glad/glad.h`；CMake 通过上述 toolchain 查找 GLFW。worker 会在程序旁放置 `shaders/` 目录。构建后可运行 `./run.ps1` 启动桌面端；桌面视频能力还需要 `ffprobe` / `ffmpeg`。

运行自动化检查：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
Set-Location frontend
npm ci
npm run build
```

2026-12-07 汇报复核为 **247 项 Python 单测通过**，Vite/TypeScript 生产构建通过。Release Worker 时间戳为 **2026-12-07 11:20:01（UTC+8）**，`--selftest` 通过。五维测评可通过 `tools/run_benchmark.py` 复跑，脚本会更新 `runtime/benchmark_results/` 中的报告和图表。

## 七、已知边界与后续方向

- 静图 `/api/export/image` 使用原图尺寸，支持五项标准后处理及当前自定义 Shader。视频与 `/api/export/lut` 使用当前 16 维参数烘焙的逐点 LUT。
- 浏览器视频预览使用 `HTMLVideoElement` 和 WebGL2 动画循环；桌面视频路径使用时间线帧预览。原生 worker 的基准计时不能作为浏览器 FPS 指标。
- 颜色取样用于读取原色与 LUT 映射色，并在 LUT 体积视图中显示空间位置关系；它不会反向修改参数。
- 阶段七验收矩阵日期为 2026-11-20，部分视频/实机条目标注为跳过或由其他测试佐证。阅读验收结论时应同时查看其证据说明。
- 原生 worker 通过 8-bit RGBA 回读；PNG 文件编码无损不等于调色管线相对输入像素数学无损。
- 后续可继续完善静态画面的按需重绘、浏览器与导出效果的一致性，以及批量媒体操作和工作流体验。
