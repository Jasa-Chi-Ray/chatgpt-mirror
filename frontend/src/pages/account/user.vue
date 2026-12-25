<template>
  <div class="workspace-page data-page users-page">
    <t-card :title="t('用户')" :subtitle="t('管理可访问系统的用户、账号池和模型权限')" :bordered="false">
      <template #actions>
        <t-button variant="outline" @click="showUnifiedLimits">{{ t('统一限制') }}</t-button>
        <t-button theme="primary" @click="showAddDialog">
          <template #icon><t-icon name="add" /></template>
          {{ t('添加用户') }}
        </t-button>
      </template>
      <div class="statistics-toolbar">
        <t-select v-model="statisticsPeriod" :aria-label="t('统计周期')" @change="applyFilters">
          <t-option value="total" :label="t('累计统计')" />
          <t-option value="day" :label="t('按日统计')" />
        </t-select>
        <t-date-picker v-if="statisticsPeriod === 'day'" v-model="statisticsDate" format="YYYY-MM-DD"
          value-type="YYYY-MM-DD" :allow-input="true" :aria-label="t('统计日期')" @change="applyFilters" />
        <label class="daily-message-control">
          <t-switch v-model="dailyMessageCount" :disabled="statisticsPeriod === 'day'"
            role="switch" :aria-checked="dailyMessageCount" :aria-disabled="statisticsPeriod === 'day'"
            :tabindex="statisticsPeriod === 'day' ? -1 : 0"
            :aria-label="t('消息数每日归零')" @change="onDailyMessageToggle"
            @keydown.space.prevent="toggleDailyMessagesFromKeyboard" @keydown.enter.prevent="toggleDailyMessagesFromKeyboard" />
          <span>{{ t('消息数每日归零') }}</span>
        </label>
        <span class="statistics-period-note">{{ statisticsPeriod === 'day' ? t('按北京时间自然日统计；同一对话当天计一次') : dailyMessageCount ? t('对话数和模型消息为累计值；消息数按北京时间每日归零。') : t('显示全部累计对话和消息') }}</span>
      </div>
      <t-alert v-if="statisticsPeriod === 'day' || dailyMessageCount" class="statistics-notice" theme="info"
        :message="t('每日明细从升级启用后开始记录，原有累计统计保留。')" />
      <t-alert v-if="!statisticsAvailable" class="statistics-notice" theme="warning"
        :message="t('统计服务暂不可用，当前统计值未能加载，请重试。')" />
      <div class="table-toolbar">
        <t-input v-model="query" clearable :placeholder="t('搜索用户名或备注')" @enter="applyFilters" />
        <t-select v-model="statusFilter" clearable :placeholder="t('全部状态')" @change="applyFilters">
          <t-option value="active" :label="t('启用')" />
          <t-option value="inactive" :label="t('禁用')" />
        </t-select>
        <t-button variant="outline" @click="applyFilters">{{ t('查询') }}</t-button>
        <t-button variant="outline" :disabled="!selectedRowKeys.length" @click="batchAction('activate')">{{ t('批量启用') }}</t-button>
        <t-button variant="outline" :disabled="!selectedRowKeys.length" @click="batchAction('deactivate')">{{ t('批量禁用') }}</t-button>
      </div>

      <t-table
        :data="tableData"
        :columns="labels(columns)"
        :loading="loading"
        :sort="tableSort"
        @sort-change="onSortChange"
        :pagination="pagination"
        @page-change="onPageChange"
        row-key="id"
        v-model:selected-row-keys="selectedRowKeys"
      >
        <template #is_active="{ row }">
          <t-tag :theme="row.is_active ? 'success' : 'danger'">
            {{ row.is_active ? t('启用') : t('禁用') }}
          </t-tag>
        </template>
        <template #expired_date="{ row }">
          {{ row.expired_date || t('永久') }}
        </template>
        <template #allow_multiple_sessions="{ row }">
          <t-tag :theme="row.allow_multiple_sessions && !row.is_admin ? 'success' : 'default'">
            {{ row.allow_multiple_sessions && !row.is_admin ? t('多会话') : t('单会话') }}
          </t-tag>
        </template>
        <template #model_limit="{ row }">
          <t-tag :theme="row.model_isolation !== false ? 'success' : 'default'">
            {{ row.unified_model_limits_configured ? t('统一限制') : row.model_isolation !== false ? t(modelMode === 'total' ? '总限制' : '分账号限制') : t('不隔离') }}
          </t-tag>
        </template>
        <template #force_chat_mode="{ row }">
          <t-tag :theme="row.force_chat_mode !== false ? 'success' : 'default'">
            {{ row.force_chat_mode !== false ? t('自动切回') : t('允许 Work') }}
          </t-tag>
        </template>
        <template #model_message_counts="{ row }">
          <t-space v-if="Object.keys(row.model_message_counts || {}).length" size="small" break-line>
            <t-tag
              v-for="([model, count]) in Object.entries(row.model_message_counts || {}).slice(0, 2)"
              :key="model"
              size="small"
              variant="light"
            >
              {{ model }}: {{ count }}
            </t-tag>
          </t-space>
          <span v-else class="text-gray">{{ t('暂无') }}</span>
        </template>
        <template #op="{ row }">
          <t-space>
            <t-link theme="primary" @click="showStatisticsDialog(row)">{{ t('对话统计') }}</t-link>
            <t-link theme="primary" @click="showCapabilityDialog(row)">MCP&amp;Skills</t-link>
            <t-link theme="primary" @click="showModelDialog(row)">{{ t('模型频率与限制') }}</t-link>
            <t-link theme="primary" @click="showEditDialog(row)">{{ t('编辑') }}</t-link>
            <t-popconfirm
              :content="t('确定撤销该用户的全部登录会话吗？用户将返回登录页面。')"
              @confirm="handleRevokeSessions(row)"
            >
              <t-link theme="warning" :disabled="revokingUserId === row.id">
                {{ revokingUserId === row.id ? t('撤销中…') : t('撤销会话') }}
              </t-link>
            </t-popconfirm>
            <t-popconfirm :content="t('确定删除该用户吗？')" @confirm="handleDelete(row)">
              <t-link theme="danger">{{ t('删除') }}</t-link>
            </t-popconfirm>
          </t-space>
        </template>
      </t-table>
    </t-card>

    <!-- 添加/编辑对话框 -->
    <t-dialog
      :visible="dialogVisible"
      :header="isEdit ? t('编辑用户') : t('添加用户')"
      :confirm-btn="{ loading: submitLoading }"
      @confirm="handleSubmit"
      @close="dialogVisible = false"
      width="600px"
    >
      <t-form :data="formData" :rules="formRules" ref="formRef" label-width="100px">
        <t-form-item :label="t('用户名')" name="username">
          <t-input v-model="formData.username" :disabled="isEdit" :placeholder="t('请输入用户名')" />
        </t-form-item>
        <t-form-item :label="t('密码')" name="password">
          <t-input v-model="formData.password" type="password" :placeholder="isEdit ? t('留空则不修改') : t('请输入密码')" />
        </t-form-item>
        <t-form-item :label="t('是否启用')" name="is_active">
          <t-switch v-model="formData.is_active" />
        </t-form-item>
        <t-form-item :label="t('多会话登录')" name="allow_multiple_sessions">
          <t-switch v-model="formData.allow_multiple_sessions" :disabled="formData.is_admin" />
          <template #help>
            <span class="form-help">{{ formData.is_admin ? t('管理员始终只能使用单会话') : t('允许多个设备同时登录；关闭后已有多会话登录将被撤销，需重新登录') }}</span>
          </template>
        </t-form-item>
        <t-form-item :label="t('允许个人自动化链接')" name="allow_personal_automation">
          <t-switch v-model="formData.allow_personal_automation" :disabled="formData.is_admin" role="switch" :aria-label="t('允许个人自动化链接')" :aria-checked="formData.allow_personal_automation" tabindex="0" @keydown.space.prevent="!formData.is_admin && (formData.allow_personal_automation = !formData.allow_personal_automation)" @keydown.enter.prevent="!formData.is_admin && (formData.allow_personal_automation = !formData.allow_personal_automation)" />
          <template #help><span class="form-help">{{ t('关闭后不能新建或重新连接个人账号，已有连接与管理员配置的账号照常使用') }}</span></template>
        </t-form-item>
        <t-form-item :label="t('项目与对话隔离')" name="isolated_session">
          <t-switch v-model="formData.isolated_session" />
          <template #help>
            <span class="form-help">{{ t('按镜像用户隔离项目和对话') }}</span>
          </template>
        </t-form-item>
        <t-form-item :label="t('允许创建分享链接')" name="allow_sharing">
          <t-switch v-model="formData.allow_sharing" role="switch" :aria-label="t('允许创建分享链接')" :aria-checked="formData.allow_sharing" />
          <template #help><span class="form-help">{{ t('关闭后不能生成新分享，已有分享仍可查看、撤销和删除') }}</span></template>
        </t-form-item>
        <t-form-item :label="t('Library 隔离')" name="hide_library">
          <div class="library-settings">
            <div class="library-settings__status">
              <t-switch :value="true" disabled role="switch" :aria-label="t('Library 隔离')" aria-checked="true" aria-disabled="true" />
              <span class="form-help">{{ t('已为所有用户开启') }}</span>
            </div>
            <div class="library-settings__visibility">
              <span id="library-entry-visibility-label">{{ t('是否隐藏入口') }}</span>
              <t-switch
                v-model="formData.hide_library"
                role="switch"
                aria-labelledby="library-entry-visibility-label"
                :aria-checked="formData.hide_library"
                tabindex="0"
                @keydown.space.prevent="formData.hide_library = !formData.hide_library"
                @keydown.enter.prevent="formData.hide_library = !formData.hide_library"
              />
            </div>
          </div>
          <template #help>
            <span class="form-help">{{ t('文件、目录、搜索及下载按镜像用户隔离') }}</span>
          </template>
        </t-form-item>
        <t-form-item :label="t('MCP 隔离')" name="mcp_isolation">
          <t-switch v-model="formData.mcp_isolation" />
        </t-form-item>
        <t-form-item :label="t('Skills 隔离')" name="skills_isolation">
          <t-switch v-model="formData.skills_isolation" />
        </t-form-item>
        <t-form-item :label="t('旧版模型隔离')" name="model_isolation">
          <t-switch v-model="formData.model_isolation" />
          <template #help>
            <span class="form-help">{{ t('仅控制旧版模型规则；新的总次数与单模型次数在统一限制中配置。') }}</span>
          </template>
        </t-form-item>
        <t-form-item :label="t('自动退出 Work')" name="force_chat_mode">
          <t-switch v-model="formData.force_chat_mode" @change="handleForceChatModeChange" />
          <template #help>
            <span class="form-help">{{ t('开启后检测到 Work 模式会自动点击“聊天 / Chat”切回聊天模式') }}</span>
          </template>
        </t-form-item>
        <t-form-item v-if="formData.force_chat_mode" :label="t('隐藏切换栏')" name="hide_chat_work_toggle">
          <t-switch v-model="formData.hide_chat_work_toggle" />
          <template #help>
            <span class="form-help">{{ t('隐藏聊天/工作切换栏；进入 Work 时显示切换栏并自动点击聊天，切回后再隐藏') }}</span>
          </template>
        </t-form-item>
        <t-form-item :label="t('隐藏建议')" name="hide_suggestions">
          <t-switch v-model="formData.hide_suggestions" />
          <template #help>
            <span class="form-help">{{ t('隐藏 ChatGPT 首页输入框下方的建议卡片') }}</span>
          </template>
        </t-form-item>
        <t-form-item :label="t('过期日期')" name="expired_date">
          <t-date-picker
            v-model="formData.expired_date"
            format="YYYY-MM-DD"
            value-type="YYYY-MM-DD"
            :presets="expiryPresets"
            presets-placement="top"
            :popup-props="{ overlayClassName: 'expiry-presets-popup' }"
            clearable
            :placeholder="t('留空则永久有效')"
          />
        </t-form-item>
        <t-form-item :label="t('每日配额')" name="daily_quota">
          <t-input-number v-model="formData.daily_quota" :min="0" />
        </t-form-item>
        <t-form-item :label="t('每月配额')" name="monthly_quota">
          <t-input-number v-model="formData.monthly_quota" :min="0" />
        </t-form-item>
        <t-form-item :label="t('关联号池')" name="gptcar_list">
          <t-select v-model="formData.gptcar_list" multiple :placeholder="t('请选择号池')">
            <t-option v-for="car in carOptions" :key="car.id" :value="car.id" :label="car.car_name" />
          </t-select>
        </t-form-item>
        <t-form-item :label="t('备注')" name="remark">
          <t-textarea v-model="formData.remark" :placeholder="t('请输入备注')" />
        </t-form-item>
      </t-form>
    </t-dialog>

    <UnifiedModelLimits v-model:visible="modelDialogVisible" :user-id="modelUserId" @saved="fetchData" />

    <t-dialog
      :visible="capabilityDialogVisible"
      :header="t('{0} 的 MCP &amp; Skills', [capabilityUser.username || ''])"
      :confirm-btn="{ loading: capabilitySaving, disabled: !capabilityAccountId || capabilityLoading || !capabilityLoaded }"
      width="820px"
      @confirm="saveCapabilities"
      @close="capabilityDialogVisible = false"
    >
      <div class="capability-toolbar">
        <div>
          <div class="capability-label">{{ t('清单来源账号') }}</div>
          <div class="form-help">{{ t('必须由管理员指定。首次配置时，当前已有项目默认全部开启。') }}</div>
        </div>
        <t-select
          v-model="capabilityAccountId"
          :loading="capabilityLoading"
          :placeholder="t('请选择一个绑定账号')"
          @change="loadCapabilities"
        >
          <t-option
            v-for="account in capabilityAccounts"
            :key="account.id"
            :value="account.id"
            :label="account.label"
          />
        </t-select>
      </div>
      <t-alert
        v-if="capabilityAccountId && !capabilityInitialized"
        theme="info"
        :message="t('当前清单默认全部开启；以后新发现的 MCP 或 Skill 默认关闭。')"
      />
      <t-alert v-if="capabilityErrors.length" theme="warning" :message="capabilityErrors.join('；')" />
      <t-loading :loading="capabilityLoading">
        <PanelTabs v-model="capabilityTab" class="capability-tabs" label="MCP &amp; Skills" :items="[
          { value: 'mcp', label: `MCP (${capabilityMcp.length})` },
          { value: 'skills', label: `Skills (${capabilitySkills.length})` },
        ]">
          <template #mcp>
            <t-checkbox-group v-if="capabilityMcp.length" v-model="selectedMcpIds" class="capability-list">
              <t-checkbox v-for="item in capabilityMcp" :key="item.id" :value="item.id">
                <span class="capability-item">
                  <strong>{{ item.name }}</strong>
                  <span v-if="item.description">{{ item.description }}</span>
                </span>
              </t-checkbox>
            </t-checkbox-group>
            <t-empty v-else :description="capabilityMcpComplete ? t('此账号没有可配置的 MCP / 插件') : t('MCP 清单暂未完整读取')" />
          </template>
          <template #skills>
            <t-checkbox-group v-if="capabilitySkills.length" v-model="selectedSkillIds" class="capability-list">
              <t-checkbox v-for="item in capabilitySkills" :key="item.id" :value="item.id">
                <span class="capability-item">
                  <strong>{{ item.name }}</strong>
                  <span v-if="item.description">{{ item.description }}</span>
                </span>
              </t-checkbox>
            </t-checkbox-group>
            <t-empty v-else :description="capabilitySkillsComplete ? t('此账号没有可配置的 Skills') : t('Skills 清单暂未完整读取')" />
          </template>
        </PanelTabs>
      </t-loading>
    </t-dialog>

    <t-dialog
      :visible="statisticsDialogVisible"
      :header="t('{0} 的对话统计', [statisticsUser.username || ''])"
      :confirm-btn="null"
      width="860px"
      @close="statisticsDialogVisible = false"
    >
      <t-loading :loading="statisticsLoading">
        <div class="statistics-toolbar">
          <t-select v-model="detailPeriod" :aria-label="t('统计周期')" @change="loadStatistics">
            <t-option value="total" :label="t('累计统计')" />
            <t-option value="day" :label="t('按日统计')" />
          </t-select>
          <t-date-picker v-if="detailPeriod === 'day'" v-model="detailDate" format="YYYY-MM-DD"
            value-type="YYYY-MM-DD" :aria-label="t('统计日期')" @change="loadStatistics" />
        </div>
        <p v-if="detailPeriod === 'day'" class="statistics-period-note">{{ t('按北京时间自然日统计；同一对话当天计一次') }}</p>
        <div class="statistics-summary">
          <div class="statistics-card">
            <span>{{ detailPeriod === 'day' ? t('当日活跃对话') : t('创建对话') }}</span>
            <strong>{{ statisticsData.conversation_count }} {{ t('条') }}</strong>
          </div>
          <div class="statistics-card">
            <span>{{ t('发送消息') }}</span>
            <strong>{{ statisticsData.message_count }} {{ t('条') }}</strong>
          </div>
        </div>

        <div class="statistics-section">
          <div class="statistics-section__title">{{ t('模型消息数') }}</div>
          <t-space v-if="modelStatisticsRows.length" break-line>
            <t-tag v-for="item in modelStatisticsRows" :key="item.model" variant="light">
              {{ item.model }}：{{ item.count }} {{ t('条') }}
            </t-tag>
          </t-space>
          <t-empty v-else :description="t('暂无模型消息统计')" />
        </div>

        <div class="statistics-section">
          <div class="statistics-section__head">
            <div class="statistics-section__title">{{ t('对话列表') }}</div>
            <t-popconfirm :content="t('确定重置该用户的全部对话统计吗？不会删除实际对话。')" @confirm="resetStatistics">
              <t-button size="small" theme="warning" variant="outline">{{ t('重置统计') }}</t-button>
            </t-popconfirm>
          </div>
          <t-alert
            v-if="!statisticsData.title_visible"
            theme="info"
            :message="t('该用户未允许管理员查看对话标题，以下仅显示官网对话路径中的 UUID。')"
          />
          <div v-if="statisticsData.conversations.length" class="conversation-stat-list">
            <div v-for="item in statisticsData.conversations" :key="item.conversation_id" class="conversation-stat-row">
              <div class="conversation-stat-title">{{ item.display_title }}</div>
              <div class="conversation-stat-meta">{{ item.message_count }} {{ t('条消息') }}</div>
            </div>
          </div>
          <t-empty v-else :description="t('暂无对话统计')" />
        </div>
      </t-loading>
    </t-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, reactive, onMounted, onBeforeUnmount, watch, h } from 'vue'
