import json
import re
import time

from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.contrib.sessions.models import Session
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from rest_framework.authtoken.models import Token
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from app.permissions import IsSuperUser

from app.accounts.models import Announcement, User, VisitLog, LoginSession, OAuthIdentity, OAuthFlow, RetiredUsername, SharedSnapshot, SharedSnapshotAsset, ModelAccessConfig, OfficialShareWithdrawal
from app.chatgpt.models import ChatgptAccount, ChatgptCar
from app.fields import decrypt_value, encrypt_value
from app.utils import req_gateway
from app.accounts.model_providers import configuration as provider_configuration, validate_providers
from app.accounts.models import ModelProviderConfig


BACKUP_VERSION = 2
GATEWAY_BACKUP_VERSION = 2
DJANGO_BACKUP_COLLECTIONS = (
    "groups",
    "users",
    "announcements",
    "chatgpt_accounts",
    "chatgpt_cars",
    "visit_logs",
    "tokens",
    "sessions",
    "admin_logs",
)
GATEWAY_BACKUP_COLLECTIONS = (
    "chatgpt_accounts",
    "gateway_sessions",
    "settings",
    "conversation_owners",
    "project_owners",
    "visit_logs",
    "conversation_statistics",
    "conversation_model_statistics",
)


def _iso(value):
    return value.isoformat() if value else None


def _permission_key(permission):
    return f"{permission.content_type.app_label}.{permission.codename}"


