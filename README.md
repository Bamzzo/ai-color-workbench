# AI Color Workbench · 智能调色工作台

用一句话描述画面，让 AI 提出可编辑的调色参数，在 WebGL2 中实时对比，再用原生 OpenGL 导出静图。

![OpenGL 3.3](https://img.shields.io/badge/OpenGL-3.3_Core-2B5B84)
![WebGL2](https://img.shields.io/badge/WebGL-2-990000)
![FastAPI](https://img.shields.io/badge/FastAPI-009688)
![C++17](https://img.shields.io/badge/C%2B%2B-17-00599C)
![Python](https://img.shields.io/badge/Python-3776AB)

[实拍对比](#showcase) · [性能与精度](#benchmarks) · [快速开始](#quickstart) · [技术原理与数学公式详解](docs/TECHNICAL_NOTES.md)

![工作台主界面，左侧直方图、中间预览和右侧调色提案及参数差异](docs/assets/ui_workbench.png)

打开内置示例图，试试“提亮前景阴影，保留天空的暖色”。右侧会列出参数差异。打开 A/B 分屏查看变化，再按住 Shift 单击一处颜色，切到 3D 立方体查看它从哪里映射到了哪里。也可以在 R、G、B 三个轴之间切换，逐片检查查找表。

## 1080p 演示

### 30 秒渲染管线原理动画

<!-- DRAG_AND_DROP: _release_stage/pipeline_1080p_web.mp4 (Pro账号可直接拖 pipeline_1080p_hd.mp4) -->

从一颗像素开始，跟随它穿过色彩变换、三维纹理、离屏缓冲与自定义着色器。

[下载原理动画 · 1080p / 60 fps](https://github.com/Bamzzo/ai-color-workbench/releases/download/v1.0.0/pipeline_1080p_hd.mp4)（v1.0.0 发布后可用）

### 端到端实机操作演示

<!-- DRAG_AND_DROP: _release_stage/walkthrough_1080p_web.mp4 (Pro账号可直接拖 walkthrough_1080p_hd.mp4) -->

99 秒看完雪夜照片从导入、看图调色、检查色彩空间，到生成星芒效果和导出 PNG 的过程。

[下载实机演示 · 1080p / 60 fps](https://github.com/Bamzzo/ai-color-workbench/releases/download/v1.0.0/walkthrough_1080p_hd.mp4)（v1.0.0 发布后可用）

## 系统架构与图形管线

以逆光银杏为例，提亮路面可以只看当前像素的 RGB。要让树冠缝隙里的光晕落在暗枝上，还得知道周围哪些地方亮、离它有多远。工作台把前一类操作保存在 3D LUT 中，后一类交给片元着色器。

**控制层**接收本地媒体、自然语言和滑杆输入。配置在线视觉模型后，调色接口可以结合缩略图和影调统计生成提案。离线时可以用本地规则。**烘焙层**将 16 维参数采样为 33³ 或 65³ 网格。**渲染层**让预览和导出共用查表结果。

![控制层、烘焙层与三条输出路径](docs/assets/arch_pipeline.png)

| 输出 | 逐点颜色映射 | 晕光、描边等空间效果 | 自定义 GLSL |
| --- | --- | --- | --- |
| WebGL2 预览 | 支持 | 支持 | 支持 |
| C++17 静图 PNG | 支持 | 支持 | 支持，导出当前时间点 |
| FFmpeg 视频 | 支持 | 不写入 | 不写入 |
| 独立 .cube | 支持 | 不包含 | 不包含 |

**采样位置**决定颜色能否准确还原。片元着色器把原图的 RGB 转成三维纹理坐标，将每个逻辑格点对齐到纹素中心。静图缩小时使用 Mipmap，逐帧更新的视频使用线性过滤。

![二维取色、四点网格中心校正和全屏三角形](docs/assets/lut_sampling_alignment.png)

**合成顺序**影响轮廓。原图先查表，高光进入半分辨率缓冲交替模糊。最终合成先做保色色阶和描边，加入暖调晕光，再对墨线附近的色散做抑制，最后计算暗角并传递 Alpha。

![多遍离屏渲染与四步合成顺序](docs/assets/fbo_post_pipeline.png)

[技术原理与数学公式详解](docs/TECHNICAL_NOTES.md)

<a id="showcase"></a>

## 实拍案例展示 · Showcase

每行从左到右依次为原图、33³ LUT 调色、叠加标准后处理、叠加动态 GLSL。沿同一行看，能分辨哪一步改变了颜色，哪一步改变了局部纹理或景深。

![校园银杏、大连菱角湾、三里屯太古里和杭州西湖的四阶段处理结果](docs/assets/gallery_4scenes.png)

| 场景 | 建议放大观察 |
| --- | --- |
| 校园银杏 | 金色高光向枝叶边缘扩散，前景行人的轮廓仍清楚 |
| 大连菱角湾 | 红屋顶与船舷留在焦带内，山林和近处海面逐渐虚化 |
| 三里屯太古里 | 竖向灯带边缘的色散与横向 CRT 扫描线 |
| 杭州西湖 | 晚霞留红，船篷和桨叶保留原来的几何轮廓 |

<details>
<summary>展开四组调色与 Shader 原始提示词</summary>

**校园银杏**

调色 · 日系通透秋日胶片，大幅提亮前景暗部阴影但不发灰，银杏叶呈现通透暖金色，阴影带一丝清冷青蓝

Shader · 摄影级 Orton 梦境柔光与胶片高光渗色（Halation）效果：对画面高光区域（树冠缝隙与金黄银杏叶）做柔和的宽半径暖金色漫射光晕，并在亮暗交界边缘产生细腻的胶片暖橙红渗色，严禁生成直线射线或硬边光柱，保持前景道路与行人清晰自然，提供柔光强度和渗色范围滑杆

**大连菱角湾**

调色 · 新海诚动画电影风格，拉高天空与海水的清澈钴蓝色，突出建筑红屋顶与船身的鲜明色彩对比

Shader · 微缩移轴镜头（Tilt-Shift）光学景深效果：保持画面中段（纵向约 35%–72% 的海边建筑群与港口渔船）绝对清晰锐利，对上方山林天空与下方海面按纵向距离平滑过渡施加自然的多点圆盘散景模糊，并略微提升色彩通透度呈现精致模型感，画面保持绝对干净无网点噪点，提供焦带宽度和虚化强度滑杆

**三里屯太古里**

调色 · 赛博朋克冷暖撞色夜景，压暗夜空与墙面暗部，竖向灯带偏冷青色，暖色灯箱饱和度增强

Shader · CRT 复古监视器效果，叠加细微水平扫描线和轻微红蓝通道错位，保留建筑主体线条清晰，提供扫描线密度和错位强度滑杆

**杭州西湖**

调色 · 电影感黄昏氛围，增强天际晚霞的粉橙色层次，远山压出冷蓝剪影，湖水呈现深邃墨绿色

Shader · 中国传统水墨山水画风格（墨分五色 + 朱砂留红）：将画面转为温润宣纸米白底与多层次浓淡墨色，远山呈现柔和的淡墨青灰晕染，近处岛屿与湖面小舟保持焦墨清晰轮廓不变形；仅选择性保留天际晚霞的柔和朱砂红橙色作为点缀；背景叠加极细腻柔和的各向同性宣纸肌理（严禁出现斜向条纹或交叉网格线），提供水墨化程度和留红强度滑杆

</details>

### AI Shader 实验室

可以用自然语言生成 GLSL，查看源码并调整动态滑杆。浏览器先检查并编译候选函数，在线生成失败时显示诊断信息。原生导出使用同一份函数和滑杆值。下图左侧是实验室界面，右侧是另一张雪夜照片的星芒导出结果。

![AI Shader 实验室与三里屯雪夜星芒导出](docs/assets/shader_lab_showcase.png)

<a id="benchmarks"></a>

## 定量基准评测 · Benchmarks

| 实验条件 | 实测结果 | 如何理解 |
| --- | --- | --- |
| 4K 逐像素参考 | 11,112.1 ms | NumPy 双精度执行完整颜色函数 |
| 4K OpenGL 渲染与回读 | **45.8 ms · 242.8×** | Worker 内部计时，排除了启动等开销 |
| 4K 完整 Worker 调用 | **1,393.2 ms · 7.98×** | 包含进程与文件桥开销，输入已准备，未计最终 PNG 压缩 |
| 33³ LUT | **60.069 dB**，平均 ΔE₀₀ **0.0376** | cinematic 预设，64³ 个颜色探针 |
| 33³ 烘焙与载荷 | **37.00 ms**，421.1 KiB | 原始 RGB float32，Base64 后约 561.5 KiB |
| 1600 × 1000，标准五项全开 | RGB 平均绝对差 **0.029/255**，Alpha 最大差 **0** | WebGL2 全图离屏与 C++ PNG 对照 |
| 再加 Bayer 抖动 | RGB 平均绝对差 **0.035805/255**，Alpha 最大差 **0** | 最大单通道差达 91 个码值 |
| 24 条中文调色指令 | 离线平均 **0.47 ms** | 本地规则解析耗时 |

2026-11-18 的计时来自 Windows ARM64、Mesa 软件光栅化与 Debug Worker。两个加速比都以同机逐像素参考为基准，体现了预烘焙查表与直接计算的差异，不能外推为独立显卡加速比或浏览器帧率。

![三档尺寸下的完整 Worker 和内部渲染计时](docs/assets/bench_4k_speedup.png)

从 33³ 提高到 65³，平均色差降到 0.0089，烘焙用时增至 341.34 ms。交互预览默认采用 33³。

![网格密度对精度、烘焙时间和传输体积的影响](docs/assets/bench_lut_density.png)

2026-12-07 的双端对照单独统计了像素差。白框中的像素落在调色板的不同档位，红通道由 139 跳到 48。小均值也可能伴随局部大误差。

![坐标 507,210 处的 Bayer 阈值跳变](docs/assets/bench_bayer_pixel_diff.png)

[测评报告](runtime/benchmark_results/benchmark_report.md) · [原始数据](runtime/benchmark_results/benchmark_raw.json) · [双端对照记录](docs/AI_COLOR_WORKBENCH_TECHNICAL_OVERVIEW.md#57-静图后处理导出与-webgl2-像素对照)

<a id="quickstart"></a>

## 快速开始

以下为 Windows PowerShell 示例。准备 Python、Node.js 和 npm，使用支持 WebGL2 的浏览器。视频处理需要系统路径中有 `ffmpeg` 与 `ffprobe`。静图原生导出需先按下文构建 Worker。

### Python 环境与配置

在仓库根目录执行以下命令。已有本地配置时会保留原文件。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
# 按需在本地 .env 配置 AI_PROVIDER / AI_BASE_URL / AI_MODEL / AI_API_KEY，请保留在本机。
```

锁定文件覆盖基础库，第二条安装命令补齐 FastAPI、Uvicorn 和表单上传依赖。若当前 Python 没有匹配的锁定版本，可在新虚拟环境中仅安装 `requirements.txt`。

未配置密钥时，调色走本地规则，Shader 实验室可按关键词匹配内置模板。`AI_DIRECT_DOMAINS` 默认列出 MiniMax 中国站、其余 MiniMax 默认主机和 DeepSeek，命中时 HTTP 客户端显式禁用系统代理。`AI_BYPASS_PROXY=true` 可使全部 AI 请求直连。Shader 可用 `AI_SHADER_MODEL` 单独选模型，默认沿用 `AI_MODEL`。默认输出预算为 8192 token，推理档位为 `low`。读流空闲上限为 45 秒，`AI_SHADER_TIMEOUT_S` 默认 180 秒，包含一次后端输出校验修复。[配置示例](.env.example)

### 启动浏览器工作台

用第一个窗口启动后端。

```powershell
.\.venv\Scripts\python.exe -m uvicorn api.server:app --host 127.0.0.1 --port 8765
```

用第二个窗口在仓库根目录启动前端。

```powershell
Set-Location frontend
npm ci
npm run dev
```

访问 <http://127.0.0.1:5173/>。Vite 将 `/api` 和 `/ws` 请求转发给本机 8765 端口。也可按项目脚本说明使用仓库根目录的 `start_web.ps1`。

### 构建 C++ worker、桌面端与验证

原生 worker 使用 CMake 3.20+、C++17、GLFW 与 GLAD，OpenGL 要求至少 3.3。Windows 配置需安装 Visual Studio 2022 C++ 工作负载、vcpkg 中的 GLFW，以及一份生成的 GLAD 头文件。按本机实际路径修改下面的工具链与 GLAD 路径。

```powershell
cmake -S . -B build-arm64 -G "Visual Studio 17 2022" -A ARM64 `
  -DCMAKE_TOOLCHAIN_FILE="C:/path/to/vcpkg/scripts/buildsystems/vcpkg.cmake" `
  -DVCPKG_TARGET_TRIPLET=arm64-windows-static-md `
  -DGLAD_INCLUDE_DIR="C:/path/to/glad/include"
cmake --build build-arm64 --config Release
```

GLAD 目录需要包含 `glad/glad.h`。CMake 通过上述 toolchain 查找 GLFW。worker 会在程序旁放置 `shaders/` 目录。构建后可运行 `./run.ps1` 启动桌面端。桌面视频能力还需要 `ffprobe` / `ffmpeg`。

以下命令运行单元测试并构建前端。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
Set-Location frontend
npm ci
npm run build
```

2026-12-07 的归档记录显示 **247 项 Python 单测通过**，Vite/TypeScript 生产构建通过。Release Worker 时间戳为 **2026-12-07 11:20:01（UTC+8）**，`--selftest` 通过。五维测评可通过 `tools/run_benchmark.py` 复跑，脚本会更新 `runtime/benchmark_results/` 中的报告和图表。

## 目录结构

| 路径 | 职责 |
| --- | --- |
| [frontend/](frontend/) | TypeScript 工作台、WebGL2 预览、示波器、立方体和切片 |
| [api/](api/) | FastAPI 接口、媒体索引、任务状态与 WebSocket |
| [ai/](ai/) | 在线提案、离线规则、Shader 生成与静态检查 |
| [baker/](baker/) | 色彩数学、预设、LUT 烘焙和 .cube 读写 |
| [app/](app/) | 渲染调度、媒体读写、Worker 客户端和桌面入口 |
| [engine/](engine/) | C++17 离屏渲染器、像素文件桥和命令行入口 |
| [shaders/](shaders/) | 查表、高光提取、模糊、合成及自定义函数包装 |
| [tools/](tools/) | 基准实验与验收工具 |
| [tests/](tests/) | 参数契约、媒体处理、接口与原生渲染测试 |

## License

© Bamzzo。仓库尚未声明开源许可证。如需复制、修改或分发，请先联系作者确认授权。
