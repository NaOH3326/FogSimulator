// Worlds page image-based world generator editor: upload a map image, place
// start / obstacles (barrel, box, pedestrian + motion path) / fog polygons /
// QR codes, then submit everything as multipart form (world_meta JSON).
(function () {
  const form = document.getElementById("wg-form");
  if (!form) return;
  const canvas = document.getElementById("wg-canvas");
  const placeholder = document.getElementById("wg-placeholder");
  const statusEl = document.getElementById("wg-status");
  const panel = document.getElementById("wg-panel-list");
  const metaInput = document.getElementById("wg-meta");
  const imageInput = document.getElementById("wg-image-input");
  const widthInput = document.getElementById("wg-width");
  const heightInput = document.getElementById("wg-height");
  const sizeHint = document.getElementById("wg-size-hint");
  const toolbar = document.getElementById("wg-toolbar");
  const ctx = canvas.getContext("2d");

  const state = {
    img: null, imgW: 0, imgH: 0,
    width: 6, height: 4,
    tool: "none",
    start: null,
    obstacles: [],
    fog: [],
    draftFog: [],
    qrs: [],
    selectedObs: -1,
    waypointTarget: -1,
    counters: { barrel: 0, box: 0, pedestrian: 0, qr: 0 },
  };

  const FC = window.FogCanvas;
  function r3(v) { return FC.r3(v); }
  function esc(s) { return FC.esc(s); }
  function setStatus(msg) { FC.setStatus(statusEl, msg); }
  function dims() {
    const w = parseFloat(widthInput && widthInput.value);
    const h = parseFloat(heightInput && heightInput.value);
    state.width = Number.isFinite(w) && w > 0 ? w : 6;
    state.height = Number.isFinite(h) && h > 0 ? h : 4;
  }
  function updateSizeHint() {
    dims();
    if (!sizeHint) return;
    const parts = [];
    if (state.imgW) {
      parts.push("图像 " + state.imgW + "×" + state.imgH + " px");
      parts.push("像素比例 " + (state.imgW / state.imgH).toFixed(3));
    }
    parts.push("现实比例 " + (state.width / state.height).toFixed(3));
    sizeHint.textContent = parts.join(" · ");
  }
  function viewSize() { return FC.viewSize(canvas, state.imgW, state.imgH); }
  function w2c(x, y) {
    const { W, H } = viewSize();
    return FC.w2c(x, y, state.width, state.height, W, H);
  }
  function c2w(clientX, clientY) {
    return FC.c2w(clientX, clientY, canvas, state.width, state.height);
  }
  function resizeCanvas() { FC.resizeCanvas(canvas, ctx, placeholder, state.img, draw); }
  function setTool(tool) {
    state.tool = tool;
    if (toolbar) {
      toolbar.querySelectorAll("button[data-tool]").forEach((b) => {
        b.classList.toggle("active", b.dataset.tool === tool);
      });
    }
    setStatus(hintForTool(tool));
  }
  function hintForTool(tool) {
    switch (tool) {
      case "start": return "点击画布放置起点";
      case "barrel": return "点击画布放置桶";
      case "box": return "点击画布放置箱";
      case "pedestrian": return "点击画布放置行人";
      case "fog": return "依次点击雾区顶点，侧栏点『完成雾区』闭合";
      case "qr": return "点击画布放置二维码";
      case "waypoint": return "点击画布为选中行人追加路径点";
      default: return "";
    }
  }
  function isConvex(pts) {
    if (!Array.isArray(pts) || pts.length < 3) return false;
    let sign = 0, area2 = 0;
    const n = pts.length;
    for (let i = 0; i < n; i++) {
      const [x1, y1] = pts[i];
      const [x2, y2] = pts[(i + 1) % n];
      const [x3, y3] = pts[(i + 2) % n];
      area2 += x1 * y2 - x2 * y1;
      const cross = (x2 - x1) * (y3 - y2) - (y2 - y1) * (x3 - x2);
      if (Math.abs(cross) <= 1e-12) continue;
      const sgn = cross > 0 ? 1 : -1;
      if (sign === 0) sign = sgn;
      else if (sgn !== sign) return false;
    }
    return Math.abs(area2) > 1e-9 && sign !== 0;
  }

  function draw() {
    if (!state.img) return;
    const { W, H } = viewSize();
    ctx.clearRect(0, 0, W, H);
    ctx.drawImage(state.img, 0, 0, W, H);
    const pxX = W / state.width;
    const pxY = H / state.height;

    const drawPoly = (pts, fill, stroke) => {
      if (!pts.length) return;
      ctx.beginPath();
      pts.forEach((p, i) => {
        const [cx, cy] = w2c(p[0], p[1]);
        if (i === 0) ctx.moveTo(cx, cy); else ctx.lineTo(cx, cy);
      });
      ctx.closePath();
      ctx.fillStyle = fill;
      ctx.fill();
      ctx.strokeStyle = stroke;
      ctx.lineWidth = 2;
      ctx.stroke();
    };
    state.fog.forEach((poly) => drawPoly(poly, "rgba(255,255,255,0.32)", "#ffffff"));
    if (state.draftFog.length) {
      ctx.beginPath();
      state.draftFog.forEach((p, i) => {
        const [cx, cy] = w2c(p[0], p[1]);
        if (i === 0) ctx.moveTo(cx, cy); else ctx.lineTo(cx, cy);
      });
      ctx.strokeStyle = "#ffd166";
      ctx.lineWidth = 2;
      ctx.stroke();
      state.draftFog.forEach((p) => {
        const [cx, cy] = w2c(p[0], p[1]);
        ctx.fillStyle = "#ffd166";
        ctx.beginPath();
        ctx.arc(cx, cy, 4, 0, Math.PI * 2);
        ctx.fill();
      });
    }

    state.obstacles.forEach((ob) => {
      if (!ob.motion || !Array.isArray(ob.motion.waypoints) || !ob.motion.waypoints.length) return;
      ctx.beginPath();
      ob.motion.waypoints.forEach((p, i) => {
        const [cx, cy] = w2c(p[0], p[1]);
        if (i === 0) ctx.moveTo(cx, cy); else ctx.lineTo(cx, cy);
      });
      if (ob.motion.mode === "loop" && ob.motion.waypoints.length > 2) ctx.closePath();
      ctx.strokeStyle = "#6ee7ff";
      ctx.lineWidth = 2;
      ctx.setLineDash([5, 4]);
      ctx.stroke();
      ctx.setLineDash([]);
      ob.motion.waypoints.forEach((p, i) => {
        const [cx, cy] = w2c(p[0], p[1]);
        ctx.fillStyle = i === 0 ? "#6ee7ff" : "#8da8ff";
        ctx.beginPath();
        ctx.arc(cx, cy, 3.5, 0, Math.PI * 2);
        ctx.fill();
      });
    });

    state.obstacles.forEach((ob, idx) => {
      const [cx, cy] = w2c(ob.x, ob.y);
      const selected = idx === state.selectedObs;
      ctx.save();
      ctx.lineWidth = selected ? 3 : 1.5;
      ctx.strokeStyle = selected ? "#ffd166" : "#ffffff";
      if (ob.type === "box") {
        const sx = (ob.size_m && ob.size_m[0]) || 0.3;
        const sy = (ob.size_m && ob.size_m[1]) || 0.3;
        const yaw = Number(ob.yaw_rad) || 0;
        const c = Math.cos(yaw), s = Math.sin(yaw);
        const corners = [[-sx / 2, -sy / 2], [sx / 2, -sy / 2],
          [sx / 2, sy / 2], [-sx / 2, sy / 2]]
          .map(([lx, ly]) => [ob.x + c * lx - s * ly, ob.y + s * lx + c * ly]);
        ctx.beginPath();
        corners.forEach((p, i) => {
          const [px, py] = w2c(p[0], p[1]);
          if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
        });
        ctx.closePath();
        ctx.fillStyle = "rgba(120,140,170,0.55)";
        ctx.fill();
        ctx.stroke();
      } else {
        const r = (Number(ob.diameter_m) || 0.3) / 2;
        ctx.beginPath();
        ctx.ellipse(cx, cy, Math.max(2, r * pxX), Math.max(2, r * pxY), 0, 0, Math.PI * 2);
        ctx.fillStyle = ob.type === "pedestrian"
          ? "rgba(120,220,120,0.55)" : "rgba(230,140,60,0.55)";
        ctx.fill();
        ctx.stroke();
      }
      ctx.fillStyle = "#eaf4ff";
      ctx.font = "11px system-ui, sans-serif";
      const label = ob.type === "pedestrian" ? "P" : (ob.type === "barrel" ? "B" : "X");
      ctx.fillText(label + (ob.id ? ":" + ob.id : ""), cx + 5, cy - 5);
      ctx.restore();
    });

    state.qrs.forEach((qr) => {
      const [cx, cy] = w2c(qr.x, qr.y);
      const size = Math.max(8, (Number(qr.size_m) || 0.25) * pxX);
      ctx.save();
      ctx.fillStyle = "rgba(80,160,255,0.55)";
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 1.5;
      ctx.fillRect(cx - size / 2, cy - size / 2, size, size);
      ctx.strokeRect(cx - size / 2, cy - size / 2, size, size);
      ctx.fillStyle = "#ffffff";
      ctx.font = "bold 11px system-ui, sans-serif";
      ctx.fillText("QR", cx - 8, cy + 4);
      ctx.restore();
    });

    if (state.start) {
      const [cx, cy] = w2c(state.start.x, state.start.y);
      const yaw = Number(state.start.yaw_rad) || 0;
      const len = 22;
      const ex = cx + Math.cos(yaw) * len;
      const ey = cy - Math.sin(yaw) * len;
      ctx.save();
      ctx.strokeStyle = "#ff5fd2";
      ctx.fillStyle = "#ff5fd2";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(cx, cy, 6, 0, Math.PI * 2);
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(cx, cy);
      ctx.lineTo(ex, ey);
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(ex, ey, 3, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }
  }

  function syncMeta() {
    if (!metaInput) return;
    metaInput.value = JSON.stringify({
      start: state.start,
      obstacles: state.obstacles,
      fog_polygons: state.fog,
      qr_codes: state.qrs,
    });
  }

  function numField(kind, i, field, label, value, extra) {
    return `<label>${label} <input type="number" step="any" ${extra || ""} data-kind="${kind}" data-i="${i}" data-field="${field}" value="${value}"></label>`;
  }
  function txtField(kind, i, field, label, value) {
    return `<label>${label} <input data-kind="${kind}" data-i="${i}" data-field="${field}" value="${esc(value)}"></label>`;
  }

  function renderPanel() {
    if (!panel) return;
    let h = "<h3>起点</h3>";
    if (state.start) {
      h += `<div class="wg-item"><div class="row">`
        + numField("start", -1, "x", "x", state.start.x)
        + numField("start", -1, "y", "y", state.start.y)
        + numField("start", -1, "yaw_rad", "yaw_rad", state.start.yaw_rad)
        + `</div></div>`;
    } else {
      h += `<div class="wg-empty">尚未放置（选择『起点』工具后点击画布）</div>`;
    }

    h += `<h3>障碍物 (${state.obstacles.length})</h3>`;
    if (!state.obstacles.length) h += `<div class="wg-empty">无</div>`;
    state.obstacles.forEach((ob, i) => {
      let fields = "";
      if (ob.type === "box") {
        const sx = ob.size_m ? ob.size_m[0] : 0.3;
        const sy = ob.size_m ? ob.size_m[1] : 0.3;
        const sz = ob.size_m ? ob.size_m[2] : 0.3;
        fields = `<div class="row">`
          + txtField("obs", i, "id", "id", ob.id || "")
          + numField("obs", i, "x", "x", ob.x)
          + numField("obs", i, "y", "y", ob.y)
          + numField("obs", i, "size_x", "size_x", sx)
          + numField("obs", i, "size_y", "size_y", sy)
          + numField("obs", i, "size_z", "size_z", sz)
          + numField("obs", i, "yaw_rad", "yaw_rad", ob.yaw_rad || 0)
          + `</div>`;
      } else {
        fields = `<div class="row">`
          + txtField("obs", i, "id", "id", ob.id || "")
          + numField("obs", i, "x", "x", ob.x)
          + numField("obs", i, "y", "y", ob.y)
          + numField("obs", i, "diameter_m", "diameter_m", ob.diameter_m)
          + numField("obs", i, "height_m", "height_m", ob.height_m);
        if (ob.type === "pedestrian") {
          fields += numField("obs", i, "mass_kg", "mass_kg", ob.mass_kg == null ? 0.5 : ob.mass_kg);
        }
        fields += `</div>`;
      }
      if (ob.type === "pedestrian") {
        const hasMotion = !!ob.motion;
        fields += `<div class="actions-row">`
          + `<label style="flex-direction:row;align-items:center;gap:6px"><input type="checkbox" data-kind="obs" data-i="${i}" data-field="ped_motion" ${hasMotion ? "checked" : ""}> 移动</label>`;
        if (hasMotion) {
          fields += `<label>mode <select data-kind="obs" data-i="${i}" data-field="motion_mode">`
            + `<option value="loop" ${ob.motion.mode === "loop" ? "selected" : ""}>loop</option>`
            + `<option value="patrol" ${ob.motion.mode === "patrol" ? "selected" : ""}>patrol</option>`
            + `</select></label>`
            + `<label>speed <input type="number" step="any" min="0.01" max="2" data-kind="obs" data-i="${i}" data-field="motion_speed" value="${ob.motion.speed_mps}"></label>`
            + `<button type="button" class="small" data-act="obs-waypoints" data-i="${i}">加路径点</button>`
            + `<button type="button" class="small" data-act="obs-clear-wp" data-i="${i}">重置路径</button>`;
        }
        fields += `</div>`;
        if (hasMotion) {
          fields += `<div class="wg-hint">waypoints (${ob.motion.waypoints.length}): `
            + esc(JSON.stringify(ob.motion.waypoints)) + `</div>`;
        }
      }
      h += `<div class="wg-item"><div class="head"><span>${esc(ob.type)}`
        + `${ob.id ? " · " + esc(ob.id) : ""}</span>`
        + `<button type="button" class="danger small" data-act="del-obs" data-i="${i}">删除</button></div>`
        + fields + `</div>`;
    });

    h += `<h3>雾区 (${state.fog.length})</h3>`;
    state.fog.forEach((poly, i) => {
      h += `<div class="wg-item"><div class="head"><span>雾区 #${i + 1} · ${poly.length} 点</span>`
        + `<button type="button" class="danger small" data-act="del-fog" data-i="${i}">删除</button></div></div>`;
    });
    if (state.draftFog.length) {
      h += `<div class="wg-item"><div class="head"><span>绘制中 · ${state.draftFog.length} 点</span><span>`
        + `<button type="button" class="small" data-act="fog-undo">撤销点</button>`
        + `<button type="button" class="small" data-act="fog-done">完成雾区</button></span></div></div>`;
    } else {
      h += `<div class="wg-empty">选择『雾区』工具后点击顶点</div>`;
    }

    h += `<h3>二维码 (${state.qrs.length})</h3>`;
    if (!state.qrs.length) h += `<div class="wg-empty">无</div>`;
    state.qrs.forEach((q, i) => {
      h += `<div class="wg-item"><div class="head"><span>${esc(q.id)}</span>`
        + `<button type="button" class="danger small" data-act="del-qr" data-i="${i}">删除</button></div>`
        + `<div class="row">`
        + txtField("qr", i, "id", "id", q.id)
        + `<label class="span-all">content <input data-kind="qr" data-i="${i}" data-field="content" value="${esc(q.content)}"></label>`
        + numField("qr", i, "x", "x", q.x)
        + numField("qr", i, "y", "y", q.y)
        + numField("qr", i, "size_m", "size_m", q.size_m)
        + numField("qr", i, "height_m", "height_m", q.height_m)
        + numField("qr", i, "yaw_rad", "yaw_rad", q.yaw_rad || 0)
        + `</div></div>`;
    });
    panel.innerHTML = h;
  }

  function onPanelEdit(ev) {
    const t = ev.target;
    const kind = t.dataset ? t.dataset.kind : null;
    if (!kind) return;
    const i = t.dataset.i !== undefined ? Number(t.dataset.i) : -1;
    const field = t.dataset.field;
    const isCheck = t.type === "checkbox";
    const isNum = t.type === "number";
    const raw = isCheck ? t.checked : t.value;
    const val = isNum ? (raw === "" ? NaN : Number(raw)) : raw;
    if (kind === "start" && state.start) {
      if (isNum) {
        if (!Number.isFinite(val)) return;
        state.start[field] = field === "yaw_rad" ? val : r3(val);
      }
    } else if (kind === "obs") {
      const ob = state.obstacles[i];
      if (!ob) return;
      if (field === "id") ob.id = raw;
      else if (field === "ped_motion") {
        if (raw) {
          ob.motion = { mode: "loop", speed_mps: 0.8, waypoints: [[ob.x, ob.y]] };
          state.waypointTarget = i;
          state.selectedObs = i;
        } else {
          delete ob.motion;
          if (state.waypointTarget === i) {
            state.waypointTarget = -1;
            if (state.tool === "waypoint") setTool("none");
          }
        }
        renderPanel(); draw(); syncMeta(); return;
      } else if (field === "motion_mode") {
        if (ob.motion) ob.motion.mode = raw;
      } else if (field === "motion_speed") {
        if (ob.motion && Number.isFinite(val)) ob.motion.speed_mps = val;
      } else if (field === "size_x") {
        if (ob.size_m && Number.isFinite(val)) ob.size_m[0] = val;
      } else if (field === "size_y") {
        if (ob.size_m && Number.isFinite(val)) ob.size_m[1] = val;
      } else if (field === "size_z") {
        if (ob.size_m && Number.isFinite(val)) ob.size_m[2] = val;
      } else if (field === "yaw_rad") {
        if (Number.isFinite(val)) ob.yaw_rad = val;
      } else if (["x", "y", "diameter_m", "height_m", "mass_kg"].indexOf(field) >= 0) {
        if (!Number.isFinite(val)) return;
        ob[field] = (field === "x" || field === "y") ? r3(val) : val;
        if (ob.motion && ob.motion.waypoints && ob.motion.waypoints.length === 1) {
          ob.motion.waypoints[0] = [Number(ob.x), Number(ob.y)];
        }
      }
    } else if (kind === "qr") {
      const q = state.qrs[i];
      if (!q) return;
      if (field === "id" || field === "content") q[field] = raw;
      else if (Number.isFinite(val)) {
        q[field] = (field === "x" || field === "y") ? r3(val) : val;
      }
    }
    draw();
    syncMeta();
  }

  function finishFog() {
    if (state.draftFog.length < 3) {
      setStatus("雾区至少需要 3 个顶点");
      return;
    }
    if (!isConvex(state.draftFog)) {
      setStatus("雾区必须是凸多边形");
      return;
    }
    state.fog.push(state.draftFog.map((p) => [r3(p[0]), r3(p[1])]));
    state.draftFog = [];
    setStatus("雾区已添加");
  }

  function onCanvasClick(ev) {
    if (!state.img) return;
    const p = c2w(ev.clientX, ev.clientY);
    const c = state.counters;
    switch (state.tool) {
      case "start":
        state.start = { x: p.x, y: p.y, yaw_rad: state.start ? state.start.yaw_rad : 0 };
        setTool("none");
        break;
      case "barrel":
        c.barrel += 1;
        state.obstacles.push({ id: "barrel" + c.barrel, type: "barrel",
          x: p.x, y: p.y, diameter_m: 0.3, height_m: 0.5 });
        break;
      case "box":
        c.box += 1;
        state.obstacles.push({ id: "box" + c.box, type: "box",
          x: p.x, y: p.y, size_m: [0.3, 0.3, 0.3], yaw_rad: 0 });
        break;
      case "pedestrian":
        c.pedestrian += 1;
        state.obstacles.push({ id: "ped" + c.pedestrian, type: "pedestrian",
          x: p.x, y: p.y, diameter_m: 0.4, height_m: 1.65, mass_kg: 0.5 });
        break;
      case "qr":
        c.qr += 1;
        state.qrs.push({ id: "qr" + c.qr, content: "qr" + c.qr,
          x: p.x, y: p.y, size_m: 0.25, height_m: 0.25, yaw_rad: 0 });
        break;
      case "fog":
        state.draftFog.push([p.x, p.y]);
        break;
      case "waypoint": {
        const ob = state.obstacles[state.waypointTarget];
        if (ob && ob.motion) ob.motion.waypoints.push([p.x, p.y]);
        else setStatus("请先在行人条目点『加路径点』");
        break;
      }
      default:
        break;
    }
    renderPanel();
    draw();
    syncMeta();
  }

  if (panel) {
    panel.addEventListener("input", onPanelEdit);
    panel.addEventListener("change", onPanelEdit);
    panel.addEventListener("click", (ev) => {
      const btn = ev.target.closest("[data-act]");
      if (!btn) return;
      const act = btn.dataset.act;
      const i = btn.dataset.i !== undefined ? Number(btn.dataset.i) : -1;
      if (act === "del-obs") {
        state.obstacles.splice(i, 1);
        if (state.waypointTarget === i) state.waypointTarget = -1;
        else if (state.waypointTarget > i) state.waypointTarget -= 1;
        state.selectedObs = -1;
      } else if (act === "obs-waypoints") {
        const ob = state.obstacles[i];
        if (ob && ob.motion) {
          state.waypointTarget = i;
          state.selectedObs = i;
          setTool("waypoint");
        }
      } else if (act === "obs-clear-wp") {
        const ob = state.obstacles[i];
        if (ob && ob.motion) ob.motion.waypoints = [[Number(ob.x), Number(ob.y)]];
      } else if (act === "del-fog") {
        state.fog.splice(i, 1);
      } else if (act === "del-qr") {
        state.qrs.splice(i, 1);
      } else if (act === "fog-undo") {
        state.draftFog.pop();
      } else if (act === "fog-done") {
        finishFog();
      }
      renderPanel();
      draw();
      syncMeta();
    });
  }

  canvas.addEventListener("click", onCanvasClick);
  if (toolbar) {
    toolbar.addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-tool]");
      if (!btn) return;
      const tool = btn.dataset.tool;
      if (tool === "waypoint" && state.waypointTarget < 0) {
        setStatus("请先在行人条目点『加路径点』");
        return;
      }
      setTool(tool);
    });
  }
  if (widthInput) widthInput.addEventListener("input", () => { updateSizeHint(); draw(); });
  if (heightInput) heightInput.addEventListener("input", () => { updateSizeHint(); draw(); });

  if (imageInput) {
    imageInput.addEventListener("change", () => {
      const file = imageInput.files && imageInput.files[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = () => {
        const img = new Image();
        img.onload = () => {
          state.img = img;
          state.imgW = img.naturalWidth;
          state.imgH = img.naturalHeight;
          if (!state.start) {
            dims();
            state.start = { x: r3(state.width / 2), y: r3(state.height / 2), yaw_rad: 0 };
          }
          updateSizeHint();
          resizeCanvas();
          renderPanel();
          syncMeta();
          setStatus("底图已载入，选择工具后点击画布放置对象");
        };
        img.src = reader.result;
      };
      reader.readAsDataURL(file);
    });
  }

  form.addEventListener("submit", (ev) => {
    syncMeta();
    if (!state.start) {
      ev.preventDefault();
      setStatus("请先放置起点");
      return;
    }
    if (state.draftFog.length) {
      ev.preventDefault();
      setStatus("还有未闭合的雾区：请点『完成雾区』或『撤销点』");
    }
  });

  const detailsPanel = document.getElementById("wg-panel");
  if (detailsPanel) {
    detailsPanel.addEventListener("toggle", () => {
      if (detailsPanel.open && state.img) resizeCanvas();
    });
  }
  window.addEventListener("resize", () => { if (state.img) resizeCanvas(); });

  const editEl = document.getElementById("wg-edit-data");
  let editWorld = null;
  try { editWorld = JSON.parse(editEl && editEl.textContent || "null"); } catch (e) {}
  if (editWorld && editWorld.track) {
    state.width = Number(editWorld.track.width_m) || state.width;
    state.height = Number(editWorld.track.height_m) || state.height;
    if (widthInput) widthInput.value = state.width;
    if (heightInput) heightInput.value = state.height;
    state.start = editWorld.track.start || null;
    state.obstacles = Array.isArray(editWorld.obstacles) ? editWorld.obstacles : [];
    state.fog = Array.isArray(editWorld.track.fog_polygons) ? editWorld.track.fog_polygons : [];
    state.qrs = Array.isArray(editWorld.qr_codes) ? editWorld.qr_codes : [];
    const counts = { barrel: 0, box: 0, pedestrian: 0, qr: 0 };
    state.obstacles.forEach((ob) => { if (ob && ob.type in counts) counts[ob.type] += 1; });
    state.qrs.forEach(() => { counts.qr += 1; });
    state.counters = counts;
    const img = new Image();
    img.onload = () => {
      state.img = img;
      state.imgW = img.naturalWidth;
      state.imgH = img.naturalHeight;
      updateSizeHint();
      resizeCanvas();
      renderPanel();
      syncMeta();
      setStatus("");
    };
    img.src = "/worlds/" + encodeURIComponent(editWorld.id) + "/track.png";
  }

  updateSizeHint();
  renderPanel();
  syncMeta();
})();
