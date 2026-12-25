import hashlib
import json
from datetime import timedelta, datetime, time

from django.conf import settings
from django.core import signing
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from rest_framework.authtoken.models import Token
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.response import Response
from rest_framework.views import APIView

from app.accounts.models import LoginSession, VisitorSession

AUTHORIZATION_SALT = "mirror.gateway-authorization.v1"


def digest(value):
    return hashlib.sha256(str(value).encode()).hexdigest()


def policy_digest(user):
    policy = {
        "pools": user.gptcar_list, "models": user.model_limit,
        "isolation": user.isolated_session, "force_chat": user.force_chat_mode,
        "allow_multiple_sessions": user.allow_multiple_sessions,
        "hide_chat_work_toggle": user.hide_chat_work_toggle, "hide_library": user.hide_library,
        "hide_suggestions": user.hide_suggestions,
        "mcp_isolation": user.mcp_isolation, "skills_isolation": user.skills_isolation,
        "model_isolation": user.model_isolation, "model_policies": user.model_policies,
        "capability_policy_initialized": user.capability_policy_initialized,
        "mcp_allowlist": user.mcp_allowlist, "skills_allowlist": user.skills_allowlist,
        "daily_quota": user.daily_quota, "monthly_quota": user.monthly_quota,
        "staff": user.is_staff, "superuser": user.is_superuser,
    }
    if user.unified_model_limits:
        policy["unified_model_limits"] = user.unified_model_limits
    return digest(json.dumps(policy, sort_keys=True, separators=(",", ":")))


def capability_aliases(user, field):
    aliases = []
    for item in getattr(user, field, None) or []:
        if not isinstance(item, dict):
            continue
        for value in [item.get("id"), *(item.get("aliases") or [])]:
            value = str(value or "").strip()
            if value and value not in aliases:
                aliases.append(value)
    return aliases


def _legacy_account_model_policy(user, account, config=None):
    from app.accounts.views.model_policy import configuration
    config = config or configuration()
    for item in user.model_policies or []:
        if not isinstance(item, dict) or not (item.get("scope") == "total" if config.mode == "total" else
                item.get("scope") != "total" and account is not None and item.get("account_id") == account.id):
            continue
        models = [
            str(model.get("id") or "").strip().lower()
            for model in item.get("models") or []
            if isinstance(model, dict) and str(model.get("id") or "").strip()
        ]
        rate_limits = {
            str(model.get("id") or "").strip().lower(): {
                "hour_window_hours": max(1, int(model.get("hour_window_hours") or 1)),
                "hour_limit": int(model.get("hour_limit") or model.get("hourly_limit") or 0),
                "day_window_days": max(1, int(model.get("day_window_days") or 1)),
                "day_limit": int(model.get("day_limit") or 0),
                "week_limit": int(model.get("week_limit") or 0),
                "month_limit": int(model.get("month_limit") or 0),
                "counter_scope": ("" if config.revision == "legacy" else
                    f"model:{config.revision}:total" if config.mode == "total" else f"model:{config.revision}:account:{account.pk}"),
            }
            for model in item.get("models") or []
            if isinstance(model, dict)
            and str(model.get("id") or "").strip()
        }
        return {
            "model_isolation": bool(user.model_isolation),
            "model_allowed_ids": models,
            "model_rate_limits": rate_limits,
        }
    return {"model_isolation": False, "model_allowed_ids": [], "model_rate_limits": {}}


ALL_MODELS_RATE_KEY = "__all_models__"


def legacy_model_blocklist(user):
    unified = user.unified_model_limits or {}
    # Older saved policies keep their effective permissions until explicitly
    # re-saved through the unified editor. Never widen access during an upgrade.
    if isinstance(unified.get("models"), list) and unified.get("legacy_blocklist_superseded") is True:
        return []
    return [item for item in (user.model_limit or []) if isinstance(item, str)]


