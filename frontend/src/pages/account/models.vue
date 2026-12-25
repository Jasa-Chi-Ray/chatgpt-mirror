<template>
  <div class="workspace-page data-page models-page">
    <t-card :bordered="false">
      <template #title><span class="provider-heading"><t-icon name="layers" aria-hidden="true" />{{ t('第三方模型添加') }}</span></template>
      <template #actions><t-button theme="primary" :disabled="!canEdit || loading" @click="edit()"><template #icon><t-icon name="add" /></template>{{ t('添加模型服务') }}</t-button></template>
      <p class="provider-intro">{{ t('在官网聊天界面选择第三方模型。每次请求同时检查用户总次数、单模型次数和下方的服务用量上限，切换上游账号不会重置额度。') }}</p>
      <t-table :data="providers" :columns="labels(columns)" :loading="loading" row-key="id">
        <template #model="{ row }"><div>{{ row.name }}</div><small>{{ row.model }} · api:{{ row.id }}</small></template>
        <template #protocol="{ row }">{{ protocolLabel(row.protocol) }}</template>
        <template #enabled="{ row }"><t-tag :theme="row.enabled ? 'default' : 'warning'" variant="light">{{ t(row.enabled ? '已启用' : '已停用') }}</t-tag></template>
        <template #budget="{ row }"><div>{{ t('单用户每日') }} {{ row.user_limits.day_limit || '—' }}</div><small>{{ t('全站每日') }} {{ row.site_daily_limit }} · {{ t('单次输出') }} {{ row.max_tokens }} tokens</small></template>
        <template #key="{ row }">{{ t(row.auth === 'none' ? '无需密钥' : row.key_configured ? '已配置' : '未配置') }}</template>
        <template #op="{ row }"><t-space><t-link :disabled="!canEdit" @click="edit(row)">{{ t('编辑') }}</t-link><t-popconfirm :content="t('移除此模型服务？已有对话和用量记录会保留。')" @confirm="remove(row)"><t-link :disabled="!canEdit" theme="danger">{{ t('移除') }}</t-link></t-popconfirm></t-space></template>
        <template #empty>{{ t('还没有模型服务。添加后即可在聊天模型列表和用户用量限额中配置。') }}</template>
      </t-table>
      <p class="provider-intro">{{ t('用户的总次数和指定模型次数请在“用户 → 模型频率与限制”设置。服务上限是额外成本控制，不会覆盖已有用户规则。') }}</p>
    </t-card>
    <t-dialog v-model:visible="dialogVisible" :header="t(editing ? '编辑模型服务' : '添加模型服务')" width="min(880px, 94vw)" :confirm-btn="{ loading: saving, content: t('保存') }" @confirm="submit">
      <div class="provider-form-scroll">
      <t-form :data="draft" label-width="116px">
        <t-form-item :label="t('服务 ID')"><t-input v-model="draft.id" :disabled="editing" placeholder="deepseek" /><template #help>{{ t('小写字母、数字、短横线或下划线；保存后保持不变，用于连续累计用量。') }}</template></t-form-item>
        <t-form-item :label="t('显示名称')"><t-input v-model="draft.name" placeholder="DeepSeek" /></t-form-item>
        <t-form-item :label="t('API 端点')"><t-input v-model="draft.endpoint" placeholder="https://api.deepseek.com/chat/completions" /><template #help>{{ t('填写完整 HTTPS 请求地址，端点中不要包含密钥。') }}</template></t-form-item>
        <t-form-item :label="t('协议格式')"><t-select v-model="draft.protocol" :options="protocolOptions" /></t-form-item>
        <t-form-item :label="t('请求模型 ID')"><t-input v-model="draft.model" placeholder="deepseek-flash" /></t-form-item>
        <t-form-item :label="t('认证方式')"><t-select v-model="draft.auth" :options="authOptions" /></t-form-item>
        <t-form-item v-if="draft.auth !== 'none'" label="API Key"><t-input v-model="draft.api_key" type="password" autocomplete="new-password" :placeholder="t(draft.key_configured ? '已配置；留空保留，修改端点后须重新填写' : '填写 API Key')" /><template #help>{{ t('密钥加密保存在服务器，读取配置时不会返回密钥。') }}</template></t-form-item>
        <t-form-item v-if="draft.auth === 'custom'" :label="t('认证头')"><t-input v-model="draft.auth_header" placeholder="X-API-Key" /><t-input v-model="draft.auth_prefix" :placeholder="t('前缀（可留空）')" /></t-form-item>
        <t-form-item :label="t('单次输出预算')"><t-input v-model="draft.max_tokens" type="number" :min="64" :max="8192" suffix="tokens" /></t-form-item>
        <t-form-item :label="t('单用户服务上限')"><RequestLimitFields :value="draft.user_limits" /><template #help>{{ t('至少设置一个大于 0 的次数；用户自己的总次数与单模型规则仍同时生效。') }}</template></t-form-item>
        <t-form-item :label="t('全站每日上限')"><t-input v-model="draft.site_daily_limit" type="number" :min="1" :max="100000" /><template #help>{{ t('所有镜像用户共享的该服务每日请求预算，防止 API 成本失控。') }}</template></t-form-item>
        <t-form-item :label="t('允许用户')"><t-select v-model="draft.allowed_user_ids" multiple filterable clearable :options="userOptions" /><template #help>{{ t('留空表示所有有效用户；已配置单模型允许列表的用户仍需单独允许此模型。') }}</template></t-form-item>
        <t-form-item :label="t('启用')"><t-switch v-model="draft.enabled" /></t-form-item>
        <details class="provider-advanced"><summary>{{ t('高级参数与自定义协议') }}</summary>
          <t-form-item :label="t('附加 JSON 参数')"><t-textarea v-model="parameterText" :autosize="{ minRows: 3, maxRows: 8 }" placeholder='{"thinking":{"type":"disabled"}}' /></t-form-item>
          <template v-if="draft.protocol === 'custom'"><t-form-item :label="t('请求模板')"><t-textarea v-model="templateText" :autosize="{ minRows: 4, maxRows: 10 }" /></t-form-item><t-form-item :label="t('响应字段映射')"><t-textarea v-model="mappingText" :autosize="{ minRows: 4, maxRows: 10 }" /></t-form-item><p class="provider-intro">{{ customHelp }}</p></template>
        </details>
      </t-form>
      </div>
    </t-dialog>
  </div>
