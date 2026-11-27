import { useEffect, useId, useRef, useState } from 'react'
import { Trash2 } from 'lucide-react'

export function CatalogDeleteButton({ label, name, description, disabled, onConfirm }: {
  label: string; name: string; description?: string; disabled: boolean; onConfirm: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const closing = useRef(false)
  const timer = useRef<number | null>(null)
  const [isClosing, setClosing] = useState(false)
  const heading = useId()
  const descriptionId = useId()
  useEffect(() => () => { if (timer.current !== null) window.clearTimeout(timer.current) }, [])
  function finishCancel() {
    if (timer.current !== null) { window.clearTimeout(timer.current); timer.current = null }
    dialog.current?.close()
    closing.current = false
    setClosing(false)
  }
  function cancel() {
    if (closing.current) return
    closing.current = true
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) { finishCancel(); return }
    setClosing(true)
    timer.current = window.setTimeout(finishCancel, 220)
  }
  return <>
    <button type="button" className="catalog-delete-button" disabled={disabled} onClick={() => dialog.current?.showModal()}>
      <Trash2 size={16} aria-hidden />{label}
    </button>
    <dialog ref={dialog} className={`song-dialog catalog-discard-dialog${isClosing ? ' song-dialog-closing' : ''}`} role="alertdialog" aria-labelledby={heading} aria-describedby={descriptionId}
      onCancel={event => { event.preventDefault(); cancel() }}
      onKeyDownCapture={event => { if (closing.current) { event.preventDefault(); event.stopPropagation() } }}
      onAnimationEnd={event => { if (event.target === event.currentTarget && event.animationName === 'newsrs-dialog-exit' && closing.current) finishCancel() }}>
      <h2 id={heading}>{label}?</h2>
      <p id={descriptionId}>„{name}“ {description ?? 'zmizí z knihovny a z nabídky pro tvorbu. Uložené skladby a jejich údaje zůstanou dostupné.'}</p>
      <div className="song-dialog-footer">
        <button type="button" className="song-secondary" autoFocus onClick={cancel}>Zrušit</button>
        <button type="button" className="catalog-delete-confirm" disabled={disabled} onClick={() => {
          if (closing.current || disabled) return
          dialog.current?.close()
          onConfirm()
        }}>{label}</button>
      </div>
    </dialog>
  </>
}
