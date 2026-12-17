// Free-view mouse controls: left drag orbit, right drag pan, wheel zoom.
// Uses rAF coalescing and <=30Hz POST /s/<token>/view (DESIGN §8.4).
(function () {
  const root = document.getElementById("free-view");
  if (!root) return;
  const token = root.dataset.token;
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
      fetch(`/s/${encodeURIComponent(token)}/view`, {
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

// Lower-controller algo view: poll /user/state and overlay NO SIGNAL on loss.
(function () {
  const root = document.getElementById("algo-view");
  if (!root) return;
  const token = root.dataset.token;
  const stateUrl = root.dataset.stateUrl || `/s/${encodeURIComponent(token)}/user/state`;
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
        img.src = `/s/${encodeURIComponent(token)}/user.mjpg?t=${Date.now()}`;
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
