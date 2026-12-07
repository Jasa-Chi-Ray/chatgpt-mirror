<template>
  <div class="workspace-page shares-page">
    <t-card :bordered="false">
      <div class="share-heading"><div><h2>我的分享</h2><p>管理自己发布的官网分享。访客无需登录镜像账号即可阅读，正文、图片和附件由官网分享页面提供。</p></div><t-button variant="outline" :loading="loading" @click="load">刷新</t-button></div>
      <t-alert v-if="!canCreate" class="share-policy-note" theme="info" :message="disabledReason" />
      <t-table :data="items" :columns="columns" row-key="id" :loading="loading" :empty="canCreate ? '还没有分享。在对话页面点击分享即可创建。' : '还没有分享记录。'">
        <template #title="{ row }"><strong>{{ row.title }}</strong><div class="share-muted">{{ row.provider === 'official' ? '官网分享' : `早期副本 · ${row.asset_count} 个文件` }}</div></template>
        <template #created_at="{ row }">{{ format(row.created_at) }}</template>
        <template #expires_at="{ row }">{{ format(row.expires_at) }}</template>
        <template #status="{ row }"><t-tag :theme="row.revoked || row.expired ? 'default' : 'success'" variant="light">{{ row.withdrawal_pending ? '官网撤销中' : row.revoked ? '已撤销' : row.expired ? '已到期' : '有效' }}</t-tag></template>
        <template #actions="{ row }"><div class="share-actions"><template v-if="!row.revoked"><t-button variant="text" :disabled="row.expired" @click="copy(row)">复制链接</t-button><t-button variant="text" :disabled="row.expired" @click="edit(row)">调整时间</t-button><t-button variant="text" theme="danger" @click="selected = row; mode = 'revoke'">撤销</t-button></template><t-button v-else variant="text" theme="danger" @click="selected = row; mode = 'delete'">删除记录</t-button></div></template>
      </t-table>
      <p class="share-muted">有效期最长为创建后 120 天。已到期或撤销的链接不能恢复，需要重新创建。撤销后可删除记录，原对话不受影响。</p>
    </t-card>
    <t-dialog :visible="!!selected" :header="currentAction.title" :confirm-btn="{ content: currentAction.confirm, loading: busy, theme: mode === 'edit' ? 'primary' : 'danger' }" @confirm="save" @close="closeDialog">
      <template v-if="mode === 'edit'"><label class="share-date">到期时间<input v-model="expires" type="datetime-local" step="1" :min="minimum" :max="maximum"></label><p class="share-muted">最晚可设置到 {{ selected ? format(selected.max_expires_at) : '' }}。日期按当前设备时区显示。</p></template>
      <p v-else-if="mode === 'revoke'">撤销“{{ selected?.title }}”后，所有访客将无法继续打开链接或下载附件。此操作不能恢复。</p>
      <p v-else>删除“{{ selected?.title }}”的分享记录后，它将从列表中移除，原对话不会被删除。此操作不能恢复。</p>
    </t-dialog>
  </div>
</template>
<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { MessagePlugin } from 'tdesign-vue-next'
import request from '@/api/request'
interface Share { id: string; title: string; created_at: string; expires_at: string; max_expires_at: string; revoked: boolean; expired: boolean; share_path: string; asset_count: number; provider: string; withdrawal_pending: boolean }
type Mode = 'edit' | 'revoke' | 'delete'
const items = ref<Share[]>([]), loading = ref(false), busy = ref(false), selected = ref<Share | null>(null), mode = ref<Mode>('edit'), expires = ref(''), minTtl = ref(600)
const canCreate = ref(true), disabledReason = ref('管理员已关闭创建分享链接；已有分享仍可查看、撤销和删除')
const actions = {
  edit: { title: '调整分享到期时间', confirm: '保存', success: '到期时间已更新', method: 'PATCH', suffix: '' },
  revoke: { title: '撤销分享', confirm: '确认撤销', success: '分享已撤销', method: 'DELETE', suffix: '' },
  delete: { title: '删除分享记录', confirm: '确认删除', success: '分享记录已删除', method: 'DELETE', suffix: '/record' },
}
const currentAction = computed(() => actions[mode.value])
const columns = [{ colKey:'title',title:'对话',minWidth:180 },{colKey:'created_at',title:'创建时间',minWidth:175},{colKey:'expires_at',title:'到期时间',minWidth:175},{colKey:'status',title:'状态',width:90},{colKey:'actions',title:'操作',width:280}]
const format = (value: string) => new Date(value).toLocaleString()
const localDate = (value: string | number) => { const d = new Date(value); return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0,19) }
const minimum = computed(() => localDate(Date.now() + minTtl.value * 1000))
const maximum = computed(() => selected.value ? localDate(selected.value.max_expires_at) : undefined)
async function load() { loading.value = true; try { const data = await request('/0x/user/shares'); if (data) {items.value = data.results; minTtl.value = data.min_ttl_seconds; canCreate.value = data.can_create !== false; disabledReason.value = data.creation_disabled_reason || disabledReason.value} } finally {loading.value = false} }
async function copy(row: Share) {try {await navigator.clipboard.writeText(location.origin + row.share_path); MessagePlugin.success('链接已复制')} catch {MessagePlugin.warning('当前浏览器无法复制，请使用 HTTPS 或本机地址')} }
function edit(row: Share) {selected.value = row; expires.value = localDate(row.expires_at); mode.value = 'edit'}
function closeDialog() { if (!busy.value) selected.value = null }
async function save() {
  if (!selected.value || busy.value) return
  const row = selected.value, action = currentAction.value
  let payload
  if (mode.value === 'edit') {const date = new Date(expires.value); if (!Number.isFinite(date.getTime())) {MessagePlugin.warning('请选择到期时间'); return} payload = {expires_at:date.toISOString()} }
  busy.value = true
  try {const data = await request('/0x/user/shares/' + row.id + action.suffix, action.method,payload); if (data) {selected.value = null; MessagePlugin.success(action.success); await load()} } finally {busy.value = false}
}
onMounted(load)
</script>
<style scoped>
.share-heading{display:flex;gap:20px;align-items:flex-start;justify-content:space-between;margin-bottom:24px}.share-heading h2{font-size:22px;margin:0 0 10px}.share-heading p,.share-muted{color:var(--td-text-color-secondary);font-size:13px;line-height:1.8}.share-actions{display:flex;flex-wrap:wrap}.share-date{display:grid;gap:12px}.share-date input{background:var(--td-bg-color-container);color:var(--td-text-color-primary);border:1px solid var(--td-border-level-2-color);border-radius:8px;padding:12px;font:inherit}.shares-page{overflow:auto}
</style>