import { MessagePlugin } from 'tdesign-vue-next'
import type { TableSort } from 'tdesign-vue-next'
import dayjs from 'dayjs'
import request from '@/api/request'
import PanelTabs from '@/components/PanelTabs.vue'
import UnifiedModelLimits from './components/UnifiedModelLimits.vue'
import { useWorkspaceCopy } from '@/pages/account/workspace-copy'
import { useUserStore } from '@/store/user'
import { nextUserTableSort, statisticsDay, nextStatisticsDayDelay } from './components/user-statistics'

const { t, labels } = useWorkspaceCopy()

const loading = ref(false)
const submitLoading = ref(false)
const dialogVisible = ref(false)
const isEdit = ref(false)
const formRef = ref()
const tableData = ref<any[]>([])
const carOptions = ref<any[]>([])
const query = ref('')
const statusFilter = ref('')
const statisticsPeriod = ref<'total' | 'day'>('total')
const statisticsDate = ref(statisticsDay())
const dailyPreferenceKey = `mirror:user-statistics:${encodeURIComponent(useUserStore().username)}:daily-messages`
const dailyMessageCount = ref(false)
try { dailyMessageCount.value = localStorage.getItem(dailyPreferenceKey) === 'true' } catch { /* Storage can be disabled. */ }
let messageRolloverTimer: ReturnType<typeof setTimeout> | undefined
let displayedMessageDay = statisticsDay()
const detailPeriod = ref<'total' | 'day'>('total')
const detailDate = ref(statisticsDate.value)
const statisticsAvailable = ref(true)
const tableSort = ref<TableSort>({ sortBy: 'id', descending: true })
const expiryPresets = computed(() => Object.fromEntries(
  [30, 60, 90, 180, 365].map(days => [t('{0} 天', [days]), () => dayjs().add(days, 'day').toDate()]),
))
const addStatisticsPeriod = (params: URLSearchParams, period: 'total' | 'day', date: string) => {
  params.set('statistics_period', period)
  if (period === 'day') params.set('statistics_date', date || statisticsDate.value)
}
let listRequestVersion = 0
let statisticsRequestVersion = 0
const selectedRowKeys = ref<Array<number | string>>([])
const revokingUserId = ref<number | string | null>(null)
const capabilityDialogVisible = ref(false)
const capabilityLoading = ref(false)
const capabilitySaving = ref(false)
const capabilityTab = ref('mcp')
const capabilityAccountId = ref<number | null>(null)
const capabilityAccounts = ref<Array<{ id: number; label: string }>>([])
const capabilityMcp = ref<any[]>([])
const capabilitySkills = ref<any[]>([])
const selectedMcpIds = ref<string[]>([])
const selectedSkillIds = ref<string[]>([])
const capabilityInitialized = ref(false)
const capabilityLoaded = ref(false)
const capabilityErrors = ref<string[]>([])
const capabilityMcpComplete = ref(true)
const capabilitySkillsComplete = ref(true)
const capabilityUser = reactive({ id: 0, username: '' })
const modelDialogVisible = ref(false)
const modelUserId = ref<number>()
const modelMode = ref<'account' | 'total'>('account')
const showModelDialog = (row: any) => { modelUserId.value = Number(row.id); modelDialogVisible.value = true }
const showUnifiedLimits = () => { modelUserId.value = undefined; modelDialogVisible.value = true }
const statisticsDialogVisible = ref(false)
const statisticsLoading = ref(false)
const statisticsUser = reactive({ id: 0, username: '' })
const statisticsData = reactive({
  conversation_count: 0,
  message_count: 0,
  model_message_counts: {} as Record<string, number>,
  conversations: [] as Array<{
    conversation_id: string
    display_title: string
    message_count: number
  }>,
  title_visible: false,
})
const modelStatisticsRows = computed(() =>
  Object.entries(statisticsData.model_message_counts)
    .map(([model, count]) => ({ model, count: Number(count) || 0 }))
    .sort((a, b) => b.count - a.count),
)

