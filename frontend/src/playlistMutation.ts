import { canonicalId, isPlaylist, type Playlist } from './playlistValidation'
import { storeReview } from './verifiedSessionTracking'

type PlaylistIdentity = { revision: number; entries: Pick<Playlist['entries'][number], 'id' | 'artifact_id'>[] }

export function matchesPlaylistChange(previous: PlaylistIdentity, updated: Playlist, path: string, payload: object): boolean {
  if (updated.revision !== previous.revision + 1) return false
  const oldIds = previous.entries.map(entry => entry.id), newIds = updated.entries.map(entry => entry.id)
  const data = payload as Record<string, unknown>
  const oldArtifacts = new Map(previous.entries.map(entry => [entry.id, entry.artifact_id]))
  if (updated.entries.some(entry => oldArtifacts.has(entry.id) && oldArtifacts.get(entry.id) !== entry.artifact_id)) return false
  if (path === '/api/v1/playlist/entries') return canonicalId(data.artifact_id) && updated.entries.length === previous.entries.length + 1 &&
    oldIds.every((id, index) => newIds[index] === id) && updated.entries.at(-1)?.artifact_id === data.artifact_id
  const match = /^\/api\/v1\/playlist\/entries\/([^/]+)\/remove$/.exec(path)
  if (match) return canonicalId(match[1]) && oldIds.includes(match[1]) && JSON.stringify(newIds) === JSON.stringify(oldIds.filter(id => id !== match[1]))
  if (path === '/api/v1/playlist/order') return Array.isArray(data.entry_ids) && JSON.stringify(newIds) === JSON.stringify(data.entry_ids)
  return false
}

export const playlistReviewKey = 'newsrs-playlist-mutation-review'
type PlaylistReview = { previous: PlaylistIdentity; path: string; payload: object; origin?: 'jobs' | 'library' }
let playlistWriteInProgress = false

export function isPlaylistWriteInProgress() { return playlistWriteInProgress }

export function readPlaylistReview(): PlaylistReview | 'invalid' | null {
  try {
    const raw = sessionStorage.getItem(playlistReviewKey)
    if (raw === null) return null
    const record = JSON.parse(raw) as Partial<PlaylistReview> | null
    const previous = record?.previous
    if (!record || !previous || !Number.isSafeInteger(previous.revision) || previous.revision < 0 ||
        !Array.isArray(previous.entries) || previous.entries.length > 1000 ||
        !previous.entries.every(entry => entry && canonicalId(entry.id) && canonicalId(entry.artifact_id)) ||
        typeof record.path !== 'string' || !record.payload || typeof record.payload !== 'object') return 'invalid'
    return { previous, path: record.path, payload: record.payload,
      origin: record.origin === 'jobs' || record.origin === 'library' ? record.origin : undefined }
  } catch {
    return 'invalid'
  }
}

export function observationStillCurrent(started: number) {
  const age = Date.now() - started
  return age >= -2000 && age <= 30000
}

export class PlaylistMutationError extends Error {
  constructor(message: string, readonly needsReview: boolean) { super(message) }
}

export async function writePlaylistChange(playlist: Playlist, path: string, method: 'POST' | 'PUT', payload: object,
    origin?: PlaylistReview['origin']) {
  if (playlistWriteInProgress || readPlaylistReview() !== null) {
    throw new PlaylistMutationError('Nejprve obnovte playlist a zkontrolujte výsledek předchozí změny.', true)
  }
  const previous = { revision: playlist.revision, entries: playlist.entries.map(({ id, artifact_id }) => ({ id, artifact_id })) }
  if (!storeReview(playlistReviewKey, { previous, path, payload, origin })) {
    throw new PlaylistMutationError('Prohlížeč neumožňuje bezpečně uložit sledování změny playlistu.', false)
  }
  playlistWriteInProgress = true
  const started = Date.now()
  try {
    const signal = AbortSignal.timeout(10000)
    const response = await fetch(path, { method, signal, headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...payload, expected_revision: playlist.revision }) })
    if (response.status === 408 || response.status >= 500) throw new TypeError()
    if (!response.ok) {
      const body: unknown = await response.json().catch(() => null)
      throw new PlaylistMutationError(body && typeof body === 'object' && 'detail' in body && typeof body.detail === 'string'
        ? body.detail : 'Změnu nelze uložit.', false)
    }
    const updated: unknown = await response.json()
    signal.throwIfAborted()
    if (!observationStillCurrent(started) || !isPlaylist(updated) || !matchesPlaylistChange(previous, updated, path, payload)) {
      throw new TypeError()
    }
    if (!storeReview(playlistReviewKey, null)) {
      throw new PlaylistMutationError('Změna je potvrzená. Sledování změny nelze odstranit. Obnovte playlist.', true)
    }
    return updated
  } catch (error) {
    if (error instanceof PlaylistMutationError) {
      if (!error.needsReview && !storeReview(playlistReviewKey, null)) {
        throw new PlaylistMutationError(error.message + ' Sledování změny nelze odstranit. Obnovte playlist.', true)
      }
      throw error
    }
    throw new PlaylistMutationError('Výsledek změny není známý. Obnovte playlist a ověřte stav před dalším pokusem.', true)
  } finally {
    playlistWriteInProgress = false
  }
}
