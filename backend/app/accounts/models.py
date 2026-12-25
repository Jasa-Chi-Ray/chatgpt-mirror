from django.contrib.auth.models import AbstractUser, AbstractBaseUser
import uuid
import hashlib
import secrets
from django.conf import settings
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone
from app.chatgpt.models import ChatgptAccount
from app.fields import EncryptedJSONField, EncryptedTextField


class User(AbstractUser):
    authorization_version = models.UUIDField(default=uuid.uuid4, editable=False)

    def save(self, *args, **kwargs):
        if self.is_staff or self.is_superuser or self.username == settings.ADMIN_USERNAME:
            self.allow_multiple_sessions = False
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = set(kwargs["update_fields"]) | {"allow_multiple_sessions"}
        # Persist the permission change and its revocation outbox entry together.
        with transaction.atomic():
            return super().save(*args, **kwargs)

    model_limit = models.JSONField(default=list, verbose_name="备注")
    remark = models.TextField(blank=True, verbose_name="备注")
    isolated_session = models.BooleanField(default=True, verbose_name="独立回话")
    allow_multiple_sessions = models.BooleanField(default=False, verbose_name="允许多会话登录")
    mcp_isolation = models.BooleanField(default=True, verbose_name="MCP 隔离")
    skills_isolation = models.BooleanField(default=True, verbose_name="Skills 隔离")
    model_isolation = models.BooleanField(default=True, verbose_name="模型隔离")
    capability_account_id = models.PositiveIntegerField(blank=True, null=True)
    capability_policy_initialized = models.BooleanField(default=False)
    mcp_allowlist = models.JSONField(default=list)
    skills_allowlist = models.JSONField(default=list)
    model_policies = models.JSONField(default=list)
    unified_model_limits = models.JSONField(default=dict)
    gptcar_list = models.JSONField(default=list)
    expired_date = models.DateField(blank=True, null=True, verbose_name="过期日期")
    daily_quota = models.PositiveIntegerField(default=0, verbose_name="每日配额")
    monthly_quota = models.PositiveIntegerField(default=0, verbose_name="每月配额")
    force_chat_mode = models.BooleanField(default=True, verbose_name="自动退出 Work 模式")
    hide_chat_work_toggle = models.BooleanField(default=False, verbose_name="隐藏聊天/工作切换栏")
    hide_library = models.BooleanField(default=False, verbose_name="隐藏资料库")
    hide_suggestions = models.BooleanField(default=False, verbose_name="隐藏建议")
    allow_personal_automation = models.BooleanField(default=True, verbose_name="允许个人自动化链接")
    allow_sharing = models.BooleanField(default=True, verbose_name="允许创建分享链接")
    allow_admin_view_conversation_titles = models.BooleanField(
        default=False,
        verbose_name="允许管理员查看对话标题",
    )

    @property
    def can_use_multiple_sessions(self):
        return bool(self.allow_multiple_sessions and not self.is_staff and not self.is_superuser
                    and self.username not in (settings.ADMIN_USERNAME, settings.FREE_ACCOUNT_USERNAME))


class ModelAccessConfig(models.Model):
    """One site mode; legacy installs retain account-scoped counters until switched."""
    mode = models.CharField(max_length=12, default="account", choices=(("account", "分账号限制"), ("total", "总限制")))
    revision = models.CharField(max_length=32, default="legacy")


