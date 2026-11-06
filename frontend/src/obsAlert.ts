import type { ObsState } from './obsMonitor'

/** Match the age policy used by the dashboard and alert center. */
export function isObsSnapshotFresh(checkedAt: string, now = Date.now()): boolean {
  const observed = Date.parse(checkedAt)
  return Number.isFinite(now) && Number.isFinite(observed) && now - observed <= 35000 && observed - now <= 5000
}

/** Describe the monitor's own observation, never assert platform stream health. */
export function obsAlert(state: ObsState, now = Date.now()): string | null {
  if ((state.phase === 'retrying' || state.phase === 'error') && state.source !== null) {
    return 'Sledování OBS se přerušilo; aktuální stav vysílání není známý. Podrobnosti jsou ve Streamu.'
  }
  if (state.phase === 'watching' || state.phase === 'snapshot') {
    if (state.snapshot) {
      if (!isObsSnapshotFresh(state.snapshot.checked_at, now)) {
        return 'Poslední kontrola OBS není aktuální nebo nesouhlasí systémový čas; současný stav vysílání není známý.'
      }
    }
    const messages = []
    if (state.snapshot?.reconnecting) messages.push('OBS při poslední kontrole hlásilo opětovné připojování výstupu.')
    if (state.inactiveAfterActive) messages.push('Výstup OBS je při poslední kontrole neaktivní, ačkoli dříve aktivní byl; mohl být zastaven i úmyslně.')
    if (messages.length) return `${messages.join(' ')} Aktuální stav ověřte ve Streamu.`
  }
  return null
}
