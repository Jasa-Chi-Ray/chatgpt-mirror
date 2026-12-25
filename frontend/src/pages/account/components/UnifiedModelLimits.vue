<template>
  <t-dialog :visible="visible" :header="t('统一限制 · 模型频率与限制')" width="1200px"
    :confirm-btn="{ content: t('保存当前用户'), loading: saving, disabled: loading || !current || (useUnifiedModels && !userReady) }"
    :cancel-btn="{ content: saving ? t('关闭窗口') : t('取消') }"
    @confirm="save(false)" @close="close">
    <t-loading :loading="loading">
      <div class="unified-limit-toolbar">
        <div>
          <div class="unified-limit-title">{{ t('用户') }} {{ current?.username || '—' }}</div>
          <p>{{ t('同一用户在全部上游账号之间共享次数，不同用户分别计数。') }}</p>
        </div>
        <t-select :value="selectedId" filterable :placeholder="t('选择用户')" :disabled="saving" :aria-label="t('选择用户')" @change="selectUser">
          <t-option v-for="user in users" :key="user.id" :value="user.id" :label="user.username" />
        </t-select>
      </div>
      <div class="inventory-progress">
        <span>{{ t('模型读取进度') }} {{ completed }} / {{ accounts.length }} · {{ t('同一上游账号只读取一次') }}</span>
        <t-button variant="text" :disabled="loading || saving || discovering || dirty" @click="discover">{{ t('重新读取全部模型') }}</t-button>
      </div>
      <t-alert v-if="failedAccounts.length" theme="warning" :message="t('部分账号模型读取失败，可先保存总次数；单模型规则需读取完整后保存。') + ' ' + failedAccounts.join('；')" />
      <template v-if="current">
        <section class="unified-limit-section" :aria-label="t('所有模型总限制')">
          <div class="unified-limit-section-title"><strong>{{ t('所有模型') }}</strong><t-tag variant="outline">{{ t('跨全部账号合计') }}</t-tag>
            <t-button size="small" variant="outline" :disabled="saving || loading" @click="save(true)">{{ t('仅保存总次数') }}</t-button>
          </div>
          <RequestLimitFields :value="overall" total :disabled="saving" />
        </section>
        <section class="unified-limit-section">
          <div class="unified-limit-section-title">
            <strong>{{ t('单模型限制') }}</strong>
            <t-switch v-model="useUnifiedModels" :disabled="saving || !current.account_ids.length" role="switch" :aria-label="t('使用统一单模型规则')" :aria-checked="useUnifiedModels" tabindex="0" @keydown.space.prevent="!saving && current.account_ids.length && (useUnifiedModels = !useUnifiedModels)" @keydown.enter.prevent="!saving && current.account_ids.length && (useUnifiedModels = !useUnifiedModels)" />
            <span class="unified-limit-note">{{ t('使用统一单模型规则') }}</span>
          </div>
          <p v-if="!useUnifiedModels" class="unified-limit-note">{{ t('当前保留旧版模型访问规则；所有模型总限制仍会独立生效。') }}</p>
          <t-alert v-if="useUnifiedModels && current.has_legacy_rules && !current.unified_models" theme="info"
            :message="t('保存后，该用户改用跨账号的单模型规则。原分账号规则保留，未结束的同周期模型计数会合并沿用。')" />
          <div class="model-search"><t-input v-model="query" clearable :placeholder="t('搜索模型名称或 ID')" /></div>
          <t-loading :loading="useUnifiedModels && !userReady && discovering">
            <div class="unified-model-list">
              <article v-for="model in filteredModels" :key="model.id" class="unified-model-row">
                <t-checkbox v-model="model.enabled" :disabled="!useUnifiedModels || saving || !userReady">
                  <span class="unified-model-name"><strong>{{ model.name || model.id }}</strong><code>{{ model.id }}</code></span>
                </t-checkbox>
                <RequestLimitFields :value="model" :disabled="!useUnifiedModels || !model.enabled || saving || !userReady" />
              </article>
              <t-empty v-if="!modelItems.length" :description="t('暂无模型，请确认用户已绑定上游账号并完成读取')" />
            </div>
          </t-loading>
        </section>
        <p class="unified-limit-note">{{ t('次数填 0 表示不加本项上限；第三方模型仍受“第三方模型添加”中的服务预算约束。各周期从首次请求起计算，小时、天、周和原有月限制同时生效。') }}</p>
        <p v-if="saving" class="unified-limit-note">{{ t('保存请求正在处理，关闭窗口不会取消本次保存。') }}</p>
      </template>
    </t-loading>
  </t-dialog>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { DialogPlugin, MessagePlugin } from 'tdesign-vue-next'