class LoginSession(models.Model):
    key = models.CharField(max_length=64, primary_key=True, editable=False)
    key_digest = models.CharField(max_length=64, unique=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    created = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        if not self.key:
            self.key = secrets.token_hex(32)
        self.key_digest = hashlib.sha256(self.key.encode()).hexdigest()
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.key


class SharedSnapshot(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name="shared_snapshots")
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    token = EncryptedTextField()
    title = models.CharField(max_length=300)
    source_conversation = models.CharField(max_length=128)
    public_prefix = models.CharField(max_length=128, blank=True)
    content = EncryptedJSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    official_share_id = models.CharField(max_length=36, null=True, blank=True, unique=True)
    official_cleanup_pending = models.BooleanField(default=False)
    official_retry_at = models.DateTimeField(null=True, blank=True)


class SharedSnapshotAsset(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    snapshot = models.ForeignKey(SharedSnapshot, on_delete=models.CASCADE, related_name="assets")
    filename = models.CharField(max_length=255)
    content_type = models.CharField(max_length=100)
    content = EncryptedTextField()
    size_bytes = models.PositiveIntegerField()


class OfficialShareWithdrawal(models.Model):
    share_id = models.CharField(max_length=36, primary_key=True)
    credentials = EncryptedJSONField(default=dict)
    retry_at = models.DateTimeField(default=timezone.now)


class VisitorSession(models.Model):
    sid = models.CharField(max_length=32, primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    expires_at = models.DateTimeField(db_index=True)


class ModelProviderConfig(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    providers = EncryptedJSONField(default=list)
    routing = models.JSONField(default=dict)
    revision = models.CharField(max_length=64, default="initial")


class GatewayRevocation(models.Model):
    subject = models.CharField(max_length=200)
    version = models.CharField(max_length=64)
    include_visitors = models.BooleanField(default=False)
    expires_at = models.DateTimeField()
    next_attempt_at = models.DateTimeField(default=timezone.now, db_index=True)
    attempts = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("subject", "version"), name="unique_gateway_revocation")]


class PendingLogin(models.Model):
    digest = models.CharField(max_length=64, primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    password_digest = models.CharField(max_length=64)
    csrf_digest = models.CharField(max_length=64)
    expires_at = models.DateTimeField(db_index=True)
    visitor = models.BooleanField(default=False)
    oauth_identity = models.ForeignKey("OAuthIdentity", null=True, editable=False,
        on_delete=models.CASCADE, related_name="pending_logins")


class OAuthIdentity(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="oauth_identities")
    provider = models.CharField(max_length=20)
    subject = models.CharField(max_length=64)
    username = models.CharField(max_length=150, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("provider", "subject"), name="oauth_provider_subject_unique"),
            models.UniqueConstraint(fields=("provider", "user"), name="oauth_provider_user_unique"),
        ]


class OAuthFlow(models.Model):
    state_digest = models.CharField(max_length=64, primary_key=True)
    browser_digest = models.CharField(max_length=64)
    intent = models.CharField(max_length=10)
    admitted_session = models.BooleanField(default=False)
    user = models.ForeignKey(User, null=True, on_delete=models.CASCADE)
    session_digest = models.CharField(max_length=64, blank=True)
    fingerprint = models.JSONField(default=dict)
    stage = models.CharField(max_length=12, default="started")
    result_digest = models.CharField(max_length=64, null=True, unique=True)
    profile = models.JSONField(default=dict)
    expires_at = models.DateTimeField(db_index=True)


class Announcement(models.Model):
    SCOPE_GLOBAL = "global"
    SCOPE_PERSONAL = "personal"
    SCOPE_CHOICES = (
        (SCOPE_GLOBAL, "全局公告"),
        (SCOPE_PERSONAL, "个人公告"),
    )

    title = models.CharField(max_length=120, verbose_name="标题")
    content = models.TextField(verbose_name="内容")
    scope = models.CharField(max_length=16, choices=SCOPE_CHOICES, verbose_name="范围")
    target_user = models.ForeignKey(
        User,
        related_name="targeted_announcements",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        verbose_name="目标用户",
    )
    is_active = models.BooleanField(default=True, verbose_name="启用")
    block_chatgpt_login = models.BooleanField(default=False, verbose_name="阻止进入 ChatGPT")
    start_at = models.DateTimeField(default=timezone.now, verbose_name="开始时间")
    end_at = models.DateTimeField(null=True, blank=True, verbose_name="结束时间")
    display_timezone = models.CharField(
        max_length=64,
        default="Asia/Shanghai",
        verbose_name="显示时区",
    )
    created_by = models.ForeignKey(
        User,
        related_name="created_announcements",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        verbose_name="发布人",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        ordering = ("-updated_at", "-id")
        constraints = (
            models.CheckConstraint(
                condition=(
                    Q(scope="global", target_user__isnull=True)
                    | Q(scope="personal", target_user__isnull=False)
                ),
                name="announcement_scope_matches_target",
            ),
        )
        indexes = (
            models.Index(fields=("scope", "is_active"), name="announce_scope_active_idx"),
            models.Index(fields=("target_user", "is_active"), name="announce_user_active_idx"),
        )


class LoginGuardMutex(models.Model):
    touched_at = models.DateTimeField(default=timezone.now)


class LoginFailureState(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    account_digest = models.CharField(max_length=64, db_index=True)
    ip = models.GenericIPAddressField()
    failures = models.PositiveIntegerField(default=0)
    fingerprint = models.JSONField(default=dict)
    fingerprint_anchor = models.CharField(max_length=40, blank=True, db_index=True)
    blocked_until = models.DateTimeField(null=True, db_index=True)
    updated_at = models.DateTimeField(default=timezone.now)


class VisitLog(models.Model):
    failure_count = models.PositiveIntegerField(default=0)
    cooldown_seconds = models.PositiveIntegerField(default=0)
    username = models.CharField(max_length=150, verbose_name="用户名")
    chatgpt_username = models.CharField(max_length=150, null=True, verbose_name="chatgpt")
    log_type = models.CharField(max_length=20, verbose_name="登录类型")
    created_at = models.IntegerField(verbose_name="登录时间")
    ip = models.GenericIPAddressField(verbose_name="登录IP")
    browser_ip = models.GenericIPAddressField(
        null=True, blank=True, verbose_name="浏览器检测IP（参考）"
    )
    user_agent = models.TextField(verbose_name="User-Agent")

    @classmethod
    def save_data(cls, data):
        obj = cls.objects.create(**data)
        return obj


class RetiredUsername(models.Model):
    name = models.CharField(max_length=200, primary_key=True)
    retired_at = models.DateTimeField(default=timezone.now)


class UserWorkModeSync(models.Model):
    user = models.OneToOneField(User,on_delete=models.CASCADE)
    revision = models.UUIDField(default=uuid.uuid4)
    next_attempt_at = models.DateTimeField(default=timezone.now,db_index=True)
    attempts = models.PositiveIntegerField(default=0)
