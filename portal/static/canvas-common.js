// Shared canvas helpers for the Worlds page editors (worldgen.js / routegen.js).
(function () {
  function r3(v) { return Math.round(Number(v) * 1000) / 1000; }

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function setStatus(el, msg) {
    if (el) el.textContent = msg || "";
  }

  function viewSize(canvas, imgW, imgH) {
    const W = canvas.clientWidth || 800;
    const H = imgW ? W * imgH / imgW : 500;
    return { W, H };
  }

  function w2c(x, y, width, height, W, H) {
    return [x / width * W, (1 - y / height) * H];
  }

  function c2w(clientX, clientY, canvas, width, height) {
    const rect = canvas.getBoundingClientRect();
    const mx = (clientX - rect.left) / Math.max(1, rect.width);
    const my = (clientY - rect.top) / Math.max(1, rect.height);
    return {
      x: r3(Math.max(0, Math.min(1, mx)) * width),
      y: r3(Math.max(0, Math.min(1, 1 - my)) * height),
    };
  }

  function resizeCanvas(canvas, ctx, placeholder, img, onResize) {
    if (!img) return;
    const dpr = window.devicePixelRatio || 1;
    const W = Math.max(200, (canvas.parentElement ? canvas.parentElement.clientWidth : 800) - 16);
    const H = W * img.naturalHeight / Math.max(1, img.naturalWidth);
    canvas.style.display = "block";
    if (placeholder) placeholder.style.display = "none";
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    onResize();
  }

  window.FogCanvas = {
    r3, esc, setStatus, viewSize, w2c, c2w, resizeCanvas,
  };
})();
