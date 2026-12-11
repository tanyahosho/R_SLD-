import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'

const MIN = 1
const MAX = 8
const STEP = 1.25
const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v))

interface Props {
  /** Natural size of the content (any unit): only its aspect ratio and fit matter */
  natural: { w: number; h: number } | null
  /** Text / links shown at the left of the bar */
  barLeft?: ReactNode
  tall?: boolean
  /** Called with the content's size on screen in CSS pixels (a PDF can render sharper when it grows) */
  onDisplaySize?: (w: number, h: number) => void
  /** The drawing: it is stretched to fill the zoomed box (width / height 100%) */
  children: ReactNode
  /** Shown over the frame instead of the content (loading / error text) */
  message?: ReactNode
}

/**
 * A drawing that zooms by itself, never the page: Ctrl + wheel or a trackpad pinch zooms towards the
 * pointer, drag moves it, double-click zooms in, the buttons zoom around the centre, Fit goes back.
 */
export function ZoomPane({ natural, barLeft, tall, onDisplaySize, children, message }: Props) {
  const frameRef = useRef<HTMLDivElement>(null)
  const [box, setBox] = useState({ w: 0, h: 0 })
  const [zoom, setZoom] = useState(1)
  const zoomRef = useRef(1)
  const pending = useRef<{ fx: number; fy: number; px: number; py: number } | null>(null)
  const drag = useRef<{ x: number; y: number; sl: number; st: number; id: number } | null>(null)
  const [dragging, setDragging] = useState(false)

  // the frame's own size: the drawing fits it at zoom 1. Measured without its border but WITH the room
  // scrollbars take, so scrollbars showing up when zoomed in do not change the fit (no jump).
  useLayoutEffect(() => {
    const el = frameRef.current
    if (!el) return
    const measure = () => setBox({ w: el.offsetWidth - 2, h: el.offsetHeight - 2 })
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    measure()
    return () => ro.disconnect()
  }, [])

  const fit = natural && natural.w > 0 && natural.h > 0 && box.w > 0 ? Math.min(box.w / natural.w, box.h / natural.h) : 0
  const w = natural ? natural.w * fit * zoom : 0
  const h = natural ? natural.h * fit * zoom : 0

  /** Zoom to `next`, keeping the drawing point under (px, py) (frame pixels; default: the centre) still. */
  const zoomAt = useCallback((next: number, px?: number, py?: number) => {
    const el = frameRef.current
    const cur = zoomRef.current
    next = clamp(next, MIN, MAX)
    if (!el || !natural || !fit || Math.abs(next - cur) < 1e-3) return
    const cw = natural.w * fit * cur
    const ch = natural.h * fit * cur
    const x = px ?? el.clientWidth / 2
    const y = py ?? el.clientHeight / 2
    const ox = Math.max(0, (el.clientWidth - cw) / 2)   // the drawing is centred while it is smaller than the frame
    const oy = Math.max(0, (el.clientHeight - ch) / 2)
    pending.current = { fx: (el.scrollLeft + x - ox) / cw, fy: (el.scrollTop + y - oy) / ch, px: x, py: y }
    zoomRef.current = next
    setZoom(next)
  }, [natural, fit])

  // after the drawing got its new size: scroll so the same point is under the pointer again
  useLayoutEffect(() => {
    const el = frameRef.current
    const p = pending.current
    if (!el || !p) return
    pending.current = null
    const ox = Math.max(0, (el.clientWidth - w) / 2)
    const oy = Math.max(0, (el.clientHeight - h) / 2)
    el.scrollLeft = p.fx * w + ox - p.px
    el.scrollTop = p.fy * h + oy - p.py
  }, [w, h])

  useEffect(() => {
    if (w && h) onDisplaySize?.(w, h)
  }, [w, h, onDisplaySize])

  // Ctrl + wheel and trackpad pinch (the browser sends it as Ctrl + wheel): zoom the drawing, not the page.
  // A plain wheel scrolls the drawing when it is zoomed in, else the page as usual.
  useEffect(() => {
    const el = frameRef.current
    if (!el) return
    const onWheel = (e: WheelEvent) => {
      if (!(e.ctrlKey || e.metaKey)) return
      e.preventDefault()
      const r = el.getBoundingClientRect()
      const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY
      zoomAt(zoomRef.current * Math.exp(-dy * 0.002), e.clientX - r.left, e.clientY - r.top)
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => el.removeEventListener('wheel', onWheel)
  }, [zoomAt])

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    const el = frameRef.current
    if (!el || e.button !== 0 || zoomRef.current <= MIN) return
    drag.current = { x: e.clientX, y: e.clientY, sl: el.scrollLeft, st: el.scrollTop, id: e.pointerId }
    el.setPointerCapture(e.pointerId)
    setDragging(true)
  }
  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const el = frameRef.current
    const d = drag.current
    if (!el || !d || d.id !== e.pointerId) return
    el.scrollLeft = d.sl - (e.clientX - d.x)
    el.scrollTop = d.st - (e.clientY - d.y)
  }
  const endDrag = (e: React.PointerEvent<HTMLDivElement>) => {
    if (drag.current?.id !== e.pointerId) return
    drag.current = null
    setDragging(false)
  }
  const onDoubleClick = (e: React.MouseEvent<HTMLDivElement>) => {
    const r = e.currentTarget.getBoundingClientRect()
    if (zoomRef.current >= MAX / 2) zoomAt(MIN)
    else zoomAt(zoomRef.current * 2, e.clientX - r.left, e.clientY - r.top)
  }

  return (
    <div className={`cmp-doc ${tall ? 'cmp-doc-tall' : ''}`}>
      <div className="cmp-doc-bar">
        {barLeft}
        <div className="zoom" role="group" aria-label="Zoom">
          <button onClick={() => zoomAt(zoomRef.current / STEP)} disabled={zoom <= MIN} aria-label="Zoom out">−</button>
          <output aria-live="polite" title="Ctrl + mouse wheel or pinch to zoom, drag to move, double-click to zoom in">
            {Math.round(zoom * 100)}%
          </output>
          <button onClick={() => zoomAt(zoomRef.current * STEP)} disabled={zoom >= MAX} aria-label="Zoom in">+</button>
          <button className="zoom-fit" onClick={() => zoomAt(MIN)} disabled={zoom <= MIN} aria-label="Fit the drawing">Fit</button>
        </div>
      </div>
      <div
        ref={frameRef}
        className={`cmp-frame zoom-frame ${zoom > MIN ? 'zoom-in' : ''} ${dragging ? 'zoom-drag' : ''}`}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={endDrag}
        onPointerCancel={endDrag}
        onDoubleClick={onDoubleClick}
      >
        {message && <div className="hint cmp-frame-msg">{message}</div>}
        {/* stays mounted under a message, so a canvas can be drawn while "loading" shows */}
        <div className="zoom-content" hidden={!!message} style={{ width: w || undefined, height: h || undefined }}>
          {children}
        </div>
      </div>
    </div>
  )
}
