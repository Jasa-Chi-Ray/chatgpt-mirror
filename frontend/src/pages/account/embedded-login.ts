export const embeddedLoginMessageType = 'mirror:web-login:complete'

export function isEmbeddedLoginCompletion(
  event: Pick<MessageEvent, 'origin' | 'source' | 'data'>,
  origin: string,
  frame: Window | null,
  flow: string,
): boolean {
  const data: unknown = event.data
  return Boolean(frame && /^[a-f0-9]{64}$/.test(flow)
    && event.origin === origin && event.source === frame
    && data !== null && typeof data === 'object' && !Array.isArray(data)
    && 'type' in data && data.type === embeddedLoginMessageType
    && 'flow' in data && data.flow === flow)
}

type MonitorOptions = {
  probe: () => Promise<'pending' | 'ready' | null>
  ready: () => void
  unavailable: () => void
  expired: () => void
  paused: () => boolean
}

/** The server verifies the flow, current user, browser binding and login session.
 * Notifications are an optimization; a lost postMessage must not strand a ready flow.
 */
export function createEmbeddedLoginMonitor(options: MonitorOptions) {
  let generation = 0
  let active = false
  let timer: ReturnType<typeof setTimeout> | null = null
  let expiresAt = 0
  let inFlight = false
  let failures = 0
  function stop() {
    active = false
    generation++
    if (timer !== null) clearTimeout(timer)
    timer = null
  }
  function schedule(delay: number) {
    if (!active) return
    if (timer !== null) clearTimeout(timer)
    timer = setTimeout(() => { timer = null; void check() }, delay)
  }
  async function check() {
    if (!active || inFlight) return
    if (Date.now() >= expiresAt) { stop(); options.expired(); return }
    if (options.paused()) { schedule(2500); return }
    const current = generation
    inFlight = true
    let status: 'pending' | 'ready' | null = null
    try { status = await options.probe() } catch { /* A retry retains the same transaction. */ }
    finally { inFlight = false }
    if (!active || generation !== current) {
      if (active) schedule(0)
      return
    }
    if (status === 'ready') { stop(); options.ready(); return }
    failures = status === 'pending' ? 0 : failures + 1
    if (failures === 3) options.unavailable()
    schedule(Math.min(12000, 2500 * Math.max(1, failures)))
  }
  return {
    start(seconds = 1200) {
      stop()
      active = true
      failures = 0
      expiresAt = Date.now() + Math.min(1200, Math.max(1, seconds)) * 1000
      schedule(1500)
    },
    checkNow() { schedule(0) },
    stop,
  }
}