import request from '@/api/request'
import { useWorkspaceCopy } from '@/pages/account/workspace-copy'
import RequestLimitFields from './RequestLimitFields.vue'
import { defaultLimits, projectModelItems, limitSavePayload } from './unified-limit-editor'
import type { RequestLimits, ModelLimitItem, UnifiedUserState, Inventory } from './unified-limit-editor'

const props = defineProps<{ visible: boolean; userId?: number }>()
const emit = defineEmits(['update:visible', 'saved'])
const { t } = useWorkspaceCopy()
const users = ref<UnifiedUserState[]>([])
const accounts = ref<Array<{ id: number; label: string; user_id: number }>>([])
const inventories = ref<Record<number, Inventory>>({})
const failed = ref<number[]>([])
const loading = ref(false), saving = ref(false), discovering = ref(false)
const completed = ref(0), selectedId = ref<number>(), query = ref(''), useUnifiedModels = ref(false)
const current = computed(() => users.value.find(user => user.id === selectedId.value))
const overall = ref<RequestLimits>(defaultLimits()), modelItems = ref<ModelLimitItem[]>([]), baseline = ref('')
const serialized = () => JSON.stringify([overall.value, useUnifiedModels.value, modelItems.value])
const dirty = computed(() => baseline.value !== serialized())
const userReady = computed(() => Boolean(current.value) && current.value!.account_ids.every(id => Boolean(inventories.value[id])))
const failedAccounts = computed(() => accounts.value.filter(account => failed.value.includes(account.id)).map(account => account.label))
const filteredModels = computed(() => modelItems.value.filter(model => `${model.id} ${model.name}`.toLowerCase().includes(query.value.trim().toLowerCase())))
let generation = 0

