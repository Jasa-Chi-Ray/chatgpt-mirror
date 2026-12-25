import assert from 'node:assert/strict'
import { test } from 'node:test'
import { nextUserTableSort, statisticsDay, nextStatisticsDayDelay } from '../src/pages/account/components/user-statistics.ts'

test('each requested header toggles numeric/date ordering and starts a new field ascending', () => {
  for (const field of ['expired_date', 'conversation_count', 'message_count']) {
    const ascending = nextUserTableSort({ sortBy: 'id', descending: true }, field)
    assert.deepEqual(ascending, { sortBy: field, descending: false })
    const descending = nextUserTableSort(ascending, field)
    assert.deepEqual(descending, { sortBy: field, descending: true })
    assert.deepEqual(nextUserTableSort([descending], field), ascending)
    assert.deepEqual(nextUserTableSort(undefined, field), ascending)
  }
})

test('the displayed day follows Shanghai midnight rather than the browser timezone', () => {
  assert.equal(statisticsDay(Date.parse('2026-12-16T15:59:59.999Z')), '2026-12-16')
  assert.equal(statisticsDay(Date.parse('2026-12-16T16:00:00Z')), '2026-12-17')
  assert.equal(statisticsDay(Date.parse('2026-12-31T16:00:00Z')), '2027-01-01')
})

test('the refresh timer runs just after midnight and remains bounded for background tabs', () => {
  const before = Date.parse('2026-12-16T15:59:59Z')
  assert.equal(nextStatisticsDayDelay(before), 1100)
  assert.equal(nextStatisticsDayDelay(before + 900), 250)
  assert.equal(nextStatisticsDayDelay(Date.parse('2026-12-16T16:00:00Z')), 86400100)
})
