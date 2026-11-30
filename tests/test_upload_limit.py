"""YouTube upload limits stop short retries and defer this channel only."""
import os
import sys
import tempfile
from unittest.mock import patch
sys.path.insert(0, '.')
with tempfile.TemporaryDirectory() as folder:
    os.environ.update(PEAKCUT_DATA=folder, DATABASE_URL='')
    from studio import posting, ctx
    ctx.set_uid('test')
    post = dict(id='p', user='test', job='j', clip='c', creator=None, account='yt_a',
                account_name='Channel', platform='youtube', status='posting', due_at=100, title='clip', tries=0)
    clip = dict(id='c', status='done', file='clip.mp4')
    job = dict(id='j', dir=folder, creator=None, clips=[clip])
    posting._posts[:] = [post]
    with patch.object(posting.time, 'time', return_value=1000), patch.object(posting.jobs, 'get', return_value=job), patch.object(posting.accounts, 'get', return_value=dict(platform='youtube', name='Channel')), patch.object(posting.creators, 'get', return_value=None), patch.object(posting.creators, 'log'), patch.object(posting.accounts, 'youtube_upload', side_effect=RuntimeError('400 uploadLimitExceeded')), patch.object(posting, '_save'), patch.object(posting, '_mirror'), patch.object(posting.alerts, 'notify') as notify:
        posting._post(post)
        assert post['status'] == 'failed' and post['retry_after'] == 87400
        assert post['error'] == posting.UPLOAD_LIMIT_MESSAGE and post['tries'] == 1
        assert notify.call_count == 1
        other = dict(post, id='q', status='scheduled', due_at=900, error_reason=None, retry_after=0)
        assert posting._defer_for_upload_limit(other) and other['due_at'] == 87400
        other['account'] = 'yt_other'
        assert not posting._defer_for_upload_limit(other)
        try:
            posting.retry('p')
            raise AssertionError('Early retry accepted')
        except ValueError:
            pass
        posting._post(post)
        assert notify.call_count == 1
    post.update(status='failed', retry_after=87400)
    posting._posts[:] = [post]
    with patch.object(posting.time, 'time', return_value=2000), patch.object(posting.accounts, 'settings', return_value={'paused': False}), patch.object(posting, '_save'), patch.object(posting, '_mirror'):
        posting.retry_once('p')
        assert post['status'] == 'scheduled' and post['due_at'] == 2000
        assert not posting._defer_for_upload_limit(post)
        assert post['manual_retry_active'] and not post.get('manual_retry_once')
        try:
            posting.retry_once('p')
            raise AssertionError('Repeated probe accepted')
        except ValueError:
            pass
    with patch.object(posting.time, 'time', return_value=2001), patch.object(posting.jobs, 'get', return_value=job), patch.object(posting.accounts, 'get', return_value=dict(platform='youtube', name='Channel')), patch.object(posting.creators, 'get', return_value=None), patch.object(posting.creators, 'log'), patch.object(posting.accounts, 'youtube_upload', side_effect=RuntimeError('network error')), patch.object(posting, '_save'), patch.object(posting, '_mirror'), patch.object(posting.alerts, 'notify'):
        posting._post(post)
        assert post['status'] == 'failed' and not post.get('manual_retry_active')
    with patch.object(posting.time, 'time', return_value=3000), patch.object(posting.jobs, 'get', return_value=job), patch.object(posting.accounts, 'get', return_value=dict(platform='youtube', name='Channel')), patch.object(posting.creators, 'get', return_value=None), patch.object(posting.creators, 'log'), patch.object(posting.accounts, 'youtube_upload', return_value=('remote','https://youtube.com/shorts/test')), patch.object(posting, '_save'), patch.object(posting, '_mirror'):
        post['manual_retry_active'] = True
        posting._post(post)
        assert post['status'] == 'posted' and posting._upload_cooldown('yt_a') == 0
print('PASS permanent limit handling, readable error, account isolation, retry guard, notification dedup')