def _export_django_data():
    from app.accounts.views.model_policy import configuration
    model_config = configuration()
    groups = Group.objects.prefetch_related("permissions__content_type").order_by("id")
    users = User.objects.prefetch_related("groups", "user_permissions__content_type").order_by("id")
    return {
        "model_access_config": {"mode": model_config.mode, "revision": model_config.revision},
        "model_provider_config": {"providers": provider_configuration().providers,
                                  "revision": provider_configuration().revision},
        "shared_snapshots": [dict(id=str(item.pk), owner_username=item.owner.username,
            token=item.token, token_hash=item.token_hash, title=item.title,
            source_conversation=item.source_conversation, public_prefix=item.public_prefix,
            content=item.content, created_at=_iso(item.created_at), expires_at=_iso(item.expires_at),
            revoked_at=_iso(item.revoked_at), official_share_id=item.official_share_id,
            official_cleanup_pending=item.official_cleanup_pending, official_retry_at=_iso(item.official_retry_at)) for item in SharedSnapshot.objects.select_related("owner")],
        "official_share_withdrawals": [dict(share_id=item.share_id, credentials=item.credentials, retry_at=_iso(item.retry_at))
            for item in OfficialShareWithdrawal.objects.all()],
        "shared_snapshot_assets": [dict(id=str(item.pk), snapshot_id=str(item.snapshot_id),
            filename=item.filename, content_type=item.content_type, content=item.content,
            size_bytes=item.size_bytes) for item in SharedSnapshotAsset.objects.all()],
        "retired_usernames": [{"name": item.name, "retired_at": _iso(item.retired_at)} for item in RetiredUsername.objects.order_by("name")],
        "groups": [
            {
                "id": group.id,
                "name": group.name,
                "permissions": [_permission_key(item) for item in group.permissions.all()],
            }
            for group in groups
        ],
        "users": [
            {
                "id": user.id,
                "username": user.username,
                "password": user.password,
                "first_name": user.first_name,
                "last_name": user.last_name,
                "email": user.email,
                "is_active": user.is_active,
                "is_staff": user.is_staff,
                "is_superuser": user.is_superuser,
                "last_login": _iso(user.last_login),
                "date_joined": _iso(user.date_joined),
                "remark": user.remark,
                "isolated_session": user.isolated_session,
                "allow_multiple_sessions": user.allow_multiple_sessions,
                "mcp_isolation": user.mcp_isolation,
                "skills_isolation": user.skills_isolation,
                "model_isolation": user.model_isolation,
                "capability_account_id": user.capability_account_id,
                "capability_policy_initialized": user.capability_policy_initialized,
                "mcp_allowlist": user.mcp_allowlist,
                "skills_allowlist": user.skills_allowlist,
                "model_policies": user.model_policies,
                "unified_model_limits": user.unified_model_limits,
                "gptcar_list": user.gptcar_list,
                "model_limit": user.model_limit,
                "expired_date": _iso(user.expired_date),
                "daily_quota": user.daily_quota,
                "monthly_quota": user.monthly_quota,
                "force_chat_mode": user.force_chat_mode,
                "hide_chat_work_toggle": user.hide_chat_work_toggle,
                "hide_library": user.hide_library,
                "hide_suggestions": user.hide_suggestions,
                "allow_personal_automation": user.allow_personal_automation,
                "allow_sharing": user.allow_sharing,
                "allow_admin_view_conversation_titles": user.allow_admin_view_conversation_titles,
                "groups": list(user.groups.values_list("name", flat=True)),
                "user_permissions": [
                    _permission_key(item) for item in user.user_permissions.all()
                ],
            }
            for user in users
        ],
        "announcements": [
            {
                "id": item.id,
                "title": item.title,
                "content": item.content,
                "scope": item.scope,
                "target_username": item.target_user.username if item.target_user else None,
                "is_active": item.is_active,
                "block_chatgpt_login": item.block_chatgpt_login,
                "start_at": _iso(item.start_at),
                "end_at": _iso(item.end_at),
                "display_timezone": item.display_timezone,
                "created_by_username": item.created_by.username if item.created_by else None,
                "created_at": _iso(item.created_at),
                "updated_at": _iso(item.updated_at),
            }
            for item in Announcement.objects.select_related("target_user", "created_by").order_by("id")
        ],
        "chatgpt_accounts": [
            {
                "id": account.id,
                **{
                    field: getattr(account, field)
                    for field in (
                        "chatgpt_username",
                        "auth_status",
                        "plan_type",
                        "access_token",
                        "session_token",
                        "extra_cookies",
                        "refresh_token",
                        "refresh_client_id",
                        "web_identity_id",
                        "web_identity_version", "automation_owner_id", "usage_snapshot", "usage_checked_at", "usage_next_check_at",
                        "access_token_valid",
                        "session_token_valid",
                        "proxy_node_id",
                        "last_check_at",
                        "last_error",
                        "login_count",
                        "remark",
                        "created_time",
                        "updated_time",
                    )
                },
            }
            for account in ChatgptAccount.objects.order_by("id")
        ],
        "chatgpt_cars": list(
            ChatgptCar.objects.order_by("id").values(
                "id", "car_name", "remark", "gpt_account_list", "created_time", "updated_time"
            )
        ),
        "visit_logs": list(
            VisitLog.objects.order_by("id").values(
                "id", "username", "chatgpt_username", "log_type", "created_at", "ip", "browser_ip", "user_agent"
            )
        ),
        "tokens": [
            {
                "key": token.key,
                "username": token.user.username,
                "created": _iso(token.created),
            }
            for token in Token.objects.select_related("user").order_by("key")
        ],
        "login_sessions": [
            {"key": token.key, "username": token.user.username, "created": _iso(token.created)}
            for token in LoginSession.objects.select_related("user").order_by("key")
        ],
        "oauth_identities": [
            {"provider": item.provider, "subject": item.subject,
             "username": item.username, "local_username": item.user.username,
             "created_at": _iso(item.created_at)}
            for item in OAuthIdentity.objects.select_related("user").order_by("id")
        ],
        "sessions": [
            {
                "session_key": item.session_key,
                "session_data": item.session_data,
                "expire_date": _iso(item.expire_date),
            }
            for item in Session.objects.order_by("session_key")
        ],
        "admin_logs": [
            {
                "id": item.id,
                "action_time": _iso(item.action_time),
                "username": item.user.username,
                "content_type": (
                    f"{item.content_type.app_label}.{item.content_type.model}"
                    if item.content_type
                    else None
                ),
                "object_id": item.object_id,
                "object_repr": item.object_repr,
                "action_flag": item.action_flag,
                "change_message": item.change_message,
            }
            for item in LogEntry.objects.select_related("user", "content_type").order_by("id")
        ],
    }


def _require_complete_django_backup(payload):
    if not isinstance(payload, dict):
        raise ValidationError({"archive": "备份缺少 Django 数据"})
    for name in DJANGO_BACKUP_COLLECTIONS:
        if not isinstance(payload.get(name), list):
            raise ValidationError({"archive": f"完整备份缺少 {name}"})


def _require_complete_gateway_backup(payload):
    if not isinstance(payload, dict):
        raise ValidationError({"archive": "完整备份缺少 Gateway 数据"})
    if payload.get("version") != GATEWAY_BACKUP_VERSION:
        raise ValidationError({"archive": "Gateway 备份版本不匹配"})
    for name in GATEWAY_BACKUP_COLLECTIONS:
        if not isinstance(payload.get(name), list):
            raise ValidationError({"archive": f"完整 Gateway 备份缺少 {name}"})


