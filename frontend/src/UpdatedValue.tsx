import { useLayoutEffect, useRef } from 'react'

/** Animate only a value that actually changed, never its surrounding panel. */
export function UpdatedValue({ value }: { value: string | number }) {
  const element = useRef<HTMLSpanElement>(null)
  const previous = useRef(value)
  useLayoutEffect(() => {
    if (Object.is(previous.current, value)) return
    previous.current = value
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches || !element.current?.animate) return
    const animation = element.current.animate(
      [{ opacity: .65, transform: 'translateY(2px)' }, { opacity: 1, transform: 'translateY(0)' }],
      { duration: 160, easing: 'ease-out' },
    )
    return () => animation.cancel()
  }, [value])
  return <span className="updated-value" ref={element}>{value}</span>
}
