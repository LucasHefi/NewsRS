/** A current warning from an already-running local monitor, not platform delivery. */
export type OperationalNotice = { id: 'obs-direct' | 'obs-background' | 'live-effect' | 'live-audio'; text: string; source: string; checkedAt: number | null }
