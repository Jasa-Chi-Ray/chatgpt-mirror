<template>
  <div class="workspace-page profile-page profile-grid">
    <LinuxDOConnection />
    <t-card :title="t('自动化链接')" :subtitle="t('连接个人账号，查看连接状态与最近更新时间')" :bordered="false">
      <t-button theme="primary" @click="$router.push('/account/connections')">{{ t('管理自动化链接') }}</t-button>
    </t-card>
    <t-card :title="t('用量配额')" :subtitle="t('配额为 0 表示不限制')" :bordered="false">
      <t-loading :loading="loading">
        <div v-for="item in quotaItems" :key="item.label" class="quota-row">
          <div class="quota-head">
            <span>{{ t(item.label) }}</span>
            <span>{{ item.used }} / {{ item.limit || t('不限') }}</span>
          </div>
          <t-progress :percentage="item.limit ? Math.min(100, item.used / item.limit * 100) : 0" :label="false" />
        </div>
      </t-loading>
    </t-card>
    <AccountPasswordCard />
    <t-card :title="t('对话标题隐私')" :subtitle="t('对话次数和模型消息统计始终可见，标题由你决定是否授权')" :bordered="false">
      <t-loading :loading="privacyLoading">
        <div class="privacy-row">
          <div>
            <div class="privacy-title">{{ t('允许管理员查看对话标题') }}</div>
            <div class="privacy-desc">{{ t('默认关闭。关闭时管理员只能看到官网对话路径中的 UUID，且不能点击。') }}</div>
          </div>
          <t-switch
            v-model="allowAdminViewConversationTitles"
            :loading="privacySaving"
            @change="saveTitlePrivacy"
          />
        </div>
      </t-loading>
    </t-card>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { MessagePlugin } from 'tdesign-vue-next'
import request from '@/api/request'
import { useWorkspaceCopy } from '@/pages/account/workspace-copy'
import LinuxDOConnection from '@/components/LinuxDOConnection.vue'
import AccountPasswordCard from '@/components/AccountPasswordCard.vue'

const { t } = useWorkspaceCopy()

const quota = ref<any>({ daily: { limit: 0, used: 0 }, monthly: { limit: 0, used: 0 } })
const loading = ref(false)
const privacyLoading = ref(false)
const privacySaving = ref(false)
const allowAdminViewConversationTitles = ref(false)
const quotaItems = computed(() => [
  { label: '今日用量', ...quota.value.daily },
  { label: '本月用量', ...quota.value.monthly }
])

const loadQuota = async () => {
  loading.value = true
  quota.value = (await request('/0x/user/quota')) || quota.value
  loading.value = false
}

const loadTitlePrivacy = async () => {
  privacyLoading.value = true
  const data = await request('/0x/user/me')
  privacyLoading.value = false
  if (data) {
    allowAdminViewConversationTitles.value = Boolean(data.allow_admin_view_conversation_titles)
  }
}

const saveTitlePrivacy = async () => {
  privacySaving.value = true
  const data = await request('/0x/user/conversation-title-privacy', 'POST', {
    allow_admin_view_conversation_titles: allowAdminViewConversationTitles.value,
  })
  privacySaving.value = false
  if (data) {
    MessagePlugin.success(data.message)
  }
}

onMounted(() => {
  loadQuota()
  loadTitlePrivacy()
})
</script>

<style scoped>
.profile-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 20px; }
.quota-row + .quota-row { margin-top: 24px; }
.quota-head { display: flex; justify-content: space-between; margin-bottom: 10px; color: var(--app-text); font-size: 14px; }
.privacy-row { display: flex; gap: 20px; align-items: center; justify-content: space-between; }
.privacy-title { color: var(--app-text); font-size: 14px; font-weight: 600; }
.privacy-desc { margin-top: 6px; color: var(--app-text-muted); font-size: 13px; line-height: 1.6; }
@media (max-width: 900px) { .profile-grid { grid-template-columns: 1fr; } }
</style>
