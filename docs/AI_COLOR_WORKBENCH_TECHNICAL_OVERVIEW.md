# AI Color Workbench · 全栈技术架构与计算机图形学原理

本文整理智能暗房调色工作台的技术事实，供结课论文、答辩和课程配套说明查证。v2.0 汇报基线核对日期为 2026-12-07，五维基准引用 2026-11-18 的独立归档。本轮单测、双端渲染对照和界面截图各有独立的测量条件。[项目仓库](https://github.com/Bamzzo/ai-color-workbench) · [原始测评数据](../runtime/benchmark_results/benchmark_raw.json) · [阶段七验收记录](STAGE7_ACCEPTANCE_REPORT.md)

## 一、选题背景与核心设计

专业调色软件提供曝光、白平衡、曲线与色彩监看等精细控制，使用者需要把视觉意图转译为参数。固定滤镜减少操作步骤，但只要风格与你希望保留的细节冲突，就需要进一步拆解和调整。以生成式重绘为主的编辑方法可能修改原始纹理，独立逐帧处理视频时还可能引入帧间变化。这些是技术路线的设计背景，本项目的基准实验没有测量商业软件或扩散模型的画质、延迟与隐私表现。

本项目把语义解析、颜色运算和渲染分开。AI 根据输入文字和当前参数返回可读的调色参数，Python 用固定数学公式烘焙三维查找表（3D LUT），WebGL2 和原生 OpenGL 各自负责图像查表。视频导出使用 FFmpeg 把同一个导出 LUT 应用到各帧。用户可以看见 AI 修改了哪些参数，再继续微调，导出流程另写结果文件。系统的颜色模型为 SDR sRGB，视频输出有 BT.709 标签设置，项目没有实现完整的 ACES 调色或 HDR 母版链路。[README](../README.md) · [参数定义](../baker/params.py) · [调色变换](../baker/color_transform.py) · [视频导出](../app/video_io.py)

调色参数的确定性从给定参数开始。对于同一组输入参数，LUT 烘焙采用固定数学公式。在线模型对同一条文字的提案仍可能变化。当前 DeepSeek 请求发送文字意图与现有参数；图像、视频和外部 `.cube` 文件由浏览器上传给项目 FastAPI，默认快速启动配置把服务绑定在本机回环地址。[提示词](../ai/prompts.py) · [在线请求构造](../ai/deepseek.py) · [工作台导入](../frontend/src/app/workbench.ts) · [启动说明](../README.md)

## 二、系统架构与端到端数据流

### 2.1 浏览器、FastAPI、桌面端与原生 worker

```text
本地素材 ── POST /api/media/upload ── FastAPI 本地媒体索引与文件
    └── GET /api/media/{media_id}/content ── 浏览器图像或视频解码 ── WebGL2

文字、原图影调统计与可选 JPEG 缩略图 ── POST /api/ai/propose ── MiniMax-M4 / DeepSeek / OfflineProvider
当前 ColorParams v2 与 post_fx ────────────────────────────────────────┘
滑杆与预设 ────────────────────────────────────────────────┘
ColorParams ── POST /api/lut/bake ── Python 烘焙 ── Base64 Float32 ── WebGL2
外部 .cube ── POST /api/lut/upload_cube ── Python 解析 ────────┘

Shader 意图、可选图像上下文与当前源码 ── POST /api/ai/shader ── MiniMax-M4 或离线模板
    └── Python 静态安检 → WebGL2 静态安检与编译 → 应用效果或携带编译错误请求修复

Web 导出 ── FastAPI 导出任务 ─┬─ 图像：RenderPipeline → C++ worker → PNG/JPEG
                              ├─ 视频：烘焙并校验 .cube → FFmpeg → MP4
                              └─ LUT：烘焙并校验 .cube → 下载
Tkinter ── RenderPipeline / 桌面任务队列 ── 原生预览、媒体与混合批处理
```

前端由 TypeScript、DOM、Vite 和 WebGL2 构成。FastAPI 负责解析、烘焙、媒体登记和导出编排。默认 `start_web.ps1` 路径使用 Vite 代理将 `/api`、`/ws` 转发给本地 FastAPI。服务端将上传素材保存到 `runtime/cache/api_media/<media_id>/`，并在同一根目录维护 `index.json`。浏览器从媒体内容端点加载 `HTMLImageElement` 或 `HTMLVideoElement`。内置示例图由浏览器生成，随后也通过媒体上传流程加载。外部 `.cube` 经 API 临时文件解析，临时文件在解析后清除。[前端控制器](../frontend/src/app/workbench.ts) · [Vite 配置](../frontend/vite.config.ts) · [媒体索引](../api/media_store.py) · [API 实现](../api/server.py)

参数变化触发独立的烘焙请求。手动调整通过 220 ms 防抖调度，滑杆读数和状态可以先更新，实际预览在新 LUT 返回后刷新。`bakeGen` 按烘焙请求代号过滤旧回包。强度与晕光独立设置，通过 WebGL2 uniform 更新。默认浏览器参数预览为 33³，`/api/lut/bake` 接受 33 或 65，返回 `lut_id`、`size`、`domain_min`、`domain_max`、`data_b64`。`lut_id` 是原始样本字节的 SHA-256；Base64 中的载荷为连续三分量 `float32`，浏览器解码为 `Float32Array`。`.cube` 则是单独的文本交换格式。[前端控制器](../frontend/src/app/workbench.ts) · [API 客户端](../frontend/src/services/api_client.ts) · [烘焙端点](../api/server.py)

静图导出以规范化原图尺寸，经 `RenderPipeline.export_image` 和一次性 C++ worker 执行 OpenGL 多遍后处理；参数 LUT 或外部 LUT 均可作为调色输入，五项屏幕空间效果由 `post_fx` 控制。PNG 对 worker 产生的 RGBA8 像素无损编码，JPEG 有损。视频导出只提交 16 维参数和强度，后端生成逐点 `.cube` 后由 FFmpeg 按 `scale → format=rgb24 → lut3d → format=yuv420p` 处理，默认 `libx264`、CRF 18、`medium`，输入存在音轨时使用 AAC 编码。视频和独立 `.cube` 导出不包含外部 LUT 或空间后处理。独立 `.cube` 导出以 33³ 开始，用探针比较导出效果与参考。最大差异超过 2/255 时尝试 65³，仍超阈值则返回警告并尝试写入 `.strength.json`。浏览器作业状态仅返回结果文件名，不含服务端绝对路径。视频任务成功或失败都会清理临时 `.cube` 与 `.strength.json` sidecar；通过 API 提供媒体下载端点。[渲染与导出](../app/pipeline.py) · [LUT 验证](../baker/cube_writer.py) · [视频参数与命令](../app/video_io.py) · [API 导出与作业状态](../api/server.py)

| 接口 | 职责 |
| --- | --- |
| `GET /api/presets` | 返回内置风格预设及参数。 |
| `POST /api/params/validate`、`POST /api/ai/propose` | 参数校验与自然语言提案。 |
| `GET /api/ai/shader/status`、`POST /api/ai/shader` | 查询当前在线模型名，生成、修复或载入 Shader 模板。 |
| `POST /api/lut/bake`、`POST /api/lut/upload_cube` | 烘焙参数 LUT，或解析上传的 3D `.cube`。 |
| `POST /api/media/upload`、`GET /api/media/{media_id}/content` | 上传登记素材、读取媒体内容。 |
| `POST /api/histogram` | 服务器端计算源图直方图。正常 Web 视口另用 WebGL2 统计当前效果。 |
| `POST /api/export/image`、`POST /api/export/video`、`POST /api/export/lut` | 创建图像、视频或 LUT 导出任务。 |
| `GET /api/jobs/{job_id}`、`GET /api/jobs/{job_id}/download`、`WS /ws/jobs/{job_id}` | 查询任务、下载结果、订阅进度。 |

服务按导出任务启动后台线程，任务状态保存在服务进程内。前端一边订阅 WebSocket 进度，一边每 800 ms 轮询任务状态，连接异常时轮询仍可继续。Tkinter 的混合批处理使用自己的桌面队列。[API 路由](../api/server.py) · [API 任务记录](../api/job_runner.py) · [Web 进度监听](../frontend/src/services/job_watch.ts) · [桌面批处理](../app/batch.py)

### 2.2 实现权衡与语义契约

- **共用 LUT 数学。** Python 负责复杂色彩公式，GPU 着色器对每个片元做常数次数的采样和混合。LUT 烘焙随 $N^3$ 扩大，视口计算随输出像素和渲染遍数增加。WebGL2、C++、FFmpeg 共享 LUT 思路，但纹理精度、图像解码、过滤、量化和输出格式存在差异。[烘焙](../baker/color_transform.py) · [浏览器视口](../frontend/src/core/gl_viewport.ts) · [原生片元着色器](../shaders/grade.frag) · [视频管线](../app/video_io.py)
- **导入与导出的定义域。** Python `.cube` 读取器支持 2–65 的 3D 网格、可选标题和 `DOMAIN_MIN/MAX`，默认定义域为 $[0,1]^3$，逐通道检查最大值大于最小值并核对 $N^3$ 行。外部 LUT 在浏览器查表时使用原定义域。桌面端导出外部效果时，会将它与强度一起重采样到标准单位定义域。Web 静图导出可通过 `external_lut_id` 使用已上传的外部 LUT，Web 视频和独立 LUT 导出采用参数模式。[读取器](../baker/cube_reader.py) · [写入器](../baker/cube_writer.py) · [导出重采样](../app/pipeline.py) · [API 导出](../api/server.py)
- **在线 AI 校验。** 配置键为 `AI_API_KEY`，`DEEPSEEK_API_KEY` 是兼容名，示例配置使用 `deepseek-flash`。适用的兼容接口请求 `response_format={"type":"json_object"}`。MiniMax 走独立请求字段，由本地验证结构。提示词要求完整参数文档，接着由本地按 Draft 2020-12 校验版本、字段、类型与范围。严格 JSON 路径拒绝重复键、布尔值充当数值及非有限值，校验后的参数统一归一化。客户端会在预算内处理可重试错误并允许一次格式修复；无密钥或启用 `AI_OFFLINE_ONLY` 时直接用离线 provider。Web 请求允许在捕获 `AIError` 后退回离线解析，在线失败后的等待时间取决于此前的尝试。[示例配置](../.env.example) · [provider 工厂](../ai/provider.py) · [在线客户端](../ai/deepseek.py) · [参数 Schema](../schemas/color_params.v2.schema.json) · [API 回退](../api/server.py)
- **多模态 AI 输入。** `POST /api/ai/propose` 除 `intent`、`current_params` 外，可接收原图 `image_stats`、最长边 256 px 的 JPEG `image_data_url`、当前五项 `post_fx` 和离线回退开关。前端从原图或当前视频帧生成统计与缩略图。MiniMax-M4 等 OpenAI 兼容视觉模型可同时处理文字和图像；若服务不接受图像，则本轮请求退回仅文本加原图统计，后端错误时可由 API 选择离线规则。实际采用哪个 provider、是否联网和回退结果应以运行配置及响应字段为准。[上下文生成](../frontend/src/core/image_context.ts) · [请求体与 API 回退](../api/server.py) · [图像请求与重试](../ai/deepseek.py) · [MiniMax 示例配置](../.env.example)
- **空间后处理契约。** `post_fx` 与 16 维 `ColorParams v2` 并列，不扩展其 Schema。键为 `bloom`（[0,1]）及 `cel_bands`、`cel_edge`、`aberration`、`vignette`（各 [0,100]）。离线和在线意图处理器只修改明确提出的效果，并钳制值；整体三渲二或赛博朋克意图可触发对应的配套效果，单独调色阶、保留或关闭语句维持其单项语义。[范围与归一化](../app/post_fx.py) · [意图匹配](../ai/post_fx_intent.py) · [在线处理](../ai/deepseek.py) · [回归测试](../tests/test_ai.py)
- **AI 请求直连。** `AI_DIRECT_DOMAINS` 默认按精确主机名匹配 `api.minimaxi.com`、`api.minimax.chat`、`api.minimax.cn`、`api.deepseek.com`。目标命中名单或启用 `AI_BYPASS_PROXY` 时，httpx 显式使用 `trust_env=False`。Shader 流的空闲读取上限为 45 秒，`AI_SHADER_TIMEOUT_S` 配置单次 Shader API 请求总时限，默认 180 秒，覆盖兼容重试和后端校验修复。Vite 代理及浏览器请求默认留 200 秒，较大的总时限配置会相应提高两层等待预算。[配置与主机匹配](../ai/provider.py) · [HTTP 客户端](../ai/deepseek.py) · [Vite 代理](../frontend/vite.config.ts) · [浏览器 API](../frontend/src/services/api_client.ts)
- **离线 AI 规则。** `OfflineProvider` 先尝试识别显式数字，至少命中两个数值字段时合并到当前参数并钳制。其余路径结合风格模板、修饰词和参数词。在方向判断中检查参数名两侧各 6 个字符的窗口。程度词使用小步长（曝光 0.25 EV，其余常规规则 15），普通方向使用标准步长（0.40 EV、25），极值词可吸附到参数端点。未识别到有效指令时保留当前参数。0.47 ms 是 24 条指令中的离线 provider 平均用时。[离线解析](../ai/offline.py) · [实测报告](../runtime/benchmark_results/benchmark_report.md)

## 三、计算机图形学技术

### 3.1 混合色彩空间与 3D LUT 烘焙

`ColorParams` 是不可变 Python dataclass。`schema_version` 为 `"2.0"`，`algorithm_version` 为 `"sdr-srgb-v2"`。完整 v2 参数文档必填下列 16 个 `number` 字段，应用模型中均为 `float`，默认 `0.0`，范围包含端点。旧 v1 参数文档仍可读取，新增字段补零。`strength` 属于外层渲染和导出参数，默认 1，范围 $[0,1]$。Web `bloom` 是独立预览强度，默认 0，范围同为 $[0,1]$。[Python 参数定义](../baker/params.py) · [v2 Schema](../schemas/color_params.v2.schema.json) · [前端状态](../frontend/src/core/state_store.ts)

| 分组 | 字段 | 范围 | 当前实现含义 |
| --- | --- | --- | --- |
| 基础光影 | `exposure_ev` | [−2, 2] EV | 在线性光域按 $2^{EV}$ 调节曝光。 |
| 基础光影 | `contrast` | [−100, 100] | 以编码值 0.5 为枢轴。正值使中间值远离枢轴。 |
| 基础光影 | `highlights` | [−100, 100] | 使用亮度平方权重调节亮区。 |
| 基础光影 | `shadows` | [−100, 100] | 使用反向亮度平方权重调节暗区。 |
| 基础光影 | `whites` | [−100, 100] | 调节亮度上半区，权重向白端增加。 |
| 基础光影 | `blacks` | [−100, 100] | 调节亮度下半区，权重向黑端增加。 |
| 白平衡与色彩 | `temperature` | [−100, 100] | 通过红蓝增益让正值偏暖。 |
| 白平衡与色彩 | `tint` | [−100, 100] | 通过通道增益让正值偏品红。 |
| 白平衡与色彩 | `saturation` | [−100, 100] | 按统一系数缩放颜色相对亮度代理的偏离量。 |
| 白平衡与色彩 | `vibrance` | [−100, 100] | 用较大权重调整低彩度像素。 |
| 白平衡与色彩 | `hue` | [−180°, 180°] | 编码域 RGB 矩阵色相旋转。 |
| 分离色调 | `split_shadow_hue` | [0°, 360°] | 阴影染色色相，按周期折回。 |
| 分离色调 | `split_shadow_amount` | [0, 100] | 阴影染色量，基准混合系数上限 0.30。 |
| 分离色调 | `split_highlight_hue` | [0°, 360°] | 高光染色色相，按周期折回。 |
| 分离色调 | `split_highlight_amount` | [0, 100] | 高光染色量，基准混合系数上限 0.30。 |
| 分离色调 | `split_balance` | [−100, 100] | 调整分离色调的亮度偏置，正值提高高光权重。 |

**线性光与曝光。** 输入 $c$ 为归一化的编码 sRGB 单通道。代码采用分段 sRGB 传递函数，先解码、乘曝光和通道增益，再钳制到 $[0,1]$ 后重新编码。设 $t=\mathrm{temperature}/100$、$m=\mathrm{tint}/100$，白平衡是通道增益近似，公式中没有额外的中灰归一化。

$$
D(c)=\begin{cases}c/12.92 & c\le 0.04045 \\ ((c+0.055)/1.055)^{2.4} & c>0.04045\end{cases}
\quad
E(x)=\begin{cases}12.92x & x\le 0.0031308 \\ 1.055x^{1/2.4}-0.055 & x>0.0031308\end{cases}
$$

$$
\mathbf g=\bigl(2^{0.25t+0.10m},\ 2^{-0.20m},\ 2^{-0.25t+0.10m}\bigr),
\qquad \mathbf C = E\!\left(\mathrm{clip}_{01}\!\left(D(\mathbf C_0)\,2^{EV}\odot \mathbf g\right)\right).
$$

**编码域影调。** 设 $\mathrm{sat}(x)=\mathrm{clip}_{01}(x)$，下文 $Y(\mathbf C)=0.2126R+0.7152G+0.0722B$ 为编码域亮度代理。设 $C_i$ 为每通道，$d_i=2C_i-1$，对比度输出 $0.5+0.5\,\mathrm{sgn}(d_i)|d_i|^{2^{-\mathrm{contrast}/100}}$。随后按以下顺序处理，标量偏移加到每个通道上，每一步钳位。

1. 高光与阴影同时调整。$\Delta=0.20\bigl[(\mathrm{shadows}/100)(1-Y)^2+(\mathrm{highlights}/100)Y^2\bigr]$。
2. 白点使用更新后亮度，增量 $0.25(\mathrm{whites}/100)\,\mathrm{sat}(2Y-1)^2$。
3. 黑点再次计算更新后亮度，增量 $0.25(\mathrm{blacks}/100)\,\mathrm{sat}(1-2Y)^2$。

**色相、饱和度与分离色调。** 色相矩阵令 $a=\cos\theta$，$b=\sin\theta$，$J=\mathbf1(0.213,0.715,0.072)$。按源码写成 $M=J+a(I-J)+bK$：

$$
K=\begin{bmatrix}
-0.213 & -0.715 & 0.928 \\
0.143 & 0.140 & -0.283 \\
-0.787 & 0.715 & 0.072
\end{bmatrix}.
$$

输出是 $\mathrm{sat}(M\mathbf C)$。矩阵的亮度系数是近似值，后续钳位也可能改变亮度，适合描述为近似保亮度的色相变换。普通饱和度执行 $Y+(1+\mathrm{saturation}/100)(\mathbf C-Y)$ 并钳位。自然饱和度用当前 $\chi=\max(\mathbf C)-\min(\mathbf C)$，把缩放因子改为 $1+(\mathrm{vibrance}/100)(1-\chi)$。这种规则对高彩度区域的改动较小，代码没有肤色识别步骤。

分离色调先计算 $Y'=\mathrm{sat}(Y+0.25\mathrm{split\_balance}/100)$。阴影权重为 $0.30(\mathrm{split\_shadow\_amount}/100)(1-Y')^2$，高光权重为 $0.30(\mathrm{split\_highlight\_amount}/100)Y'^2$。按先阴影后高光的顺序，把当前 RGB 与 `hue_to_rgb` 得到的 HSV 全饱和、全亮度色样做线性混合，最后钳位。[数学实现](../baker/color_transform.py) · [对比度方向决策](decisions/ADR-006-contrast-direction.md)

