import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createEmbeddedLoginMonitor, isEmbeddedLoginCompletion } from '../src/pages/account/embedded-login.ts'

const flush = async () => { for (let i = 0; i < 8; i++) await Promise.resolve() }
function setup(t, probe) {
  t.mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1000 })
  const events = []
  const monitor = createEmbeddedLoginMonitor({ probe,
    ready: () => events.push('ready'), unavailable: () => events.push('unavailable'),
    expired: () => events.push('expired'), paused: () => false })
  return { monitor, events }
}

test('a lost completion message is recovered from the server exactly once', async t => {
  let calls = 0
  const { monitor, events } = setup(t, async () => { calls++; return 'ready' })
  monitor.start(); t.mock.timers.tick(1500); await flush()
  assert.deepEqual(events, ['ready'])
  monitor.checkNow(); t.mock.timers.tick(20000); await flush()
  assert.equal(calls, 1)
})

test('pending authentication is not imported before the server reports ready', async t => {
  let ready = false
  const { monitor, events } = setup(t, async () => ready ? 'ready' : 'pending')
  monitor.start(); t.mock.timers.tick(1500); await flush()
  assert.deepEqual(events, [])
  ready = true; t.mock.timers.tick(2500); await flush()
  assert.deepEqual(events, ['ready'])
})

test('frame-load checks never create overlapping status requests', async t => {
  let finish, calls = 0
  const { monitor, events } = setup(t, () => { calls++; return new Promise(resolve => { finish = resolve }) })
  monitor.start(); t.mock.timers.tick(1500); await flush()
  monitor.checkNow(); t.mock.timers.tick(0); await flush()
  assert.equal(calls, 1)
  finish('ready'); await flush()
  assert.deepEqual(events, ['ready'])
})

test('closing a dialog ignores a late readiness response', async t => {
  let finish
  const { monitor, events } = setup(t, () => new Promise(resolve => { finish = resolve }))
  monitor.start(); t.mock.timers.tick(1500); await flush()
  monitor.stop(); finish('ready'); await flush()
  assert.deepEqual(events, [])
})

test('a response from the previous dialog cannot finish a new transaction', async t => {
  let finish, calls = 0
  const { monitor, events } = setup(t, () => {
    calls++
    return calls === 1 ? new Promise(resolve => { finish = resolve }) : Promise.resolve('pending')
  })
  monitor.start(); t.mock.timers.tick(1500); await flush()
  monitor.start(); finish('ready'); await flush()
  t.mock.timers.tick(0); await flush()
  assert.equal(calls, 2)
  assert.deepEqual(events, [])
  monitor.stop()
})

test('temporary failures produce a recoverable message and bounded retry delay', async t => {
  let ready = false
  const { monitor, events } = setup(t, async () => ready ? 'ready' : null)
  monitor.start()
  for (const delay of [1500, 2500, 5000]) { t.mock.timers.tick(delay); await flush() }
  assert.deepEqual(events, ['unavailable'])
  ready = true; t.mock.timers.tick(7500); await flush()
  assert.deepEqual(events, ['unavailable', 'ready'])
})

test('expired transactions stop rather than waiting indefinitely', async t => {
  const { monitor, events } = setup(t, async () => 'pending')
  monitor.start(1); t.mock.timers.tick(1500); await flush()
  assert.deepEqual(events, ['expired'])
})

test('completion notifications retain origin, iframe and exact flow checks', () => {
  const frame = {}, flow = 'a'.repeat(64), origin = 'https://mirror.example'
  const event = { source: frame, origin, data: { type: 'mirror:web-login:complete', flow } }
  assert.ok(isEmbeddedLoginCompletion(event, origin, frame, flow))
  for (const changed of [{ origin: 'https://other.example' }, { source: {} }, { data: { ...event.data, flow: 'b'.repeat(64) } }]) {
    assert.equal(isEmbeddedLoginCompletion({ ...event, ...changed }, origin, frame, flow), false)
  }
})
