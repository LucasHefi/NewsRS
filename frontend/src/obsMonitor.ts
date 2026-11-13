export type ObsRenderStats = { active_fps: number; average_render_ms: number; render_skipped_frames: number; render_total_frames: number; output_skipped_frames: number; output_total_frames: number }
export type ObsSnapshot = {
  port: number; obs_version: string; websocket_version: string; active: boolean; reconnecting: boolean; duration_ms: number
  output_bytes: number; skipped_frames: number; total_frames: number; current_scene: string | null; scenes: string[]
  scenes_truncated: boolean; width: number; height: number; fps_numerator: number; fps_denominator: number; checked_at: string; render_stats: ObsRenderStats | null
}
export type ObsState = { phase: 'idle' | 'checking' | 'watching' | 'snapshot' | 'retrying' | 'error'; snapshot: ObsSnapshot | null; bitrateKbps: number | null; inactiveAfterActive: boolean; error: string; repeat: boolean; retrySeconds: number | null; port: number | null; source: 'direct' | 'broker' | null }
type Timer = ReturnType<typeof setTimeout>
type Dependencies = { request: typeof fetch; schedule: (fn: () => void, milliseconds: number) => Timer; cancel: (timer: Timer) => void; now: () => number }
const initial: ObsState = { phase: 'idle', snapshot: null, bitrateKbps: null, inactiveAfterActive: false, error: '', repeat: false, retrySeconds: null, port: null, source: null }
const messages: Record<string, string> = {
  unavailable: 'OBS se nepodařilo na místním portu kontaktovat.', timeout: 'OBS neodpovědělo v časovém limitu.',
  authentication: 'OBS odmítlo přístup. Zkontrolujte heslo a verzi obs-websocket.',
  authentication_required: 'V OBS zapněte ověřování heslem pro WebSocket.',
  invalid_response: 'OBS vrátilo neočekávanou odpověď; stav není známý.',
  request_failed: 'OBS nedokázalo poskytnout požadované údaje; stav není známý.',
  broker_unavailable: 'Místní čtecí služba OBS není nastavená nebo dostupná.', busy: 'Místní čtecí služba OBS je zaneprázdněná.',
}
class Failure extends Error { constructor(readonly code: string) { super(code) } }

function parseSnapshot(value: unknown, port: number | null): ObsSnapshot {
  if (!value || typeof value !== 'object') throw new Failure('invalid_response')
  const data = value as Record<string, unknown>
  const nonnegative = (v: unknown) => Number.isSafeInteger(v) && Number(v) >= 0
  const positive = (v: unknown) => nonnegative(v) && Number(v) > 0
  if (!positive(data.port) || Number(data.port) > 65535 || (port !== null && data.port !== port) || typeof data.obs_version !== 'string' || !data.obs_version || typeof data.websocket_version !== 'string' || !data.websocket_version ||
      typeof data.active !== 'boolean' || typeof data.reconnecting !== 'boolean' || typeof data.scenes_truncated !== 'boolean' ||
      !['duration_ms', 'output_bytes', 'skipped_frames', 'total_frames'].every(key => nonnegative(data[key])) ||
      !['width', 'height', 'fps_numerator', 'fps_denominator'].every(key => positive(data[key])) ||
      (data.current_scene !== null && typeof data.current_scene !== 'string') || !Array.isArray(data.scenes) || data.scenes.length > 200 || !data.scenes.every(name => typeof name === 'string') ||
      typeof data.checked_at !== 'string' || !Number.isFinite(Date.parse(data.checked_at))) throw new Failure('invalid_response')
  if (Number(data.skipped_frames) > Number(data.total_frames)) throw new Failure('invalid_response')
  const raw = data.render_stats
  let render_stats: ObsRenderStats | null = null
  if (raw && typeof raw === 'object') {
    const stats = raw as Record<string, unknown>
    if (typeof stats.active_fps === 'number' && Number.isFinite(stats.active_fps) && stats.active_fps >= 0 && stats.active_fps <= 1000 &&
        typeof stats.average_render_ms === 'number' && Number.isFinite(stats.average_render_ms) && stats.average_render_ms >= 0 && stats.average_render_ms <= 60000 &&
        ['render_skipped_frames', 'render_total_frames', 'output_skipped_frames', 'output_total_frames'].every(key => Number.isSafeInteger(stats[key]) && Number(stats[key]) >= 0) &&
        Number(stats.render_skipped_frames) <= Number(stats.render_total_frames) && Number(stats.output_skipped_frames) <= Number(stats.output_total_frames)) {
      render_stats = { active_fps:stats.active_fps, average_render_ms:stats.average_render_ms,
        render_skipped_frames:Number(stats.render_skipped_frames), render_total_frames:Number(stats.render_total_frames),
        output_skipped_frames:Number(stats.output_skipped_frames), output_total_frames:Number(stats.output_total_frames) }
    }
  }
  return { ...data, render_stats } as ObsSnapshot
}

