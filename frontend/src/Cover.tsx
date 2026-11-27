import { useState } from 'react'
import { AudioLines } from 'lucide-react'
import type { Entry } from './playlistValidation'

export function Cover({ entry, small = false }: { entry: Entry | null; small?: boolean }) {
  const [failed, fail] = useState('')
  const path = entry?.image_url
  const src = path && /^\/api\/v1\/articles\/[a-f0-9-]{36}\/cover$/.test(path) ? path + (small ? '?small=true' : '') : null
  return <div className={'deck-cover' + (small ? ' small' : '')} aria-hidden="true">
    {src && src !== failed ? <img src={src} alt="" loading={small ? 'lazy' : 'eager'} decoding="async" onError={() => fail(src)} /> :
      <div className="deck-sleeve"><AudioLines/><strong>NewsRS</strong></div>}
  </div>
}
