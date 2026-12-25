"""Administrator-issued API model catalog and mandatory cost ceilings."""
import copy
import ipaddress
import re
import socket
import json
from urllib.parse import parse_qsl, urlsplit

from rest_framework.exceptions import ValidationError

from app.accounts.models import ModelProviderConfig
from app.accounts.serializers import UserModelPolicySerializer

PROTOCOLS = ("openai_chat", "openai_responses", "anthropic", "custom")
DEFAULT_LIMITS = {"hour_window_hours": 1, "hour_limit": 20, "day_window_days": 1,
                  "day_limit": 100, "week_limit": 500, "month_limit": 0}
LIMIT_FIELDS = tuple(DEFAULT_LIMITS)


def configuration(*, lock=False):
    ModelProviderConfig.objects.get_or_create(pk=1)
    query = ModelProviderConfig.objects.select_for_update() if lock else ModelProviderConfig.objects
    return query.get(pk=1)


def public_provider(provider):
    value = copy.deepcopy(provider)
    value["key_configured"] = bool(value.pop("api_key", ""))
    return value


def public_configuration(config):
    return {"revision": config.revision, "providers": [public_provider(p) for p in config.providers]}


def model_id(provider):
    return "api:" + provider["id"]


def inventory(user=None):
    return [{"id": model_id(p), "name": f"{p['name']} · {p['model']}",
             "provider_id": p["id"], "user_limits": p["user_limits"]}
            for p in configuration().providers if p.get("enabled") and (p.get("api_key") or p.get("auth") == "none")
            and (user is None or not p.get("allowed_user_ids") or user.pk in p["allowed_user_ids"])]


def validate_endpoint(value, *, resolve=True):
    if not isinstance(value, str) or not 1 <= len(value) <= 2048:
        raise ValidationError("请输入有效的完整 API 端点")
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        raise ValidationError("API 端点格式无效")
    if url.scheme != "https" or not url.hostname or port not in (None, 443) or not url.path or url.username or url.password or url.fragment:
        raise ValidationError("API 端点须使用 HTTPS，并包含完整请求路径")
    query = parse_qsl(url.query, keep_blank_values=True)
    if len(query) > 16 or any(re.search(r"token|secret|password|credential|api.?key", k, re.I) or len(v) > 256 for k, v in query):
        raise ValidationError("请在独立 API Key 字段填写凭据，不要放入端点地址")
    if not resolve:
        return value
    try:
        addresses = {row[4][0] for row in socket.getaddrinfo(url.hostname, 443, type=socket.SOCK_STREAM)}
    except OSError:
        raise ValidationError("无法解析 API 端点域名")
    if not addresses or any(not ipaddress.ip_address(address).is_global for address in addresses):
        raise ValidationError("API 端点须解析为公网地址")
    return value


def limits(value):
    return UserModelPolicySerializer().validate_model_rate_limits({"provider": value})["provider"]


