import type { LutSnapshot } from "../components/color_probe";

type Axis = "r" | "g" | "b";
type Layout = "grid" | "strip";
type Texel = { slice: number; column: number; row: number };
const GRID_GAP = 8;

export class LutAtlasView {
  readonly canvas = document.createElement("canvas");
  private readonly bitmap = document.createElement("canvas");
  private readonly readout = document.createElement("output");
  private readonly context: CanvasRenderingContext2D;
  private lut: LutSnapshot | null = null;
  private axis: Axis = "b";
  private layout: Layout = "grid";
  private active = false;
  private columns = 1;
  private pitch = 1;
  private zoom = 1;
  private panX = 0;
  private panY = 0;
  private locked: Texel | null = null;
  private hovered: Texel | null = null;
  private pointer = { x: 0, y: 0 };

  constructor(container: HTMLElement) {
    this.canvas.className = "viewport-canvas atlas-canvas";
    this.canvas.setAttribute("aria-label", "3D LUT 纹理切片图集");
    this.canvas.hidden = true;
    this.context = this.canvas.getContext("2d")!;
    this.readout.className = "atlas-probe";
    this.readout.hidden = true;
    container.append(this.canvas, this.readout);
    new ResizeObserver(() => this.paint()).observe(container);
    this.bindInteraction();
  }

  setLut(lut: LutSnapshot): void {
    const resized = lut.size !== this.lut?.size;
    this.lut = lut;
    if (resized) this.fit();
    if (this.active) this.rebuild();
  }

  setActive(active: boolean): void {
    if (active === this.active) return;
    this.active = active;
    this.canvas.hidden = !active;
    if (active) this.rebuild();
    else this.readout.hidden = true;
  }

  setPresentation(axis: Axis, layout: Layout): void {
    this.axis = axis;
    this.layout = layout;
    this.fit();
    if (this.active) this.rebuild();
  }

  private coordinates(slice: number, column: number, row: number): [number, number, number] {
    const v = this.lut!.size - 1 - row;
    if (this.axis === "r") return [slice, column, v];
    if (this.axis === "g") return [column, slice, v];
    return [column, v, slice];
  }

  private lutIndex(r: number, g: number, b: number): number {
    const n = this.lut!.size;
    return (b * n * n + g * n + r) * 3;
  }

  private origin(slice: number): [number, number] {
    return [(slice % this.columns) * this.pitch, Math.floor(slice / this.columns) * this.pitch];
  }

  private rebuild(): void {
    if (!this.lut) {
      this.paint();
      return;
    }
    const { size, samples } = this.lut;
    const gap = this.layout === "grid" ? GRID_GAP : 0;
    this.columns = this.layout === "grid" ? Math.ceil(Math.sqrt(size)) : size;
    this.pitch = size + gap;
    this.bitmap.width = this.columns * this.pitch - gap;
    this.bitmap.height = Math.ceil(size / this.columns) * this.pitch - gap;
    const ctx = this.bitmap.getContext("2d")!;
    const tile = ctx.createImageData(size, size);
    for (let slice = 0; slice < size; slice++) {
      for (let row = 0; row < size; row++) {
        for (let col = 0; col < size; col++) {
          const index = this.lutIndex(...this.coordinates(slice, col, row));
          const offset = (row * size + col) * 4;
          tile.data[offset] = samples[index] * 255;
          tile.data[offset + 1] = samples[index + 1] * 255;
          tile.data[offset + 2] = samples[index + 2] * 255;
          tile.data[offset + 3] = 255;
        }
      }
      ctx.putImageData(tile, ...this.origin(slice));
    }
    this.paint();
  }

  private transform(): { x: number; y: number; scale: number } {
    const { clientWidth: w, clientHeight: h } = this.canvas;
    const top = 106;
    const bottom = 66;
    const fit = Math.max(0.01, Math.min((w - 36) / this.bitmap.width, (h - top - bottom) / this.bitmap.height));
    const scale = fit * this.zoom;
    return {
      x: (w - this.bitmap.width * scale) * 0.5 + this.panX,
      y: (h + top - bottom - this.bitmap.height * scale) * 0.5 + this.panY,
      scale,
    };
  }

  private paint(): void {
    if (!this.active) return;
    const dpr = Math.min(devicePixelRatio || 1, 2);
    const w = this.canvas.clientWidth;
    const h = this.canvas.clientHeight;
    this.canvas.width = Math.max(1, Math.round(w * dpr));
    this.canvas.height = Math.max(1, Math.round(h * dpr));
    const ctx = this.context;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.imageSmoothingEnabled = false;
    if (!this.lut) return;
    const { x, y, scale } = this.transform();
    ctx.drawImage(this.bitmap, x, y, this.bitmap.width * scale, this.bitmap.height * scale);

    ctx.font = "11px ui-monospace, monospace";
    ctx.fillStyle = "#d1cfd4";
    for (let slice = 0; slice < this.lut.size; slice++) {
      const [sx, sy] = this.origin(slice);
      const label = this.axis.toUpperCase() + "=" + String(slice).padStart(2, "0");
      const labelWidth = ctx.measureText(label).width;
      const tileWidth = this.lut.size * scale;
      if (tileWidth >= labelWidth + 3 || this.layout === "grid") {
        ctx.fillText(label, x + sx * scale, y + sy * scale - 4, tileWidth);
      } else {
        // Keep every slice identifiable when the strip is fit to the viewport.
        ctx.save();
        ctx.font = `${Math.max(4, Math.min(10, tileWidth - 1))}px ui-monospace, monospace`;
        ctx.translate(x + sx * scale + tileWidth * 0.65, y + sy * scale - 4);
        ctx.rotate(-Math.PI / 2);
        ctx.fillText(label, 0, 0);
        ctx.restore();
      }
    }
    if (this.locked) {
      const { slice, row, column } = this.locked;
      const [sx, sy] = this.origin(slice);
      ctx.strokeStyle = "#f59e0b";
      ctx.lineWidth = 1.5;
      ctx.strokeRect(x + (sx + column) * scale, y + (sy + row) * scale, scale, scale);
    }
    this.updateReadout();
  }

