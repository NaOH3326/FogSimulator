// Free-view mouse controls: left drag orbit, right drag pan, wheel zoom.
// Uses rAF coalescing and <=30Hz POST /s/<sid>/view.
(function () {
  const root = document.getElementById("free-view");
  if (!root) return;
  const sid = root.dataset.sid;
  const img = root.querySelector("img");
  let acc = { orbit: [0, 0], pan: [0, 0], zoom: 0 };
  let dragging = null;
  let last = { x: 0, y: 0 };
  let scheduled = false;
  let lastFlush = 0;

  function flush(now) {
    scheduled = false;
    const minGap = 33; // ~30Hz
    if (now - lastFlush < minGap) {
      scheduled = true;
      requestAnimationFrame(flush);
      return;
    }
    lastFlush = now;
    const ops = [];
    if (acc.orbit[0] || acc.orbit[1]) {
      ops.push({ op: "orbit", dx: acc.orbit[0], dy: acc.orbit[1], dz: 0 });
      acc.orbit = [0, 0];
    }
    if (acc.pan[0] || acc.pan[1]) {
      ops.push({ op: "pan", dx: acc.pan[0], dy: acc.pan[1], dz: 0 });
      acc.pan = [0, 0];
    }
    if (acc.zoom) {
      ops.push({ op: "zoom", dx: 0, dy: 0, dz: acc.zoom });
      acc.zoom = 0;
    }
    ops.forEach((body) => {
      fetch(`/s/${encodeURIComponent(sid)}/view`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }).catch(() => {});
    });
  }

  function schedule() {
    if (!scheduled) {
      scheduled = true;
      requestAnimationFrame(flush);
    }
  }

  root.addEventListener("contextmenu", (e) => e.preventDefault());
  root.addEventListener("mousedown", (e) => {
    dragging = e.button === 0 ? "orbit" : e.button === 2 ? "pan" : null;
    last = { x: e.clientX, y: e.clientY };
    e.preventDefault();
  });
  window.addEventListener("mouseup", () => { dragging = null; });
  window.addEventListener("mousemove", (e) => {
    if (!dragging) return;
    const dx = e.clientX - last.x;
    const dy = e.clientY - last.y;
    last = { x: e.clientX, y: e.clientY };
    if (dragging === "orbit") {
      acc.orbit[0] += dx; acc.orbit[1] += dy;
    } else if (dragging === "pan") {
      acc.pan[0] += dx; acc.pan[1] += dy;
    }
    schedule();
  });
  root.addEventListener("wheel", (e) => {
    e.preventDefault();
    acc.zoom += e.deltaY;
    schedule();
  }, { passive: false });
})();

// Read-only session shell text (same content exposed to agents via HTTP).
(function () {
  const root = document.getElementById("shell-view");
  if (!root) return;
  const sid = root.dataset.sid;
  let timer = null;
  async function poll() {
    try {
      const r = await fetch(`/s/${encodeURIComponent(sid)}/shell`, { cache: "no-store" });
      if (!r.ok) return;
      const text = await r.text();
      if (text !== root.textContent) {
        const atBottom = root.scrollTop + root.clientHeight >= root.scrollHeight - 24;
        root.textContent = text || "(empty)";
        if (atBottom) root.scrollTop = root.scrollHeight;
      }
    } catch (e) {
      // keep the last visible content
    }
  }
  poll();
  timer = setInterval(poll, 1000);
  window.addEventListener("fogsim:shell-refresh", poll);
})();

// Lower-controller algo view: poll /user/state and overlay NO SIGNAL on loss.
(function () {
  const root = document.getElementById("algo-view");
  if (!root) return;
  const sid = root.dataset.sid;
  const stateUrl = root.dataset.stateUrl || `/s/${encodeURIComponent(sid)}/user/state`;
  const stage = root.querySelector(".algo-stage");
  const info = root.querySelector(".signal-info");
  const img = root.querySelector("img");
  let lastOn = null;

  function apply(state) {
    const on = !!(state && state.has_signal);
    stage.classList.toggle("no-signal", !on);
    if (on) {
      const parts = [];
      if (state.width && state.height) parts.push(`${state.width}x${state.height}`);
      parts.push(state.mode ? "gray" : "color");
      if (state.fps) parts.push(`${Number(state.fps).toFixed(1)} fps`);
      if (state.age_ms != null) parts.push(`age ${Math.round(state.age_ms)}ms`);
      info.textContent = parts.join(" · ");
      if (lastOn === false && img) {
        img.src = `/s/${encodeURIComponent(sid)}/user.mjpg?t=${Date.now()}`;
      }
    } else if (state) {
      info.textContent = state.connected
        ? `no recent PUT_PROC (timeout ${state.timeout_ms}ms)`
        : "lower controller disconnected";
    } else {
      info.textContent = "waiting for signal…";
    }
    lastOn = on;
  }

  async function poll() {
    try {
      const r = await fetch(stateUrl, { cache: "no-store" });
      if (!r.ok) {
        apply(null);
        return;
      }
      apply(await r.json());
    } catch (e) {
      apply(null);
    }
  }

  poll();
  setInterval(poll, 300);
})();

