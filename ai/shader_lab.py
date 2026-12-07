"""Shader 实验室的提案校验、离线模板与在线生成。"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
import uuid

from baker.params import strict_json_loads
from .deepseek import DeepSeekProvider, _ImageUnsupported, _Retryable, _thumbnail_url
from .prompts import format_image_stats
from .provider import AIConfig, AIError
from .shader_sandbox import MAX_CODE, validate_shader

MIX_THRESHOLD = 1e-4
LOGGER = logging.getLogger("uvicorn.error").getChild("shader")
_THINK = re.compile(r"^<think>.*?</think>\s*", re.IGNORECASE | re.DOTALL)
_FENCE = re.compile(r"^```(?:json)?[^\S\r\n]*\r?\n(.*?)\r?\n[ \t]*```$", re.IGNORECASE | re.DOTALL)
_BLOCKS = re.compile(
    r"^```json[ \t]*\r?\n(?P<metadata>.*?)\r?\n[ \t]*```\s*"
    r"```glsl[ \t]*\r?\n(?P<code>.*?)\r?\n[ \t]*```$",
    re.IGNORECASE | re.DOTALL,
)
SIGNATURE = "vec3 applyCustomFx(sampler2D uTex, vec2 uv, vec2 texSize, float uTime, vec4 uParams)"
SYSTEM = f"""你为 WebGL2 与 OpenGL 3.3 Core 生成图像后处理 GLSL。按顺序只输出两个 Markdown 代码块。
第一个以 ```json 开头，只放 name, description, uses_time, params。params 含 1~4 个参数，字段 index（0~3，唯一）、
label（中文）、min、max、default、value，建议量程 0~1。uses_time 是严格布尔值。
第二个以 ```glsl 开头，直接写多行 GLSL，只包含函数定义，入口必须为 {SIGNATURE}。
uv 为左上原点的图像坐标，texSize 为输入纹理宽高，uTime 是秒，uParams 为滑杆值。
需要像素坐标时用 uv * texSize，严禁 gl_FragCoord 和其他 gl_ 变量。
只允许局部变量，禁止顶层变量、预处理、main、discard、in/out、while、do、递归。
for 示例 for (int i = -6; i <= 6; i += 2) {{ ... }}。要求常量整数边界和花括号，每层最多 48 次，
最多两层，逐像素总循环步数最多 320。循环体禁止写回计数器。
安检会把循环内的每次函数调用（含 texture、数学函数及辅助函数）展开计数，每像素最多 1024 次。
使用 GLSL 330 Core 和 GLSL ES 300 共有语法。int 与 float 混算必须先显式转换，如 float(i)。
数组仅使用常量下标，动态查询用 if/else 选择常量；采样示例 texture(uTex, clamp(p, 0.0, 1.0)).rgb。
动态效果须实际使用 uTime 且标记 uses_time=true。源码至多 {MAX_CODE} 字符。
只使用底图纹理。光晕或星芒用少量固定方向采样，建议总共不超过 24 次纹理读取，避免嵌套采样。
复杂效果同样采用简洁近似，GLSL 以 40–80 行为目标，简单效果可更短。省略注释、推导和块外解释。"""

# 内置模板按同一个入口编译，RGBA 混合及透明度由双端共用的包装器负责。
PRESETS = {
    "crt": ("复古 CRT 电视", "桶形畸变结合扫描线、RGB 荧光格与边缘衰减。", ("曲率", "扫描线"), (.38, .55), False, """
    vec2 p = uv * 2.0 - 1.0;
    vec2 curved = 0.5 + 0.5 * p * (1.0 + 0.22 * uParams.x * dot(p, p));
    vec3 rgb = texture(uTex, clamp(curved, 0.0, 1.0)).rgb;
    float line = 1.0 - 0.45 * uParams.y * (0.5 + 0.5 * cos(curved.y * texSize.y * 2.1));
    float cell = mod(floor(uv.x * texSize.x), 3.0);
    vec3 phosphor = vec3(0.85) + 0.15 * (1.0 - step(0.5, abs(vec3(0.0, 1.0, 2.0) - cell)));
    float rim = 1.0 - smoothstep(0.61, 1.02, max(abs(p.x), abs(p.y)));
    return rgb * phosphor * line * mix(0.28, 1.0, rim);