</template>
<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { MessagePlugin } from 'tdesign-vue-next'
import request from '@/api/request'
import { useWorkspaceCopy } from './workspace-copy'
import RequestLimitFields from './components/RequestLimitFields.vue'
import { defaultLimits, validateLimits } from './components/unified-limit-editor'
const { t, labels } = useWorkspaceCopy()
const clone = <T,>(value:T):T => JSON.parse(JSON.stringify(value))
const customHelp = '模板支持 {{model}}、{{messages}}、{{stream}}、{{max_tokens}}，整个占位值保留原始类型。响应字段可配置 delta_path、usage_path、done_path（布尔值）和 event_type。'
const defaults = () => ({ id: '', name: '', endpoint: 'https://api.deepseek.com/chat/completions', protocol: 'openai_chat', model: 'deepseek-flash', auth: 'bearer', auth_header: 'X-API-Key', auth_prefix: '', api_key: '', key_configured: false, enabled: false, max_tokens: 768, user_limits: defaultLimits({hour_limit:20,day_limit:100,week_limit:500}), site_daily_limit:1000, allowed_user_ids: [] as number[], parameters:{},body_template:{},response_mapping:{} })
type Provider = ReturnType<typeof defaults>
const providers = ref<Provider[]>([]), revision = ref(''), canEdit = ref(false), loading = ref(false), saving = ref(false), dialogVisible = ref(false), editing = ref(false), draft = ref(defaults())
const users = ref<Array<{id:number;username:string}>>([])
const parameterText=ref('{}'), templateText=ref('{}'), mappingText=ref('{}')
const protocolOptions=[{label:'OpenAI Chat Completions',value:'openai_chat'},{label:'OpenAI Responses',value:'openai_responses'},{label:'Anthropic Messages',value:'anthropic'},{label:'自定义 JSON / SSE',value:'custom'}]
const authOptions=[{label:'Bearer Token',value:'bearer'},{label:'X-API-Key',value:'x-api-key'},{label:'自定义认证头',value:'custom'},{label:'无需认证',value:'none'}]
const protocolLabel=(value:string)=>protocolOptions.find(o=>o.value===value)?.label||value
const userOptions=computed(()=>users.value.map(u=>({label:u.username,value:u.id})))
const columns=[{colKey:'model',title:'模型服务',cell:'model'},{colKey:'protocol',title:'协议',cell:'protocol'},{colKey:'enabled',title:'状态',cell:'enabled',width:95},{colKey:'key',title:'密钥',cell:'key',width:95},{colKey:'budget',title:'服务预算',cell:'budget'},{colKey:'op',title:'操作',cell:'op',width:120}]
function adopt(data:any){providers.value=data.providers;revision.value=data.revision;canEdit.value=data.can_edit}
async function load(){loading.value=true;try{const data=await request('/0x/user/model-providers');if(data)adopt(data);const list=await request('/0x/user/unified-model-limits');if(list)users.value=list.users}catch{}finally{loading.value=false}}
onMounted(load)
function edit(row?:Provider){editing.value=!!row;draft.value=row?{...clone(row),api_key:''}:defaults();parameterText.value=JSON.stringify(draft.value.parameters,null,2);templateText.value=JSON.stringify(draft.value.body_template,null,2);mappingText.value=JSON.stringify(draft.value.response_mapping,null,2);dialogVisible.value=true}
async function save(next:Provider[]){saving.value=true;try{const data=await request('/0x/user/model-providers','POST',{revision:revision.value,providers:next},{timeoutMs:20000});if(!data)return false;adopt(data);MessagePlugin.success(t('模型配置已保存'));return true}catch(e){MessagePlugin.error(e instanceof Error?e.message:t('请检查模型配置'));return false}finally{saving.value=false}}
function parse(text:string){const value=JSON.parse(text);if(!value||Array.isArray(value)||typeof value!=='object')throw new Error('高级参数须为 JSON 对象');return value}
async function submit(){try{const p={...clone(draft.value),max_tokens:Number(draft.value.max_tokens),site_daily_limit:Number(draft.value.site_daily_limit),user_limits:validateLimits(draft.value.user_limits),parameters:parse(parameterText.value),body_template:parse(templateText.value),response_mapping:parse(mappingText.value)};if(![p.user_limits.hour_limit,p.user_limits.day_limit,p.user_limits.week_limit,p.user_limits.month_limit].some(v=>v>0))throw new Error('请设置单用户服务次数上限');if(await save(editing.value?providers.value.map(row=>row.id===p.id?p:row):[...providers.value,p]))dialogVisible.value=false}catch(e){MessagePlugin.error(e instanceof Error?e.message:t('请检查模型配置'))}}
async function remove(row:Provider){if(!canEdit.value)return;await save(providers.value.filter(p=>p.id!==row.id))}
</script>
<style scoped>
.provider-heading { display: inline-flex; align-items: center; gap: 8px; }
.provider-heading :deep(.t-icon) { flex: 0 0 auto; font-size: 18px; }
.provider-intro{color:var(--td-text-color-secondary);font-size:13px;line-height:1.8;margin:4px 0 20px;max-width:960px}.models-page small{color:var(--td-text-color-secondary);font-size:12px}.provider-form-scroll{max-height:68vh;overflow:auto;padding:4px 14px 4px 0}.provider-advanced{margin:18px 0}.provider-advanced summary{cursor:pointer;margin-bottom:20px;font-size:13px;color:var(--td-text-color-secondary)}
</style>
