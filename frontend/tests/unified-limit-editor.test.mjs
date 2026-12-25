import assert from 'node:assert/strict'
import { test } from 'node:test'
import { defaultLimits, validateLimits, projectModelItems, limitSavePayload } from '../src/pages/account/components/unified-limit-editor.ts'

const user = (extra = {}) => ({ id: 1, username: 'alice', account_ids: [10], revision: 'current', overall: {}, models: [], unified_models: false, has_legacy_rules: false, legacy_policies: [{ model_isolation: false, model_allowed_ids: [] }], ...extra })
const inventories = { 10: { models: [{ id: 'gpt-a', name: 'A' }], inventory_token: 'signed-current-account' } }

test('the current user can save a complete model list while unrelated inventories are still pending', () => {
  const selected = user(), models = projectModelItems(selected, inventories)
  assert.deepEqual(models.map(model => model.id), ['gpt-a'])
  assert.deepEqual(limitSavePayload(selected, defaultLimits(), models, inventories, true).models.map(model => model.id), ['gpt-a'])
})

test('saving only the overall budget never sends a model replacement or requires inventory tickets', () => {
  const selected = user({ unified_models: true, models: [{ id: 'gpt-a', hour_limit: 3 }] })
  const payload = limitSavePayload(selected, defaultLimits({ day_limit: 20 }), [], {}, false, true)
  assert.equal(payload.overall.day_limit, 20)
  assert.equal(Object.hasOwn(payload, 'models'), false)
  assert.equal(Object.hasOwn(payload, 'inventory_tokens'), false)
})

test('later inventory completions preserve unsaved model edits and discover additional model IDs', () => {
  const selected = user({ account_ids: [10, 11], legacy_policies: [] })
  const draft = projectModelItems(selected, inventories)
  draft[0].day_limit = 4; draft[0].enabled = false
  const merged = projectModelItems(selected, { ...inventories, 11: { models: [{ id: 'gpt-a', name: 'A' }, { id: 'gpt-b', name: 'B' }], inventory_token: 'second' } }, draft)
  assert.equal(merged.find(model => model.id === 'gpt-a').day_limit, 4)
  assert.equal(merged.find(model => model.id === 'gpt-a').enabled, false)
  assert.equal(merged.find(model => model.id === 'gpt-b').enabled, true)
})

test('saved restrictions deny newly discovered IDs and preserve previously authorized retired models', () => {
  const selected = user({ unified_models: true, models: [{ id: 'retired', week_limit: 2 }] })
  const models = projectModelItems(selected, inventories)
  assert.equal(models.find(model => model.id === 'gpt-a').enabled, false)
  assert.equal(models.find(model => model.id === 'retired').enabled, true)
  assert.deepEqual(limitSavePayload(selected, defaultLimits(), models, inventories, true).models.map(model => model.id), ['retired'])
})

test('conflicting legacy permissions are not silently expanded by the editor', () => {
  const selected = user({ account_ids: [10, 11], legacy_policies: [{ model_isolation: true, model_allowed_ids: ['gpt-a'] }, { model_isolation: true, model_allowed_ids: [] }] })
  const models = projectModelItems(selected, { ...inventories, 11: inventories[10] })
  assert.equal(models[0].enabled, false)
})

test('old blocklists remain visible as disabled models until an administrator explicitly changes the unified rule', () => {
  for (const unified_models of [false, true]) {
    const selected = user({ unified_models, models: [{ id: 'gpt-a' }], legacy_blocked_ids: ['gpt-a'] })
    assert.equal(projectModelItems(selected, inventories)[0].enabled, false)
  }
  assert.equal(projectModelItems(user({ unified_models: true, models: [{ id: 'gpt-a' }], legacy_blocked_ids: [] }), inventories)[0].enabled, true)
})

test('blank, fractional, boolean and out-of-range inputs cannot silently disable limits', () => {
  for (const invalid of ['', ' ', null, undefined, true, 1.5, -1, 100001]) {
    assert.throws(() => validateLimits({ ...defaultLimits(), hour_limit: invalid }))
  }
  assert.equal(validateLimits({ ...defaultLimits(), day_limit: '0' }).day_limit, 0)
  assert.equal(validateLimits({ ...defaultLimits(), day_window_days: '2' }).day_window_days, 2)
})

test('saving rules includes the whole model list, not only the current search result, and drops client counter scopes', () => {
  const models = projectModelItems(user(), inventories)
  models[0].counter_scope = 'foreign-user'
  const payload = limitSavePayload(user(), defaultLimits(), models, inventories, true)
  assert.equal(Object.hasOwn(payload.models[0], 'counter_scope'), false)
  assert.equal(payload.inventory_tokens[0], inventories[10].inventory_token)
  assert.equal(payload.revision, 'current')
})

test('registered API models appear with native models and retain saved user limits', () => {
  const selected=user({provider_models:[{id:'api:deepseek',name:'DeepSeek'}],unified_models:true,models:[{id:'api:deepseek',day_limit:2}]})
  const items=projectModelItems(selected,inventories)
  assert.equal(items.find(m=>m.id==='api:deepseek').enabled,true)
  assert.equal(items.find(m=>m.id==='api:deepseek').day_limit,2)
  assert.equal(items.find(m=>m.id==='gpt-a').enabled,false)
  assert.deepEqual(limitSavePayload(selected,defaultLimits({day_limit:3}),items,inventories,true).models.map(m=>m.id),['api:deepseek'])
})