**LUT 排列与精度。** `lut_grid` 在每条轴上采样 $i/(N-1)$，轴索引的行号为 $bN^2+gN+r$。R 变化最快、G 次之、B 最慢，每行存一组 RGB。`bake_lut` 的公式中间计算使用 `float64`，结果转为连续 `float32`。33³ 表包含 35,937 个样本，原始 RGB Float32 数据为 431,244 B（约 421.1 KiB），Base64 载荷约 561.5 KiB。这个字节数是数据载荷，具体显存占用还要看纹理内部格式和驱动。导出参数 LUT 可在网格点把恒等颜色和基础表按 `strength` 混合。[烘焙与强度](../baker/color_transform.py) · [LUT 字节数原始记录](../runtime/benchmark_results/benchmark_raw.json)

### 3.2 跨域采样与半体素中心校正

设归一化输入 $\mathbf q=\mathrm{sat}((\mathbf C-\mathbf d_{min})/(\mathbf d_{max}-\mathbf d_{min}))$，各运算逐通道执行。LUT 的连续格点索引是 $i=q(N-1)$，硬件线性过滤的索引关系是 $i=N\,tc-0.5$。联立得到：

$$tc=\frac{q(N-1)+0.5}{N}.$$

第 $k$ 个逻辑网格点 $q=k/(N-1)$ 因而映射到第 $k$ 个纹素中心 $(k+0.5)/N$。直接用 `q` 时，即使 `CLAMP_TO_EDGE` 会保护端点，中间格点的插值位置仍会和逻辑网格不一致。线性过滤沿三个轴取相邻格点，使用 8 个角点的权重积。原生 `grade.frag` 核心代码如下，保留原逻辑并省略注释。[原生片元着色器](../shaders/grade.frag) · [对应浏览器着色器](../frontend/src/core/gl_viewport.ts)

