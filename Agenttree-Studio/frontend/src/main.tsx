import { StrictMode, Suspense } from "react"
import { createRoot } from "react-dom/client"
import { RouterProvider } from "react-router-dom"

import { initMotion } from "@/components/motion/preferences"
import { applyInitialTheme } from "@/components/theme-toggle"

import { preloadChatEntry, router } from "@/router"
import { AuthProvider } from "@/auth"
import { translationsReady } from "@/i18n"
import "@/index.css"
import "@/components/studio-experience.css"
import "@/components/orbit-experience.css"
import "@/components/approved-experience.css"
import "@/components/workspace-refinement.css"
import "@/components/motion/motion.css"
import "@/components/motion/creative.css"
import "@/components/technology/technology.css"
import "@/components/technology/adaptive-workspace.css"
import "@/components/tree/architect-save.css"
import "@/components/christmas/winter.css"
import "@/components/christmas/winter-character.css"
import "@/components/christmas/midnight.css"
import "@/components/product-layout.css"
import "@fontsource-variable/bricolage-grotesque"
import "@fontsource-variable/plus-jakarta-sans"
import "@fontsource-variable/noto-sans-thai"

applyInitialTheme()

initMotion()
const root = document.getElementById("root")!
root.classList.add("motion-scope")
preloadChatEntry(window.location.pathname, window.location.search)
void translationsReady.then(() => createRoot(root).render(
  <StrictMode>
    <AuthProvider><Suspense fallback={null}><RouterProvider router={router} /></Suspense></AuthProvider>
  </StrictMode>,
))
