"""Model inventories and per-user limits, with an explicit installation-wide mode."""
import uuid

from django.core import signing
from django.db.models import Q
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated, IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from app.accounts.models import User, ModelAccessConfig
from app.accounts.serializers import UserModelPolicySerializer
from app.accounts.target_security import managed_write, require_manage_user
from app.chatgpt.models import ChatgptAccount
from app.utils import req_gateway

INVENTORY_SALT = "mirror.model-inventory.v1"


def configuration(*, lock=False):
    ModelAccessConfig.objects.get_or_create(pk=1)
    queryset = ModelAccessConfig.objects.select_for_update() if lock else ModelAccessConfig.objects
    return queryset.get(pk=1)


class ModelLimitModeView(APIView):
    permission_classes = (IsAuthenticated, IsAdminUser)

    def get(self, request):
        config = configuration()
        affected = sum(1 for user in User.objects.exclude(model_policies=[])
                       if not isinstance((user.unified_model_limits or {}).get("models"), list))
        return Response({"mode": config.mode, "revision": config.revision,
                         "configured_users": affected, "can_change": request.user.is_superuser})

    def post(self, request):
        with managed_write(request.user) as actor:
            if not actor.is_superuser:
                raise PermissionDenied("仅超级管理员可以切换全站模型限制方式")
            config = configuration(lock=True)
            mode = request.data.get("mode")
            if mode not in ("account", "total"):
                raise ValidationError("请选择有效的模型限制方式")
            if request.data.get("revision") != config.revision:
                raise ValidationError("模型限制方式已变更，请刷新页面后重试")
            if mode == config.mode:
                return Response({"mode": config.mode, "revision": config.revision, "cleared_users": 0})
            if request.data.get("confirm_clear") is not True:
                raise ValidationError("切换需要确认清理全部用户的模型访问及频率规则")
            cleared = 0
            for user in User.objects.select_for_update().filter(~Q(model_policies=[]) | ~Q(model_limit=[])).order_by("pk"):
                if isinstance((user.unified_model_limits or {}).get("models"), list):
                    continue
                if not user.model_policies and not user.model_limit:
                    continue
                user.model_policies = []
                user.model_limit = []
                # The existing transactional revocation outbox invalidates old grants.
                user.save(update_fields=["model_policies", "model_limit"])
                cleared += 1
            config.mode = mode
            config.revision = uuid.uuid4().hex
            config.save(update_fields=["mode", "revision"])
        return Response({"mode": config.mode, "revision": config.revision, "cleared_users": cleared,
                         "message": "模型限制方式已切换，原有模型规则已清理"})


