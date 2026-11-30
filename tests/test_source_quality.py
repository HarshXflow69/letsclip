"""Regression: an SD H.264 rendition must not hide an available HD rendition."""
import inspect
import sys

sys.path.insert(0, '.')
from studio import jobs, live, media
from yt_dlp import YoutubeDL

formats = [
    dict(format_id='sd', url='https://example.com/sd.mp4', ext='mp4',
         width=640, height=360, vcodec='avc1', acodec='mp4a', tbr=500),
    dict(format_id='hd', url='https://example.com/hd.webm', ext='webm',
         width=1920, height=1080, vcodec='vp9', acodec='none', tbr=5000),
    dict(format_id='audio', url='https://example.com/audio.m4a', ext='m4a',
         vcodec='none', acodec='mp4a', abr=128),
]
for cap, expected in [(1080, 1080), (720, 360)]:
    with YoutubeDL({'quiet': True, 'format': media._video_format(cap)}) as ydl:
        info = ydl.process_ie_result(
            {'id': 'quality-test', 'title': 'test', 'formats': formats}, download=False)
        assert info['height'] == expected, (cap, info['height'])
assert jobs.DEFAULTS['quality'] == 1080
assert inspect.signature(live.resolve).parameters['height'].default == 1080
print('PASS HD selection across codecs, explicit resolution cap, HD defaults')
