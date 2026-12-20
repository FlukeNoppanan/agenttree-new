import { TechnologyArt, technologyForPath } from "@/components/technology/technology-art"
import type { ReactNode } from "react"

interface PageHeaderProps {
  title: string
  description: string
  action?: ReactNode
}

export function PageHeader({ title, description, action }: PageHeaderProps) {
  const technology = technologyForPath(typeof window === "undefined" ? "/" : window.location.pathname)
  return (
    <header className="studio-page-header tech-page-header">
      <div className="tech-title-lockup">
        <div className="tech-title-line"><h1>{title}</h1><TechnologyArt kind={technology} location="page-heading" ambient /></div>
        <p>{description}</p>
      </div>
      {action ? <div className="studio-page-actions flex min-w-0 max-w-full flex-wrap gap-2">{action}</div> : null}
    </header>
  )
}
