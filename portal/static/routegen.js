// Worlds page route generator: pick a world, click waypoints on the track,
// submit them to the server which plans a closed route.json and preview.
(function () {
  const form = document.getElementById("rg-form");
  if (!form) return;
  const select = document.getElementById("rg-world");
  const canvas = document.getElementById("rg-canvas");
  const placeholder = document.getElementById("rg-placeholder");
  const statusEl = document.getElementById("rg-status");
  const panel = document.getElementById("rg-panel-list");
  const input = document.getElementById("rg-waypoints");
  const ctx = canvas.getContext("2d");

  const state = {
    world: "",
    width: 6,
    height: 4,
    start: null,
    img: null,
    waypoints: [],
    route: null,
    stats: null,
    warnings: [],
    loadToken: 0,
  };

  function r3(v) { return Math.round(Number(v) * 1000) / 1000; }
  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }
  function setStatus(msg) { if (statusEl) statusEl.textContent = msg || ""; }
  function viewSize() {
    const W = canvas.clientWidth || 800;
    const H = state.img ? W * state.img.naturalHeight / state.img.naturalWidth : 500;
    return { W, H };
  }
  function w2c(x, y) {
    const { W, H } = viewSize();
    return [x / state.width * W, (1 - y / state.height) * H];
  }
  function c2w(clientX, clientY) {
    const rect = canvas.getBoundingClientRect();
    const mx = (clientX - rect.left) / Math.max(1, rect.width);
    const my = (clientY - rect.top) / Math.max(1, rect.height);
    return {
      x: r3(Math.max(0, Math.min(1, mx)) * state.width),
      y: r3(Math.max(0, Math.min(1, 1 - my)) * state.height),
    };
  }
  function resizeCanvas() {
    if (!state.img) return;
    const dpr = window.devicePixelRatio || 1;
    const W = Math.max(200, (canvas.parentElement ? canvas.parentElement.clientWidth : 800) - 16);
    const H = W * state.img.naturalHeight / Math.max(1, state.img.naturalWidth);
    canvas.style.display = "block";
    if (placeholder) placeholder.style.display = "none";
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    draw();
  }

  function draw() {
    if (!state.img) return;
    const { W, H } = viewSize();
    ctx.clearRect(0, 0, W, H);
    ctx.drawImage(state.img, 0, 0, W, H);

    if (state.route && Array.isArray(state.route.points) && state.route.points.length >= 2) {
      ctx.beginPath();
      state.route.points.forEach((p, i) => {
        const [cx, cy] = w2c(p[0], p[1]);
        if (i === 0) ctx.moveTo(cx, cy); else ctx.lineTo(cx, cy);
      });
      ctx.closePath();
      ctx.strokeStyle = "rgba(110, 231, 255, 0.85)";
      ctx.lineWidth = 2.5;
      ctx.stroke();
    }

    const pts = state.waypoints;
    if (pts.length) {
      ctx.beginPath();
      pts.forEach((p, i) => {
        const [cx, cy] = w2c(p[0], p[1]);
        if (i === 0) ctx.moveTo(cx, cy); else ctx.lineTo(cx, cy);
      });
      if (pts.length >= 2) ctx.closePath();
      ctx.strokeStyle = "#ffd166";
      ctx.lineWidth = 2;
      ctx.setLineDash([6, 4]);
      ctx.stroke();
      ctx.setLineDash([]);
      pts.forEach((p, i) => {
        const [cx, cy] = w2c(p[0], p[1]);
        ctx.beginPath();
        ctx.arc(cx, cy, i === 0 ? 6 : 5, 0, Math.PI * 2);
        ctx.fillStyle = i === 0 ? "#7dff8a" : "#ff9fe6";
        ctx.fill();
        ctx.strokeStyle = "#0b1119";
        ctx.lineWidth = 1.5;
        ctx.stroke();
        ctx.fillStyle = "#eaf4ff";
        ctx.font = "11px system-ui, sans-serif";
        ctx.fillText(String(i + 1), cx + 8, cy - 6);
      });
    }

    if (state.start && !pts.length) {
      const [sx, sy] = w2c(state.start.x, state.start.y);
      ctx.beginPath();
      ctx.arc(sx, sy, 5, 0, Math.PI * 2);
      ctx.fillStyle = "#7dff8a";
      ctx.fill();
    }
  }

  function renderPanel() {
    if (!panel) return;
    let h = `<h3>${esc(state.world || "未选择")}</h3>`;
    if (state.route) {
      const len = state.route.length_m != null ? state.route.length_m : "?";
      const n = state.route.points ? state.route.points.length : 0;
      h += `<div class="wg-item"><div class="head"><span>已有路线</span>`
        + `<span>${esc(len)} m · ${n} 点</span></div>`
        + `<div class="wg-hint"><a href="/worlds/${encodeURIComponent(state.world)}/route.png" target="_blank">查看路线预览</a>`
        + ` · <a href="/worlds/${encodeURIComponent(state.world)}/route.json" target="_blank">route.json</a></div>`
        + `<form method="get" action="/worlds/${encodeURIComponent(state.world)}/route.h" class="inline">`
        + `<button type="submit" class="small">生成头文件</button></form>`;
      if (state.stats) {
        const parts = [];
        if (state.stats.min_road_clearance_m != null) parts.push("最小离边 " + state.stats.min_road_clearance_m + " m");
        if (state.stats.max_curvature_1_m != null) parts.push("最大曲率 " + state.stats.max_curvature_1_m + " 1/m");
        if (parts.length) h += `<div class="wg-hint">${esc(parts.join(" · "))}</div>`;
      }
      if (state.warnings && state.warnings.length) {
        h += `<div class="wg-hint">注意：${esc(state.warnings.join("; "))}</div>`;
      }
      h += `</div>`;
    } else {
      h += `<div class="wg-empty">该 World 还没有路线</div>`;
    }

    h += `<h3>路径点 (${state.waypoints.length})</h3>`;
    if (!state.waypoints.length) {
      h += `<div class="wg-empty">在画布上点击添加路线点</div>`;
    } else {
      state.waypoints.forEach((p, i) => {
        h += `<div class="wg-item"><div class="head"><span>#${i + 1}`
          + `${i === 0 ? " · 起点" : ""}</span>`
          + `<span>(${esc(p[0])}, ${esc(p[1])})</span></div></div>`;
      });
    }
    h += `<div class="wg-hint">路线会依次连接所有路径点并闭合回第 1 个点。路径点顺序就是行驶顺序。</div>`;
    panel.innerHTML = h;
  }

  function sync() {
    if (input) input.value = JSON.stringify(state.waypoints);
  }

  function updateUI() {
    renderPanel();
    draw();
    sync();
  }

  async function loadWorld(name) {
    const token = ++state.loadToken;
    state.world = name;
    state.img = null;
    state.route = null;
    state.stats = null;
    state.warnings = [];
    state.waypoints = [];
    state.start = null;
    sync();
    if (placeholder) {
      placeholder.style.display = "block";
      placeholder.textContent = "正在加载赛道图...";
    }
    canvas.style.display = "none";
    if (select) {
      const opt = select.options[select.selectedIndex];
      if (opt) {
        state.width = parseFloat(opt.dataset.width) || 6;
        state.height = parseFloat(opt.dataset.height) || 4;
        const sx = parseFloat(opt.dataset.startX);
        const sy = parseFloat(opt.dataset.startY);
        if (Number.isFinite(sx) && Number.isFinite(sy)) state.start = { x: sx, y: sy };
      }
    }
    form.action = `/worlds/${encodeURIComponent(name)}/route`;
    setStatus("加载中...");
    renderPanel();

    let route = null;
    try {
      const res = await fetch(`/worlds/${encodeURIComponent(name)}/route.json`, { cache: "no-store" });
      if (res.ok) route = await res.json();
    } catch (err) {
      route = null;
    }
    if (token !== state.loadToken) return;
    if (route && Array.isArray(route.points) && route.points.length >= 3) {
      state.route = route;
      state.stats = route.stats || null;
      state.warnings = route.warnings || [];
      if (Array.isArray(route.waypoints) && route.waypoints.length >= 2) {
        state.waypoints = route.waypoints.map((p) => [r3(p[0]), r3(p[1])]);
      } else {
        const n = route.points.length;
        const count = Math.min(8, n);
        const sampled = [];
        for (let i = 0; i < count; i++) {
          const p = route.points[Math.round(i * (n - 1) / Math.max(1, count - 1))];
          sampled.push([r3(p[0]), r3(p[1])]);
        }
        state.waypoints = sampled;
      }
    } else if (state.start) {
      state.waypoints = [[r3(state.start.x), r3(state.start.y)]];
    }

    const img = new Image();
    img.onload = () => {
      if (token !== state.loadToken) return;
      state.img = img;
      resizeCanvas();
      renderPanel();
      sync();
      setStatus(state.route
        ? "已载入已有路线，可继续添加或调整路径点后重新生成"
        : "在赛道上依次点击路径点，然后点击“生成路线”");
    };
    img.onerror = () => {
      if (token !== state.loadToken) return;
      if (placeholder) placeholder.textContent = "无法加载该 World 的 track.png";
      setStatus("赛道图加载失败");
    };
    img.src = `/worlds/${encodeURIComponent(name)}/track.png?t=${Date.now()}`;
  }

  if (select) {
    select.addEventListener("change", () => {
      if (select.value) loadWorld(select.value);
    });
  }

  canvas.addEventListener("click", (ev) => {
    if (!state.img) return;
    const p = c2w(ev.clientX, ev.clientY);
    state.waypoints.push([r3(p.x), r3(p.y)]);
    updateUI();
    setStatus(`已添加第 ${state.waypoints.length} 个路径点`);
  });

  const undoBtn = document.getElementById("rg-undo");
  if (undoBtn) undoBtn.addEventListener("click", () => {
    state.waypoints.pop();
    updateUI();
  });
  const clearBtn = document.getElementById("rg-clear");
  if (clearBtn) clearBtn.addEventListener("click", () => {
    state.waypoints = [];
    updateUI();
  });
  const resetBtn = document.getElementById("rg-reset-start");
  if (resetBtn) resetBtn.addEventListener("click", () => {
    state.waypoints = state.start ? [[r3(state.start.x), r3(state.start.y)]] : [];
    updateUI();
  });

  form.addEventListener("submit", (ev) => {
    sync();
    if (!state.world) {
      ev.preventDefault();
      setStatus("请先选择 World");
      return;
    }
    if (state.waypoints.length < 2) {
      ev.preventDefault();
      setStatus("至少需要 2 个路径点");
      return;
    }
    if (state.route && !window.confirm("该 World 已有路线，确定覆盖？")) {
      ev.preventDefault();
    }
  });

  const details = document.getElementById("rg-panel");
  if (details) {
    details.addEventListener("toggle", () => {
      if (details.open && state.img) resizeCanvas();
    });
  }
  window.addEventListener("resize", () => { if (state.img) resizeCanvas(); });

  if (select && select.value) loadWorld(select.value);
  else {
    renderPanel();
    sync();
  }
})();


