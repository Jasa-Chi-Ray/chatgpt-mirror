import uuid

from django.conf import settings
from django.utils.crypto import constant_time_compare
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated, IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from app.accounts.models import User
from app.accounts.model_providers import (configuration, public_configuration, validate_providers,
                                          model_id, inventory)
from app.accounts.session_authority import authorization_details, account_model_policy, ALL_MODELS_RATE_KEY, legacy_model_blocklist
from app.accounts.target_security import managed_write
from app.chatgpt.models import ChatgptAccount


def service_auth(request):
    secret = settings.GATEWAY_ADMIN_SECRET
    if not secret or not constant_time_compare(request.headers.get("Authorization", ""), "Bearer " + secret):
        raise AuthenticationFailed("无效的网关认证")


class ModelProviderConfigView(APIView):
    permission_classes = (IsAuthenticated, IsAdminUser)

    def get(self, request):
        return Response({**public_configuration(configuration()), "can_edit": request.user.is_superuser})

    def post(self, request):
        if not request.user.is_superuser:
            raise PermissionDenied("只有超级管理员可以修改模型服务和凭据")
        if not isinstance(request.data, dict):
            raise ValidationError("模型配置须为 JSON 对象")
        initial = configuration()
        if request.data.get("revision") != initial.revision:
            raise ValidationError("模型配置已变更，请刷新后重试")
        providers = validate_providers(request.data.get("providers"), initial.providers)
        if request.data.get("routing") not in (None, {}):
            raise ValidationError("自动路由已移除，请直接配置具体模型服务")
        with managed_write(request.user) as actor:
            if not actor.is_superuser:
                raise PermissionDenied("管理员权限已改变")
            config = configuration(lock=True)
            if config.revision != initial.revision:
                raise ValidationError("模型配置已变更，请刷新后重试")
            config.providers, config.routing, config.revision = providers, {}, uuid.uuid4().hex
            config.save(update_fields=["providers", "routing", "revision"])
        return Response({**public_configuration(config), "can_edit": True, "message": "模型配置已保存"})


class GatewayProviderConfigView(APIView):
    """Private runtime configuration; never exposed through user authentication."""
    authentication_classes = ()
    permission_classes = ()
    throttle_classes = ()

    def post(self, request):
        service_auth(request)
        config = configuration()
        return Response({"revision": config.revision, "providers": config.providers})


class GatewayProviderPolicyView(APIView):
    authentication_classes = ()
    permission_classes = ()
    throttle_classes = ()

    def post(self, request):
        service_auth(request)
        user, account, current, details = runtime_identity(request)
        config=configuration()
        if request.data.get('revision')!=config.revision:
            return Response({'message':'模型配置已更新，请重试'},status=409)
        provider = next((p for p in config.providers if model_id(p) == request.data.get("model") and p.get("enabled")), None)
        if provider is None or not provider.get("api_key") and provider.get("auth") != "none":
            raise PermissionDenied("该模型服务未启用")
        if provider.get("allowed_user_ids") and user.pk not in provider["allowed_user_ids"]:
            raise PermissionDenied("此用户未获准使用该模型服务")
        mid = model_id(provider)
        if mid in {item.strip().lower() for item in legacy_model_blocklist(user)}:
            raise PermissionDenied("此用户未获准使用该模型")
        if current["model_isolation"] and mid not in current["model_allowed_ids"]:
            raise PermissionDenied("此用户未获准使用该模型")
        charges = [{"model": mid, "limits": {**provider["user_limits"],
            "counter_scope": f"provider:user:{user.pk}:{provider['id']}"}}]
        selected = current["model_rate_limits"].get(mid)
        if selected:
            charges.append({"model": mid, "limits": selected})
        overall = current["model_rate_limits"].get(ALL_MODELS_RATE_KEY)
        if overall:
            charges.append({"model": ALL_MODELS_RATE_KEY, "limits": overall})
        charges.append({"model": mid, "limits": {
            "counter_subject": "\0api-provider:" + provider["id"],
            "counter_scope": "provider:site:" + provider["id"],
            "day_window_days": 1, "day_limit": provider["site_daily_limit"],
        }})
        return Response({"active": True, "model": mid, "charges": charges,
            "daily_quota": user.daily_quota, "monthly_quota": user.monthly_quota,
            "authorization_version": details["version"]})


def runtime_identity(request):
    if not isinstance(request.data, dict):
        raise ValidationError("服务请求须为 JSON 对象")
    subject = request.data.get("subject", "")
    proof = request.data.get("authorization", "")
    if not isinstance(subject, str) or not isinstance(proof, str):
        raise AuthenticationFailed("无效的用户授权")
    details = authorization_details(proof, subject)
    if not details:
        raise AuthenticationFailed("登录已失效，请重新登录")
    user = User.objects.get(pk=details["user_id"])
    account = ChatgptAccount.get_for_user(user).filter(chatgpt_username=request.data.get("chatgpt_username")).first()
    if account is None:
        raise PermissionDenied("当前上游账号授权已改变")
    return user, account, account_model_policy(user, account), details


class GatewayProviderContextView(APIView):
    """Private, non-billing catalog for the authenticated native model picker."""
    authentication_classes = ()
    permission_classes = ()
    throttle_classes = ()

    def post(self, request):
        service_auth(request)
        user, account, current, details = runtime_identity(request)
        blocked = {item.strip().lower() for item in legacy_model_blocklist(user)}
        allowed = set(current["model_allowed_ids"]) if current["model_isolation"] else None
        models = [item["id"] for item in inventory(user)
                  if item["id"] not in blocked and (allowed is None or item["id"] in allowed)]
        return Response({"subject": request.data["subject"], "models": models})
