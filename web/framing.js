/* Show framing consequences before exporting; never infer an important subject. */
window.letsclipFraming = {
  update(job, clip) {
    const root=document.querySelector('#clipdlg'), note=root?.querySelector('#framing-note');
    if(!note)return;
    const layout=root.querySelector('[data-f=layout]').value, ratio=root.querySelector('[data-f=aspect_ratio]').value;
    const dims=ratio==='original'?[job.width,job.height]:ratio.split(':').map(Number);
    const source=job.width/job.height,target=dims[0]/dims[1];
    const crop=['crop','zoom','gameplay'].includes(layout);
    root.querySelectorAll('[data-f=crop_x],[data-f=crop_y]').forEach(input=>{input.disabled=!crop;});
    note.classList.toggle('framing-crop',crop);
    if(!Number.isFinite(source)||!Number.isFinite(target)){note.textContent='Source dimensions unavailable. Preview the original before exporting.';return;}
    if(layout==='stack'){note.textContent='Facecam fills the top panel; full gameplay fits below. Detection runs when you re-make. Use Facecam crop to correct the box, or clear all four values to detect again. The preview updates after rendering.';return;}
    if(crop){
      const loss=Math.round((1-Math.min(source/target,target/source))*100);
      note.textContent=layout==='zoom'?'Zoomed layout crops the source. Preview the full source to check phone screens, HUD and facecam.':`Fill layout hides about ${loss}% of the original picture area${source>target?' at the left/right edges':source<target?' at the top/bottom edges':''}. Phone screens, HUD or facecam may be cut. Choose Keep full frame + blur to preserve the scene.`;
    }else note.textContent=layout==='blur'?'Full original frame stays visible over a blurred background. Crop sliders are disabled. Re-make the clip to apply.':'Full original frame stays visible with padding. Crop sliders are disabled. Re-make the clip to apply.';
  }
};
document.addEventListener('change',event=>{
  if(event.target.matches('#clipdlg [data-f=layout],#clipdlg [data-f=aspect_ratio]')){
    const job=jobOf(D.jid),clip=job?.clips.find(c=>c.id===D.cid);if(clip)window.letsclipFraming.update(job,clip);
  }
});
