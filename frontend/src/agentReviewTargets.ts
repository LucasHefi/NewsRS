const databaseReviewTargets = {
 'agent-review-heading':['settings','Rozhodnutí o skladbách'],
 'agent-article-heading':['settings','Rozhodnutí o zprávách'],
 'agent-lyric-heading':['settings','Schvalování textů'],
 'agent-playlist-entry-heading':['settings','Změny playlistu'],
 'agent-playlist-heading':['settings','Pravidla playlistu'],
 'agent-feed-updates':['settings','Změny zdrojů'],
 'agent-feed-rules':['settings','Pravidla výběru zpráv'],
 'agent-feed-deletes':['settings','Odstranění zdrojů'],
 'agent-feed-conflicts':['settings','Sporné položky zdrojů'],
 'agent-opml':['settings','Import zdrojů OPML'],
 'agent-feed-refresh':['settings','Načítání zdrojů'],
 'agent-local-start':['settings','Spuštění místního přehrávače'],
 'agent-local-control':['settings','Ovládání místního přehrávače'],
 'agent-model-selection':['settings','Výběr hudebního modelu'],
 'agent-model-license':['models','Potvrzení podmínek modelu'],
 'agent-scene-library':['settings','Změny uložených scén'],
 'agent-scene-heading':['settings','Ovládání scén OBS'],
 'agent-stream-heading':['settings','Ovládání přenosu OBS'],
 'agent-obs-video-heading':['settings','Nastavení obrazu OBS'],
 'agent-obs-sync-heading':['settings','Synchronizace playlistu s OBS'],
 'agent-obs-vst-title':['settings','Přepnutí VST2 filtru v OBS'],
 'agent-obs-scene-create-title':['settings','Vytvoření scény v OBS'],
 'agent-hls-title':['settings','Ovládání zvukového mostu'],
 'agent-visual-title':['settings','Ovládání obrazového mostu'],
 'agent-visual-deletes':['settings','Odstranění obrazových médií'],
 'agent-backup-cleanup':['settings','Úklid dočasných kopií záloh'],
 'agent-work-link-cleanup':['settings','Úklid pracovních odkazů skladeb'],
 'agent-model-removal-title':['settings','Odstranění modelu'],
 'agent-session-title':['settings','Správa relací'],
 'agent-provider-changes-title':['settings','Změny přihlašovacích údajů'],
 'agent-manual-transfer-title':['models','Zastavení přenosu modelu'],
 'agent-partial-discard-title':['models','Odstranění rozpracovaného modelu'],
 'agent-engine-import-title':['models','Převzetí enginu'],
 'agent-music-start':['settings','Spuštění hudební úlohy'],
 'agent-vst3-scan':['settings','Kontrola VST3'],
 'agent-vst3-render':['settings','Render VST3'],
 'agent-vst3-preview':['settings','Náhled VST3'],
 'agent-vst3-recovery':['settings','Obnova VST3'],
 'agent-vst3-live-check-title':['music','Živá zkouška VST3'],
 'agent-vst3-snapshot-delete-title':['music','Odstranění kopie VST3'],
} as const
export const localReviewTargets = {
 'agent-ace-settings':['settings','Nastavení ACE-Step'],
 'agent-dataset-heading':['settings','Výběr dat pro další spuštění'],
 'agent-plugin-heading':['settings','Správa textových pluginů'],
} as const
export const reviewTargets = {...databaseReviewTargets,...localReviewTargets} as const
export type ReviewTarget = keyof typeof reviewTargets
export type LocalReviewItem = {request_id:string;status:'pending'|'approved'}
export function isLocalReviewList(value:unknown):value is LocalReviewItem[] {
 if(!Array.isArray(value)||value.length>25)return false
 const ids=new Set<string>(),uuid=/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/
 return value.every(item=>{if(!item||typeof item!=='object'||typeof item.request_id!=='string'||!uuid.test(item.request_id)||ids.has(item.request_id)||!['pending','approved'].includes(item.status))return false;ids.add(item.request_id);return true})
}
export type ReviewSummary = { observed_at:string; coverage:'database_only'; counts:{kind:ReviewTarget;count:number}[] }
export function isReviewSummary(value:unknown):value is ReviewSummary {
 if(!value||typeof value!=='object')return false
 const x=value as ReviewSummary
 if(typeof x.observed_at!=='string'||!Number.isFinite(Date.parse(x.observed_at))||x.coverage!=='database_only'||!Array.isArray(x.counts)||x.counts.length>Object.keys(databaseReviewTargets).length)return false
 const seen=new Set<string>()
 return x.counts.every(item=>!!item&&typeof item.kind==='string'&&Object.hasOwn(databaseReviewTargets,item.kind)&&!seen.has(item.kind)&&(seen.add(item.kind),true)&&Number.isSafeInteger(item.count)&&item.count>0&&item.count<=100000)
}