// Small toast stack shared by AJAX forms.
(function () {
  let stack = null;
  function ensureStack() {
    if (stack && document.body.contains(stack)) return stack;
    stack = document.getElementById("toast-stack");
    if (!stack) {
      stack = document.createElement("div");
      stack.id = "toast-stack";
      stack.className = "toast-stack";
      stack.setAttribute("aria-live", "polite");
      document.body.appendChild(stack);
    }
    return stack;
  }
  function show(message, type, ms) {
    const text = String(message || "").trim();
    if (!text || !document.body) return null;
    const root = ensureStack();
    while (root.children.length >= 5) root.removeChild(root.firstElementChild);
    const el = document.createElement("div");
    el.className = "toast " + (type === "success" || type === "error" ? type : "info");
    el.textContent = text;
    let timer = null;
    const dismiss = () => {
      if (timer) clearTimeout(timer);
      el.classList.add("leaving");
      setTimeout(() => el.remove(), 220);
    };
    el.addEventListener("click", dismiss);
    root.appendChild(el);
    timer = setTimeout(dismiss, Math.max(1200, Number(ms) || 3600));
    return el;
  }
  window.FogToast = {
    show,
    success: (m, ms) => show(m, "success", ms),
    error: (m, ms) => show(m, "error", ms),
    info: (m, ms) => show(m, "info", ms),
  };
})();

// progressive AJAX for session/page actions (inline toast instead of error pages)
(function () {
  const patterns = [
    /^\/login$/,
    /^\/sessions\/new$/,
    /^\/sessions\/clear-finished$/,
    /^\/sessions\/[^/]+\/delete$/,
    /^\/s\/[^/]+\/(upload|compile|run|stop-program|pause|resume|reset|recordings\/start|recordings\/stop|stop)$/,
  ];
  function actionPath(raw) {
    try { return new URL(raw || location.href, location.origin).pathname; }
    catch (e) { return ""; }
  }
  function setBusy(form, busy) {
    form.querySelectorAll("button, input[type='submit']").forEach((b) => {
      if (busy) {
        if (b.dataset.prevDisabled === undefined) {
          b.dataset.prevDisabled = b.disabled ? "1" : "0";
        }
        b.disabled = true;
      } else {
        b.disabled = b.dataset.prevDisabled === "1";
        delete b.dataset.prevDisabled;
      }
    });
  }
  function toastError(msg) {
    if (window.FogToast) window.FogToast.error(msg, 5200);
    else window.alert(msg);
  }
  function plainText(html) {
    return String(html || "").replace(/<[^>]*>/g, " ")
      .replace(/\s+/g, " ").trim().slice(0, 400);
  }
  document.addEventListener("submit", async (ev) => {
    const form = ev.target;
    if (!(form instanceof HTMLFormElement)) return;
    if (ev.defaultPrevented) return;
    if (String(form.getAttribute("method") || "get").toLowerCase() !== "post") return;
    const action = form.getAttribute("action") || location.href;
    const path = actionPath(action);
    if (!patterns.some((re) => re.test(path))) return;
    ev.preventDefault();
    if (form.dataset.busy === "1") return;
    form.dataset.busy = "1";
    setBusy(form, true);
    try {
      const res = await fetch(action, {
        method: "POST",
        body: new FormData(form),
        headers: { "X-Requested-With": "fetch", "Accept": "application/json" },
        credentials: "same-origin",
      });
      const ctype = (res.headers.get("content-type") || "").toLowerCase();
      if (!ctype.includes("application/json")) {
        if (res.redirected) {
          window.location.href = res.url;
          return;
        }
        throw new Error(plainText(await res.text()) || ("HTTP " + res.status));
      }
      const data = await res.json().catch(() => null);
      if (!data) throw new Error("HTTP " + res.status);
      if (res.ok && data.ok !== false) {
        if (path.endsWith("/upload")) form.reset();
        if (data.message && window.FogToast) window.FogToast.success(data.message);
        if (data.redirect) {
          setTimeout(() => { window.location.href = data.redirect; },
                    data.message ? 220 : 0);
          return;
        }
        window.dispatchEvent(new Event("fogsim:shell-refresh"));
      } else {
        toastError(data.error || ("请求失败（HTTP " + res.status + "）"));
        window.dispatchEvent(new Event("fogsim:shell-refresh"));
      }
    } catch (err) {
      toastError((err && err.message) ? err.message : "请求失败");
    } finally {
      form.dataset.busy = "0";
      setBusy(form, false);
    }
  });
})();
