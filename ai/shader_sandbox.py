"""校验浏览器与原生端共同接受的纯函数 GLSL 子集。"""

import re

MAX_CODE = 8192
_COMMENTS = re.compile(r"/\*[\s\S]*?\*/|//[^\r\n]*")
_ENTRY = "vec3 applyCustomFx(sampler2D uTex, vec2 uv, vec2 texSize, float uTime, vec4 uParams)"
_TOKENS = re.compile(r"\w+|[^\s]", re.ASCII)
_FUNC = re.compile(r"\s*(\w+)\s+(\w+)\s*\(([^()]*)\)\s*\{", re.ASCII)
_FOR = re.compile(
    r"\bfor\s*\(\s*int\s+(\w+)\s*=\s*(-?(?:0|[1-9]\d{0,3}))\s*;\s*(\w+)\s*(<=|<)\s*(-?(?:0|[1-9]\d{0,3}))"
    r"\s*;\s*(?:(\w+)\s*\+\+|\+\+\s*(\w+)|(\w+)\s*\+=\s*([1-9]\d{0,3}))\s*\)\s*\{", re.ASCII,
)
_FOR_TOKEN = re.compile(r"\bfor\b")
_CALL = re.compile(r"\b([A-Za-z_][A-Za-z_0-9]*)\s*\(")
_FORBIDDEN = re.compile(
    r"[#\\]|/\*|\b(?:main|discard|uniform|in|out|inout|layout|while|do|gl_\w+"
    r"|modf|frexp|uaddCarry|usubBorrow|umulExtended|imulExtended)\b",
    re.ASCII,
)


def _close_brace(source: str, opening: int) -> int:
    depth = 0
    for match in re.finditer(r"[{}]", source[opening:]):
        depth += 1 if match[0] == "{" else -1
        if not depth:
            return opening + match.start()
    raise ValueError("GLSL 花括号未闭合")


def validate_shader(code: str) -> None:
    """拒绝隐式循环、调用环和会写回循环计数器的操作。"""
    if not isinstance(code, str) or not code.strip() or len(code) > MAX_CODE:
        raise ValueError("GLSL 源码须为 1–8192 个字符")
    source = _COMMENTS.sub(" ", code).strip(" \t\r\n")
    if re.search(r"[^\x20-\x7e\t\r\n]", source):
        raise ValueError("GLSL 标识符与语法须使用 ASCII，注释可用中文")
    banned = _FORBIDDEN.search(source)
    if banned:
        raise ValueError(f"GLSL 不允许使用 {banned[0]}")

    bodies = {}
    cursor = 0
    while cursor < len(source):
        match = _FUNC.match(source, cursor)
        if not match:
            raise ValueError("GLSL 顶层只允许函数定义")
        kind, name, args = match.groups()
        if name in bodies:
            raise ValueError(f"GLSL 不允许重载或重复定义 {name}")
        if name == "applyCustomFx" and _TOKENS.findall(f"{kind} {name}({args})") != _TOKENS.findall(_ENTRY):
            raise ValueError("GLSL 入口签名必须为 " + _ENTRY)
        end = _close_brace(source, match.end() - 1)
        bodies[name] = source[match.end():end]
        cursor = end + 1
    if "applyCustomFx" not in bodies:
        raise ValueError("GLSL 缺少 applyCustomFx 入口")

    loops = {}
    for name, body in bodies.items():
        spans = []
        for token in _FOR_TOKEN.finditer(body):
            loop = _FOR.match(body, token.start())
            if not loop:
                raise ValueError("for 只允许带花括号的常量整数递增循环")
            counter, start, condition, op, stop, postfix, prefix, increment, step = loop.groups()
            stride = int(step or 1)
            distance = int(stop) - int(start) + (op == "<=")
            count = max(0, (distance + stride - 1) // stride)
            if counter != condition or counter != (postfix or prefix or increment) or count > 48:
                raise ValueError("for 循环须使用同一计数器，最多执行 48 次")
            end = _close_brace(body, loop.end() - 1)
            block = body[loop.end():end]
            if re.search(
                rf"(?<![.\w]){counter}\b[\s)]*(?:\+\+|--|(?:[+\-*/%&|^]|<<|>>)=|=(?!=))"
                rf"|(?:\+\+|--)[\s(]*{counter}\b", block,
            ):
                raise ValueError("for 循环体不得修改计数器")
            spans.append((loop.start(), loop.end(), end, count))
        loops[name] = spans

    # 展开自定义函数的调用成本，跨函数嵌套也计入同一个逐像素预算。
    memo = {}

    def cost(name: str, chain: tuple[str, ...] = (), inherited_depth: int = 0) -> tuple[int, int]:
        if name in chain:
            raise ValueError("GLSL 不允许递归")
        key = name, inherited_depth
        if key in memo:
            return memo[key]
        spans = loops[name]

        def context(position: int) -> tuple[int, int]:
            multiplier = 1
            depth = inherited_depth
            for _, start, end, count in spans:
                if start <= position < end:
                    depth += 1
                    multiplier *= count
            if depth > 2:
                raise ValueError("for 循环嵌套最多两层")
            return multiplier, depth

        total = 0
        calls = 0
        for start, _, _, count in spans:
            multiplier, depth = context(start)
            if depth == 2:
                raise ValueError("for 循环嵌套最多两层")
            total += multiplier * count
        for call in _CALL.finditer(bodies[name]):
            multiplier, depth = context(call.start())
            calls += multiplier
            if call[1] in bodies:
                steps, nested_calls = cost(call[1], (*chain, name), depth)
                total += multiplier * steps
                calls += multiplier * nested_calls
        if total > 320:
            raise ValueError("for 循环的逐像素预算最多 320 步")
        if calls > 1024:
            raise ValueError("GLSL 的逐像素函数调用预算最多 1024 次")
        memo[key] = (total, calls)
        return memo[key]

    for name in bodies:
        cost(name)
