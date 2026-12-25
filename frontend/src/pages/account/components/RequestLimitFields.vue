<template>
  <div class="request-limit-fields">
    <label class="request-limit-field">
      <span>{{ t('每') }}</span>
      <t-input v-model="value.hour_window_hours" type="number" :min="1" :max="8760" :disabled="disabled" :aria-label="t('小时周期')" />
      <span>{{ total ? t('小时一共使用') : t('小时使用') }}</span>
      <t-input v-model="value.hour_limit" type="number" :min="0" :max="100000" :disabled="disabled" :aria-label="t('小时次数')" />
      <span>{{ t('次') }}</span>
    </label>
    <label class="request-limit-field">
      <span>{{ t('每') }}</span>
      <t-input v-model="value.day_window_days" type="number" :min="1" :max="365" :disabled="disabled" :aria-label="t('天数周期')" />
      <span>{{ total ? t('天一共使用') : t('天使用') }}</span>
      <t-input v-model="value.day_limit" type="number" :min="0" :max="100000" :disabled="disabled" :aria-label="t('天数次数')" />
      <span>{{ t('次') }}</span>
    </label>
    <label class="request-limit-field">
      <span>{{ total ? t('每周一共使用') : t('每周使用') }}</span>
      <t-input v-model="value.week_limit" type="number" :min="0" :max="100000" :disabled="disabled" :aria-label="t('每周次数')" />
      <span>{{ t('次') }}</span>
    </label>
    <details class="monthly-limit" :open="Number(value.month_limit) > 0">
      <summary>{{ t('每月次数') }}</summary>
      <t-input v-model="value.month_limit" type="number" :min="0" :max="100000" :disabled="disabled" :aria-label="t('每月次数')" />
    </details>
  </div>
</template>

<script setup lang="ts">
import { useWorkspaceCopy } from '@/pages/account/workspace-copy'
import type { RequestLimits } from './unified-limit-editor'
defineProps<{ value: RequestLimits; disabled?: boolean; total?: boolean }>()
const { t } = useWorkspaceCopy()
</script>

<style scoped>
.request-limit-fields { display: flex; gap: 12px 20px; flex-wrap: wrap; align-items: center; }
.request-limit-field { display: flex; gap: 6px; align-items: center; white-space: nowrap; font-size: 12px; color: var(--td-text-color-secondary); }
.request-limit-field :deep(.t-input__wrap) { width: 72px; }
.monthly-limit { font-size: 12px; color: var(--td-text-color-secondary); }
.monthly-limit summary { cursor: pointer; }
.monthly-limit :deep(.t-input__wrap) { width: 88px; margin-top: 6px; }
@media (max-width: 700px) { .request-limit-fields { gap: 12px; } .request-limit-field { flex-wrap: wrap; } }
</style>
