// FogSim theme registry: CSS color tokens, presets, localStorage persistence and picker UI.
(function () {
  "use strict";

  const STORAGE_KEY = "fogsim.theme.v1";

  const TOKENS = [
    { key: "bg", cssVar: "--bg", label: "背景" },
    { key: "bgSoft", cssVar: "--bg-soft", label: "次级背景" },
    { key: "panel", cssVar: "--panel", label: "面板" },
    { key: "panel2", cssVar: "--panel-2", label: "标题栏" },
    { key: "line", cssVar: "--line", label: "边框" },
    { key: "text", cssVar: "--text", label: "主文字" },
    { key: "muted", cssVar: "--muted", label: "次要文字" },
    { key: "accent", cssVar: "--accent", label: "主强调" },
    { key: "accent2", cssVar: "--accent-2", label: "次强调" },
    { key: "ok", cssVar: "--ok", label: "成功" },
    { key: "warn", cssVar: "--warn", label: "警告" },
    { key: "danger", cssVar: "--danger", label: "危险" },
  ];

  const PRESETS = [
    {
      id: "phosphor-green",
      name: "GREEN",
      label: "Phosphor Green",
      tokens: {
        bg: "#050805", bgSoft: "#08100a", panel: "#0a140d", panel2: "#0f1f14",
        line: "#1f3a28", text: "#c8f7d0", muted: "#6e9a78", accent: "#7dff8a",
        accent2: "#63d9ff", ok: "#67e480", warn: "#ffd166", danger: "#ff6b6b",
      },
    },
    {
      id: "amber-crt",
      name: "AMBER",
      label: "Amber CRT",
      tokens: {
        bg: "#0b0803", bgSoft: "#130e05", panel: "#171006", panel2: "#21180a",
        line: "#4a3515", text: "#ffe0a3", muted: "#b8935a", accent: "#ffb000",
        accent2: "#ffd875", ok: "#d7e36a", warn: "#ff8c42", danger: "#ff5d5d",
      },
    },
    {
      id: "cyan-tui",
      name: "CYAN",
      label: "Cyan TUI",
      tokens: {
        bg: "#04080e", bgSoft: "#07121a", panel: "#091822", panel2: "#0d2431",
        line: "#1c4354", text: "#d3f4ff", muted: "#78a5b8", accent: "#63e6ff",
        accent2: "#7aa7ff", ok: "#57d99a", warn: "#ffd166", danger: "#ff6b7a",
      },
    },
    {
      id: "magenta-synth",
      name: "MAGENTA",
      label: "Magenta Synth",
      tokens: {
        bg: "#0c0514", bgSoft: "#140a20", panel: "#170c24", panel2: "#22112f",
        line: "#43245e", text: "#f4dcff", muted: "#a583bd", accent: "#ff6ad5",
        accent2: "#5ce1ff", ok: "#6ef0a0", warn: "#ffd166", danger: "#ff5f6d",
      },
    },
    {
      id: "mono-ice",
      name: "ICE",
      label: "Mono Ice",
      tokens: {
        bg: "#090c10", bgSoft: "#10151b", panel: "#151c24", panel2: "#1b252f",
        line: "#31404f", text: "#e6eef6", muted: "#93a3b3", accent: "#9fd8ff",
        accent2: "#7fb8ff", ok: "#8fe3b0", warn: "#f0cf7a", danger: "#ff8a8a",
      },
    },
  ];

  const DEFAULT_PRESET = "phosphor-green";
  const HEX_RE = /^#[0-9a-fA-F]{6}$/;

  let activePreset = DEFAULT_PRESET;
  let current = copyTokens(presetById(DEFAULT_PRESET).tokens);

  function copyTokens(tokens) {
    const out = {};
    TOKENS.forEach(({ key }) => { out[key] = tokens[key]; });
    return out;
  }

  function presetById(id) {
    return PRESETS.find((p) => p.id === id) || PRESETS[0];
  }

  function matchesPreset(tokens) {
    return PRESETS.find((p) => TOKENS.every(({ key }) => tokens[key] === p.tokens[key])) || null;
  }

  function normalize(saved) {
    const base = presetById(activePreset).tokens;
    const out = {};
    TOKENS.forEach(({ key }) => {
      const raw = saved && saved.tokens ? saved.tokens[key] : null;
      out[key] = typeof raw === "string" && HEX_RE.test(raw.trim())
        ? raw.trim().toLowerCase()
        : base[key];
    });
    return out;
  }

  function loadSaved() {
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      if (!raw) return null;
      const data = JSON.parse(raw);
      return data && typeof data === "object" ? data : null;
    } catch (e) {
      return null;
    }
  }

  function save() {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify({
        preset: activePreset,
        tokens: current,
      }));
    } catch (e) {
      // storage can be disabled; theme still applies for this page load
    }
  }

  function hexToRgb(hex) {
    const n = parseInt(hex.slice(1), 16);
    return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255 };
  }

  function rgba(hex, alpha) {
    const c = hexToRgb(hex);
    return `rgba(${c.r}, ${c.g}, ${c.b}, ${alpha})`;
  }

  function inkFor(hex) {
    const c = hexToRgb(hex);
    return (c.r * 299 + c.g * 587 + c.b * 114) / 1000 > 145 ? "#050805" : "#f4fff6";
  }

  function apply() {
    const root = document.documentElement;
    TOKENS.forEach(({ key, cssVar }) => root.style.setProperty(cssVar, current[key]));
    root.style.setProperty("--accent-soft", rgba(current.accent, 0.16));
    root.style.setProperty("--accent-faint", rgba(current.accent, 0.07));
    root.style.setProperty("--accent-line", rgba(current.accent, 0.55));
    root.style.setProperty("--grid", rgba(current.accent, 0.045));
    root.style.setProperty("--ok-soft", rgba(current.ok, 0.16));
    root.style.setProperty("--warn-soft", rgba(current.warn, 0.16));
    root.style.setProperty("--danger-soft", rgba(current.danger, 0.16));
    root.style.setProperty("--line-soft", rgba(current.line, 0.55));
    root.style.setProperty("--on-accent", inkFor(current.accent));
    root.style.setProperty("--on-danger", inkFor(current.danger));
    const match = matchesPreset(current);
    root.setAttribute("data-theme", match ? match.id : "custom");
    try {
      window.dispatchEvent(new Event("fogsim:theme-change"));
    } catch (e) {
      // no window event support; theme colors are already applied
    }
  }

  function adopt(saved) {
    activePreset = presetById(saved && saved.preset).id;
    current = normalize(saved);
    apply();
  }

  adopt(loadSaved());

  let panel = null;
  let toggle = null;
  let presetButtons = [];
  let rowInputs = {};

  function setToken(key, value, source) {
    const token = TOKENS.find((t) => t.key === key);
    if (!token || typeof value !== "string") return false;
    const v = value.trim();
    if (!HEX_RE.test(v)) return false;
    current[key] = v.toLowerCase();
    apply();
    save();
    syncTokenInputs(key, source);
    renderPresetState();
    return true;
  }

  function setPreset(id) {
    const preset = presetById(id);
    activePreset = preset.id;
    current = copyTokens(preset.tokens);
    apply();
    save();
    syncAllTokenInputs();
    renderPresetState();
  }

  function resetTheme() {
    setPreset(activePreset);
  }

  function syncTokenInputs(key, source) {
    const pair = rowInputs[key];
    if (!pair) return;
    if (pair.color && pair.color !== source) pair.color.value = current[key];
    if (pair.hex && pair.hex !== source) pair.hex.value = current[key];
  }

  function syncAllTokenInputs() {
    TOKENS.forEach(({ key }) => syncTokenInputs(key));
  }

  function renderPresetState() {
    if (!panel) return;
    const match = matchesPreset(current);
    presetButtons.forEach((btn) => {
      const active = !!match && match.id === btn.dataset.preset;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });
    const status = panel.querySelector(".theme-status");
    if (status) {
      status.textContent = match
        ? `PRESET: ${match.name}`
        : `PRESET: CUSTOM / ${presetById(activePreset).name}`;
    }
  }

  function setOpen(open) {
    if (!panel || !toggle) return;
    panel.hidden = !open;
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
    toggle.classList.toggle("active", open);
  }

  function buildPanel() {
    const footer = document.createElement("aside");
    footer.id = "theme-panel";
    footer.className = "theme-panel";
    footer.hidden = true;
    footer.setAttribute("aria-label", "Theme settings");
    footer.innerHTML =
      '<div class="theme-panel-head">' +
        '<span class="theme-title">+--[ THEME ]</span>' +
        '<button type="button" class="small theme-close">[ CLOSE ]</button>' +
      '</div>' +
      '<div class="theme-presets" role="group" aria-label="Presets"></div>' +
      '<div class="theme-status"></div>' +
      '<div class="theme-rows"></div>' +
      '<div class="theme-foot">' +
        '<button type="button" class="small theme-reset">[ RESET ]</button>' +
        '<span class="theme-hint">LIVE · 保存在本机</span>' +
      '</div>';

    const presetWrap = footer.querySelector(".theme-presets");
    PRESETS.forEach((p) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "theme-preset";
      btn.dataset.preset = p.id;
      btn.textContent = `[ ${p.name} ]`;
      btn.title = p.label;
      btn.addEventListener("click", () => setPreset(p.id));
      presetWrap.appendChild(btn);
      presetButtons.push(btn);
    });

    const rows = footer.querySelector(".theme-rows");
    TOKENS.forEach((token) => {
      const row = document.createElement("label");
      row.className = "theme-row";
      row.title = token.label;

      const keyEl = document.createElement("span");
      keyEl.className = "theme-key";
      keyEl.textContent = token.key;

      const labelEl = document.createElement("span");
      labelEl.className = "theme-label";
      labelEl.textContent = token.label;

      const color = document.createElement("input");
      color.type = "color";
      color.value = current[token.key];
      color.dataset.token = token.key;
      color.setAttribute("aria-label", token.label + " 颜色");

      const hex = document.createElement("input");
      hex.type = "text";
      hex.className = "theme-hex";
      hex.value = current[token.key];
      hex.dataset.token = token.key;
      hex.maxLength = 7;
      hex.spellcheck = false;
      hex.setAttribute("aria-label", token.label + " 色值");

      color.addEventListener("input", () => setToken(token.key, color.value, color));
      color.addEventListener("change", () => setToken(token.key, color.value, color));
      hex.addEventListener("input", () => {
        if (HEX_RE.test(hex.value.trim())) setToken(token.key, hex.value, hex);
      });
      hex.addEventListener("change", () => {
        const v = hex.value.trim();
        if (HEX_RE.test(v)) setToken(token.key, v, hex);
        else hex.value = current[token.key];
      });

      row.append(keyEl, labelEl, color, hex);
      rows.appendChild(row);
      rowInputs[token.key] = { color, hex };
    });

    footer.querySelector(".theme-close").addEventListener("click", () => setOpen(false));
    footer.querySelector(".theme-reset").addEventListener("click", resetTheme);
    document.body.appendChild(footer);
    return footer;
  }

  function markActiveNav() {
    const path = window.location.pathname;
    const items = [
      { href: "/", active: path === "/" || path.startsWith("/s/") },
      { href: "/worlds", active: path === "/worlds" || path.startsWith("/worlds/") },
      { href: "/vehicles", active: path === "/vehicles" || path.startsWith("/vehicles/") },
      { href: "/envconfigs", active: path === "/envconfigs" || path.startsWith("/envconfigs/") },
    ];
    items.forEach(({ href, active }) => {
      if (!active) return;
      document.querySelectorAll("header a").forEach((a) => {
        if (a.getAttribute("href") === href) {
          a.classList.add("active");
          a.setAttribute("aria-current", "page");
        }
      });
    });
  }

  function initUI() {
    if (document.getElementById("theme-panel")) return;
    markActiveNav();
    panel = buildPanel();
    toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "theme-toggle";
    toggle.textContent = "[ THEME ]";
    toggle.title = "配色主题";
    toggle.setAttribute("aria-controls", "theme-panel");
    toggle.setAttribute("aria-expanded", "false");
    const header = document.querySelector("header");
    if (header) {
      const spacer = header.querySelector(".spacer");
      if (spacer) spacer.insertAdjacentElement("afterend", toggle);
      else header.appendChild(toggle);
    } else {
      toggle.classList.add("theme-toggle-float");
      document.body.appendChild(toggle);
    }
    toggle.addEventListener("click", () => setOpen(panel.hidden));
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") setOpen(false);
    });
    document.addEventListener("click", (ev) => {
      if (!panel || panel.hidden) return;
      const t = ev.target;
      if (panel.contains(t) || toggle.contains(t)) return;
      setOpen(false);
    });
    window.addEventListener("storage", (ev) => {
      if (ev.key !== STORAGE_KEY) return;
      adopt(loadSaved());
      syncAllTokenInputs();
      renderPresetState();
    });
    syncAllTokenInputs();
    renderPresetState();
  }

  window.FogTheme = {
    tokens: TOKENS.slice(),
    presets: PRESETS,
    setPreset,
    setToken,
    reset: resetTheme,
    open: () => setOpen(true),
    close: () => setOpen(false),
    get state() {
      const match = matchesPreset(current);
      return { preset: match ? match.id : "custom", base: activePreset, tokens: copyTokens(current) };
    },
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initUI, { once: true });
  } else {
    initUI();
  }
})();
