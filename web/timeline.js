/* Source-based edit decisions use seconds on the original recording clock. */
(() => {
  const drafts = new Map();
  let current = null;
  const $ = selector => document.querySelector(selector);
  const key = (j, c) => j.id + ":" + c.id;
  const number = n => Math.round(n * 1000) / 1000;
  const escapeText = text => String(text).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const time = n => Math.max(0, n).toFixed(2);

  function video() { return $("#clipdlg video"); }
  function sourceTime() {
    const v = video();
    if (!v || !current) return null;
    if (current.sourceMode) return current.preview.start + v.currentTime;
    const c = current.clip;
    const spans = c.keep_ranges?.length ? c.keep_ranges : [[c.start, c.end]];
    let elapsed = 0;
    for (const [a,b] of spans) {
      if (v.currentTime <= elapsed + b - a) return a + v.currentTime - elapsed;
      elapsed += b - a;
    }
    return c.end;
  }
  function spans() { return drafts.get(key(current.job, current.clip)); }
  function refresh() {
    const mount = $("#cut-timeline");
    if (!mount || !current) return;
    const edit = spans();
    const preview = current.preview;
    const bars = preview ? preview.peaks.map((peak, i) => `<i style="left:${i/preview.peaks.length*100}%;height:${Math.max(2,peak*55)}px"></i>`).join("") : "";
    mount.innerHTML = `<h3>Cut timeline</h3>
      <div class="row"><button class="btn sm" type="button" data-timeline="load">Open source preview</button>
      <button class="btn sm" type="button" data-timeline="play">Preview kept parts</button>
      <button class="btn sm" type="button" data-timeline="reset">Reset segments</button></div>
      <p class="sub" role="status">${escapeText(current.note || "Open source preview to inspect frames, drag handles, or split at the playhead.")}</p>
      ${preview ? `<div class="lc-wave" aria-label="Source waveform">${bars}<input type="range" min="${preview.start}" max="${preview.end}" step="0.05" value="${preview.start}" data-timeline="seek" aria-label="Seek original source"></div>
      <div class="lc-time-labels"><span>${time(preview.start)}s</span><span>${time(preview.end)}s</span></div>` : ""}
      <div class="row"><button class="btn sm" type="button" data-timeline="mark-in">Mark in · I</button>
      <button class="btn sm" type="button" data-timeline="mark-out">Mark out · O</button>
      <button class="btn sm" type="button" data-timeline="split">Split at playhead</button></div>
      <ol class="lc-segments">${edit.map(([a,b], i) => `<li>
        <span>Segment ${i+1}</span><label>From<input type="number" step="0.05" value="${a}" data-segment="${i}" data-edge="0" aria-label="Segment ${i+1} start"></label>
        <label>To<input type="number" step="0.05" value="${b}" data-segment="${i}" data-edge="1" aria-label="Segment ${i+1} end"></label>
        <button class="btn sm" type="button" data-timeline="up" data-index="${i}" ${i===0?"disabled":""}>Earlier</button>
        <button class="btn sm" type="button" data-timeline="remove" data-index="${i}" ${edit.length===1?"disabled":""}>Remove</button>
        ${preview ? `<input type="range" min="${current.clip.start}" max="${current.clip.end}" step="0.05" value="${a}" data-segment="${i}" data-edge="0" aria-label="Drag segment ${i+1} start">
        <input type="range" min="${current.clip.start}" max="${current.clip.end}" step="0.05" value="${b}" data-segment="${i}" data-edge="1" aria-label="Drag segment ${i+1} end">` : ""}</li>`).join("")}</ol>
      <p class="sub">Kept duration ${time(edit.reduce((n,[a,b])=>n+b-a,0))}s. Update preview to render this sequence.</p>`;
  }
  async function load() {
    const selected = current;
    if (selected.preview) {
      activateSource(selected);
      return;
    }
    selected.note = "Preparing source video and waveform…"; refresh();
    try {
      const r = await fetch(`/api/jobs/${selected.job.id}/clips/${selected.clip.id}/editing`);
      const body = await r.json();
      if (!r.ok) throw Error(body.detail || "Source preview failed.");
      selected.preview = body;
      if (selected !== current) return;
      activateSource(selected);
    } catch (error) {
      if (selected !== current) return;
      selected.note = error.message; refresh();
    }
  }
  function activateSource(selected) {
    const v = video();
    if (!v) return;
    selected.sourceMode = true;
    selected.note = "Original source preview. Segment edits affect the next rendered preview.";
    v.src = `/media/${selected.job.id}/${selected.preview.file}`;
    v.load(); refresh();
  }
  window.letsclipTimeline = {
    mount(job, clip) {
      const id = key(job, clip);
      drafts.set(id, structuredClone(clip.keep_ranges?.length ? clip.keep_ranges : [[clip.start,clip.end]]));
      current = {job, clip, sourceMode:false, preview:null, sequence:false, note:""};
      refresh();
    },
    collect(job, clip) {
      if (!current || key(job, clip) !== key(current.job, current.clip)) return {};
      const start = Number($('#clipdlg [data-f="start"]').value);
      const end = Number($('#clipdlg [data-f="end"]').value);
      if (start !== clip.start || end !== clip.end) return {keep_ranges:[]};
      return {keep_ranges:structuredClone(spans())};
    },
    rendered(job, clip) {
      if (!current) return;
      if (clip.start !== current.clip.start || clip.end !== current.clip.end) current.preview = null;
      current.clip = clip;
      current.sourceMode = false;
      current.sequence = false;
      if (clip.status === "done") {
        drafts.set(key(job, clip), structuredClone(clip.keep_ranges?.length ? clip.keep_ranges : [[clip.start,clip.end]]));
        refresh();
      }
    },
    close() { if (current) drafts.delete(key(current.job,current.clip)); current = null; },
  };
  document.addEventListener("change", event => {
    const input = event.target;
    if (!current || !input.matches("#cut-timeline [data-segment]")) return;
    const row = spans()[Number(input.dataset.segment)], edge = Number(input.dataset.edge), old = row[edge];
    row[edge] = number(Number(input.value));
    if (!Number.isFinite(row[edge]) || row[0] < current.clip.start || row[1] > current.clip.end || row[1]-row[0]<0.1
        || spans().some(other => other !== row && row[0]<other[1] && row[1]>other[0])) {
      row[edge] = old; current.note = "Keep non-overlapping segments inside the clip bounds.";
    }
    refresh();
  });
  document.addEventListener("input", event => {
    const input = event.target;
    if (current?.sourceMode && input.matches('[data-timeline="seek"]')) video().currentTime = Number(input.value)-current.preview.start;
  });
  document.addEventListener("click", async event => {
    const button = event.target.closest("[data-timeline]");
    if (!button || !current || button.tagName === "INPUT") return;
    const action = button.dataset.timeline, edit = spans(), index = Number(button.dataset.index);
    if (action === "load") return load();
    if (action === "reset") { drafts.set(key(current.job,current.clip), [[current.clip.start,current.clip.end]]); refresh(); return; }
    if (action === "remove" && edit.length>1) edit.splice(index,1);
    if (action === "up" && index>0) [edit[index-1],edit[index]]=[edit[index],edit[index-1]];
    if (["split","mark-in","mark-out"].includes(action)) {
      if (!current.sourceMode) { current.note="Open source preview first for precise cut marks."; refresh(); return; }
      const at = sourceTime(), found=edit.findIndex(([a,b])=>at>a+0.1 && at<b-0.1);
      if (found<0) { current.note="Move the playhead inside a kept segment."; refresh(); return; }
      if (action==="split" && edit.length<16) edit.splice(found,1,[edit[found][0],number(at)],[number(at),edit[found][1]]);
      if (action==="mark-in") edit[found][0]=number(at);
      if (action==="mark-out") edit[found][1]=number(at);
    }
    if (action==="play") {
      if (!current.sourceMode) { await load(); if (!current?.sourceMode) return; }
      current.sequence = true; current.sequenceIndex = 0;
      video().currentTime=edit[0][0]-current.preview.start;
      video().play().catch(()=>{});
    }
    refresh();
  });
  document.addEventListener("timeupdate", event => {
    if (!current?.sourceMode || event.target!==video() || !current.sequence) return;
    const edit=spans(), row=edit[current.sequenceIndex];
    if (!row) { current.sequence=false; return; }
    if (sourceTime()>=row[1]-0.04) {
      current.sequenceIndex++;
      if (current.sequenceIndex>=edit.length) { current.sequence=false; video().pause(); }
      else video().currentTime=edit[current.sequenceIndex][0]-current.preview.start;
    }
  }, true);
  document.addEventListener("keydown", event => {
    if (!$("#clipdlg")?.open || event.target.closest("input,textarea,select,[contenteditable=true]") || event.ctrlKey || event.metaKey || event.altKey) return;
    const v=video(); if (!v) return;
    if(event.code==="Space") { event.preventDefault(); v.paused?v.play().catch(()=>{}):v.pause(); }
    if(["ArrowLeft","ArrowRight"].includes(event.code)) { event.preventDefault(); v.currentTime=Math.max(0,v.currentTime+(event.code==="ArrowRight"?1:-1)*(event.shiftKey?5:0.04)); }
    if(event.code==="KeyI" || event.code==="KeyO") { event.preventDefault(); $(`[data-timeline="${event.code==="KeyI"?"mark-in":"mark-out"}"]`)?.click(); }
  });
})();
