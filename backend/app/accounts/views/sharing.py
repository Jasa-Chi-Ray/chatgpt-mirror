"""Independent, expiring snapshots. Public requests never use an upstream credential."""
import base64
import hashlib
import json
import re
import secrets
from datetime import timedelta
from pathlib import PurePosixPath
from urllib.parse import quote

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import AuthenticationFailed, ValidationError, PermissionDenied
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from app.accounts.models import SharedSnapshot, SharedSnapshotAsset, User
from app.accounts.session_authority import authorization_details

MAX_TTL = 120 * 86400
MAX_ASSET = 8 * 1024 * 1024
MAX_TOTAL = 32 * 1024 * 1024
SAFE_MIMES = {'image/png', 'image/jpeg', 'image/webp', 'image/gif', 'image/avif',
              'application/pdf', 'text/plain', 'text/markdown',
              'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
              'application/vnd.openxmlformats-officedocument.presentationml.presentation',
              'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}


def creation_allowed(user):
    return bool(user.allow_sharing and user.username != settings.FREE_ACCOUNT_USERNAME)


def require_creation(user):
    if not creation_allowed(user):
        raise PermissionDenied('管理员已关闭创建分享链接；已有分享仍可查看、撤销和删除')


def config(user=None):
    minimum = 600
    if settings.DJANGO_ENV == 'LOCAL':
        minimum = max(10, min(600, int(getattr(settings, 'SHARE_LOCAL_MIN_TTL_SECONDS', 60))))
    data = {'min_ttl_seconds': minimum, 'max_ttl_seconds': MAX_TTL, 'default_ttl_seconds': 86400}
    if user is not None:
        data['can_create'] = creation_allowed(user)
        data['creation_disabled_reason'] = '' if data['can_create'] else '管理员已关闭创建分享链接；已有分享仍可查看、撤销和删除'
    return data


def snapshot_data(item):
    return {'id': str(item.pk), 'title': item.title, 'created_at': item.created_at.isoformat(),
            'expires_at': item.expires_at.isoformat(),
            'max_expires_at': (item.created_at + timedelta(seconds=MAX_TTL)).isoformat(),
            'revoked': item.revoked_at is not None, 'expired': item.expires_at <= timezone.now(),
            'share_path': f'{item.public_prefix}/share/{item.official_share_id or item.token}',
            'share_id': item.official_share_id or item.token,
            'provider': 'official' if item.official_share_id else 'legacy',
            'withdrawal_pending': item.official_cleanup_pending and item.revoked_at is not None,
            'asset_count': item.assets.count()}


def cleanup():
    # Revocation already removes payloads and files. Keep its small management
    # record until the owner explicitly deletes it, including after expiry.
    SharedSnapshot.objects.filter(official_share_id__isnull=True, revoked_at__isnull=True, expires_at__lte=timezone.now()).delete()


class ShareManagementView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        return Response({'results': [snapshot_data(s) for s in SharedSnapshot.objects.filter(owner=request.user).order_by('-created_at')], **config(request.user)})

    def patch(self, request, share_id=None):
        if share_id is None:
            raise ValidationError('请选择分享链接')
        with transaction.atomic():
            item = SharedSnapshot.objects.select_for_update().filter(pk=share_id, owner=request.user).first()
            if not item or item.revoked_at or item.expires_at <= timezone.now():
                return Response({'message': '分享不存在或已失效'}, status=404)
            expires = parse_datetime(str(request.data.get('expires_at') or ''))
            if expires is None or timezone.is_naive(expires):
                raise ValidationError('请提供带时区的到期时间')
            now = timezone.now()
            if expires < now + timedelta(seconds=config()['min_ttl_seconds']) or expires > item.created_at + timedelta(seconds=MAX_TTL):
                raise ValidationError('到期时间必须符合最短访问时长，且不超过创建后 120 天')
            item.expires_at = expires
            item.save(update_fields=['expires_at'])
        return Response(snapshot_data(item))

    def delete(self, request, share_id=None):
        if share_id is None:
            raise ValidationError('请选择分享链接')
        with transaction.atomic():
            item = SharedSnapshot.objects.select_for_update().filter(pk=share_id, owner=request.user).first()
            if item is None:
                return Response({'message': '分享不存在'}, status=404)
            item.revoked_at = item.revoked_at or timezone.now()
            if item.official_share_id:
                item.official_cleanup_pending = True
                item.official_retry_at = timezone.now()
            else:
                item.content = {}
            item.save(update_fields=['revoked_at', 'content', 'official_cleanup_pending', 'official_retry_at'])
            item.assets.all().delete()
        if item.official_share_id:
            from app.accounts.official_sharing import withdraw_one
            withdraw_one(item.pk)
            item.refresh_from_db()
            if item.official_cleanup_pending:
                return Response({'message': '镜像分享已停止访问，官网撤销正在重试', 'withdrawal_pending': True})
        return Response({'message': '分享已撤销'})


class ShareRecordDeleteView(APIView):
    permission_classes = (IsAuthenticated,)
    http_method_names = ['delete', 'options']

    def delete(self, request, share_id):
        with transaction.atomic():
            item = SharedSnapshot.objects.select_for_update().filter(pk=share_id, owner=request.user).first()
            if item is None:
                return Response({'message': '分享记录不存在'}, status=404)
            if item.revoked_at is None:
                return Response({'message': '请先撤销分享，再删除记录'}, status=409)
            if item.official_cleanup_pending:
                return Response({'message': '正在撤销官网分享，完成后可删除记录'}, status=409)
            item.delete()
        return Response({'message': '分享记录已删除'})


class ShareBridgeView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_classes = ()  # service-secret validation runs before parsing a payload

    def post(self, request):
        if not settings.GATEWAY_ADMIN_SECRET or not constant_time_compare(request.headers.get('Authorization', ''), 'Bearer ' + settings.GATEWAY_ADMIN_SECRET):
            raise AuthenticationFailed('无效的服务认证')
        details = authorization_details(request.data.get('authorization', ''), request.data.get('subject', ''))
        if not details:
            raise AuthenticationFailed('登录已失效')
        user = User.objects.get(pk=details['user_id'])
        if user.username == settings.FREE_ACCOUNT_USERNAME:
            return Response({'message': '请登录个人账号后创建和管理分享'}, status=403)
        if request.data.get('action') == 'config':
            return Response(config(user))
        if str(request.data.get('action') or '').startswith('native_'):
            from app.accounts.official_sharing import bridge
            return bridge(user, request.data)
        require_creation(user)
        ttl = request.data.get('ttl_seconds')
        if isinstance(ttl, bool) or not isinstance(ttl, int) or not config()['min_ttl_seconds'] <= ttl <= MAX_TTL:
            raise ValidationError('访问时长应为 10 分钟至 120 天；本地测试按当前配置执行')
        content = request.data.get('snapshot')
        if not isinstance(content, dict) or set(content) - {'messages'} or not isinstance(content.get('messages'), list) or not 1 <= len(content['messages']) <= 1000:
            raise ValidationError('分享快照格式无效')
        if len(json.dumps(content).encode()) > 2 * 1024 * 1024:
            raise ValidationError('对话内容过大，请选择较短的对话分支')
        assets = request.data.get('assets', [])
        if not isinstance(assets, list) or len(assets) > 100:
            raise ValidationError('分享文件数量过多')
        prepared, total, ids = [], 0, set()
        for raw in assets:
            if not isinstance(raw, dict):
                raise ValidationError('分享文件格式无效')
            key = str(raw.get('id') or '')
            if not re.fullmatch('[a-f0-9]{32}', key) or key in ids:
                raise ValidationError('分享文件标识无效')
            ids.add(key)
            mime = str(raw.get('content_type') or '').split(';')[0].lower()
            if mime not in SAFE_MIMES:
                raise ValidationError('此文件格式暂不能公开分享')
            try:
                blob = base64.b64decode(raw.get('content', ''), validate=True)
            except (ValueError, TypeError):
                raise ValidationError('分享文件内容无效')
            total += len(blob)
            if len(blob) > MAX_ASSET or total > MAX_TOTAL:
                raise ValidationError('单个分享文件最多 8 MiB，单次分享文件合计最多 32 MiB')
            filename = PurePosixPath(str(raw.get('filename') or 'file').replace('\\', '/')).name[:255] or 'file'
            prepared.append((key, filename, mime, base64.b64encode(blob).decode(), len(blob)))
        for message in content['messages']:
            if not isinstance(message, dict) or set(message) - {'role', 'text', 'assets', 'presentation'} or message.get('role') not in ('user', 'assistant') or not isinstance(message.get('text', ''), str):
                raise ValidationError('消息格式无效')
            refs = message.get('assets', [])
            if not isinstance(refs, list) or any(not isinstance(i, str) or i not in ids for i in refs):
                raise ValidationError('消息中的文件引用无效')
            if 'presentation' in message:
                validate_presentation(message['presentation'], set(refs))
        if SharedSnapshotAsset.objects.filter(pk__in=ids, snapshot__expires_at__gt=timezone.now(), snapshot__revoked_at__isnull=True).exists():
            raise ValidationError('分享文件标识已使用，请重新创建分享')
        prefix = str(request.data.get('public_prefix') or '')
        if prefix and not re.fullmatch(r'(?:/[A-Za-z0-9_-]+)+', prefix):
            raise ValidationError('分享地址配置无效')
        source = str(request.data.get('conversation_id') or '')
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', source):
            raise ValidationError('对话标识无效')
        cleanup()
        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=user.pk)
            if not authorization_details(request.data.get('authorization', ''), request.data.get('subject', '')):
                raise AuthenticationFailed('登录已失效')
            require_creation(user)
            if SharedSnapshot.objects.filter(owner=user).count() >= 100:
                raise ValidationError('最多保留 100 条分享记录，请先删除已撤销的记录')
            used = SharedSnapshotAsset.objects.filter(snapshot__owner=user).aggregate(n=Sum('size_bytes'))['n'] or 0
            global_used = SharedSnapshotAsset.objects.aggregate(n=Sum('size_bytes'))['n'] or 0
            if used + total > 128 * 1024 * 1024 or global_used + total > 1024 * 1024 * 1024:
                raise ValidationError('分享存储空间不足，请先撤销不再需要的分享')
            token = secrets.token_hex(32)
            item = SharedSnapshot.objects.create(owner=user, token=token, token_hash=hashlib.sha256(token.encode()).hexdigest(),
                title=str(request.data.get('title') or '分享对话')[:300], source_conversation=source,
                public_prefix=prefix, content=content, expires_at=timezone.now() + timedelta(seconds=ttl))
            SharedSnapshotAsset.objects.bulk_create([SharedSnapshotAsset(id=k, snapshot=item, filename=n, content_type=m, content=c, size_bytes=s) for k,n,m,c,s in prepared])
        return Response({**snapshot_data(item), 'share_id': token})


