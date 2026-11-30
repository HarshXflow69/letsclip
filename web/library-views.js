/* Three distinct library surfaces; keep existing clip and archive actions. */
function drawLibraryView(root) {
  const mode = S.libraryFilter || 'sources';
  root.dataset.libraryMode = mode;
  const sources = S.jobs.filter(j => !pendingDeletes.has(videoDeleteKey(j.id)));
  const recordings = sources.filter(j => j.kind === 'live');
  const cuts = sources.flatMap(j => j.clips.filter(c => !pendingDeletes.has(clipDeleteKey(j.id,c.id))).map(c => ({j,c})));
  const items = mode === 'recordings' ? recordings : sources;
  const ready = cuts.filter(({c}) => c.status === 'done').length;
  const summary = mode === 'clips' ? `${cuts.length} cuts · ${ready} ready to export` : mode === 'recordings' ? `${recordings.length} sessions · ${recordings.filter(j=>j.archive_status==='ready').length} saved archives` : `${sources.length} source videos · ${sources.filter(j=>['running','queued'].includes(j.status)).length} processing`;
  const intro = `<header class="lc-library-intro"><div><span class="lc-eyebrow">${mode === 'clips' ? 'EXPORT SHELF' : mode === 'recordings' ? 'SESSION ARCHIVE' : 'SOURCE LIBRARY'}</span><h2>${mode === 'clips' ? 'Your cuts, all together' : mode === 'recordings' ? 'Every session has a story' : 'Start with the source'}</h2><p>${summary}</p></div><span class="lc-library-symbol">${ic(mode==='clips'?'scissors':mode==='recordings'?'radio':'film')}</span></header>`;
  let body;
  if (mode === 'clips') {
    body = cuts.length ? `<div class="grid lc-export-grid">${cuts.sort((a,b)=>(b.c.made_at||b.j.created)-(a.c.made_at||a.j.created)).map(({j,c})=>`<div class="lc-export-item" data-cut="${esc(j.id+':'+c.id)}">${clipHtml(j,c)}<p class="lc-source-credit" title="${esc(j.title||j.source.name)}">${ic('film')}${esc(j.title||j.source.name)}</p></div>`).join('')}</div>` : '<div class="empty"><b>No cuts yet</b>Make clips from a source video or a saved recording first.</div>';
  } else if (mode === 'recordings') {
    body = items.length ? `<div class="lc-session-list">${items.map(j=>`<section class="job lc-session" data-job="${esc(j.id)}"><div class="lc-session-label"><span>${j.status==='live'?'● RECORDING NOW':j.archive_status==='ready'?'ARCHIVE SAVED':j.archive_status==='saving'?'SAVING ARCHIVE':j.archive_status==='error'?'ARCHIVE NEEDS ATTENTION':'SESSION ENDED'}</span><span>${new Date(j.created*1000).toLocaleDateString()}</span></div>${j.status==='live'?liveHtml(j):jobHtml(j,false)}${j.archive_status!=='ready'&&!['saving','error'].includes(j.archive_status)&&j.status!=='live'?'<p class="help">No full archive saved for this session. Existing clip exports are in Clips.</p>':''}</section>`).join('')}</div>` : '<div class="empty"><b>No recorded sessions yet</b>Add a creator and start recording. Enable Keep full recording to save an archive.</div>';
  } else {
    body = items.length ? `<div class="lc-source-list">${items.map(j=>`<section class="job lc-source-row" data-job="${esc(j.id)}">${jobHtml(j,false)}<div class="lc-source-bottom"><span class="pill">${j.source.type==='file'?'Uploaded video':j.kind==='live'?'Stream session':'Video link'}</span><button class="btn sm" data-act="sourceexpand" data-j="${esc(j.id)}" aria-expanded="${S.expandedSource===j.id}">${S.expandedSource===j.id?'Hide cuts':'View '+j.clips.length+(j.clips.length===1?' cut':' cuts')} ${ic('chevron')}</button></div>${S.expandedSource===j.id?`<div class="grid lc-source-cuts">${j.clips.map(c=>clipHtml(j,c)).join('')||'<p class="sub">No cuts generated for this source yet.</p>'}</div>`:''}</section>`).join('')}</div>` : '<div class="empty"><b>Your source library is empty</b>Upload a video or paste a recorded-video link above.</div>';
  }
  const previous = root.dataset.contentMode;
  if (previous !== mode) root.dataset.contentMode = mode;
  put(root,intro+body);
  const add=document.querySelector('#add');
  if(add) add.hidden = mode === 'clips' || mode === 'recordings';
  root.querySelectorAll('[data-act=sourceexpand] svg').forEach(svg=>svg.setAttribute('aria-hidden','true'));
}