const pagination = reactive({
  current: 1,
  pageSize: 10,
  total: 0
})

const columns = [
  { colKey: 'row-select', type: 'multiple', width: 46 },
  { colKey: 'id', sorter: true, title: 'ID', width: 80 },
  { colKey: 'username', sorter: true, title: '用户名' },
  { colKey: 'is_active', sorter: true, title: '状态', cell: 'is_active', width: 80 },
  { colKey: 'allow_multiple_sessions', sorter: true, title: '登录会话', cell: 'allow_multiple_sessions', width: 100 },
  { colKey: 'model_limit', sorter: true, title: '模型访问', cell: 'model_limit', width: 110 },
  { colKey: 'force_chat_mode', sorter: true, title: 'Work 模式', cell: 'force_chat_mode', width: 110 },
  { colKey: 'expired_date', title: () => sortableStatisticsTitle('expired_date', '过期日期'), cell: 'expired_date', width: 120 },
  { colKey: 'conversation_count', title: () => sortableStatisticsTitle('conversation_count', '对话数'), width: 90 },
  { colKey: 'message_count', title: () => sortableStatisticsTitle('message_count', dailyMessageCount.value && statisticsPeriod.value === 'total' ? '今日消息数' : '消息数'), width: 110 },
  { colKey: 'model_message_counts', sorter: true, title: '模型消息', cell: 'model_message_counts', width: 230 },
  { colKey: 'remark', sorter: true, title: '备注', ellipsis: true },
  { colKey: 'op', title: '操作', cell: 'op', width: 390 }
]