class ShareReaderView(APIView):
    """Gateway-only credential delivery for an active, explicitly public share."""
    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_classes = ()

    def post(self, request):
        if not settings.GATEWAY_ADMIN_SECRET or not constant_time_compare(request.headers.get('Authorization', ''), 'Bearer '+settings.GATEWAY_ADMIN_SECRET):
            raise AuthenticationFailed('无效的服务认证')
        sid = str(request.data.get('share_id') or '')
        if not re.fullmatch(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', sid):
            return Response({'message': '分享不存在'}, status=404)
        item = active_snapshot(sid)
        if item is None or not item.content.get('published'):
            return Response({'message': '分享已失效'}, status=404)
        credentials = item.content.get('credentials', {})
        from app.chatgpt.models import ChatgptAccount
        account = ChatgptAccount.objects.filter(chatgpt_username=credentials.get('account', '')).first()
        if account and account.access_token:
            credentials = {**credentials, 'access': account.access_token,
                'session': account.session_token, 'cookies': account.extra_cookies or []}
        response = Response({'share_id': sid, 'conversation_id': item.source_conversation,
            'owner_subject': item.owner.username,
            'expires_at': item.expires_at.isoformat(), 'expires_timestamp': int(item.expires_at.timestamp()),
            'credentials': credentials})
        response['Cache-Control'] = 'no-store'
        return response


def active_snapshot(token):
    if re.fullmatch(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', token):
        return SharedSnapshot.objects.filter(official_share_id=token, revoked_at__isnull=True, expires_at__gt=timezone.now(), official_cleanup_pending=False).first()
    if not re.fullmatch('[a-f0-9]{64}', token):
        return None
    return SharedSnapshot.objects.filter(token_hash=hashlib.sha256(token.encode()).hexdigest(), revoked_at__isnull=True, expires_at__gt=timezone.now()).first()


def public_headers(response):
    response['Cache-Control'] = 'private, no-store, max-age=0, must-revalidate'
    response['Referrer-Policy'] = 'no-referrer'
    response['X-Content-Type-Options'] = 'nosniff'
    response['X-Robots-Tag'] = 'noindex, nofollow, noarchive'
    response['Content-Security-Policy'] = "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
    return response


def validate_presentation(tree, asset_ids, depth=0, budget=None):
    """A bounded inert DOM tree; no HTML, scripts, account data or stylesheets."""
    if budget is None:
        budget = [10000]
    budget[0] -= 1
    if depth > 64 or budget[0] < 0:
        raise ValidationError('分享页面内容过多')
    if isinstance(tree, str):
        return
    if not isinstance(tree, dict) or set(tree) - {'tag', 'attrs', 'style', 'children', 'asset'}:
        raise ValidationError('分享页面格式无效')
    if not isinstance(tree.get('tag'), str) or not re.fullmatch('[a-z][a-z0-9]{0,20}', tree['tag']):
        raise ValidationError('分享页面元素无效')
    if 'asset' in tree and tree['asset'] not in asset_ids:
        raise ValidationError('分享页面文件引用无效')
    for key in ('attrs', 'style'):
        values = tree.get(key, {})
        if not isinstance(values, dict) or len(values) > 80 or any(not isinstance(k, str) or not isinstance(v, str) or len(k) > 80 or len(v) > 16000 for k, v in values.items()):
            raise ValidationError('分享页面属性无效')
    children = tree.get('children', [])
    if not isinstance(children, list):
        raise ValidationError('分享页面内容无效')
    for child in children:
        validate_presentation(child, asset_ids, depth + 1, budget)


def share_text(text):
    """Remove layout indentation without turning visible DIL text into code."""
    depth, fence, result = 0, None, []
    for line in text.splitlines(keepends=True):
        spaces = len(line) - len(line.lstrip(' '))
        normalized = line[min(spaces, depth * 2):] if depth else line
        marker = re.match(r'^\s*(`{3,}|~{3,})', normalized)
        if fence:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= fence[1]:
                fence = None
        elif marker:
            fence = (marker[1][0], len(marker[1]))
        elif depth or spaces < 4:
            prose = re.sub(r'`[^`\n]*`', '', line)
            for tag in re.finditer(r'</?(?:box|row)\b[^>]*>', prose):
                if tag[0].startswith('</'):
                    depth = max(0, depth - 1)
                elif not tag[0].endswith('/>'):
                    depth += 1
        result.append(normalized)
    return ''.join(result)


def public_share(request, token):
    if request.method not in ('GET', 'HEAD'):
        return public_headers(HttpResponse(status=405))
    item = active_snapshot(token)
    if item is None:
        return public_headers(render(request, 'accounts/shared_snapshot.html', {'unavailable': True}, status=404))
    if item.official_share_id:
        return public_headers(JsonResponse({'provider': 'official', 'share_id': item.official_share_id,
            'expires_at': item.expires_at.isoformat(), 'public_prefix': item.public_prefix}))
    assets = {a.id.hex: a for a in item.assets.all()}
    public_path = f'{item.public_prefix}/share/{token}'
    messages = []
    for value in item.content.get('messages', []):
        text = value.get('text', '')
        messages.append({'role': value['role'], 'text': share_text(text) if value['role'] == 'assistant' else text, 'assets': [
            {'id': assets[k].id.hex, 'filename': assets[k].filename,
             'content_type': assets[k].content_type, 'size_bytes': assets[k].size_bytes,
             'url': f'{public_path}/assets/{assets[k].id.hex}'}
            for k in value.get('assets', []) if k in assets], **({'presentation': value['presentation']} if 'presentation' in value else {})})
    return public_headers(JsonResponse({'title': item.title, 'created_at': item.created_at.isoformat(),
        'created_timestamp': item.created_at.timestamp(), 'expires_at': item.expires_at.isoformat(),
        'messages': messages, 'public_prefix': item.public_prefix}))


def public_asset(request, token, asset_id):
    if request.method not in ('GET', 'HEAD'):
        return public_headers(HttpResponse(status=405))
    item = active_snapshot(token)
    asset = item.assets.filter(pk=asset_id).first() if item else None
    if asset is None:
        return public_headers(HttpResponse('分享不存在或已失效', status=404, content_type='text/plain; charset=utf-8'))
    if request.GET.get('preview') == '1' and asset.content_type == 'application/pdf':
        share_url = f'{item.public_prefix}/share/{token}'
        response = public_headers(render(request, 'accounts/shared_pdf.html', {
            'filename': asset.filename, 'asset_url': f'{share_url}/assets/{asset_id}',
            'share_url': share_url, 'expires_at': item.expires_at.isoformat(),
            'renderer_url': f'/0x/user/public-share/{token}/assets/{asset_id}/viewer/',
        }))
        response['Content-Security-Policy'] = "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; worker-src 'self' blob:; img-src 'self' data: blob:; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
        return response
    if request.GET.get('preview') == '1' and asset.content_type in {'text/plain', 'text/markdown'}:
        data = base64.b64decode(asset.content)
        share_url = f'{item.public_prefix}/share/{token}'
        response = public_headers(render(request, 'accounts/shared_text.html', {
            'filename': asset.filename, 'asset_url': f'{share_url}/assets/{asset_id}',
            'share_url': share_url, 'expires_at': item.expires_at.isoformat(),
            'text': data[:1024 * 1024].decode('utf-8-sig', errors='replace'),
            'truncated': len(data) > 1024 * 1024,
        }))
        response['Content-Security-Policy'] = "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
        return response
    response = HttpResponse(base64.b64decode(asset.content), content_type=asset.content_type)
    preview = request.GET.get('preview') == '1' and asset.content_type in {
        'application/pdf', 'text/plain', 'text/markdown',
    }
    disposition = 'inline' if preview or asset.content_type.startswith('image/') else 'attachment'
    response['Content-Disposition'] = f"{disposition}; filename*=UTF-8''{quote(asset.filename, safe='')}"
    return public_headers(response)


def public_status(request, token):
    if request.method not in ('GET', 'HEAD'):
        return public_headers(HttpResponse(status=405))
    item = active_snapshot(token)
    if item is None:
        return public_headers(HttpResponse(status=404))
    return public_headers(JsonResponse({'expires_at': item.expires_at.isoformat()}))