```glsl
#version 330 core
in vec2 vUv;
out vec4 fragColor;

uniform sampler2D uImage;
uniform sampler3D uLut;
uniform vec3 uDomainMin;
uniform vec3 uDomainMax;
uniform float uLutSize;
uniform float uStrength;

void main() {
    vec4 src = texture(uImage, vUv);
    vec3 q = clamp((src.rgb - uDomainMin) / (uDomainMax - uDomainMin), 0.0, 1.0);
    vec3 tc = q * ((uLutSize - 1.0) / uLutSize) + vec3(0.5 / uLutSize);
    vec3 mapped = clamp(texture(uLut, tc).rgb, 0.0, 1.0);
    vec3 rgb = clamp(mix(src.rgb, mapped, uStrength), 0.0, 1.0);
    fragColor = vec4(rgb, src.a);
}
```

纹理单元 0 是图像，单元 1 是 3D LUT。强度混合在编码域做，两端均保留源图 Alpha。浏览器合成将直通 RGBA 写入默认帧缓冲，禁用混合后由浏览器按 straight-alpha 合成。原生上下文显式 `glDisable(GL_FRAMEBUFFER_SRGB)`，使用普通 `GL_RGBA8` 附件。透明 PNG 的 Alpha 回读值 127 在 WebGL2 和 C++ 导出中均保持为 127。[原生渲染](../engine/gl_renderer.cpp) · [浏览器合成](../shaders/post_composite.frag) · [WebGL2 视口](../frontend/src/core/gl_viewport.ts) · [透明图像 I/O](../tests/test_image_io.py)

