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
