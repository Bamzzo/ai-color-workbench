# AI Color Workbench 技术说明

[返回工作台](../README.md) · Bamzzo

同一颜色出现在两处，查表会给出同一结果。若一处靠近灯箱，另一处位于暗巷，模拟光晕时就要读取周围的像素。工作台在这里划分逐点颜色函数与屏幕空间处理。前者可写入 `.cube` 并用于视频，后者与自定义 GLSL 由 WebGL2 预览和原生静图导出执行。

![媒体和参数流向三个输出端](assets/arch_pipeline.png)

## 1. 混合色彩空间模型

[参数定义](../baker/params.py) · [颜色函数与烘焙](../baker/color_transform.py)

`sdr-srgb-v2` 面向 SDR 编码值。下文用 $Q(x)=\min(1,\max(0,x))$ 逐分量限幅，用 $Y(c)=(0.2126,0.7152,0.0722)c$ 表示编码域亮度代理。颜色均按列向量书写，标量可以广播到三个通道。16 项参数中，曝光保留 EV，角度保留度数，其余滑杆值均先除以 100。

### 在线性光中调曝光和白平衡

令 $x$ 是归一化 sRGB 分量，$L$ 是线性光分量。解码与重编码使用不同的分段点。

$$
D(x)=\begin{cases}
x/12.92 & x\le 0.04045\\
((x+0.055)/1.055)^{2.4} & x>0.04045
\end{cases}
$$

$$
E(L)=\begin{cases}
12.92L & L\le 0.0031308\\
1.055L^{1/2.4}-0.055 & L>0.0031308
\end{cases}
$$

记 `exposure_ev`、`temperature`、`tint` 分别为 $e,t,m$。曝光按档倍增，正色温让红、蓝增益沿相反方向变化。色温是相对调整量，无开尔文单位。

$$
g=\begin{pmatrix}2^{0.25t+0.10m}\\2^{-0.20m}\\2^{-0.25t+0.10m}\end{pmatrix},
\qquad c=E\left(Q\left(2^e D(x)\odot g\right)\right)
$$

例如输入 0.5，其他参数为零时，增加 1 EV 得到约 0.686。直接对编码值翻倍会把这个中间调推至白端。

### 以 0.5 为枢轴调整影调

对于 `contrast` 值 $k$，先平移至有符号区间。正对比度使幂指数小于 1，扩大中间调到枢轴的距离。

$$
z=2c-1,\quad c_0=0.5+0.5\operatorname{sgn}(z)\lvert z\rvert^{2^{-k}}
$$

按顺序用 $s,h,w,b$ 表示 `shadows`、`highlights`、`whites`、`blacks`。阴影和高光共享同一次亮度估计。白点和黑点各自读取上一步的结果。

$$
\begin{aligned}
y&=Y(c_0)\\
c_1&=Q(c_0+0.20[s(1-y)^2+hy^2])\\
c_2&=Q(c_1+0.25wQ(2Y(c_1)-1)^2)\\
c_3&=Q(c_2+0.25bQ(1-2Y(c_2))^2)
\end{aligned}
$$

### 色相、饱和度与分离色调

将 `hue` 转为弧度 $\theta$。令 $P$ 的每一行均为 $(0.213,0.715,0.072)$。把 `_hue_matrix` 的各项按正弦和余弦分组，得到

$$
S=\begin{pmatrix}
-0.213&-0.715&0.928\\
0.143&0.140&-0.283\\
-0.787&0.715&0.072
\end{pmatrix}
$$

$$
M=P+(I-P)\cos\theta+S\sin\theta,\qquad c_4=Q(Mc_3)
$$

$M$ 的每行系数之和为 1，中性灰仍为中性灰。$S$ 的对角线含非零值，因此不能把它当成严格的欧氏旋转。加权亮度只近似保持，越出色域后的裁剪还会改变亮度。

记 `saturation` 和 `vibrance` 为 $a,v$。通道极差越大，自然饱和度附加的缩放越小。

$$
\begin{aligned}
F(c,f)&=Q(Y(c)+f(c-Y(c)))\\
u&=F(c_4,1+a),\qquad C=\max(u)-\min(u)\\
c_5&=F(u,1+v(1-C))
\end{aligned}
$$

