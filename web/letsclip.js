/* Local appearance choices, search and keyboard access for the letsclip shell. */
(() => {
  "use strict";
  const preferenceKey = "letsclip.appearance.v1";
  const defaults = {theme: "light", blur: 22, reduced: false, background: "coast", customImage: ""};
  const themes = new Set(["light", "dark", "system"]);
  const backgrounds = new Set(["coast", "soft", "custom"]);
  const root = document.documentElement;
  const systemTheme = window.matchMedia("(prefers-color-scheme: dark)");
  const icon = name => {
    const paths = {search: '<circle cx="10.7" cy="10.7" r="6.7"/><path d="m16 16 4.5 4.5"/>',
      appearance: '<circle cx="12" cy="12" r="8"/><path d="M12 4v16M12 7a5 5 0 0 1 0 10"/>',
      close: '<path d="m6 6 12 12M18 6 6 18"/>'};
    return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name] || paths.search}</svg>`;
  };
  const escapeHtml = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));

  function readPreferences() {
    try {
      const saved = JSON.parse(localStorage.getItem(preferenceKey) || "{}");
      return {
        theme: themes.has(saved.theme) ? saved.theme : defaults.theme,
        blur: Number.isFinite(saved.blur) ? Math.max(0, Math.min(40, saved.blur)) : defaults.blur,
        reduced: saved.reduced === true,
        background: backgrounds.has(saved.background) ? saved.background : defaults.background,
        customImage: typeof saved.customImage === "string" && /^data:image\/(?:webp|png|jpeg);base64,[A-Za-z0-9+/=]+$/.test(saved.customImage)
          && saved.customImage.length < 1500000 ? saved.customImage : ""
      };
    } catch { return {...defaults}; }
  }

  let preferences = readPreferences();
  function applyPreferences() {
    const theme = preferences.theme === "system" ? (systemTheme.matches ? "dark" : "light") : preferences.theme;
    root.dataset.lcTheme = theme;
    const toggle = document.querySelector("#lc-dark-switch");
    if (toggle) toggle.checked = theme === "dark";
    const fallback = document.querySelector("#lc-theme-fallback");
    if (fallback) fallback.textContent = theme === "dark" ? "Light mode" : "Dark mode";
    root.dataset.lcReduced = String(preferences.reduced);
    root.style.setProperty("--lc-blur", `${preferences.blur}px`);
    root.style.setProperty("--lc-photo-blur", `${Math.max(8, preferences.blur)}px`);
    root.style.setProperty("--lc-photo-opacity", preferences.reduced || preferences.background === "soft" ? ".20" : ".82");
    if (preferences.background === "custom" && preferences.customImage) {
      root.style.setProperty("--lc-photo", `url("${preferences.customImage}")`);
    } else root.style.removeProperty("--lc-photo");
  }
  function savePreferences(next) {
    try {
      localStorage.setItem(preferenceKey, JSON.stringify(next));
      preferences = next;
      applyPreferences();
      return true;
    } catch {
      const status = document.querySelector("#lc-appearance-status");
      if (status) status.textContent = "This browser could not save that choice. Try a smaller background image.";
      return false;
    }
  }
  applyPreferences();
  systemTheme.addEventListener?.("change", applyPreferences);
  window.addEventListener("storage", event => {
    if (event.key === preferenceKey || event.key === null) { preferences = readPreferences(); applyPreferences(); }
  });

  function makeDialog(id, title, body) {
    let dialog = document.getElementById(id);
    if (!dialog) {
      dialog = document.createElement("dialog");
      dialog.id = id;
      dialog.className = "lc-panel";
      dialog.setAttribute("aria-labelledby", `${id}-title`);
      document.body.append(dialog);
      dialog.addEventListener("click", event => { if (event.target === dialog) dialog.close(); });
    }
    dialog.innerHTML = `<div class="lc-dialog-body"><header><h2 id="${id}-title">${title}</h2><button type="button" class="icon-btn" data-lc-close aria-label="Close">${icon("close")}</button></header>${body}</div>`;
    dialog.querySelector("[data-lc-close]").onclick = () => dialog.close();
    return dialog;
  }

  function openAppearance() {
    if (document.querySelector("dialog[open]")) return;
    const dialog = makeDialog("lc-appearance", "Appearance", `
      <p class="lc-help">Personalise this browser. Your background image stays on this device.</p>
      <div class="lc-appearance-grid">
        <label>Theme<select id="lc-theme"><option value="light">Light</option><option value="dark">Dark</option><option value="system">Use device theme</option></select></label>
        <label>Background<select id="lc-background"><option value="coast">Coastal light</option><option value="soft">Subtle backdrop</option><option value="custom">My image</option></select></label>
        <label class="lc-wide">Glass blur <span id="lc-blur-value"></span><input id="lc-blur" type="range" min="0" max="40" step="1" aria-label="Glass blur"></label>
        <label class="lc-check lc-wide"><input id="lc-reduced" type="checkbox">Reduce transparency for stronger text contrast</label>
        <label class="lc-wide">Background image<input id="lc-background-file" type="file" accept="image/png,image/jpeg,image/webp"><span class="lc-help">PNG, JPEG or WebP up to 5 MB.</span></label>
      </div>
      <p class="lc-file-status" id="lc-appearance-status" role="status"></p>
      <div class="row"><button type="button" class="btn" id="lc-reset-appearance">Reset appearance</button><button type="button" class="btn primary" data-lc-close>Done</button></div>`);
    dialog.querySelectorAll("[data-lc-close]").forEach(button => button.onclick = () => dialog.close());
    const theme = dialog.querySelector("#lc-theme");
    const background = dialog.querySelector("#lc-background");
    const blur = dialog.querySelector("#lc-blur");
    const reduced = dialog.querySelector("#lc-reduced");
    const status = dialog.querySelector("#lc-appearance-status");
    function refresh() {
      theme.value = preferences.theme;
      background.value = preferences.background;
      blur.value = preferences.blur;
      reduced.checked = preferences.reduced;
      dialog.querySelector("#lc-blur-value").textContent = `${preferences.blur}px`;
    }
    function update() {
      const next = {...preferences, theme: theme.value, background: background.value, blur: Number(blur.value), reduced: reduced.checked};
      if (next.background === "custom" && !next.customImage) {
        status.textContent = "Choose a background image below to use My image.";
        next.background = preferences.background;
      } else status.textContent = "Appearance saved for this browser.";
      if (savePreferences(next)) refresh();
    }
    theme.addEventListener("change", update);
    background.addEventListener("change", update);
    blur.addEventListener("input", update);
    reduced.addEventListener("change", update);
    dialog.querySelector("#lc-reset-appearance").onclick = () => {
      if (savePreferences({...defaults})) { refresh(); status.textContent = "Default appearance restored."; }
    };
    dialog.querySelector("#lc-background-file").onchange = async event => {
      const file = event.target.files?.[0];
      if (!file) return;
      if (!["image/png", "image/jpeg", "image/webp"].includes(file.type) || file.size > 5 * 1024 * 1024) {
        status.textContent = "Choose a PNG, JPEG or WebP image smaller than 5 MB.";
        event.target.value = "";
        return;
      }
      status.textContent = "Preparing backgroundâ€¦";
      let bitmap;
      try {
        bitmap = await createImageBitmap(file);
        const scale = Math.min(1, 1600 / Math.max(bitmap.width, bitmap.height));
        const canvas = document.createElement("canvas");
        canvas.width = Math.max(1, Math.round(bitmap.width * scale));
        canvas.height = Math.max(1, Math.round(bitmap.height * scale));
        const context = canvas.getContext("2d");
        if (!context) throw new Error("Image processing unavailable");
        context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        const data = canvas.toDataURL("image/webp", .75);
        if (data.length > 1500000) throw new Error("Image is too large");
        if (savePreferences({...preferences, background: "custom", customImage: data})) {
          refresh(); status.textContent = "Your background is saved on this device.";
        }
      } catch { status.textContent = "This image could not be used. Try another PNG, JPEG or WebP."; }
      finally { bitmap?.close(); event.target.value = ""; }
    };
    refresh();
    dialog.showModal();
    theme.focus();
  }

  function availableRecords() {
    try {
      const records = [];
      for (const creator of S.creators || []) records.push({kind: "Creator", title: creator.name || "Creator", creator: creator.id});
      for (const job of S.jobs || []) {
        records.push({kind: "Recording / video", title: job.title || job.source?.name || "Untitled video", jid: job.id});
        for (const clip of job.clips || []) records.push({kind: "Clip", title: clip.post_text?.youtube?.title || clip.title || clip.hook || "Untitled clip", jid: job.id, cid: clip.id, detail: job.title || ""});
      }
      return records;
    } catch { return []; }
  }
  function openSearch() {
    if (document.querySelector("dialog[open]")) return;
    const dialog = makeDialog("lc-search", "Find your next edit", `
      <label class="f">Search recordings, clips or creators<input id="lc-search-input" type="search" placeholder="Name, clip title, or creator" autocomplete="off"></label>
      <div class="lc-search-results" id="lc-search-results"></div><p class="lc-help">Searches your saved library. Press Escape to close.</p>`);
    const input = dialog.querySelector("#lc-search-input");
    const results = dialog.querySelector("#lc-search-results");
    let matches = [];
    function update() {
      const query = input.value.trim().toLocaleLowerCase();
      const records = availableRecords();
      matches = records.filter(record => !query || `${record.title} ${record.detail || ""}`.toLocaleLowerCase().includes(query)).slice(0, 35);
      results.innerHTML = matches.length ? matches.map((item, index) => `<button type="button" class="lc-search-result" data-lc-result="${index}"><b>${escapeHtml(item.title)}</b><span>${escapeHtml(item.kind)}${item.detail ? ` Â· ${escapeHtml(item.detail)}` : ""}</span></button>`).join("")
        : `<p class="lc-search-empty">${query ? "No matches in your library." : "Your saved recordings and clips will appear here."}</p>`;
    }
    results.onclick = event => {
      const target = event.target.closest("[data-lc-result]");
      const result = target && matches[Number(target.dataset.lcResult)];
      if (!result) return;
      dialog.close();
      if (result.creator) { go(`c:${result.creator}`); return; }
      go("library");
      if (result.cid) openClip(result.jid, result.cid);
      else {
        const section = document.querySelector(`section[data-job="${CSS.escape(result.jid)}"]`);
        section?.scrollIntoView({block: "start", behavior: "smooth"});
      }
    };
    input.addEventListener("input", update);
    input.addEventListener("keydown", event => {
      if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); dialog.close(); return; }
      if (event.key === "ArrowDown") { event.preventDefault(); results.querySelector("button")?.focus(); }
      if (event.key === "Enter") { event.preventDefault(); results.querySelector("button")?.click(); }
    });
    update(); dialog.showModal(); input.focus();
  }

  let themeTimer;
  function toggleTheme(dark = root.dataset.lcTheme !== "dark") {
    root.classList.add("lc-theme-changing");
    clearTimeout(themeTimer);
    savePreferences({...preferences, theme: dark ? "dark" : "light"});
    themeTimer = setTimeout(() => root.classList.remove("lc-theme-changing"), 350);
  }
  function installShellControls() {
    const topbar = document.querySelector(".topbar");
    if (topbar && !document.getElementById("lc-search-button")) {
      const button = document.createElement("button");
      button.id = "lc-search-button";
      button.className = "lc-search-trigger";
      button.type = "button";
      button.setAttribute("aria-label", "Search recordings, clips and creators");
      button.innerHTML = `${icon("search")}<span class="lc-search-label">Search your library</span><kbd>Ctrl K</kbd>`;
      button.onclick = openSearch;
      topbar.insertBefore(button, topbar.querySelector("#actions"));
    }
    if (topbar && !document.getElementById("lc-theme-control")) {
      const control = document.createElement("div");
      control.id = "lc-theme-control";
      control.className = "lc-theme-toggle";
      control.innerHTML = '<sl-switch id="lc-dark-switch" aria-label="Dark mode">Dark mode</sl-switch><button type="button" id="lc-theme-fallback">Dark mode</button>';
      const toggle = control.querySelector("sl-switch");
      const dark = root.dataset.lcTheme === "dark";
      toggle.checked = dark;
      if (dark) toggle.setAttribute("checked", "");
      toggle.addEventListener("sl-change", () => toggleTheme(toggle.checked));
      control.querySelector("button").onclick = () => toggleTheme();
      topbar.insertBefore(control, topbar.querySelector("#actions"));
    }
    const foot = document.getElementById("foot");
    if (foot && !foot.querySelector(".lc-appearance-nav")) {
      const button = document.createElement("button");
      button.className = "nav-item lc-appearance-nav";
      button.type = "button";
      button.title = "Appearance";
      button.innerHTML = `${icon("appearance")}<span class="label">Appearance</span>`;
      button.onclick = openAppearance;
      foot.append(button);
    }
    const settingsNav = document.querySelector(".set-nav");
    if (settingsNav && !settingsNav.querySelector("[data-lc-appearance]")) {
      const button = document.createElement("button");
      button.className = "set-link";
      button.type = "button";
      button.dataset.lcAppearance = "";
      button.innerHTML = `${icon("appearance")}<span><b>Appearance</b><small>Theme, glass and background</small></span>`;
      button.onclick = openAppearance;
      settingsNav.append(button);
    }
  }
  let shellScheduled = false;
  const observer = new MutationObserver(() => {
    if (shellScheduled) return;
    shellScheduled = true;
    requestAnimationFrame(() => { shellScheduled = false; installShellControls(); });
  });
  function start() {
    installShellControls();
    const app = document.getElementById("app");
    if (app) observer.observe(app, {childList: true, subtree: true});
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start, {once: true});
  else start();
  document.addEventListener("keydown", event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
      event.preventDefault(); openSearch(); return;
    }
  }, true);
})();