  private texelAt(event: PointerEvent): Texel | null {
    if (!this.lut) return null;
    const box = this.canvas.getBoundingClientRect();
    const { x, y, scale } = this.transform();
    const u = Math.floor((event.clientX - box.left - x) / scale);
    const v = Math.floor((event.clientY - box.top - y) / scale);
    if (u < 0 || v < 0 || u >= this.bitmap.width || v >= this.bitmap.height) return null;
    const slice = Math.floor(v / this.pitch) * this.columns + Math.floor(u / this.pitch);
    const row = v % this.pitch;
    const column = u % this.pitch;
    if (slice >= this.lut.size || row >= this.lut.size || column >= this.lut.size) return null;
    return { slice, row, column };
  }

  private updateReadout(): void {
    const texel = this.locked ?? this.hovered;
    const lut = this.lut;
    this.readout.hidden = !texel || !lut || !this.active;
    if (!texel || !lut) return;
    const rgb = this.coordinates(texel.slice, texel.column, texel.row);
    const index = this.lutIndex(...rgb);
    const position = rgb.map(value => (value / (lut.size - 1)).toFixed(5));
    const input = rgb.map((value, channel) => {
      const q = value / (lut.size - 1);
      return (lut.domainMin[channel] + q * (lut.domainMax[channel] - lut.domainMin[channel])).toFixed(5);
    });
    const mapped = lut.samples.subarray(index, index + 3);
    const slice = this.axis.toUpperCase() + "=" + String(texel.slice).padStart(2, "0");
    this.readout.textContent = `${this.locked ? "锁定 · " : ""}${slice} · (r, g, b) = (${rgb.join(", ")})\n`
      + `归一化 (${position.join(", ")}) → RGB (${Array.from(mapped, value => value.toFixed(5)).join(", ")})`
      + (lut.domainMin.some(v => v !== 0) || lut.domainMax.some(v => v !== 1)
        ? `\n源定义域 RGB (${input.join(", ")})` : "");
    this.readout.classList.toggle("is-hovering", !this.locked);
    if (!this.locked) {
      const maxX = this.canvas.clientWidth - this.readout.offsetWidth - 8;
      const maxY = this.canvas.clientHeight - this.readout.offsetHeight - 8;
      this.readout.style.left = `${Math.max(8, Math.min(maxX, this.pointer.x + 14))}px`;
      this.readout.style.top = `${Math.max(8, Math.min(maxY, this.pointer.y + 14))}px`;
    } else {
      this.readout.style.left = "";
      this.readout.style.top = "";
    }
  }

  private fit(): void {
    this.zoom = 1;
    this.panX = this.panY = 0;
    this.locked = this.hovered = null;
  }

  private bindInteraction(): void {
    const canvas = this.canvas;
    let drag: { x: number; y: number; dx: number; dy: number } | null = null;
    canvas.addEventListener("wheel", event => {
      event.preventDefault();
      const next = Math.min(128, Math.max(0.5, this.zoom * (event.deltaY < 0 ? 1.2 : 1 / 1.2)));
      const ratio = next / this.zoom;
      const box = canvas.getBoundingClientRect();
      const { x, y, scale } = this.transform();
      const dx = event.clientX - box.left - x;
      const dy = event.clientY - box.top - y;
      this.panX += (dx - this.bitmap.width * scale / 2) * (1 - ratio);
      this.panY += (dy - this.bitmap.height * scale / 2) * (1 - ratio);
      this.zoom = next;
      this.hovered = null;
      this.paint();
    }, { passive: false });
    canvas.addEventListener("pointerdown", event => {
      if (event.button !== 0) return;
      drag = { x: event.clientX, y: event.clientY, dx: 0, dy: 0 };
      canvas.setPointerCapture(event.pointerId);
    });
    canvas.addEventListener("pointermove", event => {
      if (drag) {
        const dx = event.clientX - drag.x;
        const dy = event.clientY - drag.y;
        this.panX += dx - drag.dx;
        this.panY += dy - drag.dy;
        drag.dx = dx;
        drag.dy = dy;
        this.hovered = null;
        this.paint();
      } else {
        const box = canvas.getBoundingClientRect();
        this.pointer = { x: event.clientX - box.left, y: event.clientY - box.top };
        this.hovered = this.texelAt(event);
        this.updateReadout();
      }
    });
    canvas.addEventListener("pointerup", event => {
      if (!drag) return;
      if (Math.hypot(drag.dx, drag.dy) < 4) {
        const texel = this.texelAt(event);
        this.locked = texel && this.locked?.slice === texel.slice
          && this.locked.column === texel.column && this.locked.row === texel.row ? null : texel;
      }
      drag = null;
      this.paint();
    });
    canvas.addEventListener("lostpointercapture", () => { drag = null; });
    canvas.addEventListener("pointerleave", () => {
      this.hovered = null;
      this.updateReadout();
    });
    canvas.addEventListener("dblclick", () => {
      this.fit();
      this.paint();
    });
  }
}