function rebuildModels(preserve = false) {
  const user = current.value
  if (!user) return
  modelItems.value = projectModelItems(user, inventories.value, preserve ? modelItems.value : [])
}
function updateInventoryProjection() {
  if (!userReady.value) return
  const wasDirty = dirty.value
  rebuildModels(wasDirty)
  if (!wasDirty) baseline.value = serialized()
}
function applyUser(id: number) {
  selectedId.value = id
  overall.value = defaultLimits(current.value?.overall)
  useUnifiedModels.value = Boolean(current.value?.unified_models || (current.value?.account_ids.length && !current.value.has_legacy_rules))
  query.value = ''
  rebuildModels()
  baseline.value = serialized()
}
function discardThen(action: () => void) {
  if (!dirty.value) return action()
  const dialog = DialogPlugin.confirm({ header: t('放弃未保存的修改？'), body: t('当前用户的修改尚未保存。'), onConfirm: () => { dialog.destroy(); action() } })
}
function selectUser(id: any) { if (Number(id) !== selectedId.value) discardThen(() => applyUser(Number(id))) }
function close() {
  const hide = () => { generation++; emit('update:visible', false) }
  if (saving.value) hide()
  else discardThen(hide)
}
async function discover() {
  const version = ++generation
  discovering.value = true; completed.value = 0; failed.value = []; inventories.value = {}
  for (let index = 0; index < accounts.value.length; index += 2) {
    if (version !== generation) return
    await Promise.all(accounts.value.slice(index, index + 2).map(async (account, slot) => {
      if (slot) await new Promise(resolve => setTimeout(resolve, 350 + Math.random() * 200))
      if (version !== generation) return
      try {
        const data = await request(`/0x/user/unified-model-limits/inventory/${account.id}?user_id=${account.user_id}`)
        if (version !== generation) return
        if (data?.inventory_token) inventories.value[account.id] = data
        else failed.value.push(account.id)
      } catch { if (version === generation) failed.value.push(account.id) }
      if (version === generation) { updateInventoryProjection(); completed.value++ }
    }))
    // Keep large inventories below the existing 120/minute administrator limit.
    if (index + 2 < accounts.value.length) await new Promise(resolve => setTimeout(resolve, 1000))
  }
  if (version !== generation) return
  discovering.value = false
  updateInventoryProjection()
}
async function save(overallOnly = false) {
  const user = current.value
  if (!user || saving.value || loading.value || (!overallOnly && useUnifiedModels.value && !userReady.value)) return
  const version = generation
  let payload
  try { payload = limitSavePayload(user, overall.value, modelItems.value, inventories.value, useUnifiedModels.value, overallOnly) }
  catch (error) { MessagePlugin.warning(t((error as Error).message)); return }
  saving.value = true
  try {
    const data = await request(`/0x/user/${user.id}/unified-model-limits`, 'POST', payload)
    if (data) {
      emit('saved')
      if (!props.visible || version !== generation || selectedId.value !== user.id) return
      const previousBaseline = baseline.value ? JSON.parse(baseline.value) : null
      const keepDraft = overallOnly && previousBaseline && JSON.stringify(previousBaseline.slice(1)) !== JSON.stringify([useUnifiedModels.value, modelItems.value])
      const draftModels = modelItems.value, draftEnabled = useUnifiedModels.value
      users.value = users.value.map(item => item.id === user.id ? data : item)
      applyUser(user.id)
      if (keepDraft) { modelItems.value = draftModels; useUnifiedModels.value = draftEnabled }
      MessagePlugin.success(data.message || t('统一限制已保存'))
    }
  } finally { saving.value = false }
}
watch(() => props.visible, async visible => {
  if (!visible) { generation++; return }
  const version = ++generation
  loading.value = true
  discovering.value = false; users.value = []; accounts.value = []; inventories.value = {}; selectedId.value = undefined
  completed.value = 0; failed.value = []
  modelItems.value = []; overall.value = defaultLimits(); useUnifiedModels.value = false; baseline.value = serialized()
  try {
    const data = await request('/0x/user/unified-model-limits')
    if (version !== generation || !data) return
    users.value = data.users || []; accounts.value = data.accounts || []; inventories.value = {}
    const selected = users.value.some(user => user.id === props.userId) ? props.userId : users.value.find(user => user.account_ids.length)?.id || users.value[0]?.id
    if (selected) applyUser(selected)
  } finally { if (version === generation) loading.value = false }
  if (version === generation) void discover()
})
</script>

<style scoped>
.unified-limit-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 20px; margin-bottom: 16px; }
.unified-limit-toolbar :deep(.t-select__wrap) { width: 240px; flex: none; }
.unified-limit-title { font-weight: 600; font-size: 17px; }
.unified-limit-toolbar p, .unified-limit-note { font-size: 12px; color: var(--td-text-color-secondary); line-height: 1.7; }
.inventory-progress { display: flex; justify-content: space-between; gap: 12px; align-items: center; font-size: 12px; color: var(--td-text-color-secondary); margin-bottom: 16px; }
.unified-limit-section { border: 1px solid var(--td-component-border); border-radius: var(--td-radius-medium); padding: 18px; margin-top: 16px; }
.unified-limit-section-title { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; margin-bottom: 16px; }
.model-search { margin: 16px 0 8px; max-width: 360px; }
.unified-model-list { max-height: 46vh; overflow-y: auto; }
.unified-model-row { padding: 16px 0; border-bottom: 1px solid var(--td-component-border); }
.unified-model-row:last-child { border-bottom: 0; }
.unified-model-name { display: flex; flex-wrap: wrap; gap: 6px 12px; align-items: center; margin-bottom: 12px; }
.unified-model-name code { font-size: 12px; color: var(--td-text-color-secondary); }
@media (max-width: 700px) { .unified-limit-toolbar { align-items: stretch; flex-direction: column; } .unified-limit-toolbar :deep(.t-select__wrap) { width: 100%; } .unified-limit-section { padding: 12px; } .inventory-progress { flex-wrap: wrap; } }
</style>