const formData = reactive({
  id: 0,
  username: '',
  password: '',
  is_active: true,
  is_admin: false,
  allow_multiple_sessions: false,
  allow_personal_automation: true,
  allow_sharing: true,
  isolated_session: true,
  mcp_isolation: true,
  skills_isolation: true,
  model_isolation: true,
  force_chat_mode: true,
  hide_chat_work_toggle: false,
  hide_library: false,
  hide_suggestions: false,
  expired_date: '',
  gptcar_list: [] as number[],
  model_limit: [] as string[],
  remark: '',
  daily_quota: 0,
  monthly_quota: 0
})

const handleForceChatModeChange = (value: unknown) => {
  if (value !== true) formData.hide_chat_work_toggle = false
}

const formRules = {
  username: [{ required: true, message: '请输入用户名' }]
}

onMounted(() => {
  void request('/0x/user/model-limit-mode').then(data => { if (data) modelMode.value = data.mode })
  fetchData()
  fetchCarOptions()
  document.addEventListener('visibilitychange', refreshDailyMessages)
  window.addEventListener('focus', refreshDailyMessages)
  scheduleMessageRollover()
})

onBeforeUnmount(() => {
  if (messageRolloverTimer) clearTimeout(messageRolloverTimer)
  document.removeEventListener('visibilitychange', refreshDailyMessages)
  window.removeEventListener('focus', refreshDailyMessages)
  listRequestVersion++
})

