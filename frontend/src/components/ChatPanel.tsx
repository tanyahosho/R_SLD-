import { useCallback, useEffect, useRef, useState } from 'react'
import { toApp } from '../uiZoom'
import type { CSSProperties } from 'react'

const KEY = 'onelineChatPanel'
const MIN_W = 280
const DEFAULT_W = 400
const STEP = 24
/** the chat never takes more than this share of the window, so the drawing keeps room */
const MAX_SHARE = 0.6

const maxW = () => Math.max(MIN_W, Math.round(toApp(window.innerWidth) * MAX_SHARE))
const clampW = (w: number) => Math.min(maxW(), Math.max(MIN_W, Math.round(w)))

function load(): { open: boolean; width: number } {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) ?? '{}') as { open?: boolean; width?: number }
    return { open: v.open !== false, width: typeof v.width === 'number' ? v.width : DEFAULT_W }
  } catch {
    return { open: true, width: DEFAULT_W }
  }
}

/* One state for every chat column (Generate and Compare): change the width or hide it on one page
   and the other page follows. Remembered in this browser. */
type PanelState = { open: boolean; width: number }
let shared: PanelState = load()
const listeners = new Set<(s: PanelState) => void>()
function update(f: (s: PanelState) => PanelState) {
  const next = f(shared)
  if (next === shared) return
  shared = next
  try { localStorage.setItem(KEY, JSON.stringify(shared)) } catch { /* private mode: not remembered */ }
  listeners.forEach((l) => l(shared))
}

/** The chat column: open or closed, and its width (dragged at its edge). */
export function useChatPanel() {
  const [state, setState] = useState(shared)
  useEffect(() => {
    listeners.add(setState)
    setState(shared)
    return () => { listeners.delete(setState) }
  }, [])
  const open = state.open
  const width = clampW(state.width)
  // a smaller window: keep the chat within its share
  useEffect(() => {
    const onResize = () => update((s) => (s.width > maxW() ? { ...s, width: maxW() } : s))
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])
  const setOpen = useCallback((o: boolean) => update((s) => (s.open === o ? s : { ...s, open: o })), [])
  const setWidth = useCallback((w: number) => update((s) => ({ ...s, width: clampW(w) })), [])
  const style = { '--chat-w': `${width}px` } as CSSProperties
  return { open, width, setOpen, setWidth, style }
}

/** The drag handle on the chat's right edge: drag, arrow keys, double-click for the default width. */
export function ChatResizer({ width, onWidth, onClose }: { width: number; onWidth: (w: number) => void; onClose: () => void }) {
  const drag = useRef<{ x: number; w: number; id: number } | null>(null)
  const [active, setActive] = useState(false)
  return (
    <div
      className={`chat-resizer ${active ? 'chat-resizer-active' : ''}`}
      role="separator"
      aria-orientation="vertical"
      aria-label="Chat width"
      aria-valuemin={MIN_W}
      aria-valuemax={maxW()}
      aria-valuenow={width}
      tabIndex={0}
      title="Drag to change the chat width, double-click for the default"
      onPointerDown={(e) => {
        if (e.button !== 0) return
        e.preventDefault()
        drag.current = { x: e.clientX, w: width, id: e.pointerId }
        e.currentTarget.setPointerCapture(e.pointerId)
        setActive(true)
      }}
      onPointerMove={(e) => {
        const d = drag.current
        if (d && d.id === e.pointerId) onWidth(d.w + toApp(e.clientX - d.x))
      }}
      onPointerUp={(e) => {
        const d = drag.current
        if (!d || d.id !== e.pointerId) return
        drag.current = null
        setActive(false)
        // dragged well past the narrowest width: close the chat
        if (d.w + toApp(e.clientX - d.x) < MIN_W - 120) onClose()
      }}
      onPointerCancel={() => { drag.current = null; setActive(false) }}
      onDoubleClick={() => onWidth(DEFAULT_W)}
      onKeyDown={(e) => {
        if (e.key === 'ArrowLeft') { e.preventDefault(); onWidth(width - STEP) }
        if (e.key === 'ArrowRight') { e.preventDefault(); onWidth(width + STEP) }
        if (e.key === 'Home') { e.preventDefault(); onWidth(MIN_W) }
        if (e.key === 'End') { e.preventDefault(); onWidth(maxW()) }
      }}
    />
  )
}
