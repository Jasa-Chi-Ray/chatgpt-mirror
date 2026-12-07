"""Official publications: metadata and retryable withdrawal, never a DOM export."""
import hashlib
import re
import secrets
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.db.models.signals import pre_delete
from django.dispatch import receiver
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from app.accounts.models import SharedSnapshot, OfficialShareWithdrawal
from app.utils import req_gateway

UUID = r'[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}'


@receiver(pre_delete, sender=SharedSnapshot)
def preserve_withdrawal(sender, instance, **kwargs):
    credentials = instance.content.get('credentials', {})
    if instance.official_share_id and credentials.get('access'):
        OfficialShareWithdrawal.objects.update_or_create(share_id=instance.official_share_id,
            defaults={'credentials': credentials, 'retry_at': timezone.now()})


def withdraw_detached():
    with transaction.atomic():
        item = OfficialShareWithdrawal.objects.select_for_update().filter(retry_at__lte=timezone.now()).first()
        if item is None:
            return False
        item.retry_at = timezone.now()+timedelta(seconds=60)
        item.save(update_fields=['retry_at'])
        payload = {'share_id': item.share_id, 'credentials': item.credentials}
    if not request_withdrawal(payload):
        return False
    OfficialShareWithdrawal.objects.filter(pk=item.pk).delete()
    return True


def request_withdrawal(payload):
    from app.chatgpt.models import ChatgptAccount
    account = ChatgptAccount.objects.filter(chatgpt_username=payload['credentials'].get('account', '')).first()
    if account and account.access_token:
        payload['credentials'] = {**payload['credentials'], 'access': account.access_token}
    try:
        result = req_gateway('post', '/api/official-share-withdraw', json=payload, timeout=(2, 20))
        return isinstance(result, dict) and result.get('withdrawn') is True
    except Exception:
        return False


def bridge(user, data):
    from app.accounts.views.sharing import config, require_creation, snapshot_data, MAX_TTL
    action = data['action']
    source = str(data.get('conversation_id') or '')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', source):
        raise ValidationError('对话标识无效')
    with transaction.atomic():
        # Serialize with the administrator's per-user creation switch.
        user = type(user).objects.select_for_update().get(pk=user.pk)
        if action == 'native_existing':
            item = SharedSnapshot.objects.filter(owner=user, source_conversation=source,
                official_share_id__isnull=False, revoked_at__isnull=True, expires_at__gt=timezone.now()).first()
            return Response({**snapshot_data(item), 'published': item.content.get('published') is True} if item else {})
        sid = str(data.get('official_share_id') or '')
        if not re.fullmatch(UUID, sid):
            raise ValidationError('官网分享标识无效')
        if action == 'native_prepare':
            require_creation(user)
            ttl = data.get('ttl_seconds')
            if isinstance(ttl, bool) or not isinstance(ttl, int) or not config()['min_ttl_seconds'] <= ttl <= MAX_TTL:
                raise ValidationError('分享访问时长无效')
            prefix = str(data.get('public_prefix') or '')
            if prefix and not re.fullmatch(r'(?:/[A-Za-z0-9_-]+)+', prefix):
                raise ValidationError('分享地址配置无效')
            credentials = data.get('credentials')
            if not isinstance(credentials, dict) or not isinstance(credentials.get('access'), str) or not credentials['access'] or len(str(credentials)) > 65536:
                raise ValidationError('官网分享凭据无效')
            if SharedSnapshot.objects.filter(official_share_id=sid).exists():
                raise ValidationError('此官网分享已登记，请通过我的分享管理')
            if SharedSnapshot.objects.filter(owner=user).count() >= 100:
                raise ValidationError('最多保留 100 条分享记录，请先删除已撤销的记录')
            token = secrets.token_hex(32)
            item = SharedSnapshot.objects.create(owner=user, token=token,
                token_hash=hashlib.sha256(token.encode()).hexdigest(), source_conversation=source,
                title=str(data.get('title') or '分享对话')[:300], public_prefix=prefix,
                expires_at=timezone.now() + timedelta(seconds=ttl), official_share_id=sid,
                official_cleanup_pending=True, official_retry_at=timezone.now()+timedelta(minutes=5),
                content={'provider': 'official', 'published': False, 'credentials': credentials})
            return Response(snapshot_data(item))
        item = SharedSnapshot.objects.select_for_update().filter(owner=user, source_conversation=source, official_share_id=sid).first()
        if not item or item.revoked_at or item.expires_at <= timezone.now():
            return Response({'message': '分享已失效'}, status=409)
        if action == 'native_commit':
            require_creation(user)
            item.content = {**item.content, 'published': True}
            item.official_cleanup_pending = False
            item.official_retry_at = None
            item.save(update_fields=['content', 'official_cleanup_pending', 'official_retry_at'])
            return Response(snapshot_data(item))
        if action == 'native_abort':
            item.revoked_at = timezone.now()
            item.official_cleanup_pending = True
            item.official_retry_at = timezone.now()
            item.save(update_fields=['revoked_at', 'official_cleanup_pending', 'official_retry_at'])
            return Response({'revoked': True})
        raise ValidationError('未知分享操作')


def withdraw_one(share_id=None):
    """Claim a bounded retry before I/O; service failures retain encrypted recovery data."""
    now = timezone.now()
    with transaction.atomic():
        rows = SharedSnapshot.objects.select_for_update().filter(official_share_id__isnull=False).filter(
            Q(official_cleanup_pending=True) | Q(revoked_at__isnull=True, expires_at__lte=now))
        if share_id is not None:
            rows = rows.filter(pk=share_id)
        item = rows.filter(Q(official_retry_at__isnull=True) | Q(official_retry_at__lte=now)).order_by('expires_at').first()
        if item is not None:
            item.revoked_at = item.revoked_at or now
            item.official_cleanup_pending = True
            item.official_retry_at = now + timedelta(seconds=60)
            item.save(update_fields=['revoked_at', 'official_cleanup_pending', 'official_retry_at'])
            payload = {'share_id': item.official_share_id, 'credentials': item.content.get('credentials', {})}
    if item is None:
        return withdraw_detached() if share_id is None else False
    if not request_withdrawal(payload):
        return False
    SharedSnapshot.objects.filter(pk=item.pk, official_share_id=item.official_share_id).update(
        content={}, official_cleanup_pending=False, official_retry_at=None)
    return True