watch([dailyMessageCount, statisticsPeriod], scheduleMessageRollover)

function scheduleMessageRollover() {
  if (messageRolloverTimer) clearTimeout(messageRolloverTimer)
  if (!dailyMessageCount.value || statisticsPeriod.value !== 'total') return
  messageRolloverTimer = setTimeout(() => {
    void fetchData()
    scheduleMessageRollover()
  }, nextStatisticsDayDelay())
}

function refreshDailyMessages() {
  if (document.visibilityState !== 'visible') return
  if (dailyMessageCount.value && statisticsPeriod.value === 'total' && displayedMessageDay !== statisticsDay()) void fetchData()
  scheduleMessageRollover()
}

function onDailyMessageToggle() {
  try { localStorage.setItem(dailyPreferenceKey, String(dailyMessageCount.value)) } catch { /* Keep the current view usable without storage. */ }
  applyFilters()
}

function toggleDailyMessagesFromKeyboard() {
  if (statisticsPeriod.value === 'day') return
  dailyMessageCount.value = !dailyMessageCount.value
  onDailyMessageToggle()
}

function sortableStatisticsTitle(field: string, label: string) {
  const sort = Array.isArray(tableSort.value) ? tableSort.value[0] : tableSort.value
  const active = sort?.sortBy === field
  const next = nextUserTableSort(sort, field)
  const action = next.descending ? t('点击降序排序') : t('点击升序排序')
  return h('button', {
    type: 'button', class: 'statistics-sort-button', title: action,
    'aria-label': `${t(label)}，${action}`, 'aria-pressed': active,
    onClick: () => onSortChange(nextUserTableSort(tableSort.value, field)),
  }, [t(label), h('svg', { class: 'statistics-sort-arrows', width: 12, height: 16, viewBox: '0 0 12 16', fill: 'none', 'aria-hidden': 'true' }, [
    h('path', { d: 'M3 6L6 3L9 6', class: active && !sort?.descending ? 'active' : '' }),
    h('path', { d: 'M3 10L6 13L9 10', class: active && sort?.descending ? 'active' : '' }),
  ])])
}

