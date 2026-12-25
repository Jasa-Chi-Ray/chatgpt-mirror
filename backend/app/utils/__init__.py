import hashlib
import ipaddress
import json
import time
import uuid
from datetime import timedelta

import requests
from django.core import signing
from django.core.signing import BadSignature, SignatureExpired
from django.utils import timezone
from requests.exceptions import RequestException
from rest_framework.exceptions import ValidationError

from app.accounts.models import VisitLog
from app.settings import (
    CHATGPT_GATEWAY_URL,
    FREE_ACCOUNT_USERNAME,
    GATEWAY_CONNECT_TIMEOUT_SECONDS,
    GATEWAY_READ_TIMEOUT_SECONDS,
)
from app.settings import GATEWAY_ADMIN_SECRET

FREE_SESSION_SALT = "chatgpt-mirror.free-session.v1"
FREE_SESSION_MAX_AGE = 7 * 24 * 60 * 60


def generate_md5(input_string):
    md5_object = hashlib.md5()
    md5_object.update(input_string.encode('utf-8'))
    return md5_object.hexdigest()

def get_client_ip(request):
    # Gateway strips untrusted forwarding headers and supplies one resolved address.
    candidates = (
        request.META.get("HTTP_X_CHATGPT_MIRROR_CLIENT_IP"),
        request.META.get("REMOTE_ADDR"),
    )
    for candidate in candidates:
        if not candidate:
            continue
        for value in candidate.split(","):
            value = value.strip().strip("[]")
            try:
                return str(ipaddress.ip_address(value))
            except ValueError:
                continue
    return ""


def issue_free_session():
    from app.accounts.models import User, VisitorSession

    sid = uuid.uuid4().hex
    VisitorSession.objects.create(
        sid=sid, user=User.objects.get(username=FREE_ACCOUNT_USERNAME),
        expires_at=timezone.now() + timedelta(seconds=FREE_SESSION_MAX_AGE),
    )
    return signing.dumps({"sid": sid}, salt=FREE_SESSION_SALT, compress=True)


def get_request_subject(request):
    if request.user.username != FREE_ACCOUNT_USERNAME:
        return request.user.username

    token = request.COOKIES.get("free_session", "").strip()
    try:
        payload = signing.loads(
            token,
            salt=FREE_SESSION_SALT,
            max_age=FREE_SESSION_MAX_AGE,
        )
    except (BadSignature, SignatureExpired):
        raise ValidationError({"message": "免费访客会话已失效，请重新进入"})

    sid = str(payload.get("sid", "")).strip()
    if len(sid) != 32 or not all(char in "0123456789abcdef" for char in sid):
        raise ValidationError({"message": "免费访客会话无效"})
    from app.accounts.models import VisitorSession
    if not VisitorSession.objects.filter(
        sid=sid, user=request.user, expires_at__gt=timezone.now(),
    ).exists():
        raise ValidationError({"message": "免费访客会话已撤销，请重新进入"})
    return f"{FREE_ACCOUNT_USERNAME}:{sid}"

class GatewayUnavailable(ValidationError):
    status_code = 503

    def __init__(self, message):
        super().__init__({"message": message, "code": "gateway_unavailable"})


def req_gateway(method, uri, *args, **kwargs):
    url = CHATGPT_GATEWAY_URL + uri
    headers = {
        "Authorization": "Bearer {}".format(GATEWAY_ADMIN_SECRET),
    }
    try:
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = (
                GATEWAY_CONNECT_TIMEOUT_SECONDS,
                GATEWAY_READ_TIMEOUT_SECONDS,
            )
        res = requests.request(method, url, headers=headers, *args, **kwargs, allow_redirects=False)
    except RequestException:
        raise GatewayUnavailable("网关连接暂时异常，请稍后重试")

    if res.status_code != 200:
        if res.status_code >= 500 or res.status_code in (408, 429):
            raise GatewayUnavailable("网关暂时不可用，请稍后重试")
        try:
            err_msg = res.json()
        except:
            err_msg = res.text

        raise ValidationError(err_msg)

    try:
        return res.json()
    except ValueError:
        raise GatewayUnavailable("网关返回了无效响应，请稍后重试")


def clean_int_list(data_list):
    if isinstance(data_list, str):
        data_list = json.loads(data_list)

    new_list = []
    for i in data_list:
        if isinstance(i, int):
            new_list.append(i)
        elif isinstance(i, str) and i.isdigit():
            new_list.append(int(i))

    return new_list


def get_browser_ip(request):
    # Untrusted browser report: keep separate from get_client_ip and all access controls.
    data = getattr(request, "data", {})
    value = data.get("browser_ip") if hasattr(data, "get") else None
    if not isinstance(value, str) or len(value) > 45 or "%" in value:
        return None
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


def save_visit_log(request, log_type, chatgpt_username=None):

    VisitLog.save_data({
        "ip": get_client_ip(request),
        "browser_ip": get_browser_ip(request),
        "log_type": log_type,
        "chatgpt_username": chatgpt_username,
        "username": request.user.username,
        "created_at": int(time.time()),
        "user_agent": request.headers.get('User-Agent') or "",
    })
