/** Produce a bounded traversal of the current playlist, never more than one cycle. */
export function candidateIndices(length: number, current: number | null, repeat: boolean): number[] {
  if (!Number.isInteger(length) || length < 0 || length > 1000) throw new Error('Playlist není platný.')
  if (current !== null && (!Number.isInteger(current) || current < 0 || current >= length)) throw new Error('Aktuální skladba byla z playlistu odebrána.')
  if (!length) return []
  if (current === null) return Array.from({ length }, (_, i) => i)
  const count = repeat ? length : length - current - 1
  return Array.from({ length: count }, (_, i) => (current + i + 1) % length)
}

export class Unplayable extends Error {
  constructor() { super('Skladba nebo její zdroj vyžaduje kontrolu. Přehrávání se zastavilo.') }
}

export async function chooseEntry<T>(entries: T[], current: number | null, repeat: boolean, skipInvalid: boolean,
                                      tryPlay: (entry: T) => Promise<'playing' | 'paused' | 'cancelled'>,
                                      cancelled: () => boolean) {
  let skipped = 0
  for (const index of candidateIndices(entries.length, current, repeat)) {
    if (cancelled()) return { played: false, skipped, phase: 'cancelled' as const }
    try {
      const phase = await tryPlay(entries[index])
      if (cancelled() || phase === 'cancelled') return { played: false, skipped, phase: 'cancelled' as const }
      return { played: true, skipped, phase }
    } catch (error) {
      if (cancelled()) return { played: false, skipped, phase: 'cancelled' as const }
      if (error instanceof Unplayable && skipInvalid) { skipped++; continue }
      throw error
    }
  }
  if (skipped) throw new Error(`Žádnou z ${skipped} zkontrolovaných skladeb nelze přehrát.`)
  return { played: false, skipped, phase: 'finished' as const }
}