const fetchData = async () => {
  const version = ++listRequestVersion
  loading.value = true
  const params = new URLSearchParams({ page: String(pagination.current), page_size: String(pagination.pageSize) })
  if (query.value.trim()) params.set('q', query.value.trim())
  if (statusFilter.value) params.set('status', statusFilter.value)
  addStatisticsPeriod(params, statisticsPeriod.value, statisticsDate.value)
  if (dailyMessageCount.value && statisticsPeriod.value === 'total') params.set('message_count_period', 'day')
  const sort = Array.isArray(tableSort.value) ? tableSort.value[0] : tableSort.value
  if (sort?.sortBy) params.set('ordering', `${sort.descending ? '-' : ''}${sort.sortBy}`)
  try {
    const data = await request(`/0x/user?${params.toString()}`)
    if (version !== listRequestVersion || !data) return
    tableData.value = data.results || []
    pagination.total = data.count || 0
    statisticsAvailable.value = data.statistics_available !== false
    displayedMessageDay = data.message_count_date || statisticsDay()
  } finally {
    if (version === listRequestVersion) loading.value = false
  }
}

const onSortChange = (sort: TableSort) => {
  tableSort.value = sort
  pagination.current = 1
  void fetchData()
}

const fetchCarOptions = async () => {
  const data = await request('/0x/chatgpt/car-enum')
  if (data) {
    carOptions.value = data.data || []
  }
}

const onPageChange = (pageInfo: any) => {
  pagination.current = pageInfo.current
  pagination.pageSize = pageInfo.pageSize
  fetchData()
}

const showAddDialog = () => {
  isEdit.value = false
  Object.assign(formData, {
    id: 0,
    username: '',
    password: '',
    is_active: true,
    is_admin: false,
    allow_multiple_sessions: false,
    allow_personal_automation: true,
    allow_sharing: true,
    isolated_session: true,
    mcp_isolation: true,
    skills_isolation: true,
    model_isolation: true,
    force_chat_mode: true,
    hide_chat_work_toggle: false,
    hide_library: false,
    hide_suggestions: false,
    expired_date: '',
    gptcar_list: [],
    model_limit: [],
    remark: '',
    daily_quota: 0,
    monthly_quota: 0
  })
  dialogVisible.value = true
}

const showEditDialog = (row: any) => {
  isEdit.value = true
  Object.assign(formData, {
    id: row.id,
    username: row.username,
    password: '',
    is_active: row.is_active,
    is_admin: row.is_admin === true,
    allow_multiple_sessions: row.is_admin !== true && row.allow_multiple_sessions === true,
    allow_personal_automation: row.allow_personal_automation ?? true,
    allow_sharing: row.allow_sharing ?? true,
    isolated_session: row.isolated_session ?? true,
    mcp_isolation: row.mcp_isolation ?? true,
    skills_isolation: row.skills_isolation ?? true,
    model_isolation: row.model_isolation ?? true,
    force_chat_mode: row.force_chat_mode ?? true,
    hide_chat_work_toggle: (row.force_chat_mode ?? true) && (row.hide_chat_work_toggle ?? false),
    hide_library: row.hide_library ?? false,
    hide_suggestions: row.hide_suggestions ?? false,
    expired_date: row.expired_date || '',
    gptcar_list: row.gptcar_list || [],
    model_limit: row.model_limit || [],
    remark: row.remark || '',
    daily_quota: Number(row.daily_quota || 0),
    monthly_quota: Number(row.monthly_quota || 0)
  })
  dialogVisible.value = true
}

const handleSubmit = async () => {
  const valid = await formRef.value?.validate()
  if (valid !== true) return

  submitLoading.value = true
  const url = '/0x/user'
  const method = 'POST'
  const payload = {
    username: formData.username,
    is_active: formData.is_active,
    allow_multiple_sessions: !formData.is_admin && formData.allow_multiple_sessions,
    allow_personal_automation: formData.is_admin || formData.allow_personal_automation,
    allow_sharing: formData.allow_sharing,
    isolated_session: formData.isolated_session,
    mcp_isolation: formData.mcp_isolation,
    skills_isolation: formData.skills_isolation,
    model_isolation: formData.model_isolation,
    force_chat_mode: formData.force_chat_mode,
    hide_chat_work_toggle: formData.force_chat_mode && formData.hide_chat_work_toggle,
    hide_library: formData.hide_library,
    hide_suggestions: formData.hide_suggestions,
    gptcar_list: formData.gptcar_list,
    model_limit: formData.model_limit,
    remark: formData.remark,
    expired_date: formData.expired_date || null,
    daily_quota: formData.daily_quota,
    monthly_quota: formData.monthly_quota
  }

  if (formData.password.trim()) {
    Object.assign(payload, { password: formData.password })
  }

  const data = await request(url, method, payload)
  submitLoading.value = false

  if (data) {
    MessagePlugin.success(isEdit.value ? t('更新成功') : t('添加成功'))
    dialogVisible.value = false
    fetchData()
  }
}

