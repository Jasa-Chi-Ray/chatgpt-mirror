from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch
from django.conf import settings
from django.db import connection
from django.test import TestCase, override_settings
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient
from app.accounts.models import User, ModelProviderConfig
from app.accounts.model_providers import configuration, validate_providers, inventory
from app.accounts.session_authority import gateway_authorization
from app.chatgpt.models import ChatgptAccount, ChatgptCar

@override_settings(GATEWAY_ADMIN_SECRET='provider-test-secret-long-enough')
class ModelProviderTests(TestCase):
    def setUp(self):
        self.admin=User.objects.create_user('provider-root',is_staff=True,is_superuser=True)
        self.staff=User.objects.create_user('provider-staff',is_staff=True)
        self.user=User.objects.create_user('provider-user')
        self.other=User.objects.create_user('provider-other')
        self.client=APIClient();self.client.force_authenticate(self.admin)
        self.account=ChatgptAccount.objects.create(chatgpt_username='provider@example.test',created_time=1,updated_time=1)
        pool=ChatgptCar.objects.create(car_name='provider-pool',gpt_account_list=[self.account.pk],created_time=1,updated_time=1)
        for user in [self.user,self.other]:user.gptcar_list=[pool.pk];user.save()
        self.provider={'id':'deepseek','name':'DeepSeek','model':'deepseek-test','protocol':'openai_chat','endpoint':'https://provider.example.test/v1/chat/completions','enabled':True,'api_key':'synthetic-provider-key-never-log','user_limits':{'day_limit':3},'site_daily_limit':10}
        self.dns=patch('app.accounts.model_providers.socket.getaddrinfo',return_value=[(2,1,6,'',('93.184.216.34',443))]);self.dns.start();self.addCleanup(self.dns.stop)
    def save(self,provider=None):
        value=self.client.get('/0x/user/model-providers').data
        return self.client.post('/0x/user/model-providers',{'revision':value['revision'],'providers':[provider or self.provider],'routing':{}},format='json')
    def policy(self,user=None,**changes):
        user=user or self.user
        token,_=Token.objects.get_or_create(user=user)
        body={'subject':user.username,'authorization':gateway_authorization(SimpleNamespace(user=user,auth=token)),'model':'api:deepseek','chatgpt_username':self.account.chatgpt_username,'revision':configuration().revision}
        body.update(changes)
        return self.client.post('/0x/user/gateway-model-provider-policy',body,format='json',HTTP_AUTHORIZATION='Bearer '+settings.GATEWAY_ADMIN_SECRET)
    def test_keys_are_encrypted_and_never_returned_to_admin_or_staff(self):
        response=self.save();self.assertEqual(response.status_code,200,response.data)
        self.assertNotIn('api_key',response.data['providers'][0]);self.assertTrue(response.data['providers'][0]['key_configured'])
        with connection.cursor() as c:
            c.execute('SELECT providers FROM accounts_modelproviderconfig');stored=c.fetchone()[0]
        self.assertTrue(stored.startswith('enc:v1:'));self.assertNotIn(self.provider['api_key'],stored)
        self.client.force_authenticate(self.staff);r=self.client.get('/0x/user/model-providers');self.assertFalse(r.data['can_edit']);self.assertNotIn('api_key',str(r.data))
        self.assertEqual(self.save().status_code,403)
        self.client.force_authenticate(self.user);self.assertEqual(self.client.get('/0x/user/model-providers').status_code,403)
    def test_private_configuration_requires_service_credential(self):
        self.save()
        self.assertIn(self.client.post('/0x/user/gateway-model-providers',{},format='json').status_code,[401,403])
        response=self.client.post('/0x/user/gateway-model-providers',{},format='json',HTTP_AUTHORIZATION='Bearer '+settings.GATEWAY_ADMIN_SECRET)
        self.assertEqual(response.status_code,200);self.assertEqual(response.data['providers'][0]['api_key'],self.provider['api_key'])
    def test_endpoint_change_never_carries_saved_key_to_a_new_destination(self):
        self.save();old=configuration().providers
        edited=deepcopy(old[0]);edited.pop('api_key');edited['endpoint']='https://another.example.test/v1/chat/completions'
        with self.assertRaises(Exception):validate_providers([edited],old)
        edited['enabled']=False;self.assertEqual(validate_providers([edited],old)[0]['api_key'],'')
        edited['endpoint']=old[0]['endpoint'];self.assertEqual(validate_providers([edited],old)[0]['api_key'],self.provider['api_key'])
    def test_unsafe_endpoints_overrides_and_unlimited_budgets_rejected(self):
        for change in [{'endpoint':'http://example.com/v1/chat'},{'endpoint':'https://example.com/v1/chat?api_key=secret'},{'user_limits':{}},{'site_daily_limit':0},{'parameters':{'max_tokens':999999}},{'auth':'custom','auth_header':'Cookie'},{'max_tokens':100000}]:
            with self.subTest(change=change):self.assertEqual(self.save({**self.provider,**change}).status_code,400)
        with patch('app.accounts.model_providers.socket.getaddrinfo',return_value=[(2,1,6,'',('127.0.0.1',443))]):self.assertEqual(self.save().status_code,400)
    def test_runtime_policy_contains_user_total_single_model_and_service_caps(self):
        self.save();self.user.unified_model_limits={'overall':{'hour_limit':4},'models':[{'id':'api:deepseek','day_limit':2}]};self.user.save()
        response=self.policy();self.assertEqual(response.status_code,200,response.data)
        charges=response.data['charges'];self.assertEqual(len(charges),4)
        self.assertEqual(charges[1]['limits']['counter_scope'],f'model:user:{self.user.pk}:unified')
        self.assertEqual(charges[2]['model'],'__all_models__');self.assertEqual(charges[2]['limits']['hour_limit'],4)
        self.assertTrue(charges[3]['limits']['counter_subject'].startswith('\0api-provider:'))
        self.assertEqual(charges[0]['limits']['day_limit'],3)
    def test_subject_user_allowlist_upstream_and_whitelist_cannot_be_forged(self):
        self.save({**self.provider,'allowed_user_ids':[self.user.pk]})
        self.assertEqual(self.policy(self.other).status_code,403)
        self.assertIn(self.policy(subject=self.other.username).status_code,[401,403])
        self.assertEqual(self.policy(chatgpt_username='foreign-account').status_code,403)
        self.user.unified_model_limits={'models':[{'id':'gpt-native','day_limit':2}]};self.user.save()
        self.assertEqual(self.policy().status_code,403)
    def test_provider_inventory_and_disabled_policy_refresh_immediately(self):
        self.save();self.assertEqual(inventory(self.user)[0]['id'],'api:deepseek')
        self.save({**self.provider,'enabled':False});self.assertEqual(inventory(self.user),[]);self.assertEqual(self.policy().status_code,403)
    def test_custom_and_all_protocol_formats_can_be_configured(self):
        for protocol in ['openai_chat','openai_responses','anthropic','custom']:
            p={**self.provider,'protocol':protocol,'body_template':{'model':'{{model}}','messages':'{{messages}}','max_tokens':'{{max_tokens}}','stream':'{{stream}}'},'response_mapping':{'delta_path':'result.text','done_path':'done'}}
            self.assertEqual(self.save(p).status_code,200)
    def test_unified_editor_includes_provider_models_and_rejects_stale_catalog(self):
        self.save();url=f'/0x/user/{self.user.pk}/unified-model-limits';state=self.client.get(url).data
        self.assertEqual(state['provider_models'][0]['id'],'api:deepseek')
        self.save({**self.provider,'name':'Changed'})
        self.assertEqual(self.client.post(url,{'revision':state['revision'],'overall':{}},format='json').status_code,400)
    def test_encrypted_backup_configuration_round_trip_and_older_archive(self):
        from app.accounts.views.backup import _export_django_data,_restore_complete_django
        self.save();snapshot=_export_django_data();expected=configuration().providers
        ModelProviderConfig.objects.all().delete();_restore_complete_django(snapshot)
        self.assertEqual(configuration().providers,expected)
        snapshot.pop('model_provider_config');_restore_complete_django(snapshot)
        self.assertEqual(configuration().providers,[])
    def test_old_runtime_catalog_is_rejected_before_admission(self):
        self.save();self.assertEqual(self.policy(revision='stale-runtime').status_code,409)
    def test_legacy_blocklist_is_case_insensitive_for_api_models(self):
        self.save();self.user.model_limit=[' API:DEEPSEEK '];self.user.save(update_fields=['model_limit'])
        self.assertEqual(self.policy().status_code,403)
    def test_removed_routing_and_non_object_config_are_validation_errors(self):
        self.save()
        for routing in [{'cheap':['deepseek']},{'strong':{'id':'deepseek'}},{'cheap':True},{'fallback':'false'},[],{'unknown':True}]:
            value=self.client.get('/0x/user/model-providers').data
            response=self.client.post('/0x/user/model-providers',{'revision':value['revision'],'providers':value['providers'],'routing':routing},format='json')
            with self.subTest(routing=routing):self.assertEqual(response.status_code,400)
        self.assertEqual(self.client.post('/0x/user/model-providers',[],format='json').status_code,400)
        value=self.client.get('/0x/user/model-providers').data
        self.assertNotIn('routing',value)
        self.assertEqual(self.client.post('/0x/user/model-providers',{'revision':value['revision'],'providers':value['providers'],'routing':{'cheap':'deepseek','strong':'deepseek','fallback':True}},format='json').status_code,400)
    def test_invalid_response_paths_are_rejected_before_any_provider_request(self):
        for mapping in [{'delta_path':[]},{'text_path':123},{'done_path':''},{'usage_path':'usage\nsecret'},{'unknown_path':'choices.0.content'}]:
            with self.subTest(mapping=mapping):self.assertEqual(self.save({**self.provider,'response_mapping':mapping}).status_code,400)
    def test_picker_catalog_filters_user_rules_without_consuming_quota(self):
        self.save({**self.provider,'allowed_user_ids':[self.user.pk]})
        def catalog(user):
            token,_=Token.objects.get_or_create(user=user)
            return self.client.post('/0x/user/gateway-model-provider-context',{'subject':user.username,'authorization':gateway_authorization(SimpleNamespace(user=user,auth=token)),'chatgpt_username':self.account.chatgpt_username},format='json',HTTP_AUTHORIZATION='Bearer '+settings.GATEWAY_ADMIN_SECRET)
        self.assertEqual(catalog(self.user).data['models'],['api:deepseek'])
        self.assertEqual(catalog(self.other).data['models'],[])
        self.user.model_limit=['API:DEEPSEEK'];self.user.save()
        self.assertEqual(catalog(self.user).data['models'],[])
        self.user.model_limit=[];self.user.unified_model_limits={'models':[{'id':'native'}]};self.user.save()
        self.assertEqual(catalog(self.user).data['models'],[])
        self.assertIn(self.client.post('/0x/user/gateway-model-provider-context',{},format='json').status_code,[401,403])
