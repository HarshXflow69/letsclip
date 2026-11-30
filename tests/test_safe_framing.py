"""Real FFmpeg regression: safe blurred layouts retain both source edges."""
import os,sys,tempfile,subprocess
from pathlib import Path
import numpy as np
sys.path.insert(0,'.')
with tempfile.TemporaryDirectory(prefix='lc-framing-') as folder:
 os.environ.update(PEAKCUT_DATA=folder,DATABASE_URL='')
 from studio import render,media
 for sw,sh in [(320,180),(320,320),(180,320)]:
  src=Path(folder)/f'{sw}x{sh}.mp4'
  media.run(['ffmpeg','-v','error','-f','lavfi','-i',f'color=lime:s={sw}x{sh}:r=10:d=1','-vf',f'drawbox=x=0:y=0:w={sw//5}:h={sh}:color=red:t=fill,drawbox=x={sw-sw//5}:y=0:w={sw//5}:h={sh}:color=blue:t=fill','-c:v','libx264',str(src)])
  for ow,oh in [(180,320),(320,180),(240,240)]:
   layout,fg,_,_=render.geometry(sw,sh,'blur',1080*oh/ow)
   chain=render._filter(layout,max(2,round(fg*ow/1080/2)*2),size=(ow,oh))
   raw=subprocess.run(['ffmpeg','-v','error','-i',str(src),'-filter_complex',chain,'-map','[v0]','-frames:v','1','-pix_fmt','rgb24','-f','rawvideo','pipe:1'],capture_output=True,check=True).stdout
   frame=np.frombuffer(raw,dtype=np.uint8).reshape(oh,ow,3)
   scale=min(ow/sw,oh/sh);fw=sw*scale
   left=frame[oh//2,int((ow-fw)/2+fw*.10)].astype(int)
   right=frame[oh//2,int((ow-fw)/2+fw*.90)].astype(int)
   assert left[0]>left[2]+80 and right[2]>right[0]+80,(sw,sh,ow,oh,layout,left,right)
   print(f'PASS blur preserves edges: {sw}x{sh} -> {ow}x{oh}')
