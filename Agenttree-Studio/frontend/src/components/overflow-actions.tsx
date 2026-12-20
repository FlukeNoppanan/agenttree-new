import { Ellipsis } from "lucide-react"
import { useEffect, useRef, type ReactNode } from "react"
import { useTranslation } from "react-i18next"

export function OverflowActions({ children, label }: { children: ReactNode; label?: string }) {
  const { t } = useTranslation()
  const disclosure = useRef<HTMLDetailsElement>(null)
  const trigger = useRef<HTMLElement>(null)

  useEffect(() => {
    function closeOutside(event: PointerEvent) {
      const element = disclosure.current
      if (element?.open && !element.contains(event.target as Node)) element.open = false
    }
    document.addEventListener("pointerdown", closeOutside)
    return () => document.removeEventListener("pointerdown", closeOutside)
  }, [])

  function close() {
    if (!disclosure.current?.open) return
    disclosure.current.open = false
    trigger.current?.focus()
  }

  return (
    <details ref={disclosure} className="studio-overflow" onKeyDown={event => {
      if (event.key === "Escape" && disclosure.current?.open) {
        event.stopPropagation()
        close()
      }
    }} onBlur={event => {
      if (!event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false
    }}>
      <summary ref={trigger} aria-label={label ?? t("refinement.moreActions")} title={label ?? t("refinement.moreActions")}>
        <Ellipsis aria-hidden="true" className="size-5" />
      </summary>
      <div className="studio-overflow-content" onClick={event => {
        if ((event.target as Element).closest("button:not(:disabled), a[href]")) close()
      }}>
        {children}
      </div>
    </details>
  )
}
