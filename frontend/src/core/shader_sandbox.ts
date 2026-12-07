// 保持与 ai/shader_sandbox.py 一致。扫描只做结构与成本检查，类型检查由驱动完成。
const ENTRY = "vec3 applyCustomFx(sampler2D uTex, vec2 uv, vec2 texSize, float uTime, vec4 uParams)";
const tokens = (source: string) => source.match(/\w+|[^\s]/g)?.join(" ");
const FOR = /^for\s*\(\s*int\s+(\w+)\s*=\s*(-?(?:0|[1-9]\d{0,3}))\s*;\s*(\w+)\s*(<=|<)\s*(-?(?:0|[1-9]\d{0,3}))\s*;\s*(?:(\w+)\s*\+\+|\+\+\s*(\w+)|(\w+)\s*\+=\s*([1-9]\d{0,3}))\s*\)\s*\{/;
const FORBIDDEN = /[#\\]|\/\*|\b(?:main|discard|uniform|in|out|inout|layout|while|do|gl_\w+|modf|frexp|uaddCarry|usubBorrow|umulExtended|imulExtended)\b/;

function closingBrace(source: string, opening: number): number {
  let depth = 0;
  for (let index = opening; index < source.length; index++) {
    if (source[index] === "{") depth++;
    if (source[index] === "}" && --depth === 0) return index;
  }
  throw new Error("GLSL 花括号未闭合");
}

export function validateShader(code: string): void {
  if (!code.trim() || [...code].length > 8192) throw new Error("GLSL 源码须为 1–8192 个字符");
  const source = code.replace(/\/\*[\s\S]*?\*\/|\/\/[^\r\n]*/g, " ").replace(/^[ \t\r\n]+|[ \t\r\n]+$/g, "");
  if (/[^\x20-\x7e\t\r\n]/.test(source)) throw new Error("GLSL 标识符与语法须使用 ASCII，注释可用中文");
  const banned = source.match(FORBIDDEN);
  if (banned) throw new Error("GLSL 不允许使用 " + banned[0]);
  const bodies = new Map<string, string>();
  let cursor = 0;
  while (cursor < source.length) {
    const match = source.slice(cursor).match(/^\s*(\w+)\s+(\w+)\s*\(([^()]*)\)\s*\{/);
    if (!match) throw new Error("GLSL 顶层只允许函数定义");
    const [header, kind, name, args] = match;
    if (bodies.has(name)) throw new Error("GLSL 不允许重载或重复定义 " + name);
    if (name === "applyCustomFx" && tokens(kind + " " + name + "(" + args + ")") !== tokens(ENTRY)) {
      throw new Error("GLSL 入口签名必须为 " + ENTRY);
    }
    const start = cursor + header.length;
    cursor = closingBrace(source, start - 1) + 1;
    bodies.set(name, source.slice(start, cursor - 1));
  }
  if (!bodies.has("applyCustomFx")) throw new Error("GLSL 缺少 applyCustomFx 入口");

  const loops = new Map([...bodies].map(([name, body]) => [name, [...body.matchAll(/\bfor\b/g)].map(token => {
    const header = token.index;
    const match = body.slice(header).match(FOR);
    if (!match) throw new Error("for 只允许带花括号的常量整数递增循环");
    const [text, counter, first, condition, op, stop, postfix, prefix, increment, step] = match;
    const distance = Number(stop) - Number(first) + Number(op === "<=");
    const count = Math.max(0, Math.ceil(distance / Number(step ?? 1)));
    if (counter !== condition || counter !== (postfix || prefix || increment) || count > 48) {
      throw new Error("for 循环须使用同一计数器，最多执行 48 次");
    }
    const start = header + text.length;
    const end = closingBrace(body, start - 1);
    const write = new RegExp("(?<![.\\w])" + counter + "\\b[\\s)]*(?:\\+\\+|--|(?:[+\\-*/%&|^]|<<|>>)=|=(?!=))|(?:\\+\\+|--)[\\s(]*" + counter + "\\b");
    if (write.test(body.slice(start, end))) throw new Error("for 循环体不得修改计数器");
    return { header, start, end, count };
  })]));

  // 把辅助函数中的循环展开计入调用位置，以最坏情况估算逐像素成本。
  const memo = new Map<string, { total: number; calls: number }>();
  function cost(name: string, chain: string[], inheritedDepth: number): { total: number; calls: number } {
    if (chain.includes(name)) throw new Error("GLSL 不允许递归");
    const key = name + ":" + inheritedDepth;
    const cached = memo.get(key);
    if (cached !== undefined) return cached;
    const spans = loops.get(name)!;
    const context = (position: number) => {
      let multiplier = 1;
      let depth = inheritedDepth;
      for (const loop of spans) {
        if (loop.start <= position && position < loop.end) {
          depth++;
          multiplier *= loop.count;
        }
      }
      if (depth > 2) throw new Error("for 循环嵌套最多两层");
      return { multiplier, depth };
    };
    let total = 0;
    let calls = 0;
    for (const loop of spans) {
      const { multiplier, depth } = context(loop.header);
      if (depth === 2) throw new Error("for 循环嵌套最多两层");
      total += multiplier * loop.count;
    }
    for (const call of bodies.get(name)!.matchAll(/\b([A-Za-z_][A-Za-z_0-9]*)\s*\(/g)) {
      const { multiplier, depth } = context(call.index);
      calls += multiplier;
      if (bodies.has(call[1])) {
        const nested = cost(call[1], [...chain, name], depth);
        total += multiplier * nested.total;
        calls += multiplier * nested.calls;
      }
    }
    if (total > 320) throw new Error("for 循环的逐像素预算最多 320 步");
    if (calls > 1024) throw new Error("GLSL 的逐像素函数调用预算最多 1024 次");
    const usage = { total, calls };
    memo.set(key, usage);
    return usage;
  }
  for (const name of bodies.keys()) cost(name, [], 0);
}