### 3.3 原生离屏渲染、全屏几何与纹理策略

原生 worker 是一次调用启动一次的 C++17 Windows 程序。`EngineClient.render` 生成 `request.json`，以 `--request <path> --response <path> --shaders <path>` 启动 worker。协议版本为 `"1.0"`，渲染请求含 `job_id`、`document_id`、`revision`、`operation`、`input_rgba`、`lut_path`、`strength`、`output_rgba`。像素文件采用 `ACRGBA01` 协议，24 B 头部依次为 8 B 魔数及四个小端 `uint32`：宽、高、行跨度（宽 × 4）、格式（1，直通 RGBA8），之后是紧密排列的像素。worker 检查长度和像素布局，校验输出和响应的父目录与请求任务目录一致。跨进程传输使用 JSON、`.rgba` 和 `.cube` 文件。[Python 客户端](../app/engine_client.py) · [原生入口](../engine/main.cpp) · [RGBA 读写](../engine/rgba_bridge.cpp)

`GlRenderer` 通过 GLFW 创建 **64×64 隐藏单缓冲窗口**承载上下文，请求 OpenGL 3.3，未指定 `GLFW_OPENGL_CORE_PROFILE` hint。实机测试由 Mesa / D3D12 提供 OpenGL 4.1 Core，worker 检查实际版本至少 3.3。初始化 GLAD；单遍路径编译 grade 着色器，启用后处理时另编译 Bloom 提取、模糊和合成着色器，所有程序均配对 `fullscreen.vert`。按输入尺寸创建 `GL_RGBA8` 颜色附件，检查 FBO 完整性及 OpenGL 错误；后处理各临时目标也进行相同检查。所有 FBO、纹理与程序在对应作用域或 shutdown 中释放。[初始化、绘制与资源释放](../engine/gl_renderer.cpp) · [worker 退出路径](../engine/main.cpp) · [原生 GLSL 源码](../shaders/)

原生顶点着色器用一个超出视口的三角形覆盖 $[-1,1]^2$，裁剪空间 $w=1$，片元在三角形内插值得到 UV。该路径使用空 VAO 和 `gl_VertexID`，无需顶点属性缓冲。浏览器的 `VS_FULL`、`VS_VIEW` 则用 VBO 提供 `aPos`，实际绘制 6 个顶点、两个三角形。下列原生核心代码省去了注释。[原生顶点着色器](../shaders/fullscreen.vert) · [浏览器几何](../frontend/src/core/gl_viewport.ts)

```glsl
#version 330 core
out vec2 vUv;
void main() {
    const vec2 p[3] = vec2[3](vec2(-1.0, -1.0), vec2(3.0, -1.0), vec2(-1.0, 3.0));
    gl_Position = vec4(p[gl_VertexID], 0.0, 1.0);
    vUv = 0.5 * (p[gl_VertexID] + 1.0);
}
```

| 纹理 | 配置与目的 |
| --- | --- |
| 原生 2D 原图 | `GL_RGBA8`，缩小和放大都用 `GL_NEAREST`，边界 `GL_CLAMP_TO_EDGE`。原尺寸导出避免额外空间模糊。 |
| 原生 3D LUT | `GL_RGB32F`，`GL_LINEAR`，三轴 `GL_CLAMP_TO_EDGE`，只用基准层。 |
| 原生后处理缓冲 | 主调色与最终合成使用源尺寸 `GL_RGBA8` FBO，晕光提取和模糊用半分辨率 `GL_RGBA8` ping-pong FBO。自定义 Shader 未生效且 `post_fx` 缺省或全零时走原单遍查表路径。 |
| 浏览器 2D 静图 | `texImage2D` 上传，`generateMipmap` 生成金字塔，`LINEAR_MIPMAP_LINEAR` 缩小、`LINEAR` 放大。缩小过滤效果取决于实际采样步骤。 |
| 浏览器 2D 视频 | 当前时间未变、纹理已就绪且无跳转时复用纹理；更新帧时 `texImage2D`，不生成 mipmap，使用 `LINEAR`。宽度大于 1920 时先尝试用 2D canvas 缩小。 |
| 浏览器 3D LUT | `texImage3D` 优先 `RGB16F`，上传报错时尝试 `RGB32F`，使用 `LINEAR` 和三轴钳边；还会请求浮点线性过滤扩展。 |

浏览器调色底图最长边设为 2560，实际频率受素材解码、纹理上传、离屏处理和设备影响。界面显示的源视频 FPS 来自媒体元数据。当前归档没有把该读数用作 WebGL2 性能数据。[主视口实现](../frontend/src/core/gl_viewport.ts) · [视频 HUD](../frontend/src/components/viewport_hud.ts)

### 3.4 三阶段 Bloom、A/B 分屏与离屏直方图

1. **调色底图。** `passGrade` 关闭混合，使用 `VS_FULL` 和 `FS_GRADE`，写入保持原图尺寸、长边不超过 2560 的 RGBA8 `graded` 离屏目标。使用全幅 UV，暂不施加缩放、平移和视口适配。后处理未启用时，原生 worker 使用既有单遍快路径，缺省 `post_fx` 与全零 `post_fx` 输出逐像素完全一致，测试最大差异为 0。
2. **高光提取与模糊。** `passBloomChain` 把 $\mathbf C\,\mathrm{smoothstep}(0.55,0.82,Y)$ 写到约半宽半高的 `ping`，Alpha 存阈值权重。每轮水平 `ping → pong`、垂直 `pong → ping`，共两轮，步距分别为 1 和 2 个纹素。`FS_BLUR` 对偏移 −4 到 4 使用对称权重 $[0.227027,0.1945948,0.1216216,0.054054,0.016216]$，累加后除以权重和。单轮把一个可分离的 9×9 核拆为两个方向的 9 次采样。81 对 18 是理论采样次数对照，实际还包括中间缓冲读写、8 位量化和第二轮的不同步距。
3. **合成与比较。** `passComposite` 关闭混合并写入 straight RGBA，按 $\mathbf u=(\mathbf s-0.5-\mathbf{pan})/(\mathbf{aspect}\,\mathrm{zoom})+0.5$ 逆映射视口坐标，越界时输出透明。共享片元着色器按 **色阶与 Sobel 描边 → 暖调晕光 → 径向色散 → 暗角** 执行。分屏用未变换的 `vScreenUv.x < uSplitRatio` 判定，左侧取原图，右侧取效果。按住原图模式取原图。两端透传源图 Alpha。[统一片元着色器](../shaders/post_composite.frag) · [C++ 调用](../engine/gl_renderer.cpp)

Bloom 大于 `0.001` 时，主视口完成一次调色、一次提取、四次模糊、一次合成，共 7 次绘制。晕光关闭时跳过提取与模糊，合成使用 1×1 黑纹理。三阶段是逻辑分组。[着色器和调用序列](../frontend/src/core/gl_viewport.ts)

色阶和 Sobel 描边从未色散的调色底图采样。亮度分段以 RGB 的统一增益保留色彩，Sobel 步长为 $\mathrm{clamp}(\min(w,h)/900,1,3)/(w,h)$。暖调晕光为 $0.85\,\mathrm{bloomAmt}\,(1.05,0.98,0.92)\odot\mathbf B$，其中 $\mathbf B$ 为模糊高光。色散偏移为 $\mathbf d(\mathbf d\cdot\mathbf d)(\mathrm{aberration}/100)\times0.022$，$\mathbf d=\mathbf u-0.5$，正负偏移位置分别为红、蓝通道供样。中心与偏移位置的描边强度共同抑制色散，最后按校正宽高比后的径向距离乘上暗角衰减。视频播放 12 帧的早期浏览器复核中，FBO 创建数保持 10，帧上传数由 4 增至 12。[共享后处理着色器](../shaders/post_composite.frag) · [C++ 多遍实现](../engine/gl_renderer.cpp) · [视频 FBO 复用](../frontend/src/core/gl_viewport.ts)