def _restore_django_and_gateway(gateway_payload, restore_django):
    previous_gateway = req_gateway("get", "/api/backup/export")
    try:
        req_gateway("post", "/api/backup/restore", json=gateway_payload)
        restore_django()
    except Exception as restore_error:
        try:
            req_gateway("post", "/api/backup/restore", json=previous_gateway)
        except Exception as rollback_error:
            raise ValidationError(
                {"archive": f"恢复失败，且 Gateway 回滚失败：{rollback_error}"}
            ) from restore_error
        raise


def _parse_datetime(value, fallback=None):
    if not value:
        return fallback
    parsed = parse_datetime(str(value))
    if parsed is None:
        raise ValidationError({"archive": f"无效时间：{value}"})
    return parsed


def _parse_date_value(value):
    if not value:
        return None
    parsed = parse_date(str(value))
    if parsed is None:
        raise ValidationError({"archive": f"无效日期：{value}"})
    return parsed


def _resolve_named_items(keys, values, label):
    missing = [key for key in keys if key not in values]
    if missing:
        raise ValidationError({"archive": f"备份引用了不存在的{label}：{missing[0]}"})
    return [values[key] for key in keys]


def _permission_map():
    return {
        _permission_key(permission): permission
        for permission in Permission.objects.select_related("content_type")
    }


