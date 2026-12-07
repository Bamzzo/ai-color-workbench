import type { GlViewport, ShaderCompileResult } from "../core/gl_viewport";
import { api, type CustomShaderExport, type ShaderProposal, type ShaderStatus } from "../services/api_client";

const PRESETS = [
  ["crt", "CRT 电视"], ["kuwahara", "Kuwahara 油画"], ["halftone", "半调网点"],
  ["thermal", "红外热成像"], ["glitch", "VHS 故障"],
] as const;

export function buildShaderLabPanel(container: HTMLElement, viewport: GlViewport,
                                    onActiveChange: (name: string) => void, service: () => ShaderStatus) {
  const panel = document.createElement("details");
  panel.className = "param-group shader-lab";
  panel.innerHTML = `
    <summary>AI Shader 实验室（动态 GLSL）</summary>
    <div class="shader-lab-body">
      <textarea aria-label="Shader 效果描述" maxlength="1200" rows="2"
        placeholder="例如：90 年代绿屏 CRT 示波器，带细扫描线"></textarea>
      <label class="shader-actions"><input type="checkbox" class="shader-vision"> 附带原图视觉分析（更懂构图，但耗时较长）</label>
      <div class="shader-actions">
        <button type="button" class="btn btn-primary shader-generate">生成 Shader</button>
        <button type="button" class="btn shader-cancel" hidden>取消本次请求</button>
      </div>
      <progress class="shader-progress" aria-label="Shader 生成进度" hidden></progress>
      <div class="shader-presets" aria-label="Shader 模板"></div>
      <p class="shader-status" role="status">等待生成或载入模板</p>
      <div class="shader-diagnostic" role="alert" hidden>
        <p></p>
        <div class="shader-actions">
          <button type="button" class="btn shader-retry">重试</button>
          <span>也可以从上方改用离线模板。</span>
        </div>
      </div>
      <div class="shader-controls" hidden>
        <p class="shader-description"></p>
        <div class="shader-actions">
          <label><input type="checkbox" class="shader-enabled"> 启用</label>
          <button type="button" class="btn shader-freeze" aria-pressed="false" hidden>冻结当前帧时间</button>
          <button type="button" class="btn shader-clear">清除</button>
        </div>
        <label class="ta-row shader-range">混合强度<input class="shader-mix" type="range" min="0" max="100" value="100"><output>100%</output></label>
        <div class="shader-params"></div>
      </div>
      <details class="shader-editor">
        <summary>查看 / 手改 GLSL 源码</summary>
        <textarea aria-label="GLSL 源码" rows="12" maxlength="8192" spellcheck="false"></textarea>
        <button type="button" class="btn shader-compile">重新编译应用</button>
        <pre class="shader-log" aria-live="polite" hidden></pre>
      </details>
    </div>`;
  container.append(panel);
  const intent = panel.querySelector<HTMLTextAreaElement>('textarea[aria-label="Shader 效果描述"]')!;
  const editor = panel.querySelector<HTMLTextAreaElement>('textarea[aria-label="GLSL 源码"]')!;
  const vision = panel.querySelector<HTMLInputElement>(".shader-vision")!;
  const generate = panel.querySelector<HTMLButtonElement>(".shader-generate")!;
  const cancel = panel.querySelector<HTMLButtonElement>(".shader-cancel")!;
  const progress = panel.querySelector<HTMLProgressElement>(".shader-progress")!;
  const diagnostic = panel.querySelector<HTMLElement>(".shader-diagnostic")!;
  const diagnosticText = diagnostic.querySelector("p")!;
  const retry = panel.querySelector<HTMLButtonElement>(".shader-retry")!;
  const presetList = panel.querySelector(".shader-presets")!;
  const status = panel.querySelector<HTMLElement>(".shader-status")!;
  const description = panel.querySelector<HTMLElement>(".shader-description")!;
  const enabled = panel.querySelector<HTMLInputElement>(".shader-enabled")!;
  const mix = panel.querySelector<HTMLInputElement>(".shader-mix")!;
  const mixValue = panel.querySelector<HTMLOutputElement>(".shader-range output")!;
  const freeze = panel.querySelector<HTMLButtonElement>(".shader-freeze")!;
  const log = panel.querySelector<HTMLElement>(".shader-log")!;
  const controls = panel.querySelector<HTMLElement>(".shader-controls")!;
  const params = panel.querySelector<HTMLElement>(".shader-params")!;
  let proposal: ShaderProposal | null = null;
  let frozen = false;
  let activeRequest: AbortController | null = null;
  let timer: number | undefined;
  let lastPreset: string | undefined;
  let values: CustomShaderExport["params"] = [0, 0, 0, 0];

  function message(text: string, kind = ""): void {
    status.textContent = text;
    status.dataset.kind = kind;
  }

  function setLog(text: string): void {
    log.textContent = text;
    log.hidden = !text;
  }

  function syncUniforms(): void {
    mixValue.textContent = mix.value + "%";
    freeze.textContent = frozen ? "继续动画" : "冻结当前帧时间";
    freeze.setAttribute("aria-pressed", String(frozen));
    viewport.setCustomUniforms(enabled.checked, mix.valueAsNumber / 100, [...values],
      proposal?.uses_time ?? false, frozen);
    onActiveChange(enabled.checked && mix.valueAsNumber > 0 ? proposal?.name ?? "" : "");
  }

  function showProposal(next: ShaderProposal): void {
    proposal = next;
    editor.value = next.glsl_code;
    description.textContent = next.name + " · " + next.description;
    controls.hidden = false;
    freeze.hidden = !next.uses_time;
    frozen = false;
    enabled.checked = true;
    values = [0, 0, 0, 0];
    params.replaceChildren();
    // 只更新 uniform，滑动参数不会触发 LUT 烘焙或 GLSL 重编译。
    for (const parameter of next.params) {
      const { index, label, min, max, value } = parameter;
      const row = document.createElement("label");
      row.className = "ta-row shader-range";
      const input = document.createElement("input");
      input.type = "range";
      input.min = String(min);
      input.max = String(max);
      input.step = "any";
      input.value = String(value);
      const output = document.createElement("output");
      const update = () => {
        values[index] = input.valueAsNumber;
        output.textContent = String(Number(input.valueAsNumber.toPrecision(4)));
        syncUniforms();
      };
      row.addEventListener("dblclick", () => {
        input.value = String(parameter.default);
        update();
      });
      input.addEventListener("input", update);
      row.append(label, input, output);
      params.append(row);
      values[index] = input.valueAsNumber;
      output.textContent = String(Number(input.valueAsNumber.toPrecision(4)));
    }
    syncUniforms();
  }

  function reportCompile(result: Exclude<ShaderCompileResult, { ok: true }>): void {
    const stage = { sandbox: "静态安检", compile: "GLSL 编译", link: "GLSL 链接" }[result.phase];
    message(stage + "失败" + (proposal ? " · 保留上次通过的 Shader" : ""), "error");
    setLog(result.errorLog);
    panel.querySelector<HTMLDetailsElement>(".shader-editor")!.open = true;
  }

  function cancelRequest(): void {
    activeRequest?.abort();
    activeRequest = null;
    window.clearInterval(timer);
    generate.disabled = false;
    generate.textContent = "生成 Shader";
    cancel.hidden = progress.hidden = true;
  }

  function showFailure(reason: string): void {
    message(proposal ? "请求未完成 · 已保留当前 Shader" : "请求未完成", "error");
    diagnosticText.textContent = reason;
    diagnostic.hidden = false;
  }

  async function requestShader(presetId?: string): Promise<void> {
    const text = intent.value.trim();
    if (!presetId && !text) {
      message("请输入 Shader 效果描述", "error");
      return;
    }
    cancelRequest();
    lastPreset = presetId;
    const controller = new AbortController();
    activeRequest = controller;
    generate.disabled = true;
    cancel.hidden = progress.hidden = false;
    diagnostic.hidden = true;
    const started = performance.now();
    const elapsed = () => (performance.now() - started) / 1000;
    const updateTimer = () => { generate.textContent = `生成中…（已耗时 ${Math.floor(elapsed())}s）`; };
    updateTimer();
    timer = window.setInterval(updateTimer, 250);
    const { model, timeout_seconds } = service();
    message(presetId ? "正在载入模板…" : `正在请求 ${model || "离线模板匹配"} 编写 GLSL…`);
    setLog("");
    try {
      const image = presetId ? null : viewport.captureAiContext(vision.checked);
      const payload = { intent: text, image_stats: image?.imageStats ?? undefined,
        image_data_url: image?.imageDataUrl ?? undefined };
      let next = await api.aiShader({
        ...payload, preset_id: presetId, current_code: presetId ? undefined : proposal?.glsl_code,
      }, controller.signal, timeout_seconds);
      let validationRepairs = 0;
      for (let repairs = 0; ; repairs++) {
        // 清除或较新的请求可以使旧结果失效，失效的回包不会替换画布。
        if (activeRequest !== controller) return;
        if (next.source === "error") {
          showFailure((repairs ? "[GLSL编译修复失败] " : "") + next.fallback_reason);
          return;
        }
        validationRepairs += next.validation_repairs ?? 0;
        message("静态安检与 WebGL2 编译中…");
        await new Promise<void>(resolve => setTimeout(resolve, 0));
        if (activeRequest !== controller) return;
        const result = viewport.setCustomShader(next.glsl_code);
        if (result.ok) {
          showProposal(next);
          const source = next.source === "online"
            ? [next.model || next.provider, next.image_context === "vision" ? "视觉" : ""].filter(Boolean).join(" · ")
            : next.fallback_reason || "离线模板";
          const repairStatus = [repairs ? `编译修复 ${repairs} 轮` : "",
            validationRepairs ? `输出校验修复 ${validationRepairs} 轮` : ""].filter(Boolean);
          message(["GLSL 编译通过", source, ...repairStatus, `${elapsed().toFixed(1)} 秒`].join(" · "), "ok");
          setLog("");
          return;
        }
        editor.value = next.glsl_code;
        if (next.source !== "online" || repairs === 2) {
          reportCompile(result);
          showFailure((repairs ? "[GLSL编译修复失败] " : "[GLSL校验失败] ") + result.errorLog);
          return;
        }
        setLog(result.errorLog);
        message(`检测到 GLSL 错误，正在自动修复 (${repairs + 1}/2)…`);
        next = await api.aiShader({ ...payload, current_code: next.glsl_code,
          compile_error: result.errorLog.slice(0, 4000), allow_offline_fallback: false }, controller.signal, timeout_seconds);
      }
    } catch (error) {
      if (activeRequest === controller && !controller.signal.aborted) {
        showFailure("[请求失败] " + (error as Error).message);
      }
    } finally {
      if (activeRequest === controller) cancelRequest();
    }
  }

  function clear(): void {
    cancelRequest();
    viewport.setCustomShader(null);
    proposal = null;
    enabled.checked = false;
    mix.value = "100";
    frozen = false;
    editor.value = "";
    controls.hidden = true;
    diagnostic.hidden = true;
    setLog("");
    message("等待生成或载入模板");
    onActiveChange("");
  }

  for (const [id, label] of PRESETS) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn";
    button.textContent = label;
    button.addEventListener("click", () => void requestShader(id));
    presetList.append(button);
  }
  for (const field of [intent, editor]) {
    field.addEventListener("keydown", event => {
      if (event.ctrlKey && /^[zy]$/i.test(event.key)) event.stopPropagation();
    });
  }
  generate.addEventListener("click", () => void requestShader());
  cancel.addEventListener("click", () => {
    cancelRequest();
    message(proposal ? "已取消 · 保留当前 Shader" : "已取消");
  });
  retry.addEventListener("click", () => void requestShader(lastPreset));
  panel.querySelector(".shader-clear")!.addEventListener("click", clear);
  mix.addEventListener("input", syncUniforms);
  enabled.addEventListener("change", syncUniforms);
  freeze.addEventListener("click", () => { frozen = !frozen; syncUniforms(); });
  panel.querySelector(".shader-compile")!.addEventListener("click", () => {
    cancelRequest();
    diagnostic.hidden = true;
    const code = editor.value;
    const result = viewport.setCustomShader(code);
    if (!result.ok) {
      reportCompile(result);
      return;
    }
    const usesTime = /\buTime\b/.test(code.replace(/\/\*[\s\S]*?\*\/|\/\/[^\r\n]*|\bfloat\s+uTime\b/g, ""));
    if (proposal) {
      proposal = { ...proposal, glsl_code: code, uses_time: usesTime };
      freeze.hidden = !usesTime;
      enabled.checked = true;
      syncUniforms();
    } else {
      showProposal({ name: "手动 Shader", description: "使用当前编辑的 GLSL。", glsl_code: code,
        params: ([0, 1, 2, 3] as const).map(index => ({
          index, label: "参数 " + "xyzw"[index], min: 0, max: 1, default: 0, value: 0,
        })), uses_time: usesTime, provider: "", source: "manual" });
    }
    setLog("");
    message("GLSL 编译通过 · 实时生效", "ok");
  });

  return {
    clear,
    focus(): void {
      panel.open = true;
      panel.scrollIntoView({ block: "nearest" });
      intent.focus({ preventScroll: true });
    },
    generate(text: string): void {
      intent.value = text.slice(0, intent.maxLength);
      void requestShader();
    },
    exportSnapshot(): CustomShaderExport | undefined {
      if (!proposal || !enabled.checked || mix.valueAsNumber === 0) return undefined;
      return { enabled: true, glsl_code: proposal.glsl_code, params: [...values],
        mix: mix.valueAsNumber / 100, time: viewport.renderedCustomTime };
    },
  };
}
