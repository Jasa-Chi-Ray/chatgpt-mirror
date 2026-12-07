<template>
    <t-card :title="t('修改密码')" :subtitle="t('修改后会撤销其他设备上的旧登录 Token')" :bordered="false">
      <t-form :data="form" label-width="100px" @submit="changePassword">
        <t-form-item :label="t('当前密码')" name="current_password">
          <t-input v-model="form.current_password" type="password" autocomplete="current-password" />
        </t-form-item>
        <t-form-item :label="t('新密码')" name="new_password">
          <t-input v-model="form.new_password" type="password" autocomplete="new-password" />
        </t-form-item>
        <t-form-item>
          <t-button theme="primary" type="submit" :loading="saving">{{ t('保存新密码') }}</t-button>
        </t-form-item>
      </t-form>
    </t-card>

</template>
<script setup lang="ts">
import { reactive, ref } from 'vue'
import { MessagePlugin } from 'tdesign-vue-next'
import request from '@/api/request'
import { useWorkspaceCopy } from '@/pages/account/workspace-copy'
const { t } = useWorkspaceCopy()
const saving = ref(false)
const form = reactive({ current_password: '', new_password: '' })
const changePassword = async () => {
  if (!form.current_password || !form.new_password) {
    MessagePlugin.warning(t('请完整填写当前密码和新密码'))
    return
  }
  saving.value = true
  const data = await request('/0x/user/change-password', 'POST', form)
  saving.value = false
  if (data) {
    form.current_password = ''
    form.new_password = ''
    MessagePlugin.success(data.message)
  }
}

</script>
