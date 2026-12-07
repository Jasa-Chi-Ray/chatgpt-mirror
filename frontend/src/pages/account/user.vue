<template>
  <div class="workspace-page data-page users-page">
    <t-card :title="t('用户')" :subtitle="t('管理可访问系统的用户、账号池和模型权限')" :bordered="false">
      <template #actions>
        <t-button theme="primary" @click="showAddDialog">
          <template #icon><t-icon name="add" /></template>
          {{ t('添加用户') }}
        </t-button>
      </template>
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
            {{ row.model_isolation !== false ? t(modelMode === 'total' ? '总限制' : '分账号限制') : t('不隔离') }}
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
        <t-form-item :label="t('模型隔离')" name="model_isolation">
          <t-switch v-model="formData.model_isolation" />
          <template #help>
            <span class="form-help">{{ t('仅限制普通 Chat 模型；Work 模型不参与隔离和频率限制') }}</span>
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

    <t-dialog
      :visible="modelDialogVisible"
      :header="t('{0} 的模型频率与限制', [modelUser.username || ''])"
      :confirm-btn="{ loading: modelSaving, disabled: modelLoading || !modelInventoryReady || (modelMode === 'account' && !modelAccountId) }"
      width="1120px"
      @confirm="saveModelPolicy"
      @close="closeModelDialog"
    >
      <div class="capability-toolbar">
        <div>
          <div class="capability-label">{{ modelMode === 'total' ? t('总限制 · 按镜像用户汇总') : t('分账号限制') }}</div>
          <div class="form-help">{{ modelMode === 'total' ? t('分批交错读取全部绑定账号的模型，同一模型 ID 共用一份次数；切换账号不会重置额度。') : t('模型清单由选定账号实时返回，次数按上游账号分别计算。') }} {{ t('各周期从首次发送起计算，次数填 0 表示不限频。') }}</div>
        </div>
        <t-select
          v-if="modelMode === 'account'"
          v-model="modelAccountId"
          :loading="modelLoading"
          :placeholder="t('请选择一个绑定账号')"
          @change="loadModelPolicy"
        >
          <t-option
            v-for="account in modelAccounts"
            :key="account.id"
            :value="account.id"
            :label="account.label"
          />
        </t-select>
      </div>
      <div v-if="modelMode === 'total'" class="model-discovery-status">
        <span>{{ t('模型读取进度') }} {{ modelProgress }} / {{ modelAccounts.length }}</span>
        <t-button variant="text" :disabled="modelLoading" @click="loadTotalModels">{{ t('重新读取全部模型') }}</t-button>
      </div>
      <t-alert v-if="modelReadErrors.length" theme="warning" :message="t('部分账号模型读取失败，原规则未修改。请重新读取后保存。') + ' ' + modelReadErrors.join('；')" />
      <t-alert
        v-if="modelInventoryReady && !modelInitialized"
        theme="info"
        :message="t('首次配置时当前普通模型默认全部开启；以后官网新增模型默认关闭。Work 模型不受此策略影响。')"
      />
      <t-loading :loading="modelLoading">
        <div v-if="modelItems.length" class="model-policy-list">
          <div v-for="item in modelItems" :key="item.id" class="model-policy-row">
            <t-checkbox v-model="item.enabled">
              <span class="capability-item">
                <strong>{{ item.name || item.id }}</strong>
                <span>{{ item.id }}</span>
              </span>
            </t-checkbox>
            <div class="model-rate-fields">
              <label class="model-limit-field">
                <span>{{ t('每') }}</span>
                <t-input v-model="item.hour_window_hours" type="number" :min="1" :max="8760" :disabled="!item.enabled" />
                <span>{{ t('小时') }}</span>
                <t-input v-model="item.hour_limit" type="number" :min="0" :max="100000" :disabled="!item.enabled" />
                <span>{{ t('次') }}</span>
              </label>
              <label class="model-limit-field">
                <span>{{ t('每周') }}</span>
                <t-input v-model="item.week_limit" type="number" :min="0" :max="100000" :disabled="!item.enabled" />
                <span>{{ t('次') }}</span>
              </label>
              <label class="model-limit-field">
                <span>{{ t('每月') }}</span>
                <t-input v-model="item.month_limit" type="number" :min="0" :max="100000" :disabled="!item.enabled" />
                <span>{{ t('次') }}</span>
              </label>
            </div>
          </div>
        </div>
        <t-empty v-else :description="t('此账号没有可配置的普通模型')" />
      </t-loading>
    </t-dialog>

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
        <div class="statistics-summary">
          <div class="statistics-card">
            <span>{{ t('创建对话') }}</span>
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
import { computed, ref, reactive, onMounted } from 'vue'
import { MessagePlugin } from 'tdesign-vue-next'
import request from '@/api/request'
import PanelTabs from '@/components/PanelTabs.vue'
import { useWorkspaceCopy } from '@/pages/account/workspace-copy'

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
const modelLoading = ref(false)
const modelSaving = ref(false)
const modelAccountId = ref<number | null>(null)
const modelMode = ref<'account' | 'total'>('account')
const modelRevision = ref('')
const modelProgress = ref(0)
const modelReadErrors = ref<string[]>([])
const modelInventoryReady = ref(false)
const modelInventoryTokens = ref<string[]>([])
let modelReadGeneration = 0
const closeModelDialog = () => { modelReadGeneration++; modelDialogVisible.value = false }
const modelAccounts = ref<Array<{ id: number; label: string }>>([])
const modelItems = ref<Array<{
  id: string
  name: string
  description?: string
  enabled: boolean
  hour_window_hours: number
  hour_limit: number
  week_limit: number
  month_limit: number
}>>([])
const modelInitialized = ref(false)
const modelUser = reactive({ id: 0, username: '' })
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
  { colKey: 'id', title: 'ID', width: 80 },
  { colKey: 'username', title: '用户名' },
  { colKey: 'is_active', title: '状态', cell: 'is_active', width: 80 },
  { colKey: 'allow_multiple_sessions', title: '登录会话', cell: 'allow_multiple_sessions', width: 100 },
  { colKey: 'model_limit', title: '普通模型', cell: 'model_limit', width: 110 },
  { colKey: 'force_chat_mode', title: 'Work 模式', cell: 'force_chat_mode', width: 110 },
  { colKey: 'expired_date', title: '过期日期', cell: 'expired_date', width: 120 },
  { colKey: 'conversation_count', title: '对话数', width: 90 },
  { colKey: 'message_count', title: '消息数', width: 90 },
  { colKey: 'model_message_counts', title: '模型消息', cell: 'model_message_counts', width: 230 },
  { colKey: 'remark', title: '备注', ellipsis: true },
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
})

