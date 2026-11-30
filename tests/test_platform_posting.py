"""Posting uses platform drafts and bounded, deduplicated, related hashtags."""
import os
import sys
import tempfile
sys.path.insert(0, '.')
with tempfile.TemporaryDirectory() as folder:
    os.environ.update(PEAKCUT_DATA=folder, DATABASE_URL='')
    from studio.post_text import caption_with_hashtags
    from studio.posting import _platform_copy
    clip = {'title': 'old title', 'description': 'old shared description', 'start': 10, 'end': 20,
            'hashtags': ['Gaming', 'GTA6', 'fyp'], 'post_text': {'span': [10,20],
            'youtube': {'title': 'YT specific', 'description': 'YT moment #GTA6 #gta6', 'keywords': ['Trailer reaction']},
            'instagram': {'title': 'cover only', 'caption': 'IG moment #GTA6', 'keywords': ['Streamer reaction']}}}
    yt, yd, tags = _platform_copy(clip, {}, 'youtube')
    it, ic, _ = _platform_copy(clip, {}, 'instagram')
    assert yt == 'YT specific' and 'YT moment' in yd and 'old shared' not in yd
    assert 'IG moment' in ic and 'cover only' not in ic and '#Streamerreaction' in ic
    assert yd.lower().count('#gta6') == 1 and '#fyp' not in ic
    assert len(tags) <= 3
    for platform, maximum, limit in [('youtube',3,5000), ('instagram',5,2200)]:
        text = caption_with_hashtags('x'*limit+' #VIRAL #fyp #Tag', ['One','Two','Three','Four','Five','Six'], platform=platform)
        assert len(text) <= limit and text.count('#') <= maximum
        assert '#VIRAL' not in text and '#fyp' not in text
    clip['end'] = 21
    try:
        _platform_copy(clip, {}, 'youtube')
        raise AssertionError('Stale drafts accepted')
    except ValueError:
        pass
print('PASS platform drafts, grounded keyword tags, tag dedup, no filler, bounds, stale-cut guard')