"""),
    "kuwahara": ("Kuwahara 油画", "每像素采样 5×5 邻域，选亮度方差最小的象限保留轮廓。", ("笔触半径",), (.65,), False, """
    vec3 sums[4] = vec3[4](vec3(0.0), vec3(0.0), vec3(0.0), vec3(0.0));
    vec4 ys = vec4(0.0);
    vec4 squares = vec4(0.0);
    vec2 stepUv = mix(0.65, 4.0, uParams.x) / texSize;
    for (int y = -2; y <= 2; ++y) {
        for (int x = -2; x <= 2; ++x) {
            vec3 c = texture(uTex, clamp(uv + vec2(float(x), float(y)) * stepUv, 0.0, 1.0)).rgb;
            float l = dot(c, vec3(0.2126, 0.7152, 0.0722));
            if (x <= 0 && y <= 0) { sums[0] += c; ys.x += l; squares.x += l*l; }
            if (x >= 0 && y <= 0) { sums[1] += c; ys.y += l; squares.y += l*l; }
            if (x <= 0 && y >= 0) { sums[2] += c; ys.z += l; squares.z += l*l; }
            if (x >= 0 && y >= 0) { sums[3] += c; ys.w += l; squares.w += l*l; }
        }
    }
    vec4 variance = squares / 9.0 - (ys / 9.0) * (ys / 9.0);
    // 极小的方差差异按稳定的象限顺序处理。
    int best = 0;
    for (int q = 1; q < 4; ++q) {
        if (variance[q] < variance[best] - 0.000001) best = q;
    }
    return sums[best] / 9.0;
"""),
    "halftone": ("漫画半调网点", "旋转印刷网格，亮度控制每个墨点的半径。", ("网点尺寸", "墨色"), (.45, .7), False, """
    float cell = mix(4.0, 22.0, uParams.x);
    vec2 grid = mat2(0.8660254, 0.5, -0.5, 0.8660254) * (uv * texSize) / cell;
    vec3 c = texture(uTex, uv).rgb;
    float l = dot(c, vec3(0.2126, 0.7152, 0.0722));
    float radius = 0.65 * sqrt(max(0.0, 1.0 - l));
    float ink = 1.0 - smoothstep(radius - 0.045, radius + 0.045, length(fract(grid) - 0.5));
    vec3 paper = mix(vec3(0.97, 0.94, 0.86), c, 0.22);
    return mix(paper, mix(c * 0.35, vec3(0.10, 0.09, 0.13), uParams.y), ink);
"""),
    "thermal": ("红外热成像", "感知亮度映射为铁红伪彩色谱，并叠加等温轮廓。", ("增益", "等温线"), (.48, .25), False, """
    vec3 c = texture(uTex, uv).rgb;
    float heat = clamp(dot(c, vec3(0.2126, 0.7152, 0.0722)) * mix(0.65, 1.5, uParams.x), 0.0, 1.0);
    vec3 iron = mix(vec3(0.06, 0.0, 0.15), vec3(0.12, 0.18, 0.80), smoothstep(0.0, 0.27, heat));
    iron = mix(iron, vec3(0.91, 0.10, 0.12), smoothstep(0.24, 0.57, heat));
    iron = mix(iron, vec3(1.0, 0.79, 0.12), smoothstep(0.55, 0.83, heat));
    iron = mix(iron, vec3(1.0), smoothstep(0.81, 1.0, heat));
    return iron * (1.0 - 0.25 * uParams.y * (1.0 - smoothstep(0.0, 0.12, fract(heat * 12.0))));
"""),
    "glitch": ("VHS 故障", "分行抖动、RGB 水平错位与磁带噪点随时间变化。", ("行错位", "色偏"), (.6, .5), True, """
    float row = floor(uv.y * 53.0);
    float frame = mod(floor(uTime * 14.0), 251.0);
    float phase = fract((row + 7.0) * (frame + 3.0) * 0.173);
    vec2 shifted = uv + vec2((phase - 0.5) * step(0.72, phase) * 0.13 * uParams.x, 0.0);
    vec2 delta = vec2(0.002 + 0.009 * uParams.y, 0.0);
    vec3 c = texture(uTex, clamp(shifted, 0.0, 1.0)).rgb;
    c.r = texture(uTex, clamp(shifted + delta, 0.0, 1.0)).r;
    c.b = texture(uTex, clamp(shifted - delta, 0.0, 1.0)).b;
    vec2 pixel = floor(uv * texSize);
    float noise = fract(mod(pixel.x, 97.0) * 0.37 + mod(pixel.y, 67.0) * 0.41 + frame * 0.33);
    return c + (noise - 0.5) * 0.12 * uParams.x;
