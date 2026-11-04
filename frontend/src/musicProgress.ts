export type MusicProgressStage = 'nar_steps' | 'ace_preparing' | 'ace_generating' | 'ace_decoding' | 'ace_finishing'

const acePhases: Partial<Record<MusicProgressStage, string>> = {
  ace_preparing: 'příprava vstupů',
  ace_generating: 'generování hudby',
  ace_decoding: 'dekódování zvuku',
  ace_finishing: 'příprava výsledného audia',
}

export function musicProgressLabel(stage: MusicProgressStage | null | undefined, progress: number | null, steps?: number): string {
  const phase = stage ? acePhases[stage] : undefined
  if (phase) return `Poslední hlášená fáze ACE-Step: ${phase}. Nejde o procento dokončení.`
  if (progress === null) return 'Průběh není k dispozici.'
  if (stage === 'nar_steps' && typeof steps === 'number') return `Nejvyšší hlášený krok výpočtu zvuku: ${Math.round(progress * steps)} z ${steps}. Nejde o celkový průběh skladby.`
  return `Poslední hlášený průběh: ${Math.round(progress * 100)} %`
}