`maybeSampleHistogram` 用 `HIST_INTERVAL_MS = 100` 节流。静图在 `histDirty` 时采样，视频播放时可周期采样，暂停或结束后等待新的脏标记。部分素材或 LUT 更新会重置计时基准。标准路径重新执行所需的离屏调色与晕光，并将全图效果写入 64×64 FBO。自定义 Shader 生效时，统计路径使用已完成该效果的离屏结果。分屏、缩放与画布留白不会进入统计。同步 `gl.readPixels` 取回 4,096 个 RGBA8 样本，跳过 Alpha 小于 8 的样本，分别对 R/G/B 与 $\mathrm{round}(0.2126R+0.7152G+0.0722B)$ 累计 256 档。归档未单独记录直方图的回读耗时。[Web 直方图实现](../frontend/src/core/gl_viewport.ts) · [曲线绘制](../frontend/src/components/histogram_view.ts)

### 3.5 LUT 点云与 2D 像素取样

`LutCubeView` 在 $[0,1]^3$ 上均匀取 $17^3=4,913$ 个输入点。CPU 按 LUT 定义域归一化，用 $q(N-1)$ 做三线性采样。采样输出 $\mathbf c'$ 同时是顶点颜色，点位为 $\mathbf c'-(0.5,0.5,0.5)$。该点云表示基础 LUT 的映射形状。外围有单位立方体棱线及 RGB 参考轴。顶点着色器使用列主序矩阵 $P\,T(0,0,-d)\,R_y(\mathrm{yaw})\,R_x(\mathrm{pitch})$，投影垂直视场 50°，近远平面 0.05、20。视口支持拖动旋转、滚轮调整 $d\in[1.2,6]$、双击恢复，俯仰限制在 $[-1.2,1.2]$ 弧度。点云与边框使用深度测试。[点云采样、矩阵与交互](../frontend/src/core/lut_cube_view.ts)

`clientToImageUv` 沿用 2D 视口的逆映射。取色器从原素材画入 1×1 Canvas 读取 RGB，用 CPU 三线性 LUT 算原色、映射色，以及按强度混合后的调色颜色。悬停和钉住栏显示原色与强度混合后的颜色，均不含 Bloom。`Shift + 点击` 钉住源色，再次 Shift 点击或按 Esc 可取消。点击状态胶囊可跳转立方体，降低背景点云明度，并用琥珀色向量线及终点标记显示输入到输出的关系。[取色器](../frontend/src/components/color_probe.ts) · [交互与状态](../frontend/src/app/workbench.ts) · [立方体标注绘制](../frontend/src/core/lut_cube_view.ts) · [截图](screenshots/04-3d-cube-probe.png)

`LutAtlasView` 把 3D LUT 展开为 2D 切片图集，可切换 R / G / B 切片轴、矩阵网格或单行长条，并无级缩放、平移和探测纹素。图集按原始 B 慢、G 次、R 快的存储索引回读数据，探针显示坐标、归一化 RGB 与 LUT 输出。[切片实现](../frontend/src/core/lut_atlas_view.ts) · [截图](screenshots/05-2d-lut-slices.png)

2D 视口的映射热力图逐像素显示输入与 LUT 映射结果的 RGB 欧氏距离，提供 0.25 灵敏档与 0.50 标准档，取色探针同步移动色标指针。左侧观察区可切换 RGB 直方图和 $Cb$–$Cr$ 色度矢量示波器，后者显示肤色参考线。截图中的矢量示波器与三渲二和晕光效果同时展示。[热力图与取色联动](../frontend/src/app/workbench.ts) · [直方图与矢量示波器](../frontend/src/components/histogram_view.ts) · [截图](screenshots/06-ta-fx-vectorscope.png)

### 3.6 AI Shader 合成、安检与原生导出

用户描述与可用的原图影调统计通过 `POST /api/ai/shader` 发送。实验室默认只采集统计，用户勾选「附带原图视觉分析」才编码并提交 JPEG 缩略图，后端在配置多模态时转发。编辑或修复时可携带 `current_code`，修复再附 `compile_error`。提案包含 `name`、`description`、`glsl_code`、`params` 和 `uses_time`，其中 `params` 有 1–4 组滑杆，记录 `index`、`label`、`min`、`max`、`default`、`value`。前端通过 uniform 调整参数和混合强度，支持冻结动画时钟。[API 请求体](../api/server.py) · [提案校验](../ai/shader_lab.py) · [实验室交互](../frontend/src/components/shader_lab_panel.ts)

纯函数入口签名如下。源码只能包含函数定义，`uv` 为左上原点，`texSize` 为输入尺寸，`uTime` 的单位为秒。Python 和 TypeScript 分别检查源码长度（最多 8192 字符）、入口签名、禁止语法与调用图。禁止预处理、`while`、`do`、`discard`、`gl_FragCoord` 等 `gl_` 变量及递归。带花括号的整数 `for` 支持负起点与正整数步进，限制单循环 48 次、嵌套两层、每像素估算循环 320 步及函数调用 1024 次，循环体不可写回计数器。驱动负责最终 GLSL 类型检查、编译和链接。[Python 安检](../ai/shader_sandbox.py) · [TypeScript 安检](../frontend/src/core/shader_sandbox.ts)

```glsl
vec3 applyCustomFx(sampler2D uTex, vec2 uv, vec2 texSize, float uTime, vec4 uParams)
```

模型依次输出元数据 `json` 和多行源码 `glsl` 两个 Markdown 代码块。后端以 SSE 聚合正文增量，也接受服务直接返回普通 JSON；剥离正文开头的完整 `<think>` 块后，优先解析双块，同时兼容旧的单对象。Shader 模型、输出预算与推理档位可分别通过 `AI_SHADER_MODEL`、`AI_SHADER_MAX_TOKENS`、`AI_SHADER_REASONING_EFFORT` 配置。服务以 HTTP 400 拒绝推理档位字段时，客户端移除该字段并重试一次。解析或静态校验失败可在该请求剩余时间内补发一次修复。前端执行 WebGL2 编译或链接，失败时最多发出两轮独立的模型修复请求，原有效果保留到新程序通过。接口通过 `source` 区分 `online`、`offline_preset`、`error`，失败返回 `error_code` 与 `fallback_reason`。没有密钥或强制离线时，只有明确命中模板关键词才会自动应用。五个预验证模板也可手动加载，分别是 CRT 电视、Kuwahara 油画、漫画半调网点、红外热成像和 VHS 故障。[生成与模板](../ai/shader_lab.py) · [流式读取](../ai/deepseek.py) · [分类诊断](../api/server.py) · [模板与导出测试](../tests/test_engine.py)

静图导出捕获已应用的 `custom_shader` 源码、混合系数、滑杆值和最近渲染时间。Python 再做静态校验，将源码写入任务目录中的 `custom_fx.glsl`，请求 JSON 通过 `custom_shader_path`、`custom_mix`、`custom_time`、`custom_p0` 到 `custom_p3` 传递文件路径和数值。worker 检查规范化后的源码文件位置及长度，将函数注入 `custom_fx_wrapper.frag`，在标准后处理完成后进行一次动态合成。共用包装器对 NaN/Inf 回退到底图 RGB，混合结果钳制到 $[0,1]$，底图 Alpha 直通。最终 PNG 无损编码回读的 RGBA8。[导出快照](../frontend/src/components/shader_lab_panel.ts) · [文件桥接](../app/engine_client.py) · [路径核验](../engine/main.cpp) · [原生合成](../engine/gl_renderer.cpp) · [共享包装器](../shaders/custom_fx_wrapper.frag)

## 四、暗房界面与交互设计

