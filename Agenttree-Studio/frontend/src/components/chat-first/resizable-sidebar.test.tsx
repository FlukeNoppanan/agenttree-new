import { fireEvent, render, screen } from "@testing-library/react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { beforeEach, describe, expect, it, vi } from "vitest"
import i18n from "@/i18n"
import { api } from "@/lib/api"
import { ChatFirstLayout } from "./layout"
import {
  SIDEBAR_DEFAULT_WIDTH,
  SIDEBAR_MAX_WIDTH,
  SIDEBAR_MIN_WIDTH,
  SIDEBAR_STORAGE_KEY,
  clampSidebarWidth,
  effectiveSidebarMax,
  readStoredSidebarWidth,
  snapSidebarWidth,
  stepSidebarSnap,
} from "./sidebar-resize"

const auth = vi.hoisted(() => ({
  user: {
    id: "user-resize",
    username: "fluke",
    display_name: "Fluke",
    is_admin: true,
    is_primary_admin: true,
    permissions: ["use_trees", "manage_trees_agents", "view_executions", "manage_providers_models"],
  },
  setUser: vi.fn(),
  can: () => true,
}))

vi.mock("@/auth", () => ({ useAuth: () => auth }))

function mountLayout() {
  return render(
    <MemoryRouter initialEntries={["/chat"]}>
      <Routes>
        <Route element={<ChatFirstLayout />}>
          <Route path="/chat" element={<div data-testid="chat-body">Chat content</div>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )
}

describe("Bounded Resizable Left Sidebar", () => {
  beforeEach(async () => {
    vi.restoreAllMocks()
    localStorage.clear()
    Object.defineProperty(window, "innerWidth", { configurable: true, writable: true, value: 1440 })
    await i18n.changeLanguage("en")
    vi.spyOn(api, "chatHistory").mockResolvedValue({ items: [], next_offset: null })
  })

  it("enforces hard min/max bounds, 32vw medium-screen cap, and ±14px snap points", () => {
    expect(clampSidebarWidth(100, 1440)).toBe(SIDEBAR_MIN_WIDTH)
    expect(clampSidebarWidth(500, 1440)).toBe(SIDEBAR_MAX_WIDTH)
    expect(effectiveSidebarMax(1440)).toBe(360)
    expect(effectiveSidebarMax(1000)).toBe(320) // 32% of 1000px
    expect(clampSidebarWidth(360, 1000)).toBe(320)

    // Snap within ±14px of 220, 256, 340
    expect(snapSidebarWidth(232, 1440)).toBe(220)
    expect(snapSidebarWidth(244, 1440)).toBe(256)
    expect(snapSidebarWidth(268, 1440)).toBe(256)
    expect(snapSidebarWidth(330, 1440)).toBe(340)
    expect(snapSidebarWidth(352, 1440)).toBe(340)
    // Beyond snap zone stays smooth clamped value
    expect(snapSidebarWidth(295, 1440)).toBe(295)
    expect(snapSidebarWidth(360, 1440)).toBe(360)

    // Keyboard stepping across blocks
    expect(stepSidebarSnap(256, -1, 1440)).toBe(220)
    expect(stepSidebarSnap(256, 1, 1440)).toBe(340)
    expect(stepSidebarSnap(340, -1, 1440)).toBe(256)

    // Corrupted / out-of-range storage is always clamped
    localStorage.setItem(SIDEBAR_STORAGE_KEY, "999")
    expect(readStoredSidebarWidth(1440)).toBe(360)
    localStorage.setItem(SIDEBAR_STORAGE_KEY, "80")
    expect(readStoredSidebarWidth(1440)).toBe(220)
    localStorage.setItem(SIDEBAR_STORAGE_KEY, "not-a-number")
    expect(readStoredSidebarWidth(1440)).toBe(SIDEBAR_DEFAULT_WIDTH)
  })

  it("clamps drag to 220px/360px, snaps near 340px, persists to localStorage, resets on double-click, and preserves collapse/expand", () => {
    const { container, unmount } = mountLayout()
    const shell = container.querySelector(".cf-shell") as HTMLElement
    const handle = screen.getByRole("separator", { name: "Resize sidebar" })

    expect(handle).toHaveAttribute("aria-orientation", "vertical")
    expect(handle).toHaveAttribute("aria-valuemin", "220")
    expect(handle).toHaveAttribute("aria-valuemax", "360")
    expect(handle).toHaveAttribute("aria-valuenow", "256")
    expect(shell.style.getPropertyValue("--cf-sidebar-width")).toBe("256px")

    // Drag far left -> clamps to 220px
    fireEvent.mouseDown(handle, { button: 0, clientX: 256 })
    expect(shell).toHaveAttribute("data-resizing", "true")
    fireEvent.mouseMove(window, { clientX: 50 })
    expect(handle).toHaveAttribute("aria-valuenow", "220")
    expect(shell.style.getPropertyValue("--cf-sidebar-width")).toBe("220px")
    fireEvent.mouseUp(window)
    expect(shell).toHaveAttribute("data-resizing", "false")
    expect(localStorage.getItem(SIDEBAR_STORAGE_KEY)).toBe("220")

    // Drag far right -> clamps to 360px
    fireEvent.mouseDown(handle, { button: 0, clientX: 220 })
    fireEvent.mouseMove(window, { clientX: 700 })
    expect(handle).toHaveAttribute("aria-valuenow", "360")
    fireEvent.mouseUp(window)
    expect(localStorage.getItem(SIDEBAR_STORAGE_KEY)).toBe("360")

    // Drag to 332px (within ±14px of 340px) -> snaps to 340px on release and persists
    fireEvent.mouseDown(handle, { button: 0, clientX: 360 })
    fireEvent.mouseMove(window, { clientX: 332 })
    expect(handle).toHaveAttribute("aria-valuenow", "332")
    fireEvent.mouseUp(window)
    expect(handle).toHaveAttribute("aria-valuenow", "340")
    expect(shell.style.getPropertyValue("--cf-sidebar-width")).toBe("340px")
    expect(localStorage.getItem(SIDEBAR_STORAGE_KEY)).toBe("340")

    // Collapse hides handle; re-expand restores 340px
    const toggle = screen.getByRole("button", { name: "Product navigation" })
    fireEvent.click(toggle)
    expect(shell).toHaveAttribute("data-compact", "true")
    expect(screen.queryByRole("separator", { name: "Resize sidebar" })).not.toBeInTheDocument()
    fireEvent.click(toggle)
    expect(shell).toHaveAttribute("data-compact", "false")
    expect(screen.getByRole("separator", { name: "Resize sidebar" })).toHaveAttribute("aria-valuenow", "340")

    // Remount restores persisted 340px from localStorage
    unmount()
    const remounted = mountLayout()
    const remountHandle = screen.getByRole("separator", { name: "Resize sidebar" })
    expect(remountHandle).toHaveAttribute("aria-valuenow", "340")
    expect((remounted.container.querySelector(".cf-shell") as HTMLElement).style.getPropertyValue("--cf-sidebar-width")).toBe("340px")

    // Double-click resets back to 256px
    fireEvent.doubleClick(remountHandle)
    expect(remountHandle).toHaveAttribute("aria-valuenow", "256")
    expect(localStorage.getItem(SIDEBAR_STORAGE_KEY)).toBe("256")

    // Keyboard ArrowRight / ArrowLeft steps across snap blocks
    fireEvent.keyDown(remountHandle, { key: "ArrowRight" })
    expect(remountHandle).toHaveAttribute("aria-valuenow", "340")
    fireEvent.keyDown(remountHandle, { key: "ArrowLeft" })
    expect(remountHandle).toHaveAttribute("aria-valuenow", "256")
    fireEvent.keyDown(remountHandle, { key: "ArrowLeft" })
    expect(remountHandle).toHaveAttribute("aria-valuenow", "220")
  })
})
