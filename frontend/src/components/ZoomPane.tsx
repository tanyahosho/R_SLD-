import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { toApp } from '../uiZoom'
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
  /** A part to show: [x, y, w, h] as fractions of the drawing. When it changes, the drawing zooms in on it. */
  focus?: number[] | null
}

/**
 * A drawing that zooms by itself, never the page: Ctrl + wheel or a trackpad pinch zooms towards the
 * pointer, drag moves it, double-click zooms in, the buttons zoom around the centre, Fit goes back.
 */
export function ZoomPane({ natural, barLeft, tall, onDisplaySize, children, message, focus }: Props) {
  const frameRef = useRef<HTMLDivElement>(null)
  const [box, setBox] = useState({ w: 0, h: 0 })
  const [zoom, setZoom] = useState(1)
  const zoomRef = useRef(1)
  const pending = useRef<{ fx: number; fy: number; px: number; py: number } | null>(null)
  const drag = useRef<{ x: number; y: number; sl: number; st: number; id: number; moved: boolean } | null>(null)
  const [dragging, setDragging] = useState(false)
  // The wheel scrolls the drawing only after a click in it; before that (and once the pointer leaves it)
  // the wheel scrolls the screen, so moving over a drawing never traps the page's scrolling.
  const [active, setActive] = useState(false)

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

  // a part was picked (an Excel row clicked): zoom in so it fills about a third of the frame, centred
  const focusKey = focus ? focus.join(',') : ''
  useEffect(() => {
    const el = frameRef.current
    if (!el || !natural || !fit || !focus) return
    const [fx, fy, fw, fh] = focus
    const dw = natural.w * fit   // the drawing at zoom 1, in px
    const dh = natural.h * fit
    const cur = zoomRef.current
    // never zoom out to show a part: the user's own zoom stays (a part clicked on a zoomed drawing kept jumping away)
    const next = Math.max(cur, clamp(Math.min((0.35 * el.clientWidth) / Math.max(fw * dw, 1), (0.35 * el.clientHeight) / Math.max(fh * dh, 1)), MIN, 4))
    const cx = fx + fw / 2
    const cy = fy + fh / 2
    if (cur > MIN && Math.abs(next - cur) < 1e-3) {
      // zoomed in already: leave the view alone when the part is on screen (it was clicked there), else scroll to it
      const cw = dw * cur
      const ch = dh * cur
      const ox = Math.max(0, (el.clientWidth - cw) / 2)
      const oy = Math.max(0, (el.clientHeight - ch) / 2)
      const left = fx * cw + ox - el.scrollLeft
      const top = fy * ch + oy - el.scrollTop
      const seen = left < el.clientWidth && top < el.clientHeight && left + fw * cw > 0 && top + fh * ch > 0
      if (!seen) el.scrollTo({ left: cx * cw + ox - el.clientWidth / 2, top: cy * ch + oy - el.clientHeight / 2, behavior: 'smooth' })
      return
    }
    if (Math.abs(next - cur) < 1e-3) {
      const cw = dw * next
      const ch = dh * next
      el.scrollTo({ left: cx * cw - el.clientWidth / 2, top: cy * ch - el.clientHeight / 2, behavior: 'smooth' })
      return
    }
    pending.current = { fx: cx, fy: cy, px: el.clientWidth / 2, py: el.clientHeight / 2 }
    zoomRef.current = next
    setZoom(next)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusKey, natural, fit])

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
  // A plain wheel scrolls the screen, and the drawing (when zoomed in) only after a click in it.
  useEffect(() => {
    const el = frameRef.current
    if (!el) return
    const onWheel = (e: WheelEvent) => {
      if (!(e.ctrlKey || e.metaKey)) return
      e.preventDefault()
      const r = el.getBoundingClientRect()
      const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY
      zoomAt(zoomRef.current * Math.exp(-dy * 0.002), toApp(e.clientX - r.left), toApp(e.clientY - r.top))
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => el.removeEventListener('wheel', onWheel)
  }, [zoomAt])

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    const el = frameRef.current
    if (e.button === 0) setActive(true)
    if (!el || e.button !== 0 || zoomRef.current <= MIN) return
    // the pointer is captured only once it really moves: a plain click must still reach the part under it
    // (a captured pointer sends the click to the frame, so clicking a part of a zoomed drawing did nothing)
    drag.current = { x: e.clientX, y: e.clientY, sl: el.scrollLeft, st: el.scrollTop, id: e.pointerId, moved: false }
  }
  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const el = frameRef.current
    const d = drag.current
    if (!el || !d || d.id !== e.pointerId) return
    if (!d.moved) {
      if (Math.hypot(e.clientX - d.x, e.clientY - d.y) <= 5) return
      d.moved = true
      el.setPointerCapture(e.pointerId)
      setDragging(true)
    }
    el.scrollLeft = d.sl - toApp(e.clientX - d.x)
    el.scrollTop = d.st - toApp(e.clientY - d.y)
  }
  const endDrag = (e: React.PointerEvent<HTMLDivElement>) => {
    if (drag.current?.id !== e.pointerId) return
    drag.current = null
    setDragging(false)
  }
  const onDoubleClick = (e: React.MouseEvent<HTMLDivElement>) => {
    const r = e.currentTarget.getBoundingClientRect()
    if (zoomRef.current >= MAX / 2) zoomAt(MIN)
    else zoomAt(zoomRef.current * 2, toApp(e.clientX - r.left), toApp(e.clientY - r.top))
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
        className={`cmp-frame zoom-frame ${zoom > MIN ? 'zoom-in' : ''} ${dragging ? 'zoom-drag' : ''} ${active ? 'zoom-active' : ''}`}
        onPointerDown={onPointerDown}
        onPointerLeave={() => { if (!drag.current?.moved) { drag.current = null; setActive(false) } }}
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
