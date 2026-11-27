/** One short server lease; its token stays in memory for this player only. */
export type LocalCommand = { request_id:string; claim:string; action:'pause'|'resume'|'stop'|'next'|'previous'|'seek'; player_id:string; entry_id:string; phase:'playing'|'paused'; transition:number; playlist_revision:number; rules_revision:number; seek_seconds:number|null }
type LocalSample = { player_id: string; phase: 'playing' | 'paused'; entry_id: string; transition: number; position_seconds: number | null; duration_seconds: number | null; buffering: boolean | null }
type Timer = ReturnType<typeof setTimeout>
type Deps = { request: typeof fetch; schedule: (fn: () => void, milliseconds: number) => Timer; cancel: (timer: Timer) => void }
const validToken = (value: unknown): value is string => typeof value === 'string' && /^[A-Za-z0-9_-]{43}$/.test(value)
const validDuration = (value: unknown): value is number => Number.isInteger(value) && Number(value) >= 12 && Number(value) <= 120

export class PlaybackLease {
  private token: string | null = null
  private entryId: string | null = null
  private playId: string | null = null
  private timer: Timer | null = null
  private controller: AbortController | null = null
  private closed = false
  private recheck = false
  private readonly deps: Deps
  constructor(private readonly lost: (reason: 'not_playable' | 'unavailable') => void, deps?: Deps, private readonly localSample?: () => LocalSample | null, private readonly onCommand?: (command: LocalCommand) => void) {
    this.deps = deps ?? { request: (...args) => fetch(...args), schedule: (fn, ms) => setTimeout(fn, ms), cancel: timer => clearTimeout(timer) }
  }
  private releaseToken(token: string) {
    void this.deps.request('/api/v1/playback/lease/release', {
      method: 'POST', cache: 'no-store', keepalive: true, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ token }),
    }).catch(() => {})
  }
  async acquire() {
    if (this.closed || this.token || this.controller) throw new Error('Oprávnění k přehrávání nelze získat.')
    const controller = new AbortController(); this.controller = controller
    try {
      const response = await this.deps.request('/api/v1/playback/lease/acquire', {
        method: 'POST', cache: 'no-store', signal: AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]),
      })
      if (response.status === 409) throw new Error('Playlist už používá jiný přehrávač NewsRS nebo průběžný zvukový tok.')
      if (!response.ok) throw new Error('Oprávnění k přehrávání nelze získat.')
      const body: unknown = await response.json()
      if (!body || typeof body !== 'object' || !('token' in body) || !validToken(body.token)) throw new Error('Oprávnění k přehrávání nelze ověřit.')
      const token = body.token
      if (this.closed || !('valid_for_seconds' in body) || !validDuration(body.valid_for_seconds)) {
        this.releaseToken(token)
        if (this.closed) return false
        throw new Error('Oprávnění k přehrávání nelze ověřit.')
      }
      this.token = token
      this.queue(body.valid_for_seconds)
      return true
    } finally {
      if (this.controller === controller) this.controller = null
    }
  }
  get credential() { return this.token }
  private queue(seconds: number) {
    this.timer = this.deps.schedule(() => { this.timer = null; void this.heartbeat() }, Math.min(5000, seconds * 250))
  }
  private async heartbeat() {
    const token = this.token
    if (!token || this.closed) return
    const reported = this.entryId
    const playId = this.playId
    const sample = this.localSample?.() ?? null
    const local = sample && ((sample.phase === 'playing' && sample.entry_id === reported) || (sample.phase === 'paused' && reported === null)) ? sample : null
    const controller = new AbortController(); this.controller = controller
    try {
      const response = await this.deps.request('/api/v1/playback/lease/heartbeat', {
        method: 'POST', cache: 'no-store', signal: AbortSignal.any([controller.signal, AbortSignal.timeout(4000)]),
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ token, entry_id: reported, play_id: playId, ...(local ? { local_player: local } : {}) }),
      })
      if (response.status === 409 && response.headers.get('X-NewsRS-Playback-Error') === 'not_playable') {
        if (!this.closed && this.token === token && (reported !== this.entryId || playId !== this.playId)) {
          this.timer = this.deps.schedule(() => { this.timer = null; void this.heartbeat() }, 0)
          return
        }
        throw new Error('not_playable')
      }
      if (!response.ok) throw new Error('expired')
      const body: unknown = await response.json()
      if (!body || typeof body !== 'object' || !('valid_for_seconds' in body) || !validDuration(body.valid_for_seconds)) throw new Error('invalid')
      if (!this.closed && this.token === token) {
        if ('command' in body && body.command && this.onCommand) {
          const command = body.command as LocalCommand
          if (typeof command.request_id === 'string' && /^[a-f0-9-]{36}$/.test(command.request_id) && validToken(command.claim) && ['pause','resume','stop','next','previous','seek'].includes(command.action) && typeof command.player_id === 'string' && typeof command.entry_id === 'string' && ['playing','paused'].includes(command.phase) && Number.isSafeInteger(command.transition) && Number.isSafeInteger(command.playlist_revision) && Number.isSafeInteger(command.rules_revision) && (command.seek_seconds === null || (typeof command.seek_seconds === 'number' && Number.isFinite(command.seek_seconds) && command.seek_seconds >= 0))) this.onCommand(command)
        }
        if (this.recheck || reported !== this.entryId || playId !== this.playId) {
          this.recheck = false
          this.timer = this.deps.schedule(() => { this.timer = null; void this.heartbeat() }, 0)
        }
        else this.queue(body.valid_for_seconds)
      }
    } catch (error) {
      if (!this.closed && this.token === token) { this.close(); this.lost(error instanceof Error && error.message === 'not_playable' ? 'not_playable' : 'unavailable') }
    } finally {
      if (this.controller === controller) this.controller = null
    }
  }
  reportPlaying(entryId: string | null) {
    if (this.closed || !this.token || this.entryId === entryId) return
    const playId = entryId === null ? null : crypto.randomUUID()
    this.entryId = entryId
    this.playId = playId
    if (this.controller) return
    if (this.timer !== null) this.deps.cancel(this.timer)
    this.timer = null
    void this.heartbeat()
  }
  /** Revalidate immediately after returning to a previously hidden tab. */
  checkNow() {
    if (this.closed || !this.token) return
    if (this.controller) { this.recheck = true; return }
    if (this.timer !== null) this.deps.cancel(this.timer)
    this.timer = null
    void this.heartbeat()
  }
  close() {
    this.closed = true
    this.recheck = false
    if (this.timer !== null) this.deps.cancel(this.timer)
    this.timer = null
    this.controller?.abort(); this.controller = null
    const token = this.token; this.token = null; this.entryId = null; this.playId = null
    if (token) this.releaseToken(token)
  }
}
