import { useEffect, useRef, useState } from 'react'
import { ListTree } from 'lucide-react'

/** Jump to the sections actually present, including panels loaded after navigation. */
export function SectionJump() {
  const control = useRef<HTMLDivElement>(null)
  const [sections, setSections] = useState<HTMLHeadingElement[]>([])
  useEffect(() => {
    const main = control.current?.closest('[data-section-scope]') ?? control.current?.closest('main')
    if (!main) return
    const collect = () => {
      const headings = Array.from(main.querySelectorAll<HTMLHeadingElement>('.panel-heading h2, section.panel > h2, #hardware-status-heading, #settings-agent-groups')).filter(heading => !heading.closest('[hidden]') && !heading.closest('details:not([open])'))
      setSections(previous => previous.length === headings.length && previous.every((h, i) => h === headings[i]) ? previous : headings)
    }
    collect()
    const observer = new MutationObserver(collect)
    observer.observe(main, { childList: true, subtree: true, attributes:true, attributeFilter:['open','hidden'] })
    return () => observer.disconnect()
  }, [])
  return <div className="section-jump" ref={control}>{sections.length > 1 && <label>
    <ListTree size={18} aria-hidden /><select aria-label="Přejít na část stránky" value="" onChange={event => {
      const heading = sections[Number(event.target.value)]
      if (!heading) return
      heading.tabIndex = -1
      heading.focus({ preventScroll: true })
      heading.scrollIntoView({ block: 'start' })
    }}>
      <option value="" disabled>Přejít na část stránky</option>
      {sections.map((heading, index) => <option key={index} value={index}>{heading.textContent}</option>)}
    </select>
  </label>}</div>
}
