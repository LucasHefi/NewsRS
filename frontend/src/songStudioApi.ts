import { apiRequest } from './api'
import { isArticlePage, type Article } from './articleValidation'
import type { MusicFormat } from './MusicFormatField'
import { isSet, type CreationSet } from './CreationSets'

export type Mode = 'manual' | 'direct'
export type Stage = 'lyrics' | 'lyric_review' | 'music' | 'music_review' | 'queued'
export type SongRun = {
  request_id: string
  title: string
  preset_name: string
  mode: Mode
  stage: Stage
  lyric_document_id: string | null
  lyric_revision_id: string | null
  job_id: string | null
  job_status: string | null
  artifact_id: string | null
  entry_id: string | null
  decision_sequence: number
  error: string | null
}
export type SongLyric = {
  id: string
  revisionId: string
  title: string
  sourceTitle: string
  articleId: string
  articleRevisionId: string
}
export type SongInput = { article?: Article; lyric?: SongLyric; presetId?: string }
type SongReview = { approve: 'lyrics'; expected_revision_id: string }
  | { approve: 'music'; expected_artifact_id: string; expected_sequence: number }
  | { retry: true }
export type SongStart = {
  request_id: string
  article_id: string
  article_revision_id: string
  creation_set_revision_id: string
  mode: Mode
  endpoint?: string
  model?: string
  lyric_document_id?: string
  lyric_revision_id?: string
  duration_seconds?: number
  audio_format?: MusicFormat
  music_model?: string
  style_revision_id?: string
}

const root = '/api/v1/song-wizard'
const stages: Stage[] = ['lyrics', 'lyric_review', 'music', 'music_review', 'queued']

async function read(path: string, signal?: AbortSignal): Promise<unknown> {
  const timeout = AbortSignal.timeout(10000)
  return (await apiRequest(path, { cache: 'no-store', signal: signal ? AbortSignal.any([signal, timeout]) : timeout })).json()
}

function isRun(value: unknown): value is SongRun {
  if (!value || typeof value !== 'object') return false
  const r = value as SongRun
  return [r.request_id, r.title, r.preset_name].every(item => typeof item === 'string') &&
    (r.mode === 'manual' || r.mode === 'direct') && stages.includes(r.stage) &&
    [r.lyric_document_id, r.lyric_revision_id, r.job_id, r.job_status, r.artifact_id, r.entry_id, r.error]
      .every(item => item == null || typeof item === 'string') &&
    Number.isSafeInteger(r.decision_sequence)
}

async function mutate(path: string, payload: SongStart | SongReview | Record<string, never>): Promise<SongRun> {
  const result: unknown = await (await apiRequest(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal: AbortSignal.timeout(25000),
  })).json()
  if (!isRun(result)) throw new Error('Odpověď průvodce se nepodařilo ověřit.')
  return result
}

export const startSong = (payload: SongStart) => mutate(root, payload)

export async function readRun(id: string): Promise<SongRun> {
  const result = await read(`${root}/${encodeURIComponent(id)}`)
  if (!isRun(result)) throw new Error('Průběh skladby se nepodařilo ověřit.')
  return result
}

export function advanceSong(id: string, approval?: SongReview) {
  return mutate(`${root}/${encodeURIComponent(id)}/advance`, approval ?? {})
}

export async function listRuns(signal: AbortSignal): Promise<SongRun[]> {
  const result = await read(root + '?limit=30', signal)
  if (!Array.isArray(result) || !result.every(isRun)) throw new Error('Přehled tvorby se nepodařilo ověřit.')
  return result
}

export async function listPresets(signal: AbortSignal): Promise<CreationSet[]> {
  const presets: CreationSet[] = []
  for (let offset = 0; offset <= 100000; offset += 200) {
    const result = await read('/api/v1/creation-sets?enabled=true&limit=200&offset=' + offset, signal)
    if (!Array.isArray(result) || !result.every(isSet)) throw new Error('Předvolby se nepodařilo ověřit.')
    presets.push(...result)
    if (result.length < 200) break
  }
  return presets
}

export async function listSources(kind: 'articles' | 'lyrics', query: string, offset: number, signal: AbortSignal) {
  const params = new URLSearchParams({ q: query, limit: '21', offset: String(offset) })
  if (kind === 'articles') {
    params.set('decision', 'selected')
    params.set('current_only', 'true')
    const result = await read('/api/v1/articles?' + params, signal)
    if (!isArticlePage(result, 21)) throw new Error('Zprávy se nepodařilo ověřit.')
    return result.map(article => ({ title: article.title, source: article.feed_title, id: article.id, input: { article } as SongInput }))
  }
  params.set('status', 'approved')
  params.set('sources_current', 'true')
  const result = await read('/api/v1/lyrics?' + params, signal)
  if (!Array.isArray(result)) throw new Error('Texty se nepodařilo ověřit.')
  return result.flatMap(value => {
    const lyric = value as { id?: string; current?: { id?: string; title?: string }; source?: { article_id?: string; article_revision_id?: string; feed_title?: string } } | null
    const id = lyric?.id, current = lyric?.current, source = lyric?.source
    if (!id || !current?.id || !current.title || !source?.article_id || !source.article_revision_id) return []
    const detail: SongLyric = { id, revisionId: current.id, title: current.title, sourceTitle: source.feed_title ?? '', articleId: source.article_id, articleRevisionId: source.article_revision_id }
    return [{ title: detail.title, source: detail.sourceTitle, id, input: { lyric: detail } as SongInput }]
  })
}

export async function readLyricReview(documentId: string, expectedRevision: string, signal: AbortSignal): Promise<string> {
  const result = await read('/api/v1/lyrics/' + encodeURIComponent(documentId), signal)
  const current = (result as { current?: { id?: string; body?: string } } | null)?.current
  if (!current || current.id !== expectedRevision || typeof current.body !== 'string')
    throw new Error('Text se mezitím změnil. Zkontrolujte poslední verzi v knihovně.')
  return current.body
}

export async function listStyles(signal: AbortSignal): Promise<{ id: string; name: string }[]> {
  const styles = new Map<string, { id: string; name: string }>()
  for (let offset = 0; offset <= 100000; offset += 200) {
    const result = await read('/api/v1/music/styles?enabled=true&limit=200&offset=' + offset, signal)
    if (!Array.isArray(result) || !result.every(value => value && typeof value.id === 'string' && typeof value.name === 'string'))
      throw new Error('Hudební styly se nepodařilo ověřit.')
    for (const { id, name } of result) styles.set(id, { id, name })
    if (result.length < 200) break
  }
  return [...styles.values()]
}