const handleDelete = async (row: any) => {
  const data = await request('/0x/user', 'DELETE', { username: row.username })
  if (data) {
    MessagePlugin.success(t('删除成功'))
    fetchData()
  }
}

const handleRevokeSessions = async (row: any) => {
  if (revokingUserId.value !== null) return
  revokingUserId.value = row.id
  try {
    const data = await request('/0x/user/revoke-sessions', 'POST', { user_id: row.id })
    if (data) {
      MessagePlugin.success(data.message || t('会话已撤销，用户将返回登录页面'))
    }
  } finally {
    revokingUserId.value = null
  }
}

const applyCapabilityData = (data: any) => {
  capabilityAccounts.value = data?.accounts || capabilityAccounts.value
  capabilityMcp.value = data?.mcp || []
  capabilitySkills.value = data?.skills || []
  selectedMcpIds.value = capabilityMcp.value.filter(item => item.enabled).map(item => item.id)
  selectedSkillIds.value = capabilitySkills.value.filter(item => item.enabled).map(item => item.id)
  capabilityInitialized.value = Boolean(data?.initialized)
  capabilityErrors.value = Array.isArray(data?.discovery_errors) ? data.discovery_errors : []
  capabilityMcpComplete.value = data?.mcp_complete !== false
  capabilitySkillsComplete.value = data?.skills_complete !== false
  capabilityLoaded.value = true
}

const loadCapabilities = async () => {
  if (!capabilityAccountId.value) return
  capabilityLoaded.value = false
  capabilityMcp.value = []
  capabilitySkills.value = []
  capabilityErrors.value = []
  capabilityLoading.value = true
  try {
    const data = await request(
      `/0x/user/${capabilityUser.id}/mcp-skills?account_id=${capabilityAccountId.value}`,
    )
    if (data) applyCapabilityData(data)
  } finally {
    capabilityLoading.value = false
  }
}

const showCapabilityDialog = async (row: any) => {
  capabilityUser.id = Number(row.id)
  capabilityUser.username = row.username
  capabilityAccountId.value = null
  capabilityAccounts.value = []
  capabilityMcp.value = []
  capabilitySkills.value = []
  capabilityDialogVisible.value = true
  capabilityLoading.value = true
  try {
    const data = await request(`/0x/user/${row.id}/mcp-skills`)
    if (!data) return
    applyCapabilityData(data)
    const configured = Number(data.selected_account_id || 0)
    capabilityAccountId.value = configured || (capabilityAccounts.value[0]?.id ?? null)
  } finally {
    capabilityLoading.value = false
  }
  if (capabilityAccountId.value) await loadCapabilities()
}

const saveCapabilities = async () => {
  if (!capabilityAccountId.value) return
  capabilitySaving.value = true
  try {
    const data = await request(`/0x/user/${capabilityUser.id}/mcp-skills`, 'POST', {
      account_id: capabilityAccountId.value,
      mcp_allowed_ids: selectedMcpIds.value,
      skills_allowed_ids: selectedSkillIds.value,
    })
    if (data) {
      MessagePlugin.success(data.message || t('MCP 与 Skills 权限已保存'))
      capabilityDialogVisible.value = false
    }
  } finally {
    capabilitySaving.value = false
  }
}

const loadStatistics = async () => {
  const version = ++statisticsRequestVersion
  const userId = statisticsUser.id
  const params = new URLSearchParams()
  addStatisticsPeriod(params, detailPeriod.value, detailDate.value)
  statisticsLoading.value = true
  try {
    const data = await request(`/0x/user/conversation-statistics/${userId}?${params}`)
    if (version !== statisticsRequestVersion || userId !== statisticsUser.id || !data) return
    Object.assign(statisticsData, {
      conversation_count: Number(data.conversation_count || 0),
      message_count: Number(data.message_count || 0),
      model_message_counts: data.model_message_counts || {},
      conversations: data.conversations || [],
      title_visible: Boolean(data.title_visible),
    })
  } finally {
    if (version === statisticsRequestVersion) statisticsLoading.value = false
  }
}

const showStatisticsDialog = async (row: any) => {
  statisticsUser.id = Number(row.id)
  statisticsUser.username = row.username
  detailPeriod.value = statisticsPeriod.value
  detailDate.value = statisticsDate.value
  Object.assign(statisticsData, { conversation_count: 0, message_count: 0, model_message_counts: {}, conversations: [], title_visible: false })
  statisticsDialogVisible.value = true
  await loadStatistics()
}

const resetStatistics = async () => {
  const data = await request(
    `/0x/user/conversation-statistics/${statisticsUser.id}`,
    'DELETE',
  )
  if (data) {
    MessagePlugin.success(data.message || t('对话统计已重置'))
    await loadStatistics()
    await fetchData()
  }
}

const applyFilters = () => {
  pagination.current = 1
  fetchData()
}

const batchAction = async (action: 'activate' | 'deactivate') => {
  const data = await request('/0x/user/batch', 'POST', {
    user_id_list: selectedRowKeys.value.map(Number),
    action
  })
  if (data) {
    selectedRowKeys.value = []
    MessagePlugin.success(data.message)
    fetchData()
  }
}
</script>

