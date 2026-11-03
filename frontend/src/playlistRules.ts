/** Produce a bounded traversal of the current playlist, never more than one cycle. */
export function candidateIndices(length: number, current: number | null, repeat: boolean, startAt: number | null = null,
                                 direction: 'forward' | 'backward' = 'forward'): number[] {
  if (!Number.isInteger(length) || length < 0 || length > 1000) throw new Error('Playlist není platný.')
  if (current !== null && (!Number.isInteger(current) || current < 0 || current >= length)) throw new Error('Aktuální skladba byla z playlistu odebrána.')
  if (startAt !== null && (current !== null || !Number.isInteger(startAt) || startAt < 0 || startAt >= length)) throw new Error('Vybraná skladba už není v playlistu.')
  if (direction !== 'forward' && direction !== 'backward') throw new Error('Směr přehrávání není platný.')
  if (direction === 'backward' && (startAt !== null || current === null)) throw new Error('Předchozí skladbu nelze určit.')
  if (!length) return []
  if (startAt !== null) return Array.from({ length: repeat ? length : length - startAt }, (_, i) => (startAt + i) % length)
  if (current === null) return Array.from({ length }, (_, i) => i)
  if (direction === 'backward') {
    // At the beginning, start the first track again unless repeat wraps to the end.
    if (current === 0 && !repeat) return [0]
    const count = repeat ? length : current
    return Array.from({ length: count }, (_, i) => (current - i - 1 + length) % length)
  }
  const count = repeat ? length : length - current - 1
  return Array.from({ length: count }, (_, i) => (current + i + 1) % length)
}

export class Unplayable extends Error {
  constructor() { super('Skladba nebo její zdroj vyžaduje kontrolu. Přehrávání se zastavilo.') }
}

export async function chooseEntry<T>(entries: T[], current: number | null, repeat: boolean, skipInvalid: boolean,
                                      tryPlay: (entry: T) => Promise<'playing' | 'paused' | 'cancelled'>,
                                      cancelled: () => boolean, startAt: number | null = null,
                                      direction: 'forward' | 'backward' = 'forward') {
  let skipped = 0
  for (const index of candidateIndices(entries.length, current, repeat, startAt, direction)) {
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
