import base64
import copy
import hashlib
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from app.accounts.models import SharedSnapshot, SharedSnapshotAsset, User
from app.accounts.session_authority import gateway_authorization, authorization_details
from app.accounts.views.sharing import MAX_TTL, share_text


@override_settings(DJANGO_ENV='PRODUCTION', SESSION_COOKIE_SECURE=False, CSRF_COOKIE_SECURE=False)
class SharingTests(TestCase):
    def test_presentation_indentation_keeps_prose_and_code_distinct(self):
        text='<box>\n  <row>\n    <box>\n      **Readable explanation**\n    </box>\n  </row>\n</box>\n\n```jsx\n<box>literal example</box>\n```\n\n    <box>indented code</box>\n'
        result=share_text(text)
        self.assertIn('\n**Readable explanation**\n',result)
        self.assertIn('```jsx\n<box>literal example</box>\n```',result)
        self.assertTrue(result.endswith('    <box>indented code</box>\n'))

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('share-owner', password='test-password')
        self.other = User.objects.create_user('share-other', password='test-password', is_staff=True, is_superuser=True)
        self.token = Token.objects.create(user=self.user)
        self.grant = gateway_authorization(SimpleNamespace(user=self.user, auth=self.token))
        self.client = APIClient()
        self.guest = APIClient()
        self.asset_id = 'b' * 32
        self.payload = {'authorization': self.grant, 'subject': self.user.username, 'action': 'create',
            'ttl_seconds': 600, 'conversation_id': 'synthetic-conversation', 'title': '<script>unsafe</script>',
            'snapshot': {'messages': [{'role': 'user', 'text': 'PUBLIC-SHARE-ALPHA', 'assets': [self.asset_id]},
                {'role': 'assistant', 'text': '# Answer\n<script>alert(1)</script>\n![remote](https://tracking.example/image)\n[private](sandbox:/mnt/data/private.txt)', 'assets': []}]},
            'assets': [{'id': self.asset_id, 'filename': '../private.txt', 'content_type': 'text/plain',
                'content': base64.b64encode(b'PUBLIC-FILE-ALPHA').decode()}]}

    def create(self, **changes):
        data = copy.deepcopy(self.payload); data.update(changes)
        return self.client.post('/0x/user/share-bridge', data, format='json', HTTP_AUTHORIZATION='Bearer ' + settings.GATEWAY_ADMIN_SECRET)

    def owned(self):
        self.client.force_authenticate(self.user, self.token)

    def test_bridge_requires_secret_and_signed_current_identity(self):
        self.assertIn(self.client.post('/0x/user/share-bridge', self.payload, format='json').status_code, (401, 403))
        self.assertIn(self.create(subject=self.other.username).status_code, (401, 403))
        self.assertIn(self.create(authorization='forged').status_code, (401, 403))
        self.assertFalse(SharedSnapshot.objects.exists())

    def test_revoked_login_cannot_publish(self):
        self.token.delete()
        self.assertIn(self.create().status_code, (401, 403))

    def test_individual_permission_is_enforced_without_revoking_login(self):
        original_version = self.user.authorization_version
        self.user.allow_sharing = False
        self.user.save(update_fields=['allow_sharing'])
        self.user.refresh_from_db()
        self.assertEqual(self.user.authorization_version, original_version)
        self.assertIsNotNone(authorization_details(self.grant, self.user.username))
        self.assertTrue(Token.objects.filter(pk=self.token.key).exists())
        self.assertFalse(self.create(action='config').data['can_create'])
        self.assertEqual(self.create().status_code, 403)
        self.assertFalse(SharedSnapshot.objects.exists())

    def test_sharing_can_be_enabled_again_for_the_same_user(self):
        self.user.allow_sharing = False
        self.user.save(update_fields=['allow_sharing'])
        self.assertEqual(self.create().status_code, 403)
        self.user.allow_sharing = True
        self.user.save(update_fields=['allow_sharing'])
        self.assertEqual(self.create().status_code, 200)

    def test_disabled_creation_keeps_existing_access_and_owner_management(self):
        item = self.create().data
        self.user.allow_sharing = False
        self.user.save(update_fields=['allow_sharing'])
        self.owned()
        listing = self.client.get('/0x/user/shares')
        self.assertEqual(listing.status_code, 200)
        self.assertFalse(listing.data['can_create'])
        self.assertEqual(len(listing.data['results']), 1)
        path = '/0x/user/public-share/' + item['share_id']
        self.assertEqual(self.guest.get(path).status_code, 200)
        self.assertEqual(self.guest.get(path + '/assets/' + self.asset_id).status_code, 200)
        self.assertEqual(self.client.delete('/0x/user/shares/' + item['id']).status_code, 200)
        self.assertEqual(self.client.delete('/0x/user/shares/' + item['id'] + '/record').status_code, 200)

    def test_permission_is_checked_again_at_the_persistence_transaction(self):
        def disable():
            User.objects.filter(pk=self.user.pk).update(allow_sharing=False)
        with patch('app.accounts.views.sharing.cleanup', side_effect=disable):
            self.assertEqual(self.create().status_code, 403)
        self.assertFalse(SharedSnapshot.objects.exists())

    def test_users_cannot_grant_themselves_sharing_permission(self):
        self.user.allow_sharing = False
        self.user.save(update_fields=['allow_sharing'])
        payload = {'username': self.user.username, 'is_active': True, 'isolated_session': True,
                   'gptcar_list': [], 'model_limit': [], 'remark': '', 'allow_sharing': True}
        self.client.force_authenticate(self.user, self.token)
        self.assertEqual(self.client.post('/0x/user/', payload, format='json').status_code, 403)
        self.user.refresh_from_db()
        self.assertFalse(self.user.allow_sharing)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.post('/0x/user/', payload, format='json').status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.allow_sharing)

    def test_old_user_edit_payload_preserves_disabled_share_permission(self):
        self.user.allow_sharing = False
        self.user.save(update_fields=['allow_sharing'])
        self.client.force_authenticate(self.other)
        payload = {'username': self.user.username, 'is_active': True, 'isolated_session': True,
                   'gptcar_list': [], 'model_limit': [], 'remark': ''}
        self.assertEqual(self.client.post('/0x/user/', payload, format='json').status_code, 200)
        self.user.refresh_from_db()
        self.assertFalse(self.user.allow_sharing)
        self.assertIsNotNone(authorization_details(self.grant, self.user.username))

    def test_individual_permission_roundtrips_and_old_archives_default_to_allowed(self):
        from app.accounts.views.backup import _export_django_data, _restore_complete_django
        self.user.allow_sharing = False
        self.user.save(update_fields=['allow_sharing'])
        data = _export_django_data()
        self.assertFalse(next(u for u in data['users'] if u['username'] == self.user.username)['allow_sharing'])
        with patch('app.accounts.revocations.req_gateway', return_value={'message': 'ok'}):
            _restore_complete_django(copy.deepcopy(data))
        self.assertFalse(User.objects.get(username='share-owner').allow_sharing)
        older = copy.deepcopy(data)
        for u in older['users']:
            u.pop('allow_sharing')
        with patch('app.accounts.revocations.req_gateway', return_value={'message': 'ok'}):
            _restore_complete_django(older)
        self.assertTrue(User.objects.get(username='share-owner').allow_sharing)

    def test_production_ttl_bounds_and_no_owner_override(self):
        for seconds in (0, 60, 599, MAX_TTL + 1, True, '600'):
            self.assertEqual(self.create(ttl_seconds=seconds).status_code, 400, seconds)
        for seconds in (600, MAX_TTL):
            self.assertEqual(self.create(ttl_seconds=seconds, owner=self.other.pk, assets=[], snapshot={'messages':[{'role':'user','text':'valid'}]}).status_code, 200)
        self.assertEqual(set(SharedSnapshot.objects.values_list('owner_id', flat=True)), {self.user.pk})

    @override_settings(DJANGO_ENV='LOCAL', SHARE_LOCAL_MIN_TTL_SECONDS=10)
    def test_short_ttl_only_local(self):
        self.assertEqual(self.create(ttl_seconds=9).status_code, 400)
        self.assertEqual(self.create(ttl_seconds=10).status_code, 200)

    def test_anonymous_snapshot_is_read_only_and_xss_safe(self):
        response = self.create(); self.assertEqual(response.status_code, 200, response.data)
        path = '/0x/user/public-share/' + response.data['share_id']
        page = self.guest.get(path); self.assertEqual(page.status_code, 200)
        html = page.content.decode()
        self.assertIn('PUBLIC-SHARE-ALPHA', html)
        self.assertTrue(page['Content-Type'].startswith('application/json'))
        self.assertEqual(set(page.json()), {'title','created_at','created_timestamp','expires_at','messages','public_prefix'})
        self.assertNotIn('access_token', html)
        self.assertNotIn('mirror_token', html)
        self.assertNotIn('source_conversation', html)
        self.assertFalse(page.cookies)
        self.assertIn("default-src 'none'", page['Content-Security-Policy'])
        self.assertEqual(page['Referrer-Policy'], 'no-referrer')
        self.assertIn('no-store', page['Cache-Control'])
        self.assertEqual(self.guest.head(path).status_code, 200)
        status = self.guest.get(path + '/status')
        self.assertEqual(status.status_code, 200)
        self.assertEqual(set(status.json()), {'expires_at'})
        for method in ('post', 'patch', 'delete'):
            self.assertIn(getattr(self.guest, method)(path, {}, format='json').status_code, (403, 405))
        for path in ('/0x/user/shares', '/0x/user/me'):
            self.assertIn(self.guest.get(path).status_code, (401,403))

    def test_assets_require_matching_active_share(self):
        first = self.create().data
        second = self.create(assets=[], snapshot={'messages':[{'role':'assistant','text':'other','assets':[]}]}).data
        path = '/0x/user/public-share/' + first['share_id'] + '/assets/' + self.asset_id
        file = self.guest.get(path); self.assertEqual(file.content, b'PUBLIC-FILE-ALPHA')
        self.assertEqual(file['Content-Disposition'], "attachment; filename*=UTF-8''private.txt")
        preview = self.guest.get(path + '?preview=1')
        self.assertTrue(preview['Content-Type'].startswith('text/html'))
        self.assertIn(b'PUBLIC-FILE-ALPHA', preview.content)
        self.assertNotIn('Content-Disposition', preview)
        self.assertEqual(self.guest.get('/0x/user/public-share/' + second['share_id'] + '/assets/' + self.asset_id).status_code,404)
        SharedSnapshot.objects.filter(pk=first['id']).update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.guest.get(path).status_code,404)
        self.assertEqual(self.guest.get('/0x/user/public-share/' + first['share_id']).status_code,404)
        self.assertEqual(self.guest.get('/0x/user/public-share/' + first['share_id'] + '/status').status_code,404)

    def test_management_only_owner_even_for_admin(self):
        item = self.create().data
        self.client.force_authenticate(self.other, Token.objects.create(user=self.other))
        self.assertEqual(self.client.get('/0x/user/shares').data['results'], [])
        path = '/0x/user/shares/' + item['id']
        self.assertEqual(self.client.patch(path, {'expires_at':(timezone.now()+timedelta(days=1)).isoformat()}, format='json').status_code,404)
        self.assertEqual(self.client.delete(path).status_code,404)
        self.owned()
        self.assertEqual(self.client.get('/0x/user/shares').data['results'][0]['id'],item['id'])

    def test_pdf_preview_and_renderer_require_the_matching_active_snapshot(self):
        created = self.create(assets=[{**self.payload['assets'][0], 'filename': 'preview.pdf',
            'content_type': 'application/pdf', 'content': base64.b64encode(b'%PDF-test').decode()}]).data
        path = '/0x/user/public-share/' + created['share_id'] + '/assets/' + self.asset_id
        self.assertEqual(self.guest.get(path).content, b'%PDF-test')
        preview = self.guest.get(path + '?preview=1')
        self.assertEqual(preview.status_code, 200)
        self.assertTrue(preview['Content-Type'].startswith('text/html'))
        self.assertIn(b'preview.pdf', preview.content)
        self.assertIn(b'isEvalSupported:false', preview.content)
        self.assertNotIn(b'access_token', preview.content)
        resource = path + '/viewer/pdf.min.mjs'
        with patch('app.accounts.views.share_pdf.renderer_resource', return_value=b'PDF-RENDERER') as load:
            result = self.guest.get(resource)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.content, b'PDF-RENDERER')
            self.assertTrue(result['Content-Type'].startswith('text/javascript'))
            load.assert_called_once_with('pdf.min.mjs')
            SharedSnapshot.objects.filter(pk=created['id']).update(revoked_at=timezone.now())
            self.assertEqual(self.guest.get(resource).status_code, 404)
            self.assertEqual(self.guest.get(path + '?preview=1').status_code, 404)
            load.assert_called_once_with('pdf.min.mjs')

    def test_expiry_edit_is_capped_from_creation_not_last_edit(self):
        item = self.create().data; self.owned(); path = '/0x/user/shares/' + item['id']
        for value in ('invalid', '2030-01-01T10:00:00', (timezone.now()+timedelta(seconds=300)).isoformat(), (timezone.now()+timedelta(days=121)).isoformat()):
            self.assertEqual(self.client.patch(path, {'expires_at':value}, format='json').status_code,400)
        self.assertEqual(self.client.patch(path, {'expires_at':(timezone.now()+timedelta(days=2)).isoformat()}, format='json').status_code,200)
        SharedSnapshot.objects.filter(pk=item['id']).update(expires_at=timezone.now()-timedelta(seconds=1))
        self.assertEqual(self.client.patch(path, {'expires_at':(timezone.now()+timedelta(days=2)).isoformat()}, format='json').status_code,404)

    def test_revoke_removes_files_and_closes_public_access(self):
        item = self.create().data; self.owned()
        self.assertEqual(self.client.delete('/0x/user/shares/'+item['id']).status_code,200)
        self.assertFalse(SharedSnapshotAsset.objects.exists())
        self.assertEqual(SharedSnapshot.objects.get(pk=item['id']).content,{})
        self.assertEqual(self.guest.get('/0x/user/public-share/'+item['share_id']).status_code,404)

    def test_record_deletion_requires_owner_and_explicit_revocation(self):
        item = self.create().data
        path = '/0x/user/shares/' + item['id']
        self.assertIn(self.guest.delete(path + '/record').status_code, (401, 403))
        self.client.force_authenticate(self.other, Token.objects.create(user=self.other))
        self.assertEqual(self.client.delete(path + '/record').status_code, 404)
        self.owned()
        self.assertEqual(self.client.delete(path + '/record').status_code, 409)
        self.assertTrue(SharedSnapshot.objects.filter(pk=item['id']).exists())
        self.assertTrue(SharedSnapshotAsset.objects.exists())
        SharedSnapshot.objects.filter(pk=item['id']).update(expires_at=timezone.now()-timedelta(seconds=1))
        self.assertEqual(self.client.delete(path + '/record').status_code, 409)
        self.assertEqual(self.client.delete(path).status_code, 200)
        revoked_at = SharedSnapshot.objects.get(pk=item['id']).revoked_at
        self.assertEqual(self.client.delete(path).status_code, 200)
        self.assertEqual(SharedSnapshot.objects.get(pk=item['id']).revoked_at, revoked_at)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.delete(path + '/record').status_code, 404)
        self.owned()
        self.assertEqual(self.client.delete(path + '/record').status_code, 200)
        self.assertFalse(SharedSnapshot.objects.filter(pk=item['id']).exists())
        self.assertEqual(self.client.get('/0x/user/shares').data['results'], [])
        self.assertEqual(self.client.delete(path + '/record').status_code, 404)
        self.assertEqual(self.guest.get('/0x/user/public-share/' + item['share_id']).status_code, 404)

    def test_new_share_cleanup_preserves_revoked_management_records(self):
        item = self.create().data
        self.owned()
        self.assertEqual(self.client.delete('/0x/user/shares/' + item['id']).status_code, 200)
        SharedSnapshot.objects.filter(pk=item['id']).update(expires_at=timezone.now()-timedelta(seconds=1))
        self.assertEqual(self.create().status_code, 200)
        self.assertTrue(SharedSnapshot.objects.filter(pk=item['id'], revoked_at__isnull=False).exists())
        self.assertEqual(SharedSnapshot.objects.get(pk=item['id']).content, {})
        self.assertEqual(SharedSnapshotAsset.objects.filter(snapshot_id=item['id']).count(), 0)

    def test_cookie_management_requires_csrf(self):
        item = self.create().data
        browser = APIClient(enforce_csrf_checks=True)
        browser.cookies['mirror_api_session'] = self.token.key
        self.assertEqual(browser.get('/0x/user/shares').status_code,200)
        self.assertEqual(browser.delete('/0x/user/shares/'+item['id']).status_code,403)
        self.assertEqual(browser.delete('/0x/user/shares/'+item['id']+'/record').status_code,403)

    def test_payload_projection_and_file_validation(self):
        bad = copy.deepcopy(self.payload['snapshot']);bad['access_token']='PRIVATE'
        self.assertEqual(self.create(snapshot=bad).status_code,400)
        for role in ('system','tool','developer'):
            self.assertEqual(self.create(snapshot={'messages':[{'role':role,'text':'PRIVATE'}]}).status_code,400)
        for assets in ([None], [{**self.payload['assets'][0],'content_type':'text/html'}], [{**self.payload['assets'][0],'content':'!bad!'}]):
            self.assertEqual(self.create(assets=assets).status_code,400)
        self.assertEqual(self.create(snapshot={'messages':[{'role':'user','text':'x','assets':['unknown']}]}).status_code,400)

    def test_official_presentation_keeps_message_and_asset_order(self):
        message = {'role': 'user', 'text': 'My file', 'assets': [self.asset_id],
                   'presentation': {'tag': 'div', 'children': [
                       {'tag': 'a', 'asset': self.asset_id, 'children': ['private.txt']}, 'My file']}}
        response = self.create(snapshot={'messages': [message, {'role': 'assistant', 'text': 'An answer'}]})
        self.assertEqual(response.status_code, 200, response.content)
        page = self.guest.get('/0x/user/public-share/' + response.data['share_id']).json()
        self.assertEqual(len(page['messages']), 2)
        self.assertEqual(page['messages'][0]['presentation'], message['presentation'])
        self.assertEqual(page['messages'][0]['assets'][0]['id'], self.asset_id)
        self.assertNotIn('presentation', page['messages'][1])

    def test_presentation_cannot_reference_another_messages_file_or_unbounded_tree(self):
        for tree in ({'tag': 'img', 'asset': 'b' * 32}, {'tag': 'div', 'html': '<script>bad()</script>'}):
            message = {'role': 'assistant', 'text': 'x', 'presentation': tree}
            self.assertEqual(self.create(snapshot={'messages': [message]}).status_code, 400)
        tree = 'deep'
        for _ in range(66):
            tree = {'tag': 'div', 'children': [tree]}
        self.assertEqual(self.create(snapshot={'messages': [{'role': 'assistant', 'presentation': tree}]}).status_code, 400)

    def test_internal_image_payload_above_form_limit_keeps_authentication(self):
        large = {**self.payload['assets'][0], 'content_type':'image/png',
                 'content':base64.b64encode(b'x' * (3 * 1024 * 1024)).decode()}
        response = self.create(assets=[large])
        self.assertEqual(response.status_code, 200, response.content[:600])
        self.assertEqual(SharedSnapshotAsset.objects.get().size_bytes,3 * 1024 * 1024)
        self.assertEqual(self.guest.post('/0x/user/share-bridge',self.payload,format='json').status_code,401)

    def test_content_and_capability_are_encrypted_at_rest(self):
        item = self.create().data
        with connection.cursor() as cursor:
            cursor.execute('SELECT token, content FROM accounts_sharedsnapshot WHERE token_hash=%s', [hashlib.sha256(item['share_id'].encode()).hexdigest()])
            token, content = cursor.fetchone()
        self.assertNotIn(item['share_id'], token)
        self.assertNotIn('PUBLIC-SHARE-ALPHA', content)

    def test_source_is_independent_and_expired_storage_is_reclaimed(self):
        item = self.create().data
        # No source FK: the snapshot renderer does not query upstream accounts,
        # conversation owners or any live conversation endpoint.
        SharedSnapshot.objects.filter(pk=item['id']).update(source_conversation='deleted-source')
        self.assertEqual(self.guest.get('/0x/user/public-share/'+item['share_id']).status_code,200)
        SharedSnapshot.objects.filter(pk=item['id']).update(expires_at=timezone.now()-timedelta(seconds=1))
        self.assertEqual(self.create().status_code,200)
        self.assertFalse(SharedSnapshot.objects.filter(pk=item['id']).exists())
        self.assertEqual(SharedSnapshotAsset.objects.count(),1)

    def test_backup_roundtrip_and_older_archives(self):
        from app.accounts.views.backup import _export_django_data, _restore_complete_django
        item = self.create().data; data = _export_django_data()
        with patch('app.accounts.revocations.req_gateway', return_value={}):
            _restore_complete_django(data)
        self.assertEqual(self.guest.get('/0x/user/public-share/'+item['share_id']).status_code,200)
        self.assertEqual(SharedSnapshotAsset.objects.get().content, self.payload['assets'][0]['content'])
        data.pop('shared_snapshots');data.pop('shared_snapshot_assets')
        with patch('app.accounts.revocations.req_gateway', return_value={}):
            _restore_complete_django(data)
        self.assertFalse(SharedSnapshot.objects.exists())