const fetchData = async () => {
  loading.value = true
  const params = new URLSearchParams({
    page: String(pagination.current),
    page_size: String(pagination.pageSize)
  })
  if (query.value.trim()) params.set('q', query.value.trim())
  if (statusFilter.value) params.set('status', statusFilter.value)
  const data = await request(`/0x/user?${params.toString()}`)
  loading.value = false
  
  if (data) {
    tableData.value = data.results || []
    pagination.total = data.count || 0
  }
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

const applyModelPolicyData = (data: any) => {
  modelAccounts.value = data?.accounts || modelAccounts.value
  modelItems.value = (data?.models || []).map((item: any) => ({
    ...item,
    enabled: Boolean(item.enabled),
    hour_window_hours: Math.max(1, Number(item.hour_window_hours || 1)),
    hour_limit: Math.max(0, Number(item.hour_limit || item.hourly_limit || 0)),
    week_limit: Math.max(0, Number(item.week_limit || 0)),
    month_limit: Math.max(0, Number(item.month_limit || 0)),
  }))
  modelInitialized.value = Boolean(data?.initialized)
}

const loadModelPolicy = async () => {
  if (!modelAccountId.value) return
  const generation = ++modelReadGeneration
  modelInventoryReady.value = false
  modelLoading.value = true
  try {
    const data = await request(`/0x/user/${modelUser.id}/model-policy?account_id=${modelAccountId.value}&revision=${modelRevision.value}`)
    if (generation !== modelReadGeneration) return
    if (data && data.mode === modelMode.value && data.revision === modelRevision.value) {
      applyModelPolicyData(data)
      modelInventoryReady.value = true
    }
  } finally {
    if (generation === modelReadGeneration) modelLoading.value = false
  }
}

const loadTotalModels = async () => {
  const generation = ++modelReadGeneration
  const userId = modelUser.id
  const revision = modelRevision.value
  modelLoading.value = true
  modelInventoryReady.value = false
  modelReadErrors.value = []
  modelProgress.value = 0
  modelInventoryTokens.value = []
  modelItems.value = []
  const merged = new Map<string, any>()
  const accounts = [...modelAccounts.value]
  // Two requests per batch, with staggered starts; never fan out over every account.
  for (let index = 0; index < accounts.length; index += 2) {
    if (generation !== modelReadGeneration) return
    await Promise.all(accounts.slice(index, index + 2).map(async (account, slot) => {
      if (slot) await new Promise(resolve => setTimeout(resolve, 350 + Math.random() * 200))
      if (generation !== modelReadGeneration) return
      const data = await request(`/0x/user/${userId}/model-policy?account_id=${account.id}&revision=${revision}`)
      if (generation !== modelReadGeneration) return
      if (!data || data.mode !== 'total' || data.revision !== revision || !data.inventory_token) {
        modelReadErrors.value.push(account.label)
      } else {
        modelInventoryTokens.value.push(data.inventory_token)
        for (const item of data.models || []) if (!merged.has(item.id)) merged.set(item.id, item)
        applyModelPolicyData({ ...data, models: [...merged.values()] })
      }
      modelProgress.value++
    }))
    if (index + 2 < accounts.length) await new Promise(resolve => setTimeout(resolve, 250))
  }
  if (generation !== modelReadGeneration) return
  modelInventoryReady.value = accounts.length > 0 && modelReadErrors.value.length === 0
  modelLoading.value = false
}

const showModelDialog = async (row: any) => {
  const generation = ++modelReadGeneration
  modelUser.id = Number(row.id)
  modelUser.username = row.username
  modelAccountId.value = null
  modelAccounts.value = []
  modelItems.value = []
  modelInventoryReady.value = false
  modelReadErrors.value = []
  modelDialogVisible.value = true
  modelLoading.value = true
  const data = await request(`/0x/user/${row.id}/model-policy`)
  if (generation !== modelReadGeneration) return
  modelLoading.value = false
  if (!data) return
  modelMode.value = data.mode || 'account'
  modelRevision.value = data.revision
  applyModelPolicyData(data)
  if (modelMode.value === 'total') await loadTotalModels()
  else {
    modelAccountId.value = modelAccounts.value[0]?.id ?? null
    if (modelAccountId.value) await loadModelPolicy()
  }
}

const saveModelPolicy = async () => {
  if (!modelInventoryReady.value || modelLoading.value) return
  modelSaving.value = true
  try {
    const enabled = modelItems.value.filter(item => item.enabled)
    const data = await request(`/0x/user/${modelUser.id}/model-policy`, 'POST', {
      ...(modelMode.value === 'account' ? { account_id: modelAccountId.value } : {}),
      mode: modelMode.value,
      revision: modelRevision.value,
      inventory_tokens: modelInventoryTokens.value,
      model_allowed_ids: enabled.map(item => item.id),
      model_rate_limits: Object.fromEntries(enabled.map(item => [item.id, {
        hour_window_hours: Math.max(1, Number(item.hour_window_hours || 1)),
        hour_limit: Math.max(0, Number(item.hour_limit || 0)),
        week_limit: Math.max(0, Number(item.week_limit || 0)),
        month_limit: Math.max(0, Number(item.month_limit || 0)),
      }])),
    })
    if (data) {
      MessagePlugin.success(data.message || t('普通模型权限与频率限制已保存'))
      closeModelDialog()
      await fetchData()
    }
  } finally {
    modelSaving.value = false
  }
}

const loadStatistics = async () => {
  statisticsLoading.value = true
  const data = await request(`/0x/user/conversation-statistics/${statisticsUser.id}`)
  statisticsLoading.value = false
  if (!data) return
  Object.assign(statisticsData, {
    conversation_count: Number(data.conversation_count || 0),
    message_count: Number(data.message_count || 0),
    model_message_counts: data.model_message_counts || {},
    conversations: data.conversations || [],
    title_visible: Boolean(data.title_visible),
  })
}

const showStatisticsDialog = async (row: any) => {
  statisticsUser.id = Number(row.id)
  statisticsUser.username = row.username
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
