from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from django.conf import settings
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient
from app.accounts.models import SharedSnapshot, User
from app.accounts.session_authority import gateway_authorization
from app.accounts.official_sharing import withdraw_one


@override_settings(DJANGO_ENV='PRODUCTION', SESSION_COOKIE_SECURE=False, CSRF_COOKIE_SECURE=False)
class OfficialSharingTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('native-owner', password='test-password')
        self.other = User.objects.create_user('native-other', password='test-password')
        self.token = Token.objects.create(user=self.owner)
        self.grant = gateway_authorization(SimpleNamespace(user=self.owner, auth=self.token))
        self.client = APIClient()
        self.sid = '6b16990f-3958-83ec-97d6-38e053b541e9'
        self.data = {'authorization': self.grant, 'subject': self.owner.username, 'conversation_id': 'test-conversation',
            'official_share_id': self.sid, 'ttl_seconds': 600, 'title': 'Native share',
            'credentials': {'access': 'PRIVATE-CREDENTIAL', 'session': None, 'cookies': []}}

    def bridge(self, action, **changes):
        return self.client.post('/0x/user/share-bridge', {**self.data, 'action': action, **changes}, format='json',
            HTTP_AUTHORIZATION='Bearer '+settings.GATEWAY_ADMIN_SECRET)

    def published(self):
        self.assertEqual(self.bridge('native_prepare').status_code, 200)
        self.assertEqual(self.bridge('native_commit').status_code, 200)
        return SharedSnapshot.objects.get(official_share_id=self.sid)

    def test_pending_publication_is_not_public_and_commit_is_anonymous_readable(self):
        self.assertEqual(self.bridge('native_prepare').status_code, 200)
        self.assertEqual(self.client.get('/0x/user/public-share/'+self.sid).status_code, 404)
        self.assertEqual(self.bridge('native_commit').status_code, 200)
        result = self.client.get('/0x/user/public-share/'+self.sid)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()['provider'], 'official')
        self.assertNotIn('PRIVATE-CREDENTIAL', result.content.decode())
        self.assertNotIn('credentials', result.json())

    def test_other_user_cannot_commit_or_list_owners_publication(self):
        self.bridge('native_prepare')
        token = Token.objects.create(user=self.other)
        grant = gateway_authorization(SimpleNamespace(user=self.other, auth=token))
        result = self.bridge('native_commit', subject=self.other.username, authorization=grant)
        self.assertEqual(result.status_code, 409)
        self.assertEqual(self.bridge('native_existing', subject=self.other.username, authorization=grant).json(), {})

    def test_switch_disabled_during_publish_prevents_commit(self):
        self.bridge('native_prepare')
        self.owner.allow_sharing = False
        self.owner.save(update_fields=['allow_sharing'])
        self.assertEqual(self.bridge('native_commit').status_code, 403)
        self.assertEqual(self.bridge('native_abort').status_code, 200)

    def test_withdrawal_failure_closes_local_read_and_retains_retry_credentials(self):
        row = self.published()
        self.client.force_authenticate(self.owner, self.token)
        with patch('app.accounts.official_sharing.req_gateway', side_effect=RuntimeError('offline')):
            result = self.client.delete('/0x/user/shares/'+str(row.pk))
        self.assertTrue(result.data['withdrawal_pending'])
        self.assertEqual(APIClient().get('/0x/user/public-share/'+self.sid).status_code, 404)
        row.refresh_from_db()
        self.assertEqual(row.content['credentials']['access'], 'PRIVATE-CREDENTIAL')
        self.assertEqual(self.client.delete('/0x/user/shares/'+str(row.pk)+'/record').status_code, 409)

    def test_expiry_withdraws_official_link_and_erases_saved_credentials(self):
        row = self.published()
        row.expires_at = timezone.now()-timedelta(seconds=1)
        row.save(update_fields=['expires_at'])
        with patch('app.accounts.official_sharing.req_gateway', return_value={'withdrawn': True}) as call:
            self.assertTrue(withdraw_one())
        self.assertEqual(call.call_args.kwargs['json']['share_id'], self.sid)
        row.refresh_from_db()
        self.assertFalse(row.official_cleanup_pending)
        self.assertEqual(row.content, {})
        self.assertIsNotNone(row.revoked_at)

    def test_interrupted_publication_is_withdrawn_after_recovery_window(self):
        self.bridge('native_prepare')
        row = SharedSnapshot.objects.get(official_share_id=self.sid)
        with patch('app.accounts.official_sharing.req_gateway', return_value={'withdrawn': True}):
            self.assertFalse(withdraw_one())
            row.official_retry_at = timezone.now()-timedelta(seconds=1)
            row.save(update_fields=['official_retry_at'])
            self.assertTrue(withdraw_one())

    def test_duplicate_registration_does_not_change_original_owner_or_expiry(self):
        row = self.published()
        self.assertEqual(self.bridge('native_prepare').status_code, 400)
        self.assertEqual(SharedSnapshot.objects.count(), 1)
        self.assertEqual(self.bridge('native_existing').data['id'], str(row.pk))

    def test_account_deletion_does_not_lose_pending_official_withdrawal(self):
        from app.accounts.models import OfficialShareWithdrawal
        self.published()
        self.owner.delete()
        self.assertEqual(OfficialShareWithdrawal.objects.count(), 1)
        with patch('app.accounts.official_sharing.req_gateway', return_value={'withdrawn': True}):
            self.assertTrue(withdraw_one())
        self.assertEqual(OfficialShareWithdrawal.objects.count(), 0)

    def test_reader_credentials_are_service_only_and_revocation_is_immediate(self):
        self.published()
        path='/0x/user/share-reader'
        self.assertIn(self.client.post(path, {'share_id': self.sid}, format='json').status_code, (401, 403))
        result=self.client.post(path, {'share_id': self.sid}, format='json', HTTP_AUTHORIZATION='Bearer '+settings.GATEWAY_ADMIN_SECRET)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.data['credentials']['access'], 'PRIVATE-CREDENTIAL')
        self.assertEqual(result.data['owner_subject'], self.owner.username)
        self.assertNotIn('owner_subject', self.client.get('/0x/user/public-share/'+self.sid).json())
        self.assertNotIn('PRIVATE-CREDENTIAL', self.client.get('/0x/user/public-share/'+self.sid).content.decode())
        SharedSnapshot.objects.filter(official_share_id=self.sid).update(revoked_at=timezone.now())
        self.assertEqual(self.client.post(path, {'share_id': self.sid}, format='json', HTTP_AUTHORIZATION='Bearer '+settings.GATEWAY_ADMIN_SECRET).status_code, 404)