def _restore_complete_django(payload):
    _require_complete_django_backup(payload)
    permissions = _permission_map()
    content_types = {
        f"{item.app_label}.{item.model}": item for item in ContentType.objects.all()
    }

    with transaction.atomic():
        model_config = payload.get("model_access_config", {"mode": "account", "revision": "legacy"})
        if (not isinstance(model_config, dict) or model_config.get("mode") not in ("account", "total")
                or not isinstance(model_config.get("revision"), str)
                or not re.fullmatch(r"legacy|[a-f0-9]{32}", model_config["revision"])
                or (model_config["mode"] == "total" and model_config["revision"] == "legacy")):
            raise ValidationError({"archive": "模型限制方式备份无效"})
        ModelAccessConfig.objects.update_or_create(pk=1, defaults=model_config)
        provider_config=payload.get('model_provider_config',{'providers':[],'routing':{},'revision':'initial'})
        if not isinstance(provider_config,dict) or not re.fullmatch(r'initial|[a-f0-9]{32}',str(provider_config.get('revision',''))):
            raise ValidationError({'archive':'模型服务备份无效'})
        providers=validate_providers(provider_config.get('providers'),[],resolve_endpoints=False)
        # Older archives may contain routing settings; restore their providers only.
        ModelProviderConfig.objects.update_or_create(pk=1,defaults={'providers':providers,'routing':{},'revision':provider_config['revision']})
        LogEntry.objects.all().delete()
        Announcement.objects.all().delete()
        Token.objects.all().delete()
        LoginSession.objects.all().delete()
        Session.objects.all().delete()
        VisitLog.objects.all().delete()
        OAuthFlow.objects.all().delete()
        User.objects.all().delete()
        Group.objects.all().delete()
        ChatgptCar.objects.all().delete()
        ChatgptAccount.objects.all().delete()

        retired = payload.get("retired_usernames", [])
        if not isinstance(retired, list):
            raise ValidationError({"archive": "历史用户名数据无效"})
        # Union with local tombstones, including names retired by this restore.
        for raw in retired:
            name = raw.get("name") if isinstance(raw, dict) else None
            if not isinstance(name, str) or not name or len(name) > 200:
                raise ValidationError({"archive": "历史用户名数据无效"})
            RetiredUsername.objects.get_or_create(name=name.strip().casefold(), defaults={
                "retired_at": _parse_datetime(raw.get("retired_at"), fallback=timezone.now())})
        groups = {}
        for raw in payload["groups"]:
            data = dict(raw)
            permission_keys = data.pop("permissions", [])
            group = Group.objects.create(**data)
            group.permissions.set(_resolve_named_items(permission_keys, permissions, "权限"))
            groups[group.name] = group

        for raw in payload["chatgpt_accounts"]:
            ChatgptAccount.objects.create(**dict(raw))
        for raw in payload["chatgpt_cars"]:
            ChatgptCar.objects.create(**dict(raw))

        users = {}
        for raw in payload["users"]:
            data = dict(raw)
            group_names = data.pop("groups", [])
            permission_keys = data.pop("user_permissions", [])
            data["last_login"] = _parse_datetime(data.get("last_login"))
            data["date_joined"] = _parse_datetime(
                data.get("date_joined"), fallback=timezone.now()
            )
            data["expired_date"] = _parse_date_value(data.get("expired_date"))
            user = User.objects.create(**data)
            user.groups.set(_resolve_named_items(group_names, groups, "用户组"))
            user.user_permissions.set(_resolve_named_items(permission_keys, permissions, "权限"))
            users[user.username] = user

        # Optional collections keep pre-snapshot backups importable.
        snapshots = payload.get("shared_snapshots", [])
        assets = payload.get("shared_snapshot_assets", [])
        if not isinstance(snapshots, list) or not isinstance(assets, list):
            raise ValidationError({"archive": "分享快照备份无效"})
        snapshot_ids = set()
        for raw in snapshots:
            data = dict(raw)
            owner = data.pop("owner_username", None)
            if owner not in users:
                raise ValidationError({"archive": "分享所属用户不存在"})
            for name in ("expires_at", "revoked_at", "official_retry_at"):
                data[name] = _parse_datetime(data.get(name))
            created = _parse_datetime(data.pop("created_at", None), fallback=timezone.now())
            item = SharedSnapshot.objects.create(owner=users[owner], **data)
            SharedSnapshot.objects.filter(pk=item.pk).update(created_at=created)
            snapshot_ids.add(str(item.pk))
        for raw in assets:
            data = dict(raw)
            if data.get("snapshot_id") not in snapshot_ids:
                raise ValidationError({"archive": "分享文件所属快照不存在"})
            SharedSnapshotAsset.objects.create(**data)

        from app.accounts.models import OfficialShareWithdrawal
        for raw in payload.get("official_share_withdrawals", []):
            data = dict(raw)
            data['retry_at'] = _parse_datetime(data.get('retry_at'), fallback=timezone.now())
            OfficialShareWithdrawal.objects.update_or_create(share_id=data.pop('share_id'), defaults=data)

        # Re-imported publications remain managed by their restored records.
        # A user-cascade during replacement may have queued the same IDs.
        OfficialShareWithdrawal.objects.filter(share_id__in=SharedSnapshot.objects.filter(
            official_share_id__isnull=False).values_list('official_share_id', flat=True)).delete()

        identities = payload.get("oauth_identities", [])
        if not isinstance(identities, list):
            raise ValidationError({"archive": "第三方账号绑定数据无效"})
        subjects, owners = set(), set()
        for raw in identities:
            if not isinstance(raw, dict):
                raise ValidationError({"archive": "第三方账号绑定数据无效"})
            provider, subject = raw.get("provider"), raw.get("subject")
            owner, username = raw.get("local_username"), raw.get("username", "")
            if (provider != "linuxdo" or not isinstance(subject, str)
                    or not re.fullmatch(r"[1-9][0-9]{0,19}", subject)
                    or owner not in users or not isinstance(username, str) or len(username) > 150
                    or subject in subjects or owner in owners):
                raise ValidationError({"archive": "第三方账号绑定数据无效或重复"})
            subjects.add(subject)
            owners.add(owner)
            OAuthIdentity.objects.create(provider=provider, subject=subject, user=users[owner],
                username=username, created_at=_parse_datetime(raw.get("created_at"), fallback=timezone.now()))

        for raw in payload["announcements"]:
            data = dict(raw)
            target_username = data.pop("target_username", None)
            created_by_username = data.pop("created_by_username", None)
            if target_username and target_username not in users:
                raise ValidationError({"archive": f"公告目标用户不存在：{target_username}"})
            if created_by_username and created_by_username not in users:
                raise ValidationError({"archive": f"公告创建者不存在：{created_by_username}"})
            data["target_user"] = users.get(target_username)
            data["created_by"] = users.get(created_by_username)
            for field in ("start_at", "end_at"):
                data[field] = _parse_datetime(data.get(field))
            created_at = _parse_datetime(data.pop("created_at", None), fallback=timezone.now())
            updated_at = _parse_datetime(data.pop("updated_at", None), fallback=created_at)
            announcement = Announcement.objects.create(**data)
            Announcement.objects.filter(pk=announcement.pk).update(
                created_at=created_at, updated_at=updated_at
            )

        for raw in payload["visit_logs"]:
            VisitLog.objects.create(**dict(raw))
        for raw in payload["tokens"]:
            data = dict(raw)
            username = data.pop("username")
            if username not in users:
                raise ValidationError({"archive": f"令牌用户不存在：{username}"})
            data["user"] = users[username]
            created = _parse_datetime(data.pop("created", None), fallback=timezone.now())
            token = Token.objects.create(**data)
            Token.objects.filter(pk=token.pk).update(created=created)
        for raw in payload.get("login_sessions", []):
            data = dict(raw)
            username = data.pop("username")
            if username not in users or not users[username].can_use_multiple_sessions:
                raise ValidationError({"archive": "多会话令牌的用户不存在或未开启多会话"})
            data["user"] = users[username]
            created = _parse_datetime(data.pop("created", None), fallback=timezone.now())
            token = LoginSession.objects.create(**data)
            LoginSession.objects.filter(pk=token.pk).update(created=created)
        for raw in payload["sessions"]:
            data = dict(raw)
            data["expire_date"] = _parse_datetime(data.get("expire_date"))
            Session.objects.create(**data)
        for raw in payload["admin_logs"]:
            data = dict(raw)
            username = data.pop("username")
            content_type = data.pop("content_type", None)
            if username not in users:
                raise ValidationError({"archive": f"管理日志用户不存在：{username}"})
            if content_type and content_type not in content_types:
                raise ValidationError({"archive": f"管理日志内容类型不存在：{content_type}"})
            data["user"] = users[username]
            data["content_type"] = content_types.get(content_type)
            data["action_time"] = _parse_datetime(
                data.get("action_time"), fallback=timezone.now()
            )
            LogEntry.objects.create(**data)