def validate_providers(values, previous, *, resolve_endpoints=True):
    if not isinstance(values, list) or len(values) > 32:
        raise ValidationError("最多配置 32 个模型服务")
    old = {p["id"]: p for p in previous}
    found, result = set(), []
    allowed = {"id", "name", "endpoint", "protocol", "model", "api_key", "key_configured", "clear_key",
               "auth", "auth_header", "auth_prefix", "enabled", "max_tokens", "parameters",
               "body_template", "response_mapping", "user_limits", "site_daily_limit", "allowed_user_ids"}
    for source in values:
        if not isinstance(source, dict) or set(source) - allowed:
            raise ValidationError("模型服务包含无效字段")
        p = copy.deepcopy(source)
        pid = p.get("id", "")
        if not isinstance(pid, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", pid) or pid in found or pid == "auto":
            raise ValidationError("服务 ID 无效或重复")
        found.add(pid)
        for name, maximum in (("name", 80), ("model", 200)):
            if not isinstance(p.get(name), str) or not 1 <= len(p[name].strip()) <= maximum:
                raise ValidationError("显示名称或模型 ID 无效")
            p[name] = p[name].strip()
        if p.get("protocol") not in PROTOCOLS:
            raise ValidationError("请选择有效的 API 协议")
        validate_endpoint(p.get("endpoint"),resolve=resolve_endpoints)
        previous_provider = old.get(pid, {})
        auth = p.setdefault("auth", "bearer")
        if auth not in ("bearer", "x-api-key", "custom", "none"):
            raise ValidationError("认证方式无效")
        key = p.get("api_key", "")
        if not isinstance(key, str) or len(key) > 4096 or "\r" in key or "\n" in key:
            raise ValidationError("API Key 格式无效")
        if not key and not p.get("clear_key") and previous_provider.get("endpoint") == p["endpoint"] and previous_provider.get("auth", "bearer") == auth:
            key = previous_provider.get("api_key", "")
        p["api_key"] = key
        p.pop("key_configured", None)
        p.pop("clear_key", None)
        if not isinstance(p.get("enabled", False), bool):
            raise ValidationError("启用状态无效")
        p.setdefault("enabled", False)
        if p["enabled"] and not key and auth != "none":
            raise ValidationError("启用服务前请填写 API Key；更换端点后需要重新填写")
        for name in ("auth_header", "auth_prefix"):
            value = p.setdefault(name, "X-API-Key" if name == "auth_header" else "")
            if not isinstance(value, str) or len(value) > 100 or "\r" in value or "\n" in value:
                raise ValidationError("自定义认证头无效")
        if auth == "custom" and (not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]{0,63}", p["auth_header"]) or p["auth_header"].lower() in {"host", "cookie", "connection", "content-length", "transfer-encoding", "proxy-authorization"}):
            raise ValidationError("自定义认证头名称无效")
        tokens = p.setdefault("max_tokens", 1024)
        if isinstance(tokens, bool) or not isinstance(tokens, int) or not 64 <= tokens <= 8192:
            raise ValidationError("单次输出预算须在 64 至 8192 tokens 之间")
        for name in ("parameters", "body_template", "response_mapping"):
            if not isinstance(p.setdefault(name, {}), dict):
                raise ValidationError("附加参数及自定义格式须为 JSON 对象")
        mapping = p['response_mapping']
        if set(mapping) - {'delta_path', 'text_path', 'usage_path', 'done_path', 'event_type'}:
            raise ValidationError("响应字段映射包含未支持的字段")
        for name, value in mapping.items():
            if (not isinstance(value, str) or len(value) > 500 or
                    any(ord(char) < 32 for char in value) or name != 'event_type' and not value.strip()):
                raise ValidationError("响应字段映射须填写有效的字段路径或事件名称")
        if set(p["parameters"]) & {"model", "messages", "input", "stream", "max_tokens", "max_output_tokens", "store"}:
            raise ValidationError("附加参数不能覆盖模型、消息或输出预算")
        if p["protocol"] == "custom" and not p["body_template"]:
            raise ValidationError("自定义协议需要请求模板")
        if p["protocol"] == "custom":
            serialized=json.dumps(p["body_template"])
            if any(json.dumps(tag) not in serialized for tag in ("{{messages}}", "{{model}}", "{{max_tokens}}")):
                raise ValidationError("自定义模板须包含 messages、model 和 max_tokens 的完整占位值")
            if set(p["parameters"]) & set(p["body_template"]):
                raise ValidationError("附加参数不能覆盖自定义请求模板")
        if len(json.dumps(p,ensure_ascii=False).encode())>65536:
            raise ValidationError("单个模型服务配置不能超过 64 KiB")
        p["user_limits"] = limits(p.get("user_limits", DEFAULT_LIMITS))
        if not any(p["user_limits"].get(k, 0) for k in ("hour_limit", "day_limit", "week_limit", "month_limit")):
            raise ValidationError("API 模型至少需要设置一个单用户用量上限")
        daily = p.setdefault("site_daily_limit", 1000)
        if isinstance(daily, bool) or not isinstance(daily, int) or not 1 <= daily <= 100000:
            raise ValidationError("全站每日请求上限须在 1 至 100000 次之间")
        users = p.setdefault("allowed_user_ids", [])
        if not isinstance(users, list) or len(users) > 10000 or any(isinstance(x, bool) or not isinstance(x, int) or x <= 0 for x in users):
            raise ValidationError("允许用户列表无效")
        result.append(p)
    if len(json.dumps(result,ensure_ascii=False).encode())>256*1024:
        raise ValidationError("模型服务配置总大小不能超过 256 KiB")
    return result