class UserModelPolicyView(APIView):
    permission_classes = (IsAuthenticated, IsAdminUser)

    def _user(self, user_id):
        user = User.objects.filter(pk=user_id).first()
        if user is None:
            raise ValidationError("用户不存在")
        require_manage_user(self.request.user, user)
        return user

    @staticmethod
    def _accounts(user):
        return list(ChatgptAccount.get_for_user(user).order_by("pk"))

    @staticmethod
    def _policy(user, config, account_id=None):
        return next((item for item in (user.model_policies or []) if isinstance(item, dict) and (
            item.get("scope") == "total" if config.mode == "total" else
            item.get("scope") != "total" and item.get("account_id") == account_id)), None)

    @staticmethod
    def _discover(account):
        result = req_gateway("post", "/api/account-models", json={
            "chatgpt_username": account.chatgpt_username, "access_token": account.access_token,
            "session_token": account.session_token, "extra_cookies": account.extra_cookies,
            "proxy_node_id": account.proxy_node_id,
        })
        if not isinstance(result, dict) or not isinstance(result.get("models"), list):
            raise ValidationError("网关返回的模型清单无效")
        models = []
        for item in result["models"][:500]:
            if not isinstance(item, dict):
                continue
            model_id = str(item.get("id") or "").strip().lower()
            if model_id and len(model_id) <= 200:
                models.append({"id": model_id, "name": str(item.get("name") or model_id)[:120]})
        if not models:
            raise ValidationError("该账号未返回模型，原有规则未修改")
        return models

    @staticmethod
    def _apply(models, policy):
        saved = {str(item.get("id") or "").lower(): item for item in (policy or {}).get("models", []) if isinstance(item, dict)}
        result = []
        for model in models:
            stored = saved.get(model["id"])
            stored = dict(stored) if stored is not None else None
            if stored is not None and not stored.get("hour_limit"):
                stored["hour_limit"] = stored.get("hourly_limit", 0)
            result.append({**model, "enabled": policy is None or stored is not None,
                **{key: int((stored or {}).get(key) or default) for key, default in (
                    ("hour_window_hours", 1), ("hour_limit", 0), ("week_limit", 0), ("month_limit", 0))}})
        return result

    def get(self, request, user_id):
        user = self._user(user_id)
        config = configuration()
        accounts = self._accounts(user)
        policy = self._policy(user, config)
        response = {"mode": config.mode, "revision": config.revision,
            "accounts": [{"id": a.pk, "label": f"{a.chatgpt_username} · {a.plan_type}"} for a in accounts],
            "models": [], "initialized": policy is not None,
            "configured_account_ids": [p.get("account_id") for p in user.model_policies or [] if isinstance(p, dict) and p.get("account_id")]}
        raw_id = request.query_params.get("account_id")
        if not raw_id:
            return Response(response)
        try:
            account = next(a for a in accounts if a.pk == int(raw_id))
        except (ValueError, TypeError, StopIteration):
            raise ValidationError("该上游账号不属于此用户当前绑定的账号")
        if request.query_params.get("revision", config.revision) != config.revision:
            raise ValidationError("模型限制方式已变更，请重新打开模型配置")
        inventory = self._discover(account)
        policy = self._policy(user, config, account.pk)
        response.update({"selected_account_id": account.pk, "initialized": policy is not None,
            "models": self._apply(inventory, policy), "inventory_token": signing.dumps({
                "user": user.pk, "account": account.pk, "revision": config.revision, "models": inventory,
            }, salt=INVENTORY_SALT, compress=True)})
        return Response(response)

    def post(self, request, user_id):
        serializer = UserModelPolicySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        # Do not hold a database write lock during network discovery.
        user = self._user(user_id)
        initial = configuration()
        if isinstance((user.unified_model_limits or {}).get("models"), list):
            raise ValidationError("该用户已启用统一单模型规则，请在统一限制中修改")
        if initial.revision != "legacy" and ("mode" not in data or "revision" not in data):
            raise ValidationError("请刷新管理页面后配置模型限制")
        if data.get("mode", initial.mode) != initial.mode or data.get("revision", initial.revision) != initial.revision:
            raise ValidationError("模型限制方式已变更，请重新打开模型配置")
        accounts = self._accounts(user)
        account = next((a for a in accounts if a.pk == data.get("account_id")), None)
        if initial.mode == "account":
            if account is None:
                raise ValidationError("请选择此用户已绑定的上游账号")
            inventory = self._discover(account)
        else:
            if "mode" not in data or "revision" not in data:
                raise ValidationError("请更新管理页面后配置总限制")
            inventories = {}
            try:
                for ticket in data["inventory_tokens"]:
                    payload = signing.loads(ticket, salt=INVENTORY_SALT, max_age=1800)
                    if payload["user"] != user.pk or payload["revision"] != initial.revision:
                        raise ValueError()
                    inventories[payload["account"]] = payload["models"]
            except (signing.BadSignature, ValueError, TypeError, KeyError):
                raise ValidationError("模型读取结果已失效，请重新读取")
            if not accounts or set(inventories) != {a.pk for a in accounts}:
                raise ValidationError("请完成全部绑定账号的模型读取后再保存")
            inventory = list({m["id"]: m for items in inventories.values() for m in items}.values())
        selected = {str(item).strip().lower() for item in data["model_allowed_ids"]}
        if not selected.issubset({item["id"] for item in inventory}):
            raise ValidationError("模型 ID 不在当前读取清单内，请刷新后重试")
        models = []
        hourly = {str(key).strip().lower(): value for key, value in data["model_hourly_limits"].items()}
        for item in inventory:
            if item["id"] not in selected:
                continue
            limits = data["model_rate_limits"].get(item["id"], {})
            models.append({**item, "hour_window_hours": limits.get("hour_window_hours", 1),
                "hour_limit": limits.get("hour_limit", hourly.get(item["id"], 0)),
                "day_window_days": limits.get("day_window_days", 1), "day_limit": limits.get("day_limit", 0),
                "week_limit": limits.get("week_limit", 0), "month_limit": limits.get("month_limit", 0)})
        with managed_write(request.user) as actor:
            current = configuration(lock=True)
            user = self._user(user_id)
            require_manage_user(actor, user)
            if isinstance((user.unified_model_limits or {}).get("models"), list):
                raise ValidationError("该用户已启用统一单模型规则，请在统一限制中修改")
            if current.mode != initial.mode or current.revision != initial.revision:
                raise ValidationError("模型限制方式已变更，本次未保存，请重新读取")
            if {a.pk for a in self._accounts(user)} != {a.pk for a in accounts}:
                raise ValidationError("用户绑定账号已变更，请重新读取模型")
            if current.mode == "total":
                user.model_policies = [{"scope": "total", "models": models}]
            else:
                user.model_policies = [p for p in user.model_policies or [] if isinstance(p, dict) and p.get("scope") != "total" and p.get("account_id") != account.pk]
                user.model_policies.append({"account_id": account.pk, "chatgpt_username": account.chatgpt_username, "models": models})
            user.save(update_fields=["model_policies"])
        return Response({"message": "模型权限与频率限制已保存，用户现有会话已撤销"})