def _restore_legacy_backup(payload):
    with transaction.atomic():
        for raw in payload.get("chatgpt_accounts", []):
            data = dict(raw)
            account_id = data.pop("id")
            username = data.pop("chatgpt_username")
            ChatgptAccount.objects.update_or_create(
                id=account_id, defaults={"chatgpt_username": username, **data}
            )
        for raw in payload.get("chatgpt_cars", []):
            data = dict(raw)
            car_id = data.pop("id")
            name = data.pop("car_name")
            ChatgptCar.objects.update_or_create(
                id=car_id, defaults={"car_name": name, **data}
            )
        for raw in payload.get("users", []):
            data = dict(raw)
            username = data.pop("username")
            User.objects.update_or_create(username=username, defaults=data)
        for raw in payload.get("visit_logs", []):
            data = dict(raw)
            log_id = data.pop("id")
            VisitLog.objects.update_or_create(id=log_id, defaults=data)


class UnifiedBackupView(APIView):
    permission_classes = (IsAuthenticated, IsSuperUser)

    def get(self, request):
        payload = {
            "version": BACKUP_VERSION,
            "created_at": int(time.time()),
            "django": _export_django_data(),
            "gateway": req_gateway("get", "/api/backup/export"),
        }
        archive = encrypt_value(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        response = Response({"archive": archive})
        response["Content-Disposition"] = (
            f'attachment; filename="chatgpt-mirror-backup-{payload["created_at"]}.json"'
        )
        return response

    def post(self, request):
        if request.data.get("confirm") != "RESTORE":
            raise ValidationError({"confirm": "恢复操作必须明确提交 RESTORE"})
        archive = str(request.data.get("archive") or "")
        try:
            payload = json.loads(decrypt_value(archive))
        except Exception:
            raise ValidationError({"archive": "备份文件无效或加密密钥不匹配"})

        version = payload.get("version")
        if version == 1:
            _restore_django_and_gateway(
                payload.get("gateway") or {}, lambda: _restore_legacy_backup(payload)
            )
            return Response({"message": "旧版统一备份已恢复；旧备份不包含新增的全部数据"})
        if version != BACKUP_VERSION:
            raise ValidationError({"archive": "不支持的备份版本"})

        django_payload = payload.get("django")
        gateway_payload = payload.get("gateway")
        _require_complete_django_backup(django_payload)
        _require_complete_gateway_backup(gateway_payload)
        _restore_django_and_gateway(
            gateway_payload, lambda: _restore_complete_django(django_payload)
        )

        return Response({"message": "全部应用数据已恢复；如备份会话已过期，请重新登录"})