工作台在深灰背景上用明度分层，顶部集中导入、对比模式与导出，左侧是 RGB/亮度直方图和六种风格预设，中央是预览、缩放、强度和晕光控制，右侧是自然语言输入、变化清单与折叠参数组。琥珀色用于主操作和部分激活状态，冷暖、绿品红、色相和饱和度分别使用不同语义渐变。数值区域使用等宽数字样式减轻读数宽度变化。[界面层级与配色](../frontend/src/theme/tokens.css) · [布局样式](../frontend/src/theme/layout.css) · [参数面板](../frontend/src/components/param_panel.ts)

手动滑杆在 `input` 时更新值，在 `change` 时提交快照。参数名支持双击归零，数值支持双击录入。Web `StateStore` 最多保留 64 份快照，包括当前条目。快照涵盖参数、强度、Bloom 与四项 TA 滑杆，撤销后继续编辑会截断重做分支。外部 LUT、素材与自定义 Shader 分别由各自组件管理。AI 返回后，`showAiDiff` 比较提案前后值，曝光变化大于 0.005 EV、其他字段变化大于 0.5 时进入列表，显示原值、结果值和增量，同时高亮相应参数行。RGB 波形动画用于等待反馈，进度不来自模型或 LUT 烘焙的百分比。[状态历史](../frontend/src/core/state_store.ts) · [参数操作](../frontend/src/components/param_panel.ts) · [差异逻辑](../frontend/src/app/workbench.ts) · [RGB 波形](../frontend/src/components/rgb_wave_loader.ts)

空状态支持从拖放中识别图片、视频与 `.cube`，也可生成 1600×1000 的晚霞示例图。示例包含 24 格采用 ColorChecker Classic 近似 sRGB 值的数字色样及 11 级灰阶条，供演示和观察色彩变化。视频 HUD 提供播放／暂停、时间、跳转和源帧率显示。中央画布支持分屏拖动、缩放与平移。[示例生成](../frontend/src/components/sample_scene.ts) · [媒体控制](../frontend/src/components/viewport_hud.ts) · [交互分发](../frontend/src/app/workbench.ts)

| 截图 | 可据此展示的功能 |
| --- | --- |
| [空状态与示例入口](screenshots/01-empty-guide.png) | 素材导入引导与内置示例入口。 |
| [AI 调色与差异列表](screenshots/02-ai-grading-diff.png) | 示例运行「胶片暖调」时展示了 14 项参数差异，字段数量随输出变化。 |
| [75% Bloom 与 A/B 分屏](screenshots/03-bloom-ab-split.png) | 左侧原图与右侧调色、晕光效果。 |
| [3D 色彩立方体与取样向量](screenshots/04-3d-cube-probe.png) | 在 2D 色卡上 Shift+点击钉住蓝色色块，再跳转到 3D 查看原色与 LUT 映射色。 |
| [R 轴 2D LUT 切片](screenshots/05-2d-lut-slices.png) | 展开 33 张 R 轴切片，矩阵排列并显示纹素探针读数。 |
| [三渲二、晕光与矢量示波器](screenshots/06-ta-fx-vectorscope.png) | 展示彩色场景的三渲二与晕光效果，以及带肤色参考线的 $Cb$–$Cr$ 示波器。 |
| [AI Shader 实验室](screenshots/07-ai-shader-lab.png) | 1440×900 实机截取。MiniMax-M4 在默认只附影调统计的模式下生成「冬夜结霜玻璃」，面板显示 70.3 秒编译通过。画面冻结在已生效的动画帧，右侧展示霜量、折射滑杆和展开的 GLSL 源码。 |

## 五、五维定量实验与验收证据

五维基准记录生成于 **2026-11-18 13:35:45**。环境为 Windows 11 ARM64、Snapdragon 8cx Gen 3、Python 3.13.12、NumPy 2.5.4。原始 JSON 的 GPU 字段记录 `Virtual Display Device`，`gl_context` 是脚本写入的 Mesa 环境描述，实际驱动版本与物理 GPU 的工作负载需要独立证据。图表由脚本以 300 DPI 生成。本文引用已有记录，并重新运行了 Python 测试和前端构建。[环境采集脚本](../tools/benchmark/common.py) · [绘图代码](../tools/benchmark/visualization.py) · [原始结果](../runtime/benchmark_results/benchmark_raw.json) · [完整测评报告](../runtime/benchmark_results/benchmark_report.md)

### 5.1 CPU 逐像素公式与原生 OpenGL 路径

使用 `cinematic`、33³ LUT，预热 1 次、测量 5 次。CPU 参考对预先转换的 `float64` 输入调用 `transform_rgb`。另一侧预先写输入 `.rgba` 并准备 `.cube`，测 `EngineClient.render`。`render_readback_ms` 包含 `GlRenderer::render` 内的纹理上传、FBO 设置、绘制与同步回读等操作，排除上下文初始化与输出文件写入。脚本对收集到的阶段计时取中位数，列表也收集了预热调用。全调用和 CPU 列取正式测量的均值。两个比值均以 CPU 解析式实现为分子，比较的是两条实现路径，包含算法和运行开销的差异。[计时代码](../tools/benchmark/dim1_speedup.py) · [预热实现](../tools/benchmark/common.py) · [worker 计时](../engine/main.cpp)

| 输入分辨率 | CPU 均值（ms） | CPU P95（ms） | Worker 全调用均值（ms） | Worker 全调用 P95（ms） | `render_readback_ms`（ms） | CPU / 全调用 | CPU / 阶段 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1080p · 1920×1080 | 2,797.3 | 2,804.4 | 1,383.4 | 1,510.9 | 22.0 | 2.02× | 126.9× |
| 2K · 2560×1440 | 4,643.8 | 4,938.4 | 1,326.9 | 1,406.3 | 34.7 | 3.50× | 134.0× |
| 4K · 3840×2160 | 11,112.1 | 11,198.1 | 1,393.2 | 1,420.4 | 45.8 | 7.98× | 242.8× |

4K 全调用均值与阶段中位数的差约 1,347.4 ms，是 OpenGL 核心渲染调用以外开销的粗略量级。完整文件导出还涉及媒体规范化、保存 PNG 或 JPEG 等额外步骤。浏览器帧率和视频编码吞吐应单独测量。复述结果时宜同时报 45.8 ms 和 1,393.2 ms 及其适用范围。[计时表与图表](../runtime/benchmark_results/benchmark_report.md) · [图 1](../runtime/benchmark_results/fig1_gpu_vs_cpu_speedup.png)

### 5.2 LUT 网格密度、误差与体积

以 `cinematic` 的 `float64` 逐像素计算为参考，对 $64^3$ RGB 探针三线性查表，在 8 位输出上计算颜色误差。烘焙取三次最佳。PSNR 对应归一化像素平方误差，ΔE00 按 CIEDE2000 衡量两种输出之间的色差。Base64 体积采用 KiB，原始 JSON 将字段命名为 `payload_kb`，计算除数为 1024。[实验脚本](../tools/benchmark/dim2_lut.py) · [指标实现](../tools/benchmark/metrics.py)

| LUT | 网格点 | PSNR（dB） | ΔE00 均值 / P95 / 最大 | 最大通道误差（8 位码值） | 烘焙（ms） | 原始 Float32（B） | Base64（KiB） |
| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| 17³ | 4,913 | 53.572 | 0.1269 / 0.5098 / 2.1493 | 4 | 5.08 | 58,956 | 76.8 |
| 33³ | 35,937 | 60.069 | 0.0376 / 0.2971 / 1.5794 | 2 | 37.00 | 431,244 | 561.5 |
| 65³ | 274,625 | 67.706 | 0.0089 / 0.0000 / 1.0816 | 1 | 341.34 | 3,295,500 | 4,291.0 |

