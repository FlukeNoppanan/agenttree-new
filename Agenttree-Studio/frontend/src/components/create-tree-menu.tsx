import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { Boxes, ChevronDown, ListChecks, PanelsTopLeft, Plus, Sparkles } from 'lucide-react'
import { useLocation, useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { creationUrl, originOfPage } from '@/lib/creation-navigation'

/** Matches the existing account menu interaction, including keyboard and outside dismissal. */
export function CreateTreeMenu({ label, variant = 'default', className, includeTemplates = true }: {
  label?: string; variant?: 'default' | 'outline' | 'ghost'; className?: string; includeTemplates?: boolean
}) {
  const { t } = useTranslation(), navigate = useNavigate(), id = useId()
  const origin = originOfPage(useLocation().pathname)
  const [open, setOpen] = useState(false)
  const container = useRef<HTMLDivElement>(null), trigger = useRef<HTMLButtonElement>(null)
  const popup = useRef<HTMLDivElement>(null)
  const items = () => [...(container.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]') ?? [])]
  function dismiss() { setOpen(false); trigger.current?.focus() }
  useEffect(() => {
    if (!open) return
    items()[0]?.focus()
    function outside(event: PointerEvent) { if (!container.current?.contains(event.target as Node)) setOpen(false) }
    document.addEventListener('pointerdown', outside)
    return () => document.removeEventListener('pointerdown', outside)
  }, [open])
  useLayoutEffect(() => {
    const panel = popup.current
    if (!open || !panel) return
    function align() {
      if (!panel) return
      panel.style.translate = ""
      const bounds = panel.getBoundingClientRect()
      const inset = 8
      const shift = Math.max(inset - bounds.left, 0) - Math.max(bounds.right - window.innerWidth + inset, 0)
      panel.style.translate = `${shift}px`
    }
    align()
    window.addEventListener("resize", align)
    return () => window.removeEventListener("resize", align)
  }, [open])
  function choose(path: string) { setOpen(false); navigate(path === '/templates' ? path : creationUrl(path, origin)) }
  return <div ref={container} className={`relative inline-flex ${className ?? ''}`} onBlur={event => {
    if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false)
  }} onKeyDown={event => {
    if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); dismiss() }
    if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
      event.preventDefault()
      if (!open) { setOpen(true); return }
      const all = items(), index = all.indexOf(document.activeElement as HTMLButtonElement)
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? all.length - 1 : (index + (event.key === 'ArrowDown' ? 1 : -1) + all.length) % all.length
      all[next]?.focus()
    }
  }}>
    <Button variant={variant} aria-haspopup="menu" aria-expanded={open} aria-controls={open ? id : undefined}
      onClick={() => setOpen(value => !value)} onFocus={event => { trigger.current = event.currentTarget }}>
      <Plus className="size-4" />{label ?? t('creationNavigation.create')}<ChevronDown className="size-3.5" />
    </Button>
    {open && <div ref={popup} id={id} role="menu" aria-label={t('consolidation.createMenu')} className="absolute right-0 top-full z-50 mt-1 w-72 max-w-[calc(100vw-2rem)] rounded-md border border-border-strong bg-elevated p-1 shadow-[var(--shadow-lifted)]">
      {([
        [t('architect.title'), 'architectHelp', '/trees/new/architect', Sparkles],
        [t('refinement.visualBuilder'), 'visualHelp', '/trees/new/visual', PanelsTopLeft],
        [t('creationNavigation.guidedWizard'), 'wizardHelp', '/trees/new/advanced', ListChecks],
        [t('creationNavigation.browseTemplates'), 'templateHelp', '/templates', Boxes],
      ] as const).filter(([, , path]) => includeTemplates || path !== '/templates').map(([name, help, path, Icon]) => <button key={path} type="button" role="menuitem" onClick={() => choose(path)}
        className="flex w-full items-start gap-3 rounded-sm px-3 py-2.5 text-left hover:bg-accent focus-visible:bg-accent focus-visible:outline-2 focus-visible:outline-primary">
        <Icon className="mt-0.5 size-4 shrink-0 text-primary" /><span><span className={`block text-sm font-medium ${help === "architectHelp" ? "text-primary" : ""}`}>{name}</span><span className="block text-xs text-muted-foreground">{t(help === "architectHelp" ? "architect.recommended" : help === "templateHelp" ? "creationNavigation.templateHelp" : `consolidation.${help}`)}</span></span>
      </button>)}
    </div>}
  </div>
}
