# -*- coding: utf-8 -*-
from django.urls import path, re_path
from app.accounts.views.sharing import ShareBridgeView, ShareReaderView, ShareManagementView, ShareRecordDeleteView, public_share, public_asset, public_status
from app.accounts.views.share_pdf import public_pdf_resource

from app.accounts.views import UserAccountView, UserRelateGPTCarView, VisitLogView, BatchModelLimit, \
    UserChatGPTAccountList, GetMirrorToken, MirrorProxyConfigView, MirrorProxyTestView, CustomScriptConfigView
from app.accounts.views import BatchUserActionView, CurrentUserView, ChangePasswordView, QuotaView, OperationsOverviewView
from app.accounts.views import ConversationTitlePrivacyView, UserConversationStatisticsView, UserSessionRevokeView
from app.accounts.views import UserCapabilityPolicyView, UserModelPolicyView
from app.accounts.views.model_policy import ModelLimitModeView
from app.accounts.views.unified_limits import UnifiedModelLimitsView, UnifiedModelInventoryView
from app.accounts.views.model_providers import ModelProviderConfigView, GatewayProviderConfigView, GatewayProviderPolicyView, GatewayProviderContextView
from app.accounts.views.login import AccountLogin, AccountLogout, UserFreeLoginView, AccountRegister, ConfirmLogin, GatewayLogoutView, LoginStatusView, LoginGuardView
from app.accounts.session_authority import GatewayAuthorizationView
from app.accounts.views.cfg import VersionConfig, AccessControlView, PoliticalModerationConfigView, PoliticalModerationTestView
from app.accounts.views.backup import UnifiedBackupView
from app.accounts.views.announcements import AnnouncementAdminView, CurrentAnnouncementView

from app.accounts.views.linuxdo import (LinuxDOStartView, LinuxDOCallbackView,
    LinuxDOCompleteView, LinuxDOBindLoginView, LinuxDOConnectionView)

urlpatterns = [
    path("model-providers", ModelProviderConfigView.as_view()),
    path("gateway-model-providers", GatewayProviderConfigView.as_view()),
    path("gateway-model-provider-context", GatewayProviderContextView.as_view()),
    path("gateway-model-provider-policy", GatewayProviderPolicyView.as_view()),
    path("shares", ShareManagementView.as_view()),
    path("shares/<uuid:share_id>", ShareManagementView.as_view()),
    path("shares/<uuid:share_id>/record", ShareRecordDeleteView.as_view()),
    path("share-bridge", ShareBridgeView.as_view()),
    path("share-reader", ShareReaderView.as_view()),
    re_path(r"^public-share/(?P<token>[a-f0-9]{64}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})$", public_share),
    re_path(r"^public-share/(?P<token>[a-f0-9]{64}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})/status$", public_status),
    re_path(r"^public-share/(?P<token>[a-f0-9]{64})/assets/(?P<asset_id>[a-f0-9]{32})$", public_asset),
    re_path(r"^public-share/(?P<token>[a-f0-9]{64})/assets/(?P<asset_id>[a-f0-9]{32})/viewer/(?P<name>pdf(?:\.worker)?\.min\.mjs)$", public_pdf_resource),
    path("oauth/linuxdo/start", LinuxDOStartView.as_view()),
    path("oauth/linuxdo/callback", LinuxDOCallbackView.as_view()),
    path("oauth/linuxdo/complete", LinuxDOCompleteView.as_view()),
    path("oauth/linuxdo/bind-login", LinuxDOBindLoginView.as_view()),
    path("oauth/linuxdo/connection", LinuxDOConnectionView.as_view()),
    path("login-status", LoginStatusView.as_view()),
    path("login-guard", LoginGuardView.as_view()),
    path("", UserAccountView.as_view()),
    path("version-cfg", VersionConfig.as_view()),
    path("get-mirror-token", GetMirrorToken.as_view()),
    path("register", AccountRegister.as_view()),
    path("login-free", UserFreeLoginView.as_view()),
    path("chatgpt-list", UserChatGPTAccountList.as_view()),
    path("batch-model-limit", BatchModelLimit.as_view()),
    path("proxy-config", MirrorProxyConfigView.as_view()),
    path("proxy-config/test", MirrorProxyTestView.as_view()),
    path("custom-scripts", CustomScriptConfigView.as_view()),
    path("relat-gptcar", UserRelateGPTCarView.as_view()),
    path("login", AccountLogin.as_view()),
    path("login-confirm", ConfirmLogin.as_view()),
    path("gateway-authorization", GatewayAuthorizationView.as_view()),
    path("gateway-logout", GatewayLogoutView.as_view()),
    path("logout", AccountLogout.as_view()),
    path("visit-log", VisitLogView.as_view()),
    path("model-limit-mode", ModelLimitModeView.as_view()),
    path("unified-model-limits", UnifiedModelLimitsView.as_view()),
    path("unified-model-limits/inventory/<int:account_id>", UnifiedModelInventoryView.as_view()),
    path("<int:user_id>/unified-model-limits", UnifiedModelLimitsView.as_view()),
    path("access-control", AccessControlView.as_view()),
    path("political-moderation", PoliticalModerationConfigView.as_view()),
    path("political-moderation/test", PoliticalModerationTestView.as_view()),
    path("me", CurrentUserView.as_view()),
    path("change-password", ChangePasswordView.as_view()),
    path("conversation-title-privacy", ConversationTitlePrivacyView.as_view()),
    path("conversation-statistics/<int:user_id>", UserConversationStatisticsView.as_view()),
    path("quota", QuotaView.as_view()),
    path("overview", OperationsOverviewView.as_view()),
    path("revoke-sessions", UserSessionRevokeView.as_view()),
    path("<int:user_id>/mcp-skills", UserCapabilityPolicyView.as_view()),
    path("<int:user_id>/model-policy", UserModelPolicyView.as_view()),
    path("batch", BatchUserActionView.as_view()),
    path("backup", UnifiedBackupView.as_view()),
    path("announcements", AnnouncementAdminView.as_view()),
    path("announcements/current", CurrentAnnouncementView.as_view()),
]