在这套探针和预设上，33³ 相对 17³ 降低了误差，65³ 进一步降低误差，同时增加烘焙与传输成本。这为项目的网格选择提供了量化依据。表中也保留最大值，强分离色调与其他参数组合的误差另见压力预设。[原始表](../runtime/benchmark_results/benchmark_raw.json) · [图 2](../runtime/benchmark_results/fig2_lut_size_accuracy.png)

### 5.3 三线性与四面体插值

实验用 CPU 实现比较两种算法。三线性使用体素的 8 个角点，四面体法在将立方体划成的 6 个四面体中选择其一，对匹配的 4 个顶点进行加权。测试覆盖 256 级灰轴、$64^3$ 全色域探针、`cinematic` 和 `tetra_stress` 两个预设。灰轴的 $C^*_{ab}$ 也受到预设主动染色影响，因此判断插值误差看相对解析参考的 ΔE00。[实验脚本](../tools/benchmark/dim3_interp.py) · [插值实现](../tools/benchmark/interpolation.py)

| 33³ LUT 预设 | 插值 | 灰轴 ΔE00 均值 | 全色域 PSNR（dB） | 全色域 ΔE00 均值 / 最大 |
| --- | --- | ---: | ---: | --- |
| `cinematic` | 三线性 | 0.0532 | 60.069 | 0.0376 / 1.579 |
| `cinematic` | 四面体 | 0.0573 | 60.135 | 0.0376 / 1.579 |
| `tetra_stress` | 三线性 | 0.4686 | 45.066 | 0.2397 / 10.050 |
| `tetra_stress` | 四面体 | 0.4580 | 45.135 | 0.2367 / 9.233 |

在所测 33³ 条件下，四面体插值的全色域 PSNR 略高，灰轴表现随预设而变。压力预设的最大误差仍明显高于常规预设。本项目 WebGL2 与 C++ 原生路径使用硬件三线性，四面体是实验对照。该对照没有直接计量两种插值在 GPU 上的速度差异。[测评报告](../runtime/benchmark_results/benchmark_report.md) · [图 3](../runtime/benchmark_results/fig3_trilinear_vs_tetrahedral.png)

### 5.4 多场景客观图像指标

六张输入为 `scene` 夹具图及 `underexposed`、`lowcontrast`、`saturated`、`skintone`、`hdr` 五张固定方法合成图。`hdr` 是合成的高反差场景名，输出仍按 SDR RGB 统计。记录包括原图对照和五种预设，33³ LUT 处理后在各图上计算亮度通道 SSIM、亮度均值与标准差、亮度熵、色彩丰富度、低高光端比例，然后对六图取平均。后两项为亮度码值 ≤2 和 ≥253 的像素占比。[图集生成](../tools/benchmark/dataset.py) · [画质评估](../tools/benchmark/dim4_quality.py) · [溢出率算法](../app/histogram.py)

| 方案 | SSIM | 亮度均值 | 亮度标准差 | 信息熵（bit） | 色彩丰富度 | 低端 / 高端比例（%） |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 原图 | 1.0000 | 117.06 | 50.69 | 5.620 | 32.75 | 0.10 / 0.87 |
| 暖色 | 0.9871 | 123.70 | 50.97 | 5.577 | 41.19 | 0.00 / 0.00 |
| 冷色 | 0.9866 | 116.05 | 48.02 | 5.532 | 33.43 | 0.00 / 0.00 |
| 柔和 | 0.9463 | 126.39 | 45.43 | 5.405 | 32.09 | 0.00 / 0.00 |
| 电影感 | 0.9797 | 119.02 | 47.40 | 5.486 | 37.83 | 0.00 / 0.00 |
| 黑白 | 0.9906 | 118.39 | 53.55 | 5.658 | 0.00 | 1.41 / 0.86 |

例如，暖色在本组样本的色彩丰富度从 32.75 增至 41.19，黑白预设则把低端占比从 0.10% 增至 1.41%。这些指标描述风格造成的图像变化，无法单独判定审美质量、纹理无损或视频时间一致性。[测评明细](../runtime/benchmark_results/benchmark_report.md) · [图 4](../runtime/benchmark_results/fig4_image_quality_radar_or_bar.png)

### 5.5 中文意图解析与响应延迟

指令集共 24 条，含单维微调 6 条、复合氛围 6 条、增量微调 4 条、极端或边界 4 条、无关噪声 4 条。延迟计时包住 `provider.generate`，包含在线网络调用时延及内部重试和修复所耗时间。脚本中的 `first_pass_valid_rate` 按 provider 最终是否返回提案计算，无法据此分辨在线首个响应是否过检。`clamping_rate` 统计输出触达量程边界的案例，达边界可能是预设本身或用户意图。[评估脚本](../tools/benchmark/dim5_ai.py)

| Provider | 样本 | 返回有效提案 | 参数触达边界 | 方向一致性 | 平均 / P95（ms） |
| --- | ---: | ---: | ---: | ---: | --- |
| 本地 `template+rules` | 24 | 100.00% | 62.50% | 100.00% | 0.47 / 1.21 |
| 在线 `deepseek-flash` | 24 | 100.00% | 62.50% | 100.00% | 1,885.67 / 2,784.91 |

同一指令集上，离线旧版纯模板规则为 11/24 条方向一致（45.83%），归档新版达到 24/24（提高 54.17 个百分点）。评价脚本检查与每条意图关联的参数方向和条件。数字的适用范围是此指令集与测量环境，0.47 ms 不含 HTTP、烘焙和渲染。[旧版实验数据](../tools/benchmark/offline_baseline.json) · [在线、离线与消融结果](../runtime/benchmark_results/benchmark_report.md)

### 5.6 阶段七验收与本次复核

2026-11-20 的 JSON 记录 `passed=18`、`total=18`。它记录四角 Alpha 全为 0，滚轮缩放 100% → 108%，静图 `minFilter=9987`（`0x2703`），直方图彩色像素 2,236、垂直跨度约 97.27%。Bloom 从 0% 调到 80% 时，该场景中央采样区域的 RGB 通道均值从约 124.21 升到 224.79，记录是亮度读数。D1/D2 在脚本中跳过视频后仍标记通过，F1/F2/F3 写入手工或单测说明的占位结果。该矩阵未存档实测的 Bloom 播放 FPS，部分界面条目的断言也仅检查状态或元素可见性。[阶段七原始结果](../runtime/benchmark_results/stage7_acceptance_matrix.json) · [验收脚本](../tools/acceptance_stage7_matrix.py) · [验收说明](STAGE7_ACCEPTANCE_REPORT.md)

2026-12-07 封版复跑 `.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -q`，**247 项通过，用时 52.536 s**。前端 `npm run build` 通过 TypeScript 检查和 Vite 生产构建。Release Worker `build-arm64/Release/render_worker.exe` 为 365,056 字节，时间戳 **2026-12-07 11:20:01（UTC+8）**，`--selftest` 在 Mesa/D3D12 的 OpenGL 4.1 Core 下通过。五维数据仍来自 2026-11-18 归档。[测试源目录](../tests/) · [前端构建命令](../frontend/package.json) · [Worker 查找规则](../app/paths.py)

SSE 实机验收使用 MiniMax-M4 与内置示例图。以下耗时从浏览器点击生成计至流程结束，两条指令均未附带原图。两段源码实际应用到 WebGL2 画布，并通过静图接口由 C++ worker 导出 1600×1000 PNG。[流式读取](../ai/deepseek.py) · [实验室与编译修复](../frontend/src/components/shader_lab_panel.ts) · [原生导出接口](../api/server.py)

