// /envconfigs interactive disturbance builder: slider <-> number sync,
// preset loading, ideal reset and live JSON preview. Form still posts as a
// normal HTML form to /envconfigs/create (works without JS).
(function () {
  const form = document.getElementById("envconfig-builder");
  if (!form) return;
  const schemaEl = document.getElementById("ec-schema-data");
  const presetsEl = document.getElementById("ec-presets-data");
  const preview = document.getElementById("ec-json-preview");
  const nameEl = document.getElementById("ec-name");
  const descEl = document.getElementById("ec-description");
  const seedEl = document.getElementById("ec-seed");
  const overwriteEl = document.getElementById("ec-overwrite");
  let schema = [];
  let presets = {};
  try { schema = JSON.parse(schemaEl.textContent || "[]"); } catch (e) { schema = []; }
  try { presets = JSON.parse(presetsEl.textContent || "{}"); } catch (e) { presets = {}; }

  function byPath(path) {
    return form.querySelector('[data-ec-path="' + path + '"]');
  }
  function sliderFor(path) {
    return form.querySelector('input[type="range"][data-ec-number="' + path + '"]');
  }
  function num(v, kind) {
    if (v === "" || v == null) return NaN;
    return kind === "int" ? parseInt(v, 10) : parseFloat(v);
  }

  function collectConfig() {
    const cfg = {
      schema_version: 1,
      id: (nameEl.value || "").trim(),
      description: (descEl.value || "").trim(),
      seed: parseInt(seedEl.value || "0", 10) || 0,
    };
    for (const g of schema) {
      cfg[g.section] = {};
      for (const f of g.fields) {
        const path = g.section + "." + f.key;
        const el = byPath(path);
        if (!el) continue;
        if (f.kind === "bool") cfg[g.section][f.key] = !!el.checked;
        else if (f.kind === "select") cfg[g.section][f.key] = el.value;
        else if (f.kind === "vec") {
          const arr = [];
          for (let i = 0; i < f.n; i++) {
            const p = path + "." + i;
            arr.push(num((byPath(p) || {}).value, f.int ? "int" : "float"));
          }
          cfg[g.section][f.key] = arr;
        } else {
          cfg[g.section][f.key] = num(el.value, f.kind);
        }
      }
    }
    return cfg;
  }

  function updatePreview() {
    if (!preview) return;
    preview.textContent = JSON.stringify(collectConfig(), null, 2);
  }

  function setValue(path, value, kind) {
    const el = byPath(path);
    if (!el) return;
    el.value = value;
    const r = sliderFor(path);
    if (r) {
      const n = Number(value);
      if (Number.isFinite(n)) r.value = String(n);
    }
  }

  function fillConfig(cfg, includeMeta = true, editing = false) {
    if (!cfg) return;
    if (includeMeta) {
      if (nameEl && cfg.id != null) nameEl.value = cfg.id;
      if (descEl && cfg.description != null) descEl.value = cfg.description;
      if (seedEl && cfg.seed != null) seedEl.value = cfg.seed;
      if (overwriteEl) overwriteEl.checked = editing;
    }
    for (const g of schema) {
      const sec = cfg[g.section] || {};
      for (const f of g.fields) {
        const path = g.section + "." + f.key;
        const el = byPath(path);
        if (!el) continue;
        if (f.kind === "bool") { el.checked = !!sec[f.key]; continue; }
        if (f.kind === "select") { if (sec[f.key] != null) el.value = sec[f.key]; continue; }
        if (f.kind === "vec") {
          const arr = Array.isArray(sec[f.key]) ? sec[f.key] : f.default;
          for (let i = 0; i < f.n; i++) setValue(path + "." + i, arr[i], f.int ? "int" : "float");
          continue;
        }
        if (sec[f.key] != null) setValue(path, sec[f.key], f.kind);
      }
    }
    updatePreview();
  }

  function idealConfig() {
    const cfg = { schema_version: 1, id: "my_env", description: "", seed: 0 };
    for (const g of schema) {
      cfg[g.section] = {};
      for (const f of g.fields) {
        cfg[g.section][f.key] = Array.isArray(f.default) ? f.default.slice() : f.default;
      }
    }
    return cfg;
  }

  form.querySelectorAll('input[type="range"][data-ec-number]').forEach((r) => {
    const target = byPath(r.dataset.ecNumber);
    r.addEventListener("input", () => {
      if (target) target.value = r.value;
      updatePreview();
    });
  });
  form.querySelectorAll("[data-ec-path]").forEach((el) => {
    const handler = () => {
      if (el.type === "number" || el.dataset.ecKind) {
        const r = sliderFor(el.dataset.ecPath);
        const n = Number(el.value);
        if (r && el.value !== "" && Number.isFinite(n)) r.value = String(n);
      }
      updatePreview();
    };
    el.addEventListener("input", handler);
    el.addEventListener("change", handler);
  });
  [nameEl, descEl, seedEl].forEach((el) => {
    if (!el) return;
    el.addEventListener("input", updatePreview);
    el.addEventListener("change", updatePreview);
  });

  const presetSel = document.getElementById("ec-preset");
  const loadBtn = document.getElementById("ec-load-preset");
  const builderPanel = document.getElementById("ec-builder-panel");
  function openBuilder() {
    if (builderPanel) builderPanel.open = true;
  }
  function loadSelectedPreset() {
    if (!presetSel) return;
    const name = presetSel.value;
    if (name && presets[name]) {
      openBuilder();
      fillConfig(presets[name], true, true);
    }
  }
  if (loadBtn) loadBtn.addEventListener("click", loadSelectedPreset);
  if (presetSel) presetSel.addEventListener("change", loadSelectedPreset);
  document.querySelectorAll(".ec-load").forEach((btn) => {
    btn.addEventListener("click", () => {
      const name = btn.dataset.name;
      if (presets[name]) {
        openBuilder();
        fillConfig(presets[name], true, true);
        if (presetSel) presetSel.value = name;
        form.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    });
  });
  const resetBtn = document.getElementById("ec-reset");
  if (resetBtn) resetBtn.addEventListener("click", () => fillConfig(idealConfig(), true, false));
  const saveBtn = form.querySelector('button[type="submit"]');
  if (saveBtn) saveBtn.addEventListener("click", updatePreview);
  updatePreview();
})();
