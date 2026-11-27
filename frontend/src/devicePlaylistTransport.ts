import { apiRequest } from './api'

const route = '/api/v1/linux-audio-output/playlist'
const phases = ['starting', 'playing', 'stopped', 'ended', 'device_lost', 'invalid', 'error'] as const
type TrackPhase = typeof phases[number]

export type DeviceTrackState = {
  phase: TrackPhase
  position: number
  duration: number | null
  message: string
}

export async function playlistDevice(signal: AbortSignal): Promise<string | null> {
  const response = await apiRequest(`${route}/mode`, {
    cache: 'no-store', signal: AbortSignal.any([signal, AbortSignal.timeout(5000)]),
  })
  const value: unknown = await response.json()
  if (value && typeof value === 'object' && 'selected' in value &&
      (value.selected === null || (typeof value.selected === 'string' && /^[A-Za-z0-9_.:-]{1,255}$/.test(value.selected)))) {
    return value.selected
  }
  throw new Error('Zvolený zvukový výstup nelze ověřit.')
}

/** One lease-bound track at a time. The normal playlist controller still owns the queue. */
export class DevicePlaylistTransport {
  private run: string | null = null
  private timer: ReturnType<typeof setTimeout> | null = null
  private latest: DeviceTrackState | null = null
  private closed = false

  constructor(private readonly token: string, private readonly device: string) {}

  private async request(action: 'start' | 'status' | 'stop', run: string, extra = {}, signal?: AbortSignal) {
    const timeout = AbortSignal.timeout(7000)
    const response = await apiRequest(`${route}/${action}`, {
      method: 'POST', cache: 'no-store', signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ token: this.token, run_id: run, ...extra }),
    })
    const data = await response.json() as Partial<DeviceTrackState> | null
    if (!data || !data.phase || !phases.includes(data.phase) || typeof data.position !== 'number' ||
        !Number.isFinite(data.position) || data.position < 0 || typeof data.message !== 'string' ||
        !(data.duration === null || (typeof data.duration === 'number' && Number.isFinite(data.duration) && data.duration >= data.position))) {
      throw new Error('Stav zvukového výstupu nelze ověřit.')
    }
    return data as DeviceTrackState
  }

  async play(entry: string, position: number, signal: AbortSignal): Promise<DeviceTrackState> {
    if (this.run !== null) await this.pause()
    signal.throwIfAborted()
    if (this.closed) throw new Error('Zvukový výstup byl ukončen.')
    const run = crypto.randomUUID()
    this.run = run
    let state = await this.request('start', run, { device: this.device, entry_id: entry, position }, signal)
    while (state.phase === 'starting') {
      await new Promise(resolve => setTimeout(resolve, 80))
      signal.throwIfAborted()
      state = await this.request('status', run, {}, signal)
    }
    signal.throwIfAborted()
    this.latest = state
    return state
  }

  watch(update: (state: DeviceTrackState) => void, failed: (error: unknown) => void) {
    const run = this.run
    if (run === null) return
    const poll = async () => {
      try {
        const state = await this.request('status', run)
        if (this.run !== run) return
        this.latest = state
        update(state)
        if (this.run === run && state.phase === 'playing') this.timer = setTimeout(poll, 220)
      } catch (error) {
        if (this.run === run) failed(error)
      }
    }
    this.clearTimer()
    this.timer = setTimeout(poll, 180)
  }

  private clearTimer() {
    if (this.timer !== null) clearTimeout(this.timer)
    this.timer = null
  }

  async pause(): Promise<DeviceTrackState | null> {
    const run = this.run
    this.clearTimer()
    if (run === null) return this.latest
    this.run = null
    try {
      this.latest = await this.request('stop', run)
      return this.latest
    } catch (error) {
      // A caller finishing the session can still retry stop for this specific run.
      if (!this.closed) this.run = run
      throw error
    }
  }

  close() {
    this.closed = true
    const run = this.run
    this.run = null
    this.clearTimer()
    if (run !== null) {
      void fetch(`${route}/stop`, {
        method: 'POST', keepalive: true, headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token: this.token, run_id: run }),
      }).catch(() => {})
    }
  }
}