| 指令 | 耗时 | GLSL 行数 | 参数滑杆 | 验收结果 |
| --- | ---: | ---: | ---: | --- |
| 光学十字星芒＋胶片红光晕 | 58.38 s | 68 | 4 | 首轮生成后一次编译通过。 |
| 冬夜结霜玻璃橱窗（含 `uTime`） | 151.38 s | 96 | 4 | 首轮耗尽 8192 token 预算，输出校验修复一轮后一次编译通过。时间冻结通过。 |

### 5.7 静图后处理导出与 WebGL2 像素对照

2026-12-07 使用内置 1600×1000 示例图、`cinematic` 预设、33³ LUT、strength=1，比较 WebGL2 全图离屏 RGBA8 和 `/api/export/image` 输出的 C++17/OpenGL PNG。两组均为 Bloom=1，`cel_bands`、`cel_edge`、`aberration`、`vignette` 各为 100。附加组采用现场由 MiniMax-M4 生成的 4×4 Bayer 有序抖动 Shader，使用生成的参数值、混合强度 1、时间 0。每组包含 4,800,000 个 RGB 通道样本，WebGL 错误码为 0。[示例图](../frontend/src/components/sample_scene.ts) · [参数预设](../presets/cinematic.json) · [WebGL2 合成](../frontend/src/core/gl_viewport.ts) · [共享着色器](../shaders/post_composite.frag) · [静图 API](../api/server.py)

| 组合 | 平均 RGB 绝对误差（归一化） | 三通道误差均 ≤2 的像素 | 单通道最大差（码值） | Alpha 最大差（码值） |
| --- | ---: | ---: | ---: | ---: |
| 五项标准特效全开 | 0.029261/255 | 99.856% | 24 | 0 |
| 五项全开与 Bayer Shader | 0.035805/255 | 99.937% | 91 | 0 |

平均值按所有 RGB 通道样本计算。离散抖动可以把阈值附近的微小输入变化放大为不同的输出级，因此表中也保留了最大码值差。这一对照只覆盖列出的素材、参数和运行环境。透明像素的 Alpha 透传也由单独的原生测试覆盖。[自定义效果原生测试](../tests/test_engine.py)

## 六、仓库文件与职责索引

| 位置 | 主要职责 |
| --- | --- |
| [`frontend/src/app/workbench.ts`](../frontend/src/app/workbench.ts) | 工作台组件装配、模式切换、媒体解码、AI 提案、LUT 调度与导出。 |
| [`frontend/src/core/`](../frontend/src/core/) | `gl_viewport.ts` 主视口、后处理与热力图，`lut_cube_view.ts` 17³ 点云和标注，`lut_atlas_view.ts` R/G/B 2D 切片图集，`state_store.ts` Web 状态与快照，`params.ts` 参数标签与约束。 |
| [`frontend/src/components/`](../frontend/src/components/) | `color_probe.ts` 取色和 2D/3D 钉选，`histogram_view.ts` RGB 直方图与 $Cb$–$Cr$ 矢量示波器，`sample_scene.ts` 示例图，`param_panel.ts` 滑杆，`media_stage.ts` 分屏线，`top_toolbar.ts` 工具栏，`viewport_hud.ts` 视口和视频控件。 |
| [`frontend/src/services/`](../frontend/src/services/) | `api_client.ts` API 和 Base64 解码，`job_watch.ts` 任务进度。 |
| [`engine/`](../engine/) | `main.cpp` worker 请求与响应，`gl_renderer.cpp` 离屏绘制，`cube.cpp` 原生 LUT 文件读取，`rgba_bridge.cpp` 像素桥，`json_lite.cpp` 轻量 JSON 解析。 |
| [`shaders/`](../shaders/) | `fullscreen.vert`、`grade.frag`、`bloom_extract.frag`、`bloom_blur.frag`、`post_composite.frag` 五份基础源码及动态 `custom_fx_wrapper.frag`。WebGL2 复用三份标准后处理片元源码及动态包装器。 |
| [`baker/`](../baker/) · [`schemas/`](../schemas/) · [`presets/`](../presets/) | `color_transform.py` 数学与烘焙，`params.py` 校验与预设加载，`cube_reader.py` / `cube_writer.py` 文件读写。保留 v1/v2 Schema 与 identity、warm、cool、soft、cinematic、mono 六份预设。 |
| [`ai/`](../ai/) | `provider.py` 配置与 provider 工厂，`deepseek.py` OpenAI 兼容多模态解析、重试与降级，`offline.py` 离线规则，`post_fx_intent.py` 空间效果意图触发，`prompts.py` 结构化提示，`shader_lab.py` Shader 生成与模板，`shader_sandbox.py` Python 静态安检。 |
| [Shader 实验室](../frontend/src/components/shader_lab_panel.ts) · [WebGL2 静态安检](../frontend/src/core/shader_sandbox.ts) | 参数滑杆、时间冻结、编译修复与导出快照，以及浏览器侧结构和预算检查。 |
| [`api/`](../api/) | `server.py` HTTP/WS 接口，`job_runner.py` 导出任务与状态，`media_store.py` 文件登记及持久化，`envelope.py` 响应信封。 |
| [`app/`](../app/) | `ui.py` 与 `session.py` 实现桌面工作台及会话，`pipeline.py` 串联渲染与导出，`engine_client.py` 管理一次性 worker，`image_io.py` 和 `video_io.py` 处理媒体，`batch.py` 与 `batch_export.py` 处理批量任务。 |
| [`tools/`](../tools/) · [`tests/`](../tests/) | `run_benchmark.py` 与 `benchmark/` 提供五维实验，`acceptance_stage7_matrix.py` 提供浏览器验收快测。测试覆盖数学、Schema、LUT、AI、API、媒体、批处理和原生 worker 等。 |
| [`runtime/benchmark_results/`](../runtime/benchmark_results/) · [`docs/screenshots/`](screenshots/) | 归档原始测评、图表、验收记录与工作台截图。 |

## 七、实现边界与课程材料使用说明

- **预览与导出。** 静图 `/api/export/image` 支持参数 LUT 或上传的外部 LUT，并通过 C++17/OpenGL worker 执行同一套五项空间后处理和当前自定义 Shader。逐点 3D `.cube` 本身无法表示依赖邻域的 Bloom 等空间效果。视频 `/api/export/video` 与 `/api/export/lut` 使用 16 维参数生成 LUT，不携带浏览器外部 LUT 或空间后处理。浏览器 3D LUT 纹理优先使用 `RGB16F`，原生 LUT 纹理使用 `RGB32F`，加上纹理过滤和 8-bit 中间附件量化，双端有细微像素差异。[Web 导出请求](../frontend/src/app/workbench.ts) · [FastAPI 导出](../api/server.py) · [C++ 后处理](../engine/gl_renderer.cpp) · [着色器](../shaders/)
- **按需重绘。** 2D 视口有 `requestAnimationFrame` 调度，静态主画面仍会随循环重绘；直方图已有脏标记与节流。视频上传可以复用当前时间未变的帧，切到 3D 图时暂停主视口绘制。后续可针对画幅、LUT、视频时钟、交互和画布尺寸建立按需更新条件，并测量绘制次数与实际帧时间。[主视口循环](../frontend/src/core/gl_viewport.ts)
- **静态网页部署。** 当前前端依赖 FastAPI 处理媒体登记、导入 `.cube`、参数烘焙、AI 和导出。静态演示版可以移植本地数学和解析、直接解码本地文件。若保留现有在线 AI、持久化和 FFmpeg/C++ 导出能力，需要保留服务端或另行实现对应路径。[Vite 配置](../frontend/vite.config.ts) · [API 路由](../api/server.py)
- **课程署名与 AI 使用。** 本文归档的是可核对的项目功能、实现与指标。个人分工、AI 的实际使用范围及是否符合课程规范，应由提交者根据实际开发记录和课程要求据实填写。[项目仓库](https://github.com/Bamzzo/ai-color-workbench)