/** A single owner for temporary credentials, requests and retry timers. */
export class ObsMonitor {
  private sequence = 0
  private timer: Timer | null = null
  private controller: AbortController | null = null
  private credentials: ({ source: 'direct'; port: number; password: string } | { source: 'broker' }) & { repeat: boolean } | null = null
  private previous: { snapshot: ObsSnapshot; received: number } | null = null
  private lastActive: boolean | null = null
  private failures = 0
  private state: ObsState = initial
  private readonly deps: Dependencies
  constructor(private readonly publish: (state: ObsState) => void, deps?: Dependencies) {
    this.deps = deps ?? { request: (...args) => fetch(...args), schedule: (fn, ms) => setTimeout(fn, ms), cancel: timer => clearTimeout(timer), now: () => performance.now() }
  }
  private emit(patch: Partial<ObsState>) { this.state = { ...this.state, ...patch }; this.publish(this.state) }
  private clear() {
    this.sequence++
    if (this.timer !== null) this.deps.cancel(this.timer)
    this.timer = null
    this.controller?.abort(); this.controller = null; this.credentials = null; this.previous = null; this.lastActive = null; this.failures = 0
  }
  stop() { this.clear(); this.state = initial; this.publish(this.state) }
  dispose() { this.clear() }
  resume() {
    if (!this.credentials?.repeat) return
    this.sequence++
    if (this.timer !== null) this.deps.cancel(this.timer)
    this.timer = null
    this.controller?.abort(); this.controller = null
    this.previous = null
    this.emit({ phase: 'checking', snapshot: null, bitrateKbps: null, error: '', retrySeconds: null })
    void this.poll(this.sequence)
  }
  start(port: number, password: string, repeat: boolean) {
    this.clear()
    if (!Number.isInteger(port) || port < 1 || port > 65535 || !password) {
      this.state = { ...initial, phase: 'error', error: 'Zkontrolujte port a heslo.' }; this.publish(this.state); return
    }
    this.credentials = { source: 'direct', port, password, repeat }
    this.state = { ...initial, phase: 'checking', repeat, port, source: 'direct' }; this.publish(this.state)
    void this.poll(this.sequence)
  }
  startBroker(repeat: boolean) {
    this.clear()
    this.credentials = { source: 'broker', repeat }
    this.state = { ...initial, phase: 'checking', repeat, source: 'broker' }; this.publish(this.state)
    void this.poll(this.sequence)
  }
  private async poll(sequence: number) {
    const credentials = this.credentials
    if (!credentials || sequence !== this.sequence) return
    const controller = new AbortController(); this.controller = controller
    let delay: number | null = null
    try {
      const response = await this.deps.request(credentials.source === 'broker' ? '/api/v1/obs/broker/check' : '/api/v1/obs/check', {
        method: 'POST', cache: 'no-store', signal: AbortSignal.any([controller.signal, AbortSignal.timeout(12000)]),
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(credentials.source === 'broker' ? {} : { port: credentials.port, password: credentials.password }),
      })
      if (!response.ok) throw new Failure(response.headers.get('X-NewsRS-Obs-Error') || (response.status >= 500 ? 'unavailable' : 'invalid_response'))
      const raw: unknown = await response.json().catch(() => { throw new Failure('invalid_response') })
      const snapshot = parseSnapshot(raw, credentials.source === 'broker' ? null : credentials.port)
      if (sequence !== this.sequence) return
      const now = this.deps.now(); const prior = this.previous
      let bitrateKbps: number | null = null
      if (credentials.repeat && prior && Number.isFinite(now) && Number.isFinite(prior.received)) {
        const elapsed = now - prior.received
        const sourceElapsed = Date.parse(snapshot.checked_at) - Date.parse(prior.snapshot.checked_at)
        const played = snapshot.duration_ms - prior.snapshot.duration_ms
        const bytes = snapshot.output_bytes - prior.snapshot.output_bytes
        const frames = snapshot.total_frames - prior.snapshot.total_frames
        const skipped = snapshot.skipped_frames - prior.snapshot.skipped_frames
        if (snapshot.active && prior.snapshot.active && !snapshot.reconnecting && !prior.snapshot.reconnecting &&
            elapsed >= 1000 && elapsed <= 15000 && sourceElapsed >= 1000 && sourceElapsed <= 15000 &&
            Math.abs(sourceElapsed - elapsed) <= 5000 && played >= sourceElapsed * 0.5 && played <= sourceElapsed * 2 &&
            frames >= 0 && frames <= 30000 && skipped >= 0 && skipped <= frames && bytes >= 0) bitrateKbps = Math.round(bytes * 8 / sourceElapsed)
      }
      const reused = prior && Date.parse(snapshot.checked_at) <= Date.parse(prior.snapshot.checked_at)
      this.previous = credentials.repeat && !reused ? { snapshot, received: now } : null
      this.failures = 0
      const inactiveAfterActive = credentials.repeat && !snapshot.active && (this.lastActive === true || this.state.inactiveAfterActive)
      if (credentials.repeat) this.lastActive = snapshot.active
      this.emit({ phase: credentials.repeat ? 'watching' : 'snapshot', snapshot, bitrateKbps, inactiveAfterActive, error: '', retrySeconds: null })
      if (credentials.repeat) delay = 5000
      else this.credentials = null
    } catch (error) {
      if (sequence !== this.sequence || controller.signal.aborted) return
      const code = error instanceof Failure ? error.code : 'unavailable'
      this.previous = null
      const transient = code === 'unavailable' || code === 'timeout' || code === 'broker_unavailable' || code === 'busy'
      const message = messages[code] || 'Kontrolu OBS se nepodařilo dokončit; stav není známý.'
      if (credentials.repeat && transient) {
        delay = Math.min(30000, 5000 * 2 ** Math.min(this.failures++, 3))
        this.emit({ phase: 'retrying', snapshot: null, bitrateKbps: null, error: message, retrySeconds: delay / 1000 })
      } else {
        this.credentials = null
        this.emit({ phase: 'error', snapshot: null, bitrateKbps: null, error: message, repeat: false, retrySeconds: null })
      }
    } finally {
      if (sequence === this.sequence) {
        this.controller = null
        if (delay !== null) this.timer = this.deps.schedule(() => { this.timer = null; void this.poll(sequence) }, delay)
      }
    }
  }
}
