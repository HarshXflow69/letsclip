"""Token connection validates first, returns no secrets, and redacts provider failures."""
import os
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, '.')
with tempfile.TemporaryDirectory() as folder:
    os.environ.update(PEAKCUT_DATA=folder, DATABASE_URL='')
    import httpx
    from fastapi import HTTPException
    from studio import accounts, server, ctx
    ctx.set_uid("test_instagram")

    token = 'test-secret-' + 'x' * 40
    me = {'user_id': '123', 'username': 'clip_test', 'account_type': 'MEDIA_CREATOR'}
    with patch.object(server, '_throttle'), patch.object(accounts.httpx, 'get', return_value=httpx.Response(200, json=me)), patch.object(accounts, '_put') as save:
        result = server.connect_instagram_token({'token': token})
        assert result['name'] == '@clip_test'
        assert token not in str(result) and 'token' not in result
        assert save.call_args.args[0]['token'] == token
    for reply in [httpx.Response(400, text=token), httpx.Response(200, json={**me, 'account_type': 'PERSONAL'})]:
        with patch.object(server, '_throttle'), patch.object(accounts.httpx, 'get', return_value=reply), patch.object(accounts, '_put') as save:
            try:
                server.connect_instagram_token({'token': token})
                raise AssertionError('Invalid token/account accepted')
            except HTTPException as exc:
                assert exc.status_code == 400 and token not in exc.detail
            save.assert_not_called()
    with patch.object(server, '_throttle'), patch.object(accounts, 'instagram_add') as add:
        try:
            server.connect_instagram_token({'token': ''})
            raise AssertionError('Blank token accepted')
        except HTTPException as exc:
            assert exc.status_code == 400
        add.assert_not_called()
    for code, text in [(190, 'Meta rejected the token'), (100, 'does not support'), (200, 'lacks access')]:
        response = httpx.Response(400, json={'error': {'code': code, 'message': token}})
        with patch.object(server, '_throttle'), patch.object(accounts.httpx, 'get', return_value=response), patch.object(accounts, '_put') as save:
            try:
                server.connect_instagram_token({'token': token})
                raise AssertionError('Rejected token accepted')
            except HTTPException as exc:
                assert text in exc.detail and token not in exc.detail and str(code) in exc.detail
            save.assert_not_called()
    unified_id = "17841448188152647"
    with patch.object(server, '_throttle'), patch.object(accounts.httpx, 'get', return_value=httpx.Response(200, json={'id': unified_id, 'username': 'clip_test'})) as get, patch.object(accounts, '_put') as save:
        result = server.connect_instagram_token({'token': token, 'instagram_user_id': unified_id})
        unified = save.call_args.args[0]
        assert result['name'] == '@clip_test' and token not in str(result)
        assert get.call_args.args[0] == 'https://graph.facebook.com/v27.0/' + unified_id
        assert accounts._ig_api(unified) == 'https://graph.facebook.com/v27.0'
        unified['token_time'] = 0
        assert accounts._ig_token(unified) == token and get.call_count == 1
    with patch.object(server, '_throttle'), patch.object(accounts.httpx, 'get') as get:
        try:
            server.connect_instagram_token({'token': token, 'instagram_user_id': '../me'})
            raise AssertionError('Invalid ID accepted')
        except HTTPException as exc:
            assert exc.status_code == 400
        get.assert_not_called()
    def graph_post(url, **kwargs):
        if url.endswith('/media_publish'):
            return httpx.Response(200, json={'id': 'media-result'})
        return httpx.Response(200, json={'id': 'container'})
    def graph_get(url, **kwargs):
        if url.endswith('/container'):
            return httpx.Response(200, json={'status_code': 'FINISHED'})
        return httpx.Response(200, json={'permalink': 'https://www.instagram.com/reel/test/'})
    with patch.object(accounts.config, 'PUBLIC_URL', 'https://example.com'), patch.object(accounts, 'clip_link', return_value='https://example.com/test.mp4'), patch.object(accounts.httpx, 'post', side_effect=graph_post) as post, patch.object(accounts.httpx, 'get', side_effect=graph_get) as get:
        rid, link = accounts.instagram_upload(unified, __import__('pathlib').Path(folder) / 'unused.mp4', 'caption', 'job-test')
        assert rid == 'media-result' and link.endswith('/test/')
        assert all(c.args[0].startswith('https://graph.facebook.com/v27.0/') for c in post.call_args_list + get.call_args_list)
print('PASS valid account, private response, rejected token, personal account, blank input')
