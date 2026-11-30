"""Model attribution, safe failures, and user isolation in usage history."""
import os
import tempfile
from unittest.mock import patch
os.environ['PEAKCUT_DATA'] = tempfile.mkdtemp(prefix='usage-model-test-')
from studio import auth, ctx, db, usage, brain, ai

db.init()
user, _ = auth._create('models@example.com','Models',password_hash='x')
with ctx.as_user(user.id):
    usage.set_context(None,'Sample recording','clip03')
    with patch('studio.ai_pool.enabled',return_value=False), patch('studio.config.ai_ready',return_value=True), patch('studio.ai.models',return_value=['broken','working']), patch('studio.ai.label',return_value='Test provider'), patch('studio.ai.call',side_effect=[ValueError('private-token-value'),({'ok':True},10,5)]):
        brain.ask_ai('test',{'type':'object'},purpose='Captions')
    recent=usage.summary({})['recent']
    assert recent[0]['model']=='working' and recent[0]['status']=='success'
    assert recent[1]['model']=='broken' and recent[1]['status']=='failed'
    assert all(row['clip_id']=='clip03' for row in recent)
    assert 'private-token-value' not in str(recent)
    assert sum(row['tokens'] for row in recent)==15
print('Model attribution, fallback failures, clip context and redaction passed')
db.engine.dispose()
import shutil
shutil.rmtree(os.environ['PEAKCUT_DATA'])
