export type UserTableSort = { sortBy: string; descending: boolean }

export function nextUserTableSort(current: UserTableSort | UserTableSort[] | undefined, field: string): UserTableSort {
  const selected = Array.isArray(current) ? current[0] : current
  return { sortBy: field, descending: selected?.sortBy === field ? !selected.descending : false }
}

export function statisticsDay(now = Date.now()): string {
  const parts = Object.fromEntries(new Intl.DateTimeFormat('en', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  }).formatToParts(new Date(now)).map(part => [part.type, part.value]))
  return `${parts.year}-${parts.month}-${parts.day}`
}

export function nextStatisticsDayDelay(now = Date.now()): number {
  const start = Date.parse(`${statisticsDay(now)}T00:00:00+08:00`)
  return Math.max(250, start + 86400000 - now + 100)
}
