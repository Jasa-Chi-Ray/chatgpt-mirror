"""Administrator workspace for per-user budgets across all upstream accounts."""
import hashlib
import json

from django.core import signing
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated, IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from app.accounts.models import User
from app.accounts.serializers import UserModelPolicySerializer
from app.accounts.session_authority import ALL_MODELS_RATE_KEY, _legacy_account_model_policy, legacy_model_blocklist
from app.accounts.target_security import can_manage_user, managed_write, require_manage_user
from app.accounts.views.model_policy import UserModelPolicyView, configuration
from app.accounts.model_providers import inventory as provider_inventory, configuration as provider_configuration

INVENTORY_SALT = "mirror.unified-model-inventory.v1"


def revision(user, accounts, config):
    value = [user.unified_model_limits, user.model_policies, user.model_isolation, user.model_limit,
             config.mode, config.revision, [account.pk for account in accounts], provider_configuration().revision]
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def account_identity(account):
    return hashlib.sha256(f"{account.pk}:{account.access_token}:{account.web_identity_version}".encode()).hexdigest()


def user_state(user, config, accounts=None):
    accounts = UserModelPolicyView._accounts(user) if accounts is None else accounts
    unified = user.unified_model_limits or {}
    # Seed the new editor from existing rules. Account-specific rules continue
    # unchanged until the administrator explicitly saves a unified model policy.
    legacy = [_legacy_account_model_policy(user, account, config) for account in accounts]
    saved = unified.get("models")
    blocked = [item.strip().lower() for item in legacy_model_blocklist(user) if item.strip()]
    seeds = {}
    if isinstance(saved, list):
        seeds = {item["id"]: item for item in saved}
    else:
        for policy in legacy:
            for model in policy["model_allowed_ids"]:
                seeds.setdefault(model, {"id": model, **policy["model_rate_limits"].get(model, {})})
    return {"id": user.pk, "username": user.username, "is_active": user.is_active,
            "account_ids": [account.pk for account in accounts],
            "revision": revision(user, accounts, config),
            "overall": unified.get("overall", {}),
            "models": list(seeds.values()), "unified_models": isinstance(saved, list),
            "provider_models": provider_inventory(user),
            "legacy_policies": legacy,
            "legacy_blocked_ids": blocked,
            "has_legacy_rules": bool(blocked) or any(policy["model_isolation"] for policy in legacy)}


class UnifiedLimitsSerializer(serializers.Serializer):
    revision = serializers.CharField(max_length=64)
    overall = serializers.JSONField()
    models = serializers.ListField(child=serializers.DictField(), max_length=500, allow_null=True, required=False)
    inventory_tokens = serializers.ListField(child=serializers.CharField(max_length=180000),
                                             max_length=500, default=list)

    def validate_overall(self, value):
        return UserModelPolicySerializer().validate_model_rate_limits({"overall": value})["overall"]

    def validate_models(self, value):
        if value is None:
            return None
        result, seen = [], set()
        for item in value:
            model = str(item.get("id") or "").strip().lower()
            if not model or len(model) > 200 or model == ALL_MODELS_RATE_KEY or model in seen:
                raise serializers.ValidationError("模型 ID 无效或重复")
            seen.add(model)
            limits = UserModelPolicySerializer().validate_model_rate_limits({model: item})[model]
            result.append({"id": model, "name": str(item.get("name") or model)[:120], **limits})
        return result