将 `split_shadow_hue` 与 `split_highlight_hue` 分别传入 `hue_to_rgb`。角度 $\phi$ 对应 $j=(\phi\bmod360)/60$，令 $x=1-\lvert(j\bmod2)-1\rvert$。按 $\lfloor j\rfloor$ 从 0 到 5 依次选 $(1,x,0),(x,1,0),(0,1,x),(0,x,1),(x,0,1),(1,0,x)$，得到两支染色向量 $T_s,T_h$。

令 `split_shadow_amount`、`split_highlight_amount` 和 `split_balance` 分别为 $A,B,d$。两次染色共用同一个权重中心，先混阴影，再混高光。

$$
\begin{aligned}
y'&=Q(Y(c_5)+0.25d)\\
\alpha&=0.30A(1-y')^2,\qquad \beta=0.30B(y')^2\\
u'&=(1-\alpha)c_5+\alpha T_s\\
c_{\mathrm{out}}&=Q((1-\beta)u'+\beta T_h)
\end{aligned}
$$

因此阴影染色最终只占 $\alpha(1-\beta)$。两次交换顺序会得到不同颜色。

## 2. 三维纹理采样与几何覆盖

[顶点着色器](../shaders/fullscreen.vert) · [查表着色器](../shaders/grade.frag) · [浏览器视口](../frontend/src/core/gl_viewport.ts)

`bake_lut` 在 RGB 立方体上以双精度计算，再存成连续的三通道 float32。红、绿、蓝索引为 $i,j,k$ 时，线性下标为 $i+Nj+N^2k$，红变化最快。默认 33³ 网格有 35,937 个顶点。

![二维取色、半体素坐标变换与三角形覆盖](assets/lut_sampling_alignment.png)

片元先在 `vUv` 读取原色，再按定义域归一化。硬件把归一化坐标 $t$ 映射到连续下标 $Nt-0.5$。令它等于 $q(N-1)$，三条轴分别得到

$$
q=Q\left(\frac{c_{\mathrm{src}}-D_{\min}}{D_{\max}-D_{\min}}\right),\qquad
t=\frac{q(N-1)+0.5}{N}
$$

当 $N=4$，逻辑位置 $0,1/3,2/3,1$ 落到 $0.125,0.375,0.625,0.875$。若省去校正，$1/3$ 对应下标 $5/6$，会掺入前一格。`GL_CLAMP_TO_EDGE` 限制边缘读取，无法修正内部间距。`sampler3D` 使用线性过滤，按三个轴的小数部分对八角点加权，再按 `uStrength` 混合原色和限幅后的查表色。

原生端绑定空 VAO，用 `gl_VertexID` 索引 $(-1,-1),(3,-1),(-1,3)$，无需 VBO。三个顶点的齐次分量均为 1，斜边 $x+y=2$ 穿过可见区域右上角。裁剪后，`vUv = 0.5 * (p[gl_VertexID] + 1.0)` 在可见范围覆盖单位方形。颜色附件保存编码值，原生端显式关闭 `GL_FRAMEBUFFER_SRGB`。

## 3. 多遍 FBO 与抗伪影顺序

[高光提取](../shaders/bloom_extract.frag) · [方向模糊](../shaders/bloom_blur.frag) · [共享合成](../shaders/post_composite.frag)

![底图与模糊分支汇合，再按顺序执行四步合成](assets/fbo_post_pipeline.png)

调色底图保留一份直接送入合成，另一份进入半宽半高的 Ping-Pong 缓冲。令 $S(a,b,x)$ 表示 `smoothstep(a,b,x)`，高光输入为 $H=cS(0.55,0.82,Y(c))$。从中心向外，权重依次为 0.227027、0.1945948、0.1216216、0.054054、0.016216。左右对称，累加后除以权重总和。

给定单位方向 $e$ 和步距 $s$，以下坐标以半分辨率纹素为单位。

$$
G_{e,s}(H)(p)=\frac{\sum_{i=-4}^{4}w_{\lvert i\rvert}H(p+ise)}{\sum_{i=-4}^{4}w_{\lvert i\rvert}}
$$

每轮水平读 Ping 写 Pong，垂直读 Pong 写 Ping。两轮步距分别为 1 和 2。单轮每个位置的采样数从 $9^2=81$ 降到 $9+9=18$，少 77.8%。中间写回与第二轮仍有成本。

1. **保色色阶和 Sobel 描边**。将色阶滑杆归一化为 $a$，令 $n=10-7a$、$z=nY(c)$。目标亮度为 $(\lfloor z\rfloor+0.25+S(0.55,0.85,\operatorname{fract}(z)))/n$。目标亮度上限为 1，除以 $\max(Y(c),10^{-4})$ 后缩放原 RGB，再按 $S(0,15,100a)$ 混合。Sobel 从调色底图取样，步长为短边除以 900 后钳至 1 至 3 像素，再按宽高归一化。描边量 $b$ 决定阈值 $T=0.38-0.27b$，墨线权重 $bS(T,T+0.18,\lVert\nabla Y\rVert)$ 将颜色混向 $(0.08,0.07,0.09)$。
2. **暖调 Bloom**。对模糊结果 $B$ 加权，叠加量为 $0.85\beta(1.05,0.98,0.92)\odot B$，其中 $\beta$ 为晕光强度。
3. **径向色散**。设 $d=uv-(0.5,0.5)$，$r^2=d\cdot d$，归一化色散量为 $h$。红蓝分别偏移 $\pm0.022hr^2d$。在中心和两侧都计算风格与晕光，取三处最大墨线权重 $m$。用 $1-S(0,0.5,m)$ 控制通道替换，减轻深色轮廓旁的红青边。
4. **暗角与透明度**。按宽高比修正距离 $\rho=\lVert(d_xW/H,d_y)\rVert$，颜色乘以 $1-0.72vS(0.32,0.95,\rho)$。$v$ 为归一化暗角量。Alpha 取原图中心采样位置的值。

## 4. AI Shader 沙盒与原生文件桥

[静态检查](../ai/shader_sandbox.py) · [生成接口](../ai/shader_lab.py) · [浏览器编译与修复](../frontend/src/components/shader_lab_panel.ts) · [原生包装器](../shaders/custom_fx_wrapper.frag)

`/api/ai/propose` 负责颜色与标准特效提案。`/api/ai/shader` 单独生成元数据与 GLSL。模型只提供下面这个入口及允许的辅助函数，宿主负责纹理、时间、参数和最终输出。

```glsl
vec3 applyCustomFx(sampler2D uTex, vec2 uv, vec2 texSize, float uTime, vec4 uParams)
```

后端按词法模式、括号配对与调用关系检查代码，拒绝递归、`while`、`do`、`discard` 和自定义 `main`。常量边界的递增循环每层最多 48 次，嵌套最多 2 层。沿调用路径展开后，每像素预算为 320 步、1,024 次调用。静态预算无法预测实际驱动耗时。

浏览器在替换当前效果前检查、编译和链接候选程序。在线候选失败时携带源码及最多 4,000 字符日志请求修复，最多两轮，修复请求禁用离线回退。浏览器通过后，原生程序仍须在本机驱动上重新编译。

[像素文件桥](../engine/rgba_bridge.cpp) · [渲染器](../engine/gl_renderer.cpp) · [Python 客户端](../app/engine_client.py)

| 字节偏移 | 内容 |
| --- | --- |
| 0–7 | ASCII 魔数 `ACRGBA01` |
| 8–11、12–15 | 宽、高，各为 32 位小端无符号整数 |
| 16–19 | 行跨度，严格等于宽度乘 4 |
| 20–23 | 格式值 1，直通 Alpha 的 RGBA8 |
| 24 起 | 自顶向下的像素行，总文件长度为 $24+4WH$ 字节 |

Worker 在隐藏窗口中请求 OpenGL 3.3 Core，按原图尺寸分配离屏附件。缺省或全零标准特效可走单遍查表路径。需要空间效果时执行多遍合成，自定义效果在标准效果之后执行。`glReadPixels` 读回 RGBA8，应用再编码成 PNG。PNG 无损保存这次读回的字节，不能逆转前面的色域裁剪或量化。

## 5. 定量基准与复现入口

[原始 JSON](../runtime/benchmark_results/benchmark_raw.json) · [五维报告](../runtime/benchmark_results/benchmark_report.md) · [计时脚本](../tools/benchmark/dim1_speedup.py) · [网格探针](../tools/benchmark/dim2_lut.py)

### 4K 耗时与网格密度

2026-11-18 归档使用 Windows ARM64、Mesa 软件光栅化、Debug Worker 和 `cinematic` 预设。4K 指 3840 × 2160。预热 1 次，正式计时 5 次。完整调用取正式测量均值，内部指标取收集到的 `render_readback_ms` 中位数，采集函数也在预热时执行。

| 4K 路径 | 耗时 | 与逐像素参考之比 |
| --- | ---: | ---: |
| float64 逐像素计算 | 11,112.1 ms | 1× |
| Worker 启动、上传、渲染、回读和文件交换 | 1,393.2 ms | 7.98× |
| 仅 OpenGL 渲染与回读 | 45.8 ms | 242.8× |

输入文件和 LUT 预先准备，最终 PNG 编码也在计时范围之外。比值按原始精度计算。这里同时改变了算法和执行路径，无法据此单独量出显卡的贡献。

在 $64^3$ 个均匀 RGB 探针上，以双精度逐点变换为参考。参考和三线性插值结果均量化到 8 位，再计算 PSNR 与 CIEDE2000。

| 网格 | 顶点数 | PSNR / dB | 平均 ΔE₀₀ | 烘焙 / ms | 原始 / KiB | Base64 / KiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 17³ | 4,913 | 53.572 | 0.1269 | 5.08 | 57.6 | 76.8 |
| 33³ | 35,937 | 60.069 | 0.0376 | 37.00 | 421.1 | 561.5 |
| 65³ | 274,625 | 67.706 | 0.0089 | 341.34 | 3,218.3 | 4,291.0 |

### 160 万像素双端对照

[双端记录第 5.7 节](AI_COLOR_WORKBENCH_TECHNICAL_OVERVIEW.md#57-静图后处理导出与-webgl2-像素对照) · [内置示例](../frontend/src/components/sample_scene.ts) · [原生测试](../tests/test_engine.py)

2026-12-07 单独对比 1600 × 1000 的 WebGL2 全图离屏 RGBA8 与 `/api/export/image` 结果。使用 `cinematic`、33³ LUT、强度 1、Bloom 1，色阶、描边、色散和暗角均为 100。第二组增加现场生成的 Bayer 函数，混合强度 1、时间 0。

| 条件 | RGB 平均绝对差（满量程 255） | 三通道差均 ≤ 2 的像素 | RGB 最大差 | Alpha 最大差 |
| --- | ---: | ---: | ---: | ---: |
| 标准五项 | 0.029261 | 99.856% | 24 | 0 |
| 再加 Bayer | 0.035805 | 99.937% | 91 | 0 |

![四阶 Bayer 调色板在临界点附近的输出](assets/bench_bayer_pixel_diff.png)

以左上角为原点，$(507,210)$ 在预览中为 $(139,172,15)$，导出为 $(48,98,48)$。阈值两侧选择了不同的绿色。调色板相邻两档的红分量 0.545 和 0.188 量化后相差 91。等间隔四级灰度的步长 85 不适用于该调色板。RGB 均差分母为 480 万个通道，合格比例分母为 160 万个像素，后者有 1,008 个像素超出 2 级。

### 如何复跑

按 [快速开始](../README.md#quickstart) 配置 Python 与原生 Worker，在仓库根目录执行。测评会更新 `runtime/benchmark_results/` 中的归档，建议在独立副本运行。

```powershell
.\.venv\Scripts\python.exe -m pip install matplotlib
.\.venv\Scripts\python.exe tools/run_benchmark.py --only dim1 dim2
```

去掉 `--only dim1 dim2` 可运行全部五维。在线意图测评需显式加 `--online` 并配置模型。另见 [插值比较](../tools/benchmark/dim3_interp.py)、[画质指标](../tools/benchmark/dim4_quality.py) 与 [意图解析](../tools/benchmark/dim5_ai.py)。

双端对照独立于五维脚本。复测时在两端固定同一份 GLSL 和参数，保存等大的预览与导出 PNG，按有符号整数相减。重新请求模型可能得到不同程序。以下片段可复核一对同名约定的图像。

```python
from PIL import Image
import numpy as np

def rgba(path):
    return np.asarray(Image.open(path).convert("RGBA"), dtype=np.int16)

a = rgba("bayer_webgl2_preview.png")
b = rgba("bayer_cpp_export.png")
assert a.shape == b.shape == (1000, 1600, 4)
diff = np.abs(a - b)
rgb = diff[..., :3]
print(rgb.mean(), rgb.max(), diff[..., 3].max())
print((rgb.max(axis=2) <= 2).mean(), a[210, 507], b[210, 507])
```
