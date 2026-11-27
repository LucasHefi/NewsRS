import { useId, useRef } from 'react'
import { Trash2 } from 'lucide-react'

export function CatalogDeleteButton({ label, name, description, disabled, onConfirm }: {
  label: string; name: string; description?: string; disabled: boolean; onConfirm: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const heading = useId()
  const descriptionId = useId()
  return <>
    <button type="button" className="catalog-delete-button" disabled={disabled} onClick={() => dialog.current?.showModal()}>
      <Trash2 size={16} aria-hidden />{label}
    </button>
    <dialog ref={dialog} className="song-dialog catalog-discard-dialog" role="alertdialog" aria-labelledby={heading} aria-describedby={descriptionId}>
      <h2 id={heading}>{label}?</h2>
      <p id={descriptionId}>„{name}“ {description ?? 'zmizí z knihovny a z nabídky pro tvorbu. Uložené skladby a jejich údaje zůstanou dostupné.'}</p>
      <div className="song-dialog-footer">
        <button type="button" className="song-secondary" autoFocus onClick={() => dialog.current?.close()}>Zrušit</button>
        <button type="button" className="catalog-delete-confirm" disabled={disabled} onClick={() => {
          dialog.current?.close()
          onConfirm()
        }}>{label}</button>
      </div>
    </dialog>
  </>
}