<style scoped>
.users-page :deep(.t-table th) { white-space: nowrap; }
.statistics-toolbar { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; margin-bottom: 16px; }
.statistics-toolbar :deep(.t-select__wrap) { width: 140px; }
.statistics-toolbar :deep(.t-date-picker) { width: 176px; }
.statistics-period-note { color: var(--app-text-muted); font-size: 12px; }
.daily-message-control { display: inline-flex; align-items: center; gap: 8px; font-size: 12px; color: var(--app-text); cursor: pointer; }
.users-page :deep(.statistics-sort-button) { display: inline-flex; align-items: center; gap: 6px; padding: 0; border: 0; background: transparent; color: inherit; font: inherit; font-weight: inherit; white-space: nowrap; cursor: pointer; }
.users-page :deep(.statistics-sort-button:focus-visible) { outline: 2px solid var(--app-action); outline-offset: 4px; border-radius: 2px; }
.users-page :deep(.statistics-sort-arrows) { flex: none; }
.users-page :deep(.statistics-sort-arrows path) { stroke: currentColor; stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; opacity: .35; }
.users-page :deep(.statistics-sort-arrows path.active) { opacity: 1; stroke-width: 2; }
.statistics-notice { margin-bottom: 16px; }

.text-gray {
  color: var(--app-text-muted);
}
.form-help {
  color: var(--app-text-muted);
  font-size: 12px;
  line-height: 1.6;
}

.library-settings {
  width: 100%;
}

.library-settings__status,
.library-settings__visibility {
  display: flex;
  align-items: center;
  gap: 12px;
}

.library-settings__visibility {
  margin-top: 12px;
  padding-left: 12px;
  border-left: 2px solid var(--app-border);
  color: var(--app-text);
  font-size: 13px;
}

.statistics-summary {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 20px;
}

.statistics-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 16px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  background: var(--app-surface-muted);
}

.statistics-card span,
.conversation-stat-meta {
  color: var(--app-text-muted);
  font-size: 13px;
}

.statistics-card strong {
  color: var(--app-text);
  font-size: 18px;
}

.statistics-section + .statistics-section {
  margin-top: 22px;
}

.statistics-section__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}

.statistics-section__title {
  margin-bottom: 10px;
  color: var(--app-text);
  font-size: 14px;
  font-weight: 600;
}

.statistics-section__head .statistics-section__title {
  margin-bottom: 0;
}

.conversation-stat-list {
  max-height: 320px;
  margin-top: 12px;
  overflow-y: auto;
  border: 1px solid var(--app-border);
  border-radius: 8px;
}

.conversation-stat-row {
  display: flex;
  gap: 16px;
  align-items: center;
  justify-content: space-between;
  padding: 10px 12px;
}

.conversation-stat-row + .conversation-stat-row {
  border-top: 1px solid var(--app-border);
}

.conversation-stat-title {
  min-width: 0;
  overflow: hidden;
  color: var(--app-text);
  font-size: 13px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

@media (max-width: 760px) {
  .statistics-summary {
    grid-template-columns: 1fr;
  }
}
.table-toolbar {
  display: grid;
  grid-template-columns: minmax(220px, 1fr) 160px auto auto auto;
  gap: 10px;
  margin-bottom: 16px;
}

.capability-toolbar {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(280px, 42%);
  gap: 20px;
  align-items: end;
  margin-bottom: 16px;
}

.capability-label {
  margin-bottom: 4px;
  color: var(--app-text);
  font-size: 14px;
  font-weight: 600;
}

.capability-tabs {
  margin-top: 12px;
}

.capability-list {
  display: grid;
  max-height: 380px;
  gap: 8px;
  overflow-y: auto;
  padding: 4px 2px;
}

.capability-item {
  display: inline-flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 0;
}

.capability-item strong {
  color: var(--app-text);
  font-size: 14px;
}

.capability-item span {
  color: var(--app-text-muted);
  font-size: 12px;
}

.model-policy-list {
  display: grid;
  max-height: 430px;
  gap: 8px;
  margin-top: 12px;
  overflow-y: auto;
}

.model-policy-row {
  display: grid;
  grid-template-columns: minmax(190px, 1fr) minmax(0, 3fr);
  gap: 24px;
  align-items: center;
  padding: 8px 12px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  background: var(--app-surface-muted);
}

.model-discovery-status { display: flex; align-items: center; justify-content: space-between; margin: 12px 0; color: var(--app-text-muted); }
.model-rate-fields {
  display: grid;
  grid-template-columns: minmax(330px, 1.45fr) repeat(2, minmax(180px, 1fr));
  gap: 16px;
}

.model-limit-field {
  display: inline-flex;
  gap: 8px;
  align-items: center;
  color: var(--app-text-muted);
  font-size: 12px;
}

.model-limit-field :deep(.t-input) {
  width: 112px;
}

@media (max-width: 760px) {
  .capability-toolbar {
    grid-template-columns: 1fr;
  }

  .model-policy-row {
    grid-template-columns: 1fr;
  }

  .model-rate-fields {
    grid-template-columns: 1fr;
  }
}
</style>

<style>
/* Keep the existing picker; place its native preset buttons between navigation and weekdays. */
.expiry-presets-popup .t-date-picker__panel { display: grid; grid-template-columns: minmax(0, 1fr); }
.expiry-presets-popup .t-date-picker__panel-content,
.expiry-presets-popup .t-date-picker__panel-date { display: contents; }
.expiry-presets-popup .t-date-picker__header { grid-row: 1; }
.expiry-presets-popup .t-date-picker__footer { grid-row: 2; border: 0; padding: 4px 12px 8px; }
.expiry-presets-popup .t-date-picker__table { grid-row: 3; }
.expiry-presets-popup .t-date-picker__presets { display: flex; gap: 4px; flex-wrap: wrap; }
.expiry-presets-popup .t-date-picker__presets .t-button { margin: 0; padding: 0 6px; font-size: 12px; }
</style>
