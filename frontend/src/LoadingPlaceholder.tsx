import { useEffect, useState } from 'react'

export function LoadingPlaceholder({ label }: { label: string }) {
  const [visible, setVisible] = useState(false)
  useEffect(() => {
    const timer = window.setTimeout(() => setVisible(true), 200)
    return () => window.clearTimeout(timer)
  }, [])

  return <div className="loading-placeholder" role="status">
    {visible && <><span>{label}</span><span className="loading-placeholder-lines" aria-hidden="true"><i /><i /><i /></span></>}
  </div>
}
