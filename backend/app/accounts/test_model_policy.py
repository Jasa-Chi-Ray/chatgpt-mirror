from unittest.mock import patch
from types import SimpleNamespace

from django.core import signing
from django.test import TestCase
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from app.accounts.models import ModelAccessConfig, User
from app.accounts.session_authority import account_model_policy, authorization_details, gateway_authorization
from app.accounts.views.model_policy import INVENTORY_SALT
from app.chatgpt.models import ChatgptAccount, ChatgptCar


class ModelPolicyTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("model-root", is_staff=True, is_superuser=True)
        self.staff = User.objects.create_user("model-staff", is_staff=True)
        self.user = User.objects.create_user("model-user")
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.accounts = [ChatgptAccount.objects.create(chatgpt_username=f"model-{i}@example.test", created_time=1, updated_time=1) for i in range(2)]
        pool = ChatgptCar.objects.create(car_name="model-test", gpt_account_list=[a.pk for a in self.accounts], created_time=1, updated_time=1)
        self.user.gptcar_list = [pool.pk]
        self.user.model_policies = [{"account_id": self.accounts[0].pk, "models": [{"id": "model-a", "hour_limit": 2}]}]
        self.user.save()
        self.url = f"/0x/user/{self.user.pk}/model-policy"

    def switch(self, mode="total", **kwargs):
        config, _ = ModelAccessConfig.objects.get_or_create(pk=1)
        return self.client.post("/0x/user/model-limit-mode", {"mode": mode, "revision": config.revision, "confirm_clear": True, **kwargs}, format="json")

    def test_upgrade_preserves_account_rules_and_counter_namespace(self):
        self.assertEqual(self.client.get("/0x/user/model-limit-mode").data["mode"], "account")
        self.user.refresh_from_db()
        policy = account_model_policy(self.user, self.accounts[0])
        self.assertEqual(policy["model_rate_limits"]["model-a"]["counter_scope"], "")
        self.assertFalse(account_model_policy(self.user, self.accounts[1])["model_isolation"])

    def test_switch_requires_confirmation_revision_and_superuser(self):
        self.assertEqual(self.switch(confirm_clear=False).status_code, 400)
        self.assertEqual(self.switch(revision="old").status_code, 400)
        self.client.force_authenticate(self.staff)
        self.assertEqual(self.switch().status_code, 403)
        self.client.force_authenticate(self.user)
        self.assertEqual(self.switch().status_code, 403)
        self.user.refresh_from_db()
        self.assertTrue(self.user.model_policies)

    def test_switch_clears_only_model_rules_and_revokes_old_grants(self):
        token = Token.objects.create(user=self.user)
        grant = gateway_authorization(SimpleNamespace(user=self.user, auth=token))
        self.user.mcp_allowlist = [{"id": "keep"}]
        self.user.model_limit = ["legacy-denied"]
        self.user.save()
        grant = gateway_authorization(SimpleNamespace(user=self.user, auth=token))
        pools = self.user.gptcar_list
        response = self.switch()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["cleared_users"], 1)
        self.user.refresh_from_db()
        self.assertEqual(self.user.model_policies, [])
        self.assertEqual(self.user.model_limit, [])
        self.assertEqual(self.user.gptcar_list, pools)
        self.assertEqual(self.user.mcp_allowlist, [{"id": "keep"}])
        self.assertIsNone(authorization_details(grant, self.user.username))

    def total_data(self):
        config = ModelAccessConfig.objects.get(pk=1)
        return {"mode": "total", "revision": config.revision, "model_allowed_ids": ["model-a"],
            "model_rate_limits": {"model-a": {"hour_limit": 3, "week_limit": 6, "month_limit": 9}},
            "inventory_tokens": [signing.dumps({"user": self.user.pk, "account": a.pk, "revision": config.revision,
                "models": [{"id": "model-a", "name": "Model A"}]}, salt=INVENTORY_SALT) for a in self.accounts]}

    def test_total_policy_is_identical_across_accounts_and_new_connections(self):
        self.switch()
        response = self.client.post(self.url, self.total_data(), format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.user.refresh_from_db()
        policies = [account_model_policy(self.user, a) for a in [*self.accounts, None]]
        self.assertEqual(policies[0], policies[1])
        self.assertEqual(policies[0], policies[2])
        self.assertTrue(policies[0]["model_isolation"])
        self.assertEqual(policies[0]["model_rate_limits"]["model-a"]["hour_limit"], 3)
        self.assertTrue(policies[0]["model_rate_limits"]["model-a"]["counter_scope"].endswith(":total"))

    def test_total_rejects_missing_forged_foreign_and_incomplete_inventories(self):
        self.switch()
        for mutate in [lambda d: d.update(inventory_tokens=[]),
                       lambda d: d.update(inventory_tokens=["forged"]),
                       lambda d: d.update(inventory_tokens=d["inventory_tokens"][:1]),
                       lambda d: d.update(model_allowed_ids=["not-discovered"]),
                       lambda d: d.update(revision="old")]:
            data = self.total_data(); mutate(data)
            self.assertEqual(self.client.post(self.url, data, format="json").status_code, 400)
        data = self.total_data()
        data["inventory_tokens"][0] = signing.dumps({"user": self.staff.pk, "account": self.accounts[0].pk,
            "revision": data["revision"], "models": []}, salt=INVENTORY_SALT)
        self.assertEqual(self.client.post(self.url, data, format="json").status_code, 400)
        self.user.refresh_from_db()
        self.assertEqual(self.user.model_policies, [])

    @patch("app.accounts.views.model_policy.req_gateway")
    def test_discovery_is_one_account_per_request_and_requires_current_binding(self, gateway):
        self.switch()
        gateway.return_value = {"models": [{"id": "MODEL-A", "name": "A"}]}
        response = self.client.get(self.url, {"account_id": self.accounts[0].pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(gateway.call_count, 1)
        self.assertEqual(response.data["models"][0]["id"], "model-a")
        ticket = signing.loads(response.data["inventory_token"], salt=INVENTORY_SALT)
        self.assertEqual(ticket["user"], self.user.pk)
        self.assertNotIn("access_token", ticket)
        self.assertEqual(self.client.get(self.url, {"account_id": 999999}).status_code, 400)
        self.assertEqual(gateway.call_count, 1)

    @patch("app.accounts.views.model_policy.req_gateway")
    def test_old_hourly_field_is_displayed_and_old_uppercase_limits_are_preserved(self, gateway):
        self.user.model_policies[0]["models"] = [{"id": "model-a", "hourly_limit": 7}]
        self.user.save(update_fields=["model_policies"])
        gateway.return_value = {"models": [{"id": "model-a", "name": "A"}]}
        response = self.client.get(self.url, {"account_id": self.accounts[0].pk})
        self.assertEqual(response.data["models"][0]["hour_limit"], 7)
        response = self.client.post(self.url, {"account_id": self.accounts[0].pk,
            "model_allowed_ids": ["MODEL-A"], "model_hourly_limits": {"MODEL-A": 9}}, format="json")
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(account_model_policy(self.user, self.accounts[0])["model_rate_limits"]["model-a"]["hour_limit"], 9)

    @patch("app.accounts.views.model_policy.req_gateway")
    def test_legacy_account_save_and_failure_preserve_other_account(self, gateway):
        gateway.return_value = {"models": [{"id": "model-b", "name": "B"}]}
        response = self.client.post(self.url, {"account_id": self.accounts[1].pk, "model_allowed_ids": ["model-b"]}, format="json")
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(len(self.user.model_policies), 2)
        gateway.return_value = {"models": []}
        self.assertEqual(self.client.post(self.url, {"account_id": self.accounts[1].pk, "model_allowed_ids": []}, format="json").status_code, 400)
        self.user.refresh_from_db()
        self.assertEqual(len(self.user.model_policies), 2)

    def test_old_editor_cannot_restore_rules_after_mode_switch(self):
        self.switch(); self.switch("account")
        self.assertEqual(self.client.post(self.url, {"account_id": self.accounts[0].pk, "model_allowed_ids": []}, format="json").status_code, 400)

    def test_old_inventory_is_rejected_after_mode_round_trip(self):
        self.switch(); data = self.total_data()
        self.switch("account"); self.switch()
        self.assertEqual(self.client.post(self.url, data, format="json").status_code, 400)

    def test_repeating_same_mode_does_not_clear_rules(self):
        before = self.user.model_policies
        self.assertEqual(self.switch("account").data["cleared_users"], 0)
        self.user.refresh_from_db()
        self.assertEqual(self.user.model_policies, before)

    def test_backup_round_trip_and_old_backup_defaults(self):
        from app.accounts.views.backup import _export_django_data, _restore_complete_django
        self.switch()
        data = _export_django_data()
        revision = data["model_access_config"]["revision"]
        _restore_complete_django(data)
        self.assertEqual(ModelAccessConfig.objects.get(pk=1).revision, revision)
        data.pop("model_access_config")
        _restore_complete_django(data)
        config = ModelAccessConfig.objects.get(pk=1)
        self.assertEqual((config.mode, config.revision), ("account", "legacy"))
