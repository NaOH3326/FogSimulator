// Theme-aware ASCII data-rain background layer. Fixed behind page content.
(function () {
  "use strict";

  const GLYPHS = "01{}[]<>/\\|+=*#:.~_-";
  const CELL_W = 26;
  const CELL_H = 18;
  const TARGET_FPS = 15;

  let canvas = null;
  let ctx = null;
  let width = 0;
  let height = 0;
  let rows = 0;
  let columns = [];
  let colors = { accent: { r: 125, g: 255, b: 138 }, accent2: { r: 99, g: 217, b: 255 } };
  let raf = null;
  let lastFrame = 0;
  let tick = 0;
  let tickAt = 0;
  let lastTime = 0;
  let resizeTimer = null;
  const reduced = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;

  function parseColor(raw, fallback) {
    const text = String(raw || "").trim();
    let m = /^#([0-9a-fA-F]{6})$/.exec(text);
    if (m) {
      const n = parseInt(m[1], 16);
      return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255 };
    }
    m = /^#([0-9a-fA-F]{3})$/.exec(text);
    if (m) {
      const h = m[1];
      return {
        r: parseInt(h[0] + h[0], 16),
        g: parseInt(h[1] + h[1], 16),
        b: parseInt(h[2] + h[2], 16),
      };
    }
    m = /^rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)/i.exec(text);
    if (m) return { r: Number(m[1]), g: Number(m[2]), b: Number(m[3]) };
    return fallback;
  }

  function rgba(c, alpha) {
    return `rgba(${c.r}, ${c.g}, ${c.b}, ${alpha})`;
  }

  function readColors() {
    const style = getComputedStyle(document.documentElement);
    colors = {
      accent: parseColor(style.getPropertyValue("--accent"), { r: 125, g: 255, b: 138 }),
      accent2: parseColor(style.getPropertyValue("--accent-2"), { r: 99, g: 217, b: 255 }),
    };
  }

  function makeColumn(index) {
    return {
      y: Math.random() * rows,
      len: 4 + Math.floor(Math.random() * 7),
      speed: 1.1 + Math.random() * 2.2,
      active: Math.random() < 0.58,
      seed: index * 17 + Math.floor(Math.random() * 97),
      x: index * CELL_W + 7,
    };
  }

  function buildColumns() {
    const count = Math.ceil(width / CELL_W);
    columns = [];
    for (let i = 0; i < count; i += 1) columns.push(makeColumn(i));
  }

  function resize() {
    if (!canvas || !ctx) return;
    width = Math.max(1, window.innerWidth);
    height = Math.max(1, window.innerHeight);
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.floor(width * dpr);
    canvas.height = Math.floor(height * dpr);
    canvas.style.width = width + "px";
    canvas.style.height = height + "px";
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.font = '12px "Fusion Pixel Mono", "Fusion Pixel Prop", monospace';
    ctx.textBaseline = "alphabetic";
    rows = Math.ceil(height / CELL_H);
    buildColumns();
    if (reduced && reduced.matches) drawStatic();
  }

  function drawGlyphs() {
    ctx.clearRect(0, 0, width, height);
    const count = columns.length;
    for (let i = 0; i < count; i += 1) {
      const col = columns[i];
      if (!col.active) continue;
      const head = Math.floor(col.y);
      for (let k = 0; k <= col.len; k += 1) {
        const row = head - k;
        if (row < 0 || row >= rows) continue;
        const glyph = GLYPHS[(col.seed + row * 7 + tick + i * 13) % GLYPHS.length];
        if (k === 0) {
          ctx.fillStyle = rgba(colors.accent, 0.34);
        } else {
          const fade = 1 - k / (col.len + 1);
          ctx.fillStyle = rgba(colors.accent2, 0.05 + fade * 0.16);
        }
        ctx.fillText(glyph, col.x, row * CELL_H + 13);
      }
    }
  }

  function drawScanline(time) {
    const span = height + 180;
    const scanY = ((time * 55) % span) - 90;
    const grad = ctx.createLinearGradient(0, scanY - 64, 0, scanY + 64);
    grad.addColorStop(0, rgba(colors.accent, 0));
    grad.addColorStop(0.5, rgba(colors.accent, 0.045));
    grad.addColorStop(1, rgba(colors.accent, 0));
    ctx.fillStyle = grad;
    ctx.fillRect(0, scanY - 64, width, 128);
  }

  function drawStatic() {
    if (!ctx) return;
    ctx.clearRect(0, 0, width, height);
    drawGlyphs();
  }

  function step(now) {
    raf = requestAnimationFrame(step);
    if (document.hidden) return;
    if (!lastFrame) lastFrame = now;
    const minGap = 1000 / TARGET_FPS;
    if (now - lastFrame < minGap) return;
    const dt = Math.min(0.1, (now - lastFrame) / 1000);
    lastFrame = now;
    lastTime += dt;
    if (now - tickAt > 140) {
      tick += 1;
      tickAt = now;
    }
    for (let i = 0; i < columns.length; i += 1) {
      const col = columns[i];
      if (!col.active) continue;
      col.y += col.speed * dt;
      if (col.y - col.len > rows + 1) {
        col.y = -Math.random() * 6;
        col.len = 4 + Math.floor(Math.random() * 7);
        col.speed = 1.1 + Math.random() * 2.2;
        col.seed = i * 17 + Math.floor(Math.random() * 97);
        col.active = Math.random() < 0.58;
      }
    }
    drawGlyphs();
    drawScanline(lastTime);
  }

  function start() {
    stop();
    if (reduced && reduced.matches) {
      drawStatic();
      return;
    }
    lastFrame = 0;
    lastTime = 0;
    raf = requestAnimationFrame(step);
  }

  function stop() {
    if (raf) cancelAnimationFrame(raf);
    raf = null;
  }

  function createLayer() {
    if (!document.body) return;
    canvas = document.createElement("canvas");
    canvas.className = "bg-canvas";
    canvas.setAttribute("aria-hidden", "true");
    document.body.prepend(canvas);
    ctx = canvas.getContext("2d");
    if (!ctx) return;
    readColors();
    resize();
    start();
  }

  function onThemeChange() {
    readColors();
    if (reduced && reduced.matches) drawStatic();
  }

  function init() {
    createLayer();
    if (!ctx) return;
    window.addEventListener("resize", () => {
      if (resizeTimer) clearTimeout(resizeTimer);
      resizeTimer = setTimeout(resize, 140);
    });
    window.addEventListener("fogsim:theme-change", onThemeChange);
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) stop();
      else start();
    });
    if (reduced) {
      const onMotion = () => start();
      if (reduced.addEventListener) reduced.addEventListener("change", onMotion);
      else if (reduced.addListener) reduced.addListener(onMotion);
    }
    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(() => {
        if (ctx) ctx.font = '12px "Fusion Pixel Mono", "Fusion Pixel Prop", monospace';
        if (reduced && reduced.matches) drawStatic();
      });
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init, { once: true });
  } else {
    init();
  }
})();