def account_model_policy(user, account, config=None):
    policy = _legacy_account_model_policy(user, account, config)
    unified = user.unified_model_limits or {}
    if isinstance(unified.get("models"), list):
        models = unified["models"]
        policy = {"model_isolation": True,
                  "model_allowed_ids": [item["id"] for item in models],
                  "model_rate_limits": {item["id"]: {**item,
                      "counter_scope": f"model:user:{user.pk}:unified",
                      "legacy_scopes": unified.get("legacy_scopes", []),
                  } for item in models}}
    overall = unified.get("overall")
    if isinstance(overall, dict):
        policy["model_rate_limits"][ALL_MODELS_RATE_KEY] = {
            **overall, "counter_scope": f"model:user:{user.pk}:all",
        }
    return policy


def account_model_policies_by_username(user, accounts):
    from app.accounts.views.model_policy import configuration
    config = configuration()
    return {
        account.chatgpt_username.lower(): account_model_policy(user, account, config)
        for account in accounts
    }


def authorization_version(user, token):
    return digest(f"{user.pk}:{user.authorization_version}:{digest(token)}")


def gateway_authorization(request):
    from app.utils import get_request_subject

    return signing.dumps({
        "user_id": request.user.pk,
        "subject": get_request_subject(request),
        "token_digest": digest(request.auth),
        "session_type": "multi" if isinstance(request.auth, LoginSession) else "single",
        "policy_digest": policy_digest(request.user),
        "version": authorization_version(request.user, request.auth),
    }, salt=AUTHORIZATION_SALT)


def authorization_details(value, subject):
    try:
        payload = signing.loads(value, salt=AUTHORIZATION_SALT, max_age=settings.API_TOKEN_TTL_SECONDS)
        multi = payload.get("session_type") == "multi"
        if multi:
            token = LoginSession.objects.select_related("user").get(
                user_id=payload["user_id"], key_digest=payload["token_digest"],
            )
        else:
            token = Token.objects.select_related("user").get(user_id=payload["user_id"])
        user = token.user
        if ((multi and not user.can_use_multiple_sessions) or not user.is_active or
                (user.expired_date and user.expired_date <= timezone.localdate()) or
                token.created + timedelta(seconds=settings.API_TOKEN_TTL_SECONDS) <= timezone.now() or
                not constant_time_compare(payload["token_digest"], digest(token.key)) or
                not constant_time_compare(payload["policy_digest"], policy_digest(user)) or
                not constant_time_compare(payload.get("version", ""), authorization_version(user, token.key)) or
                payload["subject"] != subject):
            return None
        expiry = min(timezone.now() + timedelta(hours=1), token.created + timedelta(seconds=settings.API_TOKEN_TTL_SECONDS))
        if user.expired_date:
            expiry = min(expiry, timezone.make_aware(datetime.combine(user.expired_date, time.min)))
        if user.username == settings.FREE_ACCOUNT_USERNAME:
            prefix = user.username + ":"
            if not subject.startswith(prefix):
                return None
            visitor = VisitorSession.objects.filter(sid=subject[len(prefix):], user=user,
                                                     expires_at__gt=timezone.now()).first()
            if not visitor:
                return None
            expiry = min(expiry, visitor.expires_at)
        elif subject != user.username:
            return None
        return {"active": True, "version": payload["version"], "expires_at": int(expiry.timestamp()), "user_id": user.pk,
                "is_staff": user.is_staff,
                "login_session_id": digest(token.key) if user.can_use_multiple_sessions else ""}
    except (signing.BadSignature, Token.DoesNotExist, LoginSession.DoesNotExist, KeyError, TypeError, ValueError):
        return None


def authorization_is_active(value, subject):
    return authorization_details(value, subject) is not None


class GatewayAuthorizationView(APIView):
    authentication_classes = ()
    permission_classes = ()
    throttle_classes = ()

    def post(self, request):
        secret = settings.GATEWAY_ADMIN_SECRET
        if not secret or not constant_time_compare(
            request.headers.get("Authorization", ""), "Bearer " + secret,
        ):
            raise AuthenticationFailed("无效的网关认证")
        details = authorization_details(
            request.data.get("authorization", ""), request.data.get("subject", ""),
        )
        if not details:
            raise AuthenticationFailed("登录已失效，请重新登录")
        return Response(details)
