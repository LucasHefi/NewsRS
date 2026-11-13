import { entryNeedsReview, type Entry } from './playlistValidation.ts'
export type AlertKey = 'disk' | 'feeds' | 'jobs' | 'gpu_temperature'
export type AlertIssue = { key: AlertKey; severity: 'warning' | 'critical'; count: number }
export type Priority = { id: string; severity: 'critical' | 'warning' | 'active'; text: string; page: 'sources' | 'music' | 'playlist' | 'statistics' | 'stream' | null; source: 'alerts' | 'playlist' | 'jobs' | 'operational'; sourceLabel?: string; checkedAt?: number | null; queueFilter?: 'running' | 'cancel_requested' }
export type PlaylistCheck = { entries: Pick<Entry, 'approved' | 'file_present' | 'source_current' | 'lyric_current' | 'duration_seconds'>[] }
export type JobCheck = { active: { title: string; status: 'running' | 'cancel_requested' }[]; waiting: number }

export function priorities(alerts: AlertIssue[] | null, playlist: PlaylistCheck | null, jobs: JobCheck | null): Priority[] {
  const result: Priority[] = []
  const labels: Record<AlertKey, { text: string; page: Priority['page'] }> = {
    disk: { text: 'Nedostatek volného místa. Uvolněte místo na disku s daty NewsRS', page: null },
    feeds: { text: 'Zdroje zpráv vyžadující kontrolu', page: 'sources' },
    jobs: { text: 'Selhané nebo přerušené hudební úlohy za posledních 24 hodin', page: 'music' },
    gpu_temperature: { text: 'Zvýšená teplota GPU', page: 'statistics' },
  }
  const addAlerts = (level: 'critical' | 'warning') => {
    for (const item of alerts ?? []) if (item.severity === level) {
      result.push({ id:`alert-${item.key}`, severity:level, text:item.key === 'disk' ? labels[item.key].text : `${labels[item.key].text}: ${item.count}`, page:labels[item.key].page, source:'alerts' })
    }
  }
  addAlerts('critical')
  const invalid = playlist?.entries.filter(entryNeedsReview).length ?? 0
  if (invalid) result.push({ id:'playlist-invalid',severity:'warning',text:`Položky playlistu vyžadující kontrolu: ${invalid}`,page:'playlist',source:'playlist' })
  addAlerts('warning')
  if (jobs?.active.length) {
    const first=jobs.active[0]
    result.push({ id:'jobs-active',severity:'active',text:`${first.status==='cancel_requested'?'Fronta hlásí čekání na zastavení':'Fronta hlásí rozpracovanou úlohu'}: ${first.title}${jobs.active.length>1?` · rozpracovaných úloh: ${jobs.active.length===20?'alespoň ':''}${jobs.active.length}`:''}`,page:'music',source:'jobs',queueFilter:first.status })
  }
  if (jobs && jobs.waiting>0) result.push({id:'jobs-waiting',severity:'active',text:`Čekající hudební úlohy: ${jobs.waiting}`,page:'music',source:'jobs'})
  return result
}