class UnifiedModelLimitsView(APIView):
    permission_classes = (IsAuthenticated, IsAdminUser)

    def get(self, request, user_id=None):
        config = configuration()
        if user_id is not None:
            user = User.objects.filter(pk=user_id).first()
            if user is None:
                raise ValidationError("用户不存在")
            require_manage_user(request.user, user)
            return Response(user_state(user, config))
        states, accounts = [], {}
        users = [user for user in User.objects.order_by("pk") if can_manage_user(request.user, user)]
        for user in users:
            bound = UserModelPolicyView._accounts(user)
            states.append(user_state(user, config, bound))
            for account in bound:
                accounts.setdefault(account.pk, {"id": account.pk, "user_id": user.pk,
                    "label": f"{account.chatgpt_username} · {account.plan_type}"})
        return Response({"users": states, "accounts": list(accounts.values())})

    def post(self, request, user_id):
        serializer = UnifiedLimitsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        with managed_write(request.user) as actor:
            user = User.objects.select_for_update().filter(pk=user_id).first()
            if user is None:
                raise ValidationError("用户不存在")
            require_manage_user(actor, user)
            config = configuration(lock=True)
            accounts = UserModelPolicyView._accounts(user)
            if data["revision"] != revision(user, accounts, config):
                raise ValidationError("用户规则或绑定账号已变更，请重新读取后保存")
            old = user.unified_model_limits or {}
            sources = old.get("legacy_scopes") if isinstance(old.get("models"), list) else None
            if sources is None:
                sources = list(dict.fromkeys(
                    limits.get("counter_scope") or account.chatgpt_username
                    for account in accounts
                    for limits in _legacy_account_model_policy(user, account, config)["model_rate_limits"].values()))
            if data.get("models") is not None:
                inventories = {}
                try:
                    for ticket in data["inventory_tokens"]:
                        payload = signing.loads(ticket, salt=INVENTORY_SALT, max_age=1800)
                        if payload["actor"] != actor.pk:
                            raise ValueError()
                        inventories[payload["account"]] = payload
                    for account in accounts:
                        if inventories[account.pk]["identity"] != account_identity(account):
                            raise ValueError()
                except (signing.BadSignature, KeyError, ValueError, TypeError):
                    raise ValidationError("请重新读取此用户全部绑定账号的模型后保存")
                known = {item["id"] for account in accounts for item in inventories[account.pk]["models"]}
                known.update(item["id"] for item in provider_inventory(user))
                known.update(item["id"] for item in old.get("models") or [])
                for account in accounts:
                    known.update(_legacy_account_model_policy(user, account, config)["model_allowed_ids"])
                if not {item["id"] for item in data["models"]}.issubset(known):
                    raise ValidationError("模型不在此用户的账号清单内")
            updated = {**old, "overall": data["overall"]}
            if "models" in data:
                updated.update(models=data["models"], legacy_scopes=sources,
                               legacy_blocklist_superseded=data["models"] is not None)
            user.unified_model_limits = updated
            user.save(update_fields=["unified_model_limits"])
            state = user_state(user, config)
        return Response({**state, "message": "统一限制已保存，该用户重新进入对话后生效" if "models" in data
                         else "总次数已保存，单模型规则保持不变"})


class UnifiedModelInventoryView(APIView):
    permission_classes = (IsAuthenticated, IsAdminUser)

    def get(self, request, account_id):
        account = None
        raw_user = request.query_params.get("user_id")
        if raw_user is not None:
            try:
                user = User.objects.get(pk=int(raw_user))
            except (ValueError, TypeError, User.DoesNotExist):
                raise ValidationError("用户不存在")
            require_manage_user(request.user, user)
            from app.chatgpt.models import ChatgptAccount
            account = ChatgptAccount.get_for_user(user).filter(pk=account_id).first()
        for user in ([] if raw_user is not None else User.objects.order_by("pk")):
            if can_manage_user(request.user, user):
                account = next((item for item in UserModelPolicyView._accounts(user) if item.pk == account_id), None)
                if account:
                    break
        if account is None:
            raise ValidationError("该账号不属于可管理用户")
        models = UserModelPolicyView._discover(account)
        return Response({"account_id": account.pk, "models": models, "inventory_token": signing.dumps({
            "actor": request.user.pk, "account": account.pk, "identity": account_identity(account), "models": models,
        }, salt=INVENTORY_SALT, compress=True)})