"""),
}

KEYWORDS = {
    "crt": ("crt", "显像管", "扫描线", "绿屏", "示波器", "复古电视"),
    "kuwahara": ("kuwahara", "桑原", "油画", "笔触", "梵高"),
    "halftone": ("halftone", "半调", "网点", "印刷", "漫画"),
    "thermal": ("thermal", "热成像", "红外", "铁红", "温度"),
    "glitch": ("glitch", "vhs", "故障", "磁带", "错位"),
}


def _number(value, low: float, high: float) -> float:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("Shader 参数须为有限数字")
    return float(max(low, min(high, value)))


def normalize_proposal(data: dict) -> dict:
    if not isinstance(data, dict):
        raise ValueError("Shader 提案须为对象")
    code = data.get("glsl_code")
    validate_shader(code)
    params = data.get("params")
    if not isinstance(params, list) or not 1 <= len(params) <= 4:
        raise ValueError("Shader 须提供 1–4 个参数")
    normalized = []
    indices = set()
    for param in params:
        index = param.get("index") if isinstance(param, dict) else None
        if type(index) is not int or not 0 <= index < 4 or index in indices:
            raise ValueError("Shader 参数 index 须在 0–3 且不得重复")
        indices.add(index)
        low = _number(param.get("min"), -10000, 10000)
        high = _number(param.get("max"), -10000, 10000)
        if low >= high:
            raise ValueError("Shader 参数范围须满足 min < max")
        default = _number(param.get("default"), low, high)
        label = param.get("label")
        if not isinstance(label, str) or not label.strip():
            raise ValueError("Shader 参数缺少名称")
        normalized.append(dict(index=index, label=label.strip()[:36], min=low, max=high,
                               default=default, value=_number(param.get("value", default), low, high)))
    name, desc, timed = (data.get(key) for key in ("name", "description", "uses_time"))
    if not isinstance(name, str) or not name.strip() or not isinstance(desc, str) or type(timed) is not bool:
        raise ValueError("Shader 提案缺少名称、说明或时间标志")
    return dict(name=name.strip()[:64], description=desc.strip()[:300], glsl_code=code,
                params=sorted(normalized, key=lambda param: param["index"]), uses_time=timed)


def normalize_export(data: dict | None) -> dict | None:
    if data is None:
        return None
    if not isinstance(data, dict) or type(data.get("enabled", True)) is not bool:
        raise ValueError("自定义 Shader 设置无效")
    if not data.get("enabled", True):
        return None
    mix = _number(data.get("mix", 0), 0, 1)
    if mix <= MIX_THRESHOLD:
        return None
    code = data.get("glsl_code")
    validate_shader(code)
    values = data.get("params", [])
    if not isinstance(values, list) or len(values) > 4:
        raise ValueError("自定义 Shader 最多支持四个参数值")
    params = [_number(value, -10000, 10000) for value in values]
    return dict(glsl_code=code, mix=mix, time=_number(data.get("time", 0), 0, 86400),
                params=params + [0.0] * (4 - len(params)))


def offline_shader(intent: str, preset_id: str | None = None, reason: str = "") -> dict:
    if preset_id is not None and preset_id not in PRESETS:
        raise ValueError("Shader 模板不存在")
    selected = preset_id or next(
        (key for key, words in KEYWORDS.items() if any(word in intent.lower() for word in words)), None,
    )
    if selected is None:
        raise AIError("SHADER_OFFLINE", "当前为离线模式，未匹配到对应的内置模板")
    name, description, labels, values, uses_time, body = PRESETS[selected]
    return {**normalize_proposal(dict(
        name=name, description=description, glsl_code=SIGNATURE + " {" + body + "}\n",
        params=[dict(index=i, label=label, min=0.0, max=1.0, default=value, value=value)
                for i, (label, value) in enumerate(zip(labels, values))],
        uses_time=uses_time,
    )), "source": "offline_preset", "provider": "offline",
        "preset_id": selected, "fallback_reason": reason}


def _parse_reply(raw: str) -> dict:
    text = raw.strip().lstrip("\ufeff").lstrip()
    while text.lower().startswith("<think>"):
        block = _THINK.match(text)
        if block is None:
            raise AIError("SHADER_JSON", "模型的 <think> 标签未闭合")
        text = text[block.end():]
    blocks = _BLOCKS.fullmatch(text)
    fenced = _FENCE.fullmatch(text) if blocks is None else None
    try:
        if blocks:
            data = strict_json_loads(blocks["metadata"])
            if not isinstance(data, dict) or "glsl_code" in data:
                raise ValueError("元数据须为 JSON 对象，GLSL 源码只放在第二个代码块")
            data["glsl_code"] = blocks["code"]
        else:
            data = strict_json_loads(fenced[1] if fenced else text)
    except (ValueError, RecursionError) as exc:
        raise AIError("SHADER_JSON", str(exc)[:300]) from exc
    try:
        return normalize_proposal(data)
    except (ValueError, TypeError, OverflowError) as exc:
        raise AIError("SHADER_VALIDATION", str(exc)[:300]) from exc


def generate_shader(config: AIConfig, intent: str, *, current_code=None, compile_error=None,
                    image_stats=None, image_data_url=None, transport=None) -> dict:
    return asyncio.run(_generate_shader(config, intent, current_code=current_code, compile_error=compile_error,
                                        image_stats=image_stats, image_data_url=image_data_url, transport=transport))


async def _generate_shader(config: AIConfig, intent: str, *, current_code, compile_error,
                           image_stats, image_data_url, transport) -> dict:
    """输出校验失败时在同一请求时限内尝试修复一次。"""
    if not config.configured:
        raise AIError("AI_AUTH", "在线 Shader 服务未配置")
    client = DeepSeekProvider(config, transport)
    stats = format_image_stats(image_stats)
    prompt = "用户意图：" + intent[:1200]
    if stats:
        prompt += "\n原图统计：" + stats
    if current_code:
        prompt += "\n当前 GLSL（修改或修复时参考。若用户要求全新效果，按新意图生成）：\n" + current_code[:MAX_CODE]
    if compile_error:
        prompt += "\n修复下列 WebGL2 编译或链接错误，保留效果与参数语义：\n" + compile_error[:4000]
    image = _thumbnail_url(image_data_url) if config.multimodal else None
    started = time.monotonic()
    deadline = started + config.shader_timeout_seconds
    request_id = uuid.uuid4().hex[:10]
    repair = []
    validation_problem = ""
    stage = "compile_repair" if compile_error else "generate"
    LOGGER.info("shader id=%s stage=%s model=%s proxy=%s vision=%s timeout_s=%g",
                request_id, stage, config.effective_shader_model, config.trust_env_proxy, bool(image), config.shader_timeout_seconds)
    while True:
        user = prompt if not image else [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": image}},
        ]
        messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}, *repair]
        remaining = deadline - time.monotonic()
        if remaining <= 0.1:
            raise AIError("SHADER_TIMEOUT", f"Shader 请求总时限 {config.shader_timeout_seconds:g}s 已到")
        raw = ""
        try:
            raw = await client.post_shader(messages, remaining, request_id, bool(image))
            proposal = _parse_reply(raw)
        except _ImageUnsupported:
            image = None
            LOGGER.info("shader id=%s stage=%s vision_rejected elapsed_s=%.2f",
                        request_id, stage, time.monotonic() - started)
            continue
        except (AIError, _Retryable) as exc:
            LOGGER.warning("shader id=%s stage=%s elapsed_s=%.2f code=%s repair=%s detail=%s",
                           request_id, stage, time.monotonic() - started, exc.code, bool(repair), exc.message)
            if exc.code not in ("SHADER_JSON", "SHADER_VALIDATION") or repair:
                detail = exc.message
                if validation_problem and exc.code not in ("SHADER_JSON", "SHADER_VALIDATION"):
                    detail += f"。上次输出校验失败：{validation_problem}"
                raise AIError(exc.code, detail) from exc
            validation_problem = exc.message
            if raw:
                repair.append({"role": "assistant", "content": raw[:12000]})
            repair.append({"role": "user", "content": f"请修复本地校验错误并返回完整的 json 和 glsl 两个代码块：{exc}"})
            continue
        LOGGER.info("shader id=%s stage=%s elapsed_s=%.2f status=ok validation_repairs=%d",
                    request_id, stage, time.monotonic() - started, int(bool(repair)))
        return {**proposal, "source": "online", "provider": config.provider, "model": config.effective_shader_model,
                "validation_repairs": int(bool(repair)),
                "image_context": "vision" if image else "stats" if stats else None}
