export type RequestLimits = { hour_window_hours: number; hour_limit: number; day_window_days: number; day_limit: number; week_limit: number; month_limit: number }
export type ModelLimitItem = RequestLimits & { id: string; name: string; enabled: boolean }
export type Inventory = { models: Array<{ id: string; name: string }>; inventory_token: string }
export type UnifiedUserState = {
  id: number; username: string; account_ids: number[]; revision: string;
  overall: Partial<RequestLimits>; models: Array<Partial<ModelLimitItem>>;
  unified_models: boolean; has_legacy_rules: boolean;
  legacy_blocked_ids?: string[];
  provider_models?: Array<{ id: string; name: string; user_limits?: Partial<RequestLimits> }>;
  legacy_policies: Array<{ model_isolation: boolean; model_allowed_ids: string[] }>
}

export const defaultLimits = (value: any = {}): RequestLimits => ({
  hour_window_hours: Number(value.hour_window_hours || 1), hour_limit: Number(value.hour_limit || value.hourly_limit || 0),
  day_window_days: Number(value.day_window_days || 1), day_limit: Number(value.day_limit || 0),
  week_limit: Number(value.week_limit || 0), month_limit: Number(value.month_limit || 0),
})

export function validateLimits(value: RequestLimits): RequestLimits {
  const result = {} as RequestLimits
  for (const key of Object.keys(defaultLimits()) as Array<keyof RequestLimits>) {
    const raw = value[key]
    const number = Number(raw), minimum = key === 'hour_window_hours' || key === 'day_window_days' ? 1 : 0
    const maximum = key === 'hour_window_hours' ? 8760 : key === 'day_window_days' ? 365 : 100000
    if (!['number', 'string'].includes(typeof raw) || String(raw).trim() === '' || !Number.isInteger(number) || number < minimum || number > maximum) {
      throw new Error('周期和次数必须填写有效整数')
    }
    result[key] = number
  }
  return result
}

export function projectModelItems(user: UnifiedUserState, inventories: Record<number, Inventory>, drafts: ModelLimitItem[] = []): ModelLimitItem[] {
  const edits = new Map(drafts.map(model => [model.id, model]))
  const saved = new Map(user.models.map(model => [model.id, model]))
  const found = new Map<string, { id: string; name?: string }>()
  user.account_ids.forEach(id => (inventories[id]?.models || []).forEach(model => found.set(model.id, model)))
  user.provider_models?.forEach(model => found.set(model.id, model))
  user.models.forEach(model => { if (model.id && !found.has(model.id)) found.set(model.id, { ...model, id: model.id }) })
  return [...found.values()].sort((a, b) => a.id.localeCompare(b.id)).map(model => {
    let enabled = user.unified_models ? saved.has(model.id) : true
    if (!user.unified_models) user.account_ids.forEach((id, index) => {
      const supports = inventories[id]?.models.some(item => item.id === model.id)
      const policy = user.legacy_policies[index]
      if (supports && policy?.model_isolation && !policy.model_allowed_ids.includes(model.id)) enabled = false
    })
    if (user.legacy_blocked_ids?.includes(model.id)) enabled = false
    return edits.get(model.id) || { id: model.id, name: model.name || model.id, enabled, ...defaultLimits(saved.get(model.id)) }
  })
}

export function limitSavePayload(user: UnifiedUserState, overall: RequestLimits, models: ModelLimitItem[], inventories: Record<number, Inventory>, unified: boolean, overallOnly = false) {
  const payload: { revision: string; overall: RequestLimits; models?: any[] | null; inventory_tokens?: string[] } = {
    revision: user.revision, overall: validateLimits(overall),
  }
  if (!overallOnly) {
    payload.models = unified ? models.filter(model => model.enabled).map(model => ({ id: model.id, name: model.name, ...validateLimits(model) })) : null
    payload.inventory_tokens = user.account_ids.map(id => inventories[id]?.inventory_token).filter(Boolean)
  }
  return payload
}
