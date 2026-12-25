from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase
from django.core.cache import cache
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from app.accounts.models import User
from app.accounts.session_authority import account_model_policy, authorization_details, gateway_authorization
from app.accounts.views.unified_limits import user_state
from app.accounts.views.model_policy import configuration
from app.chatgpt.models import ChatgptAccount, ChatgptCar


class UnifiedLimitsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_user('unified-root', is_staff=True, is_superuser=True)
        self.staff = User.objects.create_user('unified-staff', is_staff=True)
        self.user = User.objects.create_user('unified-user')
        self.other = User.objects.create_user('unified-other')
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.accounts = [ChatgptAccount.objects.create(chatgpt_username=f'unified-{i}@example.test', created_time=1, updated_time=1) for i in range(2)]
        pool = ChatgptCar.objects.create(car_name='unified-pool', gpt_account_list=[a.pk for a in self.accounts], created_time=1, updated_time=1)
        for user in [self.user, self.other]:
            user.gptcar_list = [pool.pk]
            user.save()
        self.url = f'/0x/user/{self.user.pk}/unified-model-limits'

    def payload(self, **changes):
        data = {'revision': self.client.get(self.url).data['revision'],
                'overall': {'hour_window_hours': 3, 'hour_limit': 20, 'day_limit': 50, 'week_limit': 100},
                'models': None}
        data.update(changes)
        return data

    @patch('app.accounts.views.model_policy.req_gateway', return_value={'models': [{'id': 'gpt-a', 'name': 'A'}]})
    def inventories(self, gateway):
        return [self.client.get(f'/0x/user/unified-model-limits/inventory/{a.pk}').data['inventory_token'] for a in self.accounts]

    def test_default_upgrade_leaves_legacy_policy_and_authorization_unchanged(self):
        self.assertEqual(self.user.unified_model_limits, {})
        self.assertEqual(account_model_policy(self.user, self.accounts[0]),
                         {'model_isolation': False, 'model_allowed_ids': [], 'model_rate_limits': {}})
        token = Token.objects.create(user=self.user)
        grant = gateway_authorization(SimpleNamespace(user=self.user, auth=token))
        self.assertIsNotNone(authorization_details(grant, self.user.username))

    def test_total_budget_applies_to_all_accounts_without_model_isolation(self):
        self.user.model_isolation = False
        self.user.save()
        self.assertEqual(self.client.post(self.url, self.payload(), format='json').status_code, 200)
        self.user.refresh_from_db()
        policies = [account_model_policy(self.user, account) for account in [*self.accounts, None]]
        self.assertEqual(policies[0], policies[1])
        self.assertEqual(policies[1], policies[2])
        limits = policies[0]['model_rate_limits']['__all_models__']
        self.assertEqual(limits['day_limit'], 50)
        self.assertEqual(limits['counter_scope'], f'model:user:{self.user.pk}:all')
        self.assertFalse(policies[0]['model_isolation'])
        self.assertNotIn('__all_models__', account_model_policy(self.other, self.accounts[0])['model_rate_limits'])

    def test_single_model_rules_cross_accounts_and_preserve_legacy_data(self):
        self.user.model_policies = [{'account_id': self.accounts[0].pk, 'models': [{'id': 'gpt-a', 'hour_limit': 2}]}]
        self.user.save()
        before = self.user.model_policies
        response = self.client.post(self.url, self.payload(models=[{'id': 'GPT-A', 'day_limit': 3}], inventory_tokens=self.inventories()), format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.user.refresh_from_db()
        self.assertEqual(self.user.model_policies, before)
        limits = account_model_policy(self.user, self.accounts[0])['model_rate_limits']['gpt-a']
        self.assertEqual(limits['day_limit'], 3)
        self.assertEqual(limits['legacy_scopes'], [self.accounts[0].chatgpt_username])
        self.assertEqual(account_model_policy(self.user, self.accounts[0]), account_model_policy(self.user, self.accounts[1]))
        self.assertEqual(self.client.post(f'/0x/user/{self.user.pk}/model-policy', {'account_id': self.accounts[0].pk, 'model_allowed_ids': []}, format='json').status_code, 400)

    def test_failed_or_incomplete_discovery_allows_only_overall_budget(self):
        tokens = self.inventories()
        for inventories in [[], ['forged'], tokens[:1]]:
            response = self.client.post(self.url, self.payload(models=[{'id': 'gpt-a'}], inventory_tokens=inventories), format='json')
            self.assertEqual(response.status_code, 400)
        self.user.refresh_from_db()
        self.assertEqual(self.user.unified_model_limits, {})
        self.assertEqual(self.client.post(self.url, self.payload(), format='json').status_code, 200)

    def test_revision_and_changed_credentials_reject_stale_editor(self):
        payload = self.payload(models=[{'id': 'gpt-a'}], inventory_tokens=self.inventories())
        self.accounts[0].access_token = 'new-private-credential'
        self.accounts[0].save()
        self.assertEqual(self.client.post(self.url, payload, format='json').status_code, 400)
        payload = self.payload()
        self.assertEqual(self.client.post(self.url, payload, format='json').status_code, 200)
        self.assertEqual(self.client.post(self.url, payload, format='json').status_code, 400)

    def test_inventory_is_actor_bound_and_cannot_grant_foreign_models(self):
        tokens = self.inventories()
        payload = self.payload(models=[{'id': 'not-discovered'}], inventory_tokens=tokens)
        self.assertEqual(self.client.post(self.url, payload, format='json').status_code, 400)
        self.client.force_authenticate(self.staff)
        payload = self.payload(models=[{'id': 'gpt-a'}], inventory_tokens=tokens)
        self.assertEqual(self.client.post(self.url, payload, format='json').status_code, 400)

    def test_actual_role_authorization_and_non_admin_denial(self):
        self.client.force_authenticate(self.staff)
        ids = {item['id'] for item in self.client.get('/0x/user/unified-model-limits').data['users']}
        self.assertNotIn(self.admin.pk, ids)
        self.assertNotIn(self.staff.pk, ids)
        for target in [self.admin, self.staff]:
            url = f'/0x/user/{target.pk}/unified-model-limits'
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.post(url, {'revision': 'old', 'overall': {}, 'models': None}, format='json').status_code, 403)
        self.client.force_authenticate(self.user)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.get('/0x/user/unified-model-limits').status_code, 403)

    def test_changes_revoke_only_target_and_backup_round_trip_preserves_rules(self):
        from app.accounts.views.backup import _export_django_data, _restore_complete_django
        token = Token.objects.create(user=self.user)
        grant = gateway_authorization(SimpleNamespace(user=self.user, auth=token))
        other_token = Token.objects.create(user=self.other)
        other_grant = gateway_authorization(SimpleNamespace(user=self.other, auth=other_token))
        self.assertEqual(self.client.post(self.url, self.payload(), format='json').status_code, 200)
        self.assertIsNone(authorization_details(grant, self.user.username))
        self.assertIsNotNone(authorization_details(other_grant, self.other.username))
        data = _export_django_data()
        expected = User.objects.get(pk=self.user.pk).unified_model_limits
        _restore_complete_django(data)
        self.assertEqual(User.objects.get(pk=self.user.pk).unified_model_limits, expected)
        for user in data['users']:
            user.pop('unified_model_limits', None)
        _restore_complete_django(data)
        self.assertEqual(User.objects.get(pk=self.user.pk).unified_model_limits, {})

    def test_input_validation_and_no_binding_bypass(self):
        for invalid in [{'hour_limit': True}, {'day_window_days': 0}, {'week_limit': -1}, {'hour_limit': 1.5}]:
            self.assertEqual(self.client.post(self.url, self.payload(overall=invalid), format='json').status_code, 400)
        foreign = User.objects.create_user('no-upstream')
        url = f'/0x/user/{foreign.pk}/unified-model-limits'
        data = {'revision': user_state(foreign, configuration())['revision'], 'overall': {}, 'models': [{'id': 'gpt-a'}], 'inventory_tokens': self.inventories()}
        self.assertEqual(self.client.post(url, data, format='json').status_code, 400)

    def test_legacy_mode_change_does_not_revoke_or_clear_an_active_unified_user(self):
        self.user.model_policies = [{'account_id': self.accounts[0].pk, 'models': [{'id': 'gpt-a', 'hour_limit': 2}]}]
        self.user.save()
        data = self.payload(models=[{'id': 'gpt-a', 'hour_limit': 3}], inventory_tokens=self.inventories())
        self.assertEqual(self.client.post(self.url, data, format='json').status_code, 200)
        self.user.refresh_from_db()
        token = Token.objects.create(user=self.user)
        grant = gateway_authorization(SimpleNamespace(user=self.user, auth=token))
        old = self.user.model_policies
        config = configuration()
        response = self.client.post('/0x/user/model-limit-mode', {'mode': 'total', 'revision': config.revision, 'confirm_clear': True}, format='json')
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.model_policies, old)
        self.assertIsNotNone(authorization_details(grant, self.user.username))

    def test_migration_preserves_an_authorized_model_missing_from_new_catalog(self):
        self.user.model_policies = [{'account_id': self.accounts[0].pk, 'models': [{'id': 'retired-model', 'hour_limit': 2}]}]
        self.user.save()
        response = self.client.post(self.url, self.payload(models=[{'id': 'retired-model', 'hour_limit': 2}], inventory_tokens=self.inventories()), format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.user.refresh_from_db()
        self.assertEqual(account_model_policy(self.user, self.accounts[0])['model_allowed_ids'], ['retired-model'])

    def test_overall_only_update_preserves_active_model_rules_without_any_discovery(self):
        data = self.payload(models=[{'id': 'gpt-a', 'hour_limit': 2}], inventory_tokens=self.inventories())
        self.assertEqual(self.client.post(self.url, data, format='json').status_code, 200)
        self.user.refresh_from_db()
        before = self.user.unified_model_limits
        data = self.payload(overall={'day_limit': 12})
        data.pop('models')
        data['inventory_tokens'] = ['unavailable-catalog']
        response = self.client.post(self.url, data, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.user.refresh_from_db()
        self.assertEqual(self.user.unified_model_limits['models'], before['models'])
        self.assertEqual(self.user.unified_model_limits['legacy_scopes'], before['legacy_scopes'])
        self.assertEqual(self.user.unified_model_limits['overall']['day_limit'], 12)

    def test_overall_only_configuration_is_shown_as_configured_without_turning_on_a_model_allowlist(self):
        from app.accounts.serializers import ShowUserAccountModelSerializer
        data = self.payload(); data.pop('models')
        self.assertEqual(self.client.post(self.url, data, format='json').status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(ShowUserAccountModelSerializer(self.user).data['unified_model_limits_configured'])
        self.assertNotIn('models', self.user.unified_model_limits)
        self.assertFalse(account_model_policy(self.user, self.accounts[0])['model_isolation'])

    @patch('app.accounts.views.model_policy.req_gateway', return_value={'models': [{'id': 'gpt-a', 'name': 'A'}]})
    def test_inventory_owner_hint_keeps_target_role_and_binding_checks(self, gateway):
        url = f'/0x/user/unified-model-limits/inventory/{self.accounts[0].pk}'
        self.assertEqual(self.client.get(url, {'user_id': self.user.pk}).status_code, 200)
        self.client.force_authenticate(self.staff)
        self.assertEqual(self.client.get(url, {'user_id': self.admin.pk}).status_code, 403)
        outsider = User.objects.create_user('unified-unbound')
        self.assertEqual(self.client.get(url, {'user_id': outsider.pk}).status_code, 400)
        self.assertEqual(gateway.call_count, 1)

    def test_combined_inventory_deduplicates_shared_accounts_and_keeps_a_manageable_owner(self):
        self.client.force_authenticate(self.staff)
        data = self.client.get('/0x/user/unified-model-limits').data
        self.assertEqual({account['id'] for account in data['accounts']}, {a.pk for a in self.accounts})
        self.assertEqual(len(data['accounts']), 2)
        self.assertTrue(all(account['user_id'] in [self.user.pk, self.other.pk] for account in data['accounts']))

    def test_old_blocklist_keeps_effective_permissions_until_explicit_unified_save(self):
        from app.accounts.session_authority import legacy_model_blocklist
        self.user.model_limit = ['gpt-a']
        self.user.unified_model_limits = {'models': [{'id': 'gpt-a', 'hour_limit': 3}]}
        self.user.save()
        self.assertEqual(legacy_model_blocklist(self.user), ['gpt-a'])
        state = self.client.get(self.url).data
        self.assertEqual(state['legacy_blocked_ids'], ['gpt-a'])
        partial = {'revision': state['revision'], 'overall': {'hour_limit': 10}}
        self.assertEqual(self.client.post(self.url, partial, format='json').status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(legacy_model_blocklist(self.user), ['gpt-a'])
        full = self.payload(models=[{'id': 'gpt-a', 'hour_limit': 3}], inventory_tokens=self.inventories())
        self.assertEqual(self.client.post(self.url, full, format='json').status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(legacy_model_blocklist(self.user), [])
        self.assertEqual(self.user.model_limit, ['gpt-a'])
        self.assertEqual(self.client.post(self.url, self.payload(models=None), format='json').status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(legacy_model_blocklist(self.user), ['gpt-a'])

    def test_all_login_paths_use_the_same_effective_model_blocklist(self):
        from app.accounts.views import normalized_model_limits
        from app.chatgpt.views.web_login import login_policy
        self.user.model_limit = ['gpt-a']
        self.user.unified_model_limits = {'models': [{'id': 'gpt-a'}], 'legacy_blocklist_superseded': True}
        self.user.save()
        token = Token.objects.create(user=self.user)
        self.assertEqual(normalized_model_limits(self.user), [])
        request = SimpleNamespace(user=self.user, auth=token, COOKIES={})
        self.assertEqual(login_policy(request)['limits'], [])
        self.accounts[0].access_token_valid = True
        self.accounts[0].save()
        self.client.force_authenticate(self.user, token)
        with patch('app.accounts.views.req_gateway', return_value={}) as gateway:
            self.assertEqual(self.client.get('/0x/user/get-mirror-token').status_code, 200)
            self.assertEqual(gateway.call_args.kwargs['json']['limits'], [])
        with patch('app.chatgpt.views.chatgpt.req_gateway', return_value={}) as gateway:
            response = self.client.post('/0x/chatgpt/login', {'chatgpt_id': self.accounts[0].pk, 'login_mode': 'api'}, format='json')
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(gateway.call_args.kwargs['json']['limits'], [])
        from app.accounts.models import VisitLog
        self.assertEqual(VisitLog.objects.get(username=self.user.username,log_type='choose-gpt').user_agent, '')

    def test_legacy_batch_editor_cannot_silently_change_inactive_rules_or_partially_update_a_batch(self):
        self.other.unified_model_limits = {'models': [{'id': 'gpt-a'}], 'legacy_blocklist_superseded': True}
        self.other.save()
        before = self.user.model_limit
        response = self.client.post('/0x/user/batch-model-limit', {'user_id_list': [self.user.pk,self.other.pk], 'model_limit': ['gpt-a']}, format='json')
        self.assertEqual(response.status_code, 400)
        self.user.refresh_from_db()
        self.assertEqual(self.user.model_limit, before)

    def test_old_general_user_editor_does_not_clear_an_omitted_model_blocklist(self):
        self.user.model_limit = ['gpt-a']
        self.user.save()
        response = self.client.post('/0x/user/', {'username': self.user.username, 'is_active': True,
            'isolated_session': True, 'gptcar_list': self.user.gptcar_list}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.user.refresh_from_db()
        self.assertEqual(self.user.model_limit, ['gpt-a'])

    def test_concurrent_legacy_blocklist_edit_rejects_an_outdated_unified_draft(self):
        draft = self.payload(models=[{'id': 'gpt-a', 'hour_limit': 3}], inventory_tokens=self.inventories())
        self.user.model_limit = ['gpt-a']
        self.user.save(update_fields=['model_limit'])
        response = self.client.post(self.url, draft, format='json')
        self.assertEqual(response.status_code, 400, response.data)
        self.user.refresh_from_db()
        self.assertEqual(self.user.unified_model_limits, {})
        self.assertEqual(self.user.model_limit, ['gpt-a'])

    def test_unified_change_revokes_all_target_sessions_and_preserves_other_users(self):
        from app.accounts.models import LoginSession, GatewayRevocation
        self.user.allow_multiple_sessions = True
        self.user.save(update_fields=['allow_multiple_sessions'])
        sessions = [LoginSession.objects.create(user=self.user) for _ in range(2)]
        grants = [gateway_authorization(SimpleNamespace(user=self.user, auth=token)) for token in sessions]
        other_token = Token.objects.create(user=self.other)
        other_grant = gateway_authorization(SimpleNamespace(user=self.other, auth=other_token))
        self.assertTrue(all(authorization_details(grant, self.user.username) for grant in grants))
        with self.captureOnCommitCallbacks(execute=True), patch('app.accounts.revocations.req_gateway', side_effect=OSError('test outage')):
            response = self.client.post(self.url, self.payload(), format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(all(authorization_details(grant, self.user.username) is None for grant in grants))
        self.assertIsNotNone(authorization_details(other_grant, self.other.username))
        pending = GatewayRevocation.objects.filter(subject=self.user.username)
        self.assertEqual(pending.count(), 2)
        self.assertTrue(all(event.attempts == 1 for event in pending))
        self.assertEqual(LoginSession.objects.filter(user=self.user).count(), 2)
        self.user.refresh_from_db()
        for token in sessions:
            grant = gateway_authorization(SimpleNamespace(user=self.user, auth=token))
            self.assertIsNotNone(authorization_details(grant, self.user.username))

    def test_inflight_legacy_save_cannot_change_rules_after_unified_activation(self):
        legacy = [{'account_id': self.accounts[0].pk, 'models': [{'id': 'gpt-a', 'hour_limit': 2}]}]
        self.user.model_policies = legacy
        self.user.save(update_fields=['model_policies'])
        def finish_discovery(account):
            # A second administrator saves the unified policy while the legacy
            # request is waiting for the upstream model catalog.
            current = User.objects.get(pk=self.user.pk)
            current.unified_model_limits = {'models': [{'id': 'gpt-a', 'hour_limit': 3}]}
            current.save(update_fields=['unified_model_limits'])
            return [{'id': 'gpt-a', 'name': 'A'}]
        with patch('app.accounts.views.model_policy.UserModelPolicyView._discover', side_effect=finish_discovery):
            response = self.client.post(f'/0x/user/{self.user.pk}/model-policy', {
                'account_id': self.accounts[0].pk, 'model_allowed_ids': [],
            }, format='json')
        self.assertEqual(response.status_code, 400, response.data)
        self.user.refresh_from_db()
        self.assertEqual(self.user.model_policies, legacy)
        self.assertEqual(self.user.unified_model_limits['models'][0]['hour_limit'], 3)
