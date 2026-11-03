/** Produce a bounded traversal of the current playlist, never more than one cycle. */
export function candidateIndices(length: number, current: number | null, repeat: boolean, startAt: number | null = null): number[] {
  if (!Number.isInteger(length) || length < 0 || length > 1000) throw new Error('Playlist není platný.')
  if (current !== null && (!Number.isInteger(current) || current < 0 || current >= length)) throw new Error('Aktuální skladba byla z playlistu odebrána.')
  if (startAt !== null && (current !== null || !Number.isInteger(startAt) || startAt < 0 || startAt >= length)) throw new Error('Vybraná skladba už není v playlistu.')
  if (!length) return []
  if (startAt !== null) return Array.from({ length: repeat ? length : length - startAt }, (_, i) => (startAt + i) % length)
  if (current === null) return Array.from({ length }, (_, i) => i)
  const count = repeat ? length : length - current - 1
  return Array.from({ length: count }, (_, i) => (current + i + 1) % length)
}

export class Unplayable extends Error {
  constructor() { super('Skladba nebo její zdroj vyžaduje kontrolu. Přehrávání se zastavilo.') }
}

export async function chooseEntry<T>(entries: T[], current: number | null, repeat: boolean, skipInvalid: boolean,
                                      tryPlay: (entry: T) => Promise<'playing' | 'paused' | 'cancelled'>,
                                      cancelled: () => boolean, startAt: number | null = null) {
  let skipped = 0
  for (const index of candidateIndices(entries.length, current, repeat, startAt)) {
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
