import { forwardRef, memo, useCallback, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react'
import * as pdfjs from 'pdfjs-dist'
import type { PDFDocumentProxy, RenderTask } from 'pdfjs-dist'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import { toApp } from '../uiZoom'
import type { AreaSelection, Box, PdfChange } from './api'

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl

export type Tool = 'pan' | 'select'
export type Fit = 'width' | 'page' | null

export interface ViewerHandle {
  goToPage: (page: number) => void
  showBox: (page: number, box: Box) => void
  zoomBy: (factor: number) => void
  setZoom: (scale: number) => void
  fit: (mode: 'width' | 'page') => void
  /** where each dragged cloud was put and its size: change id -> [dx, dy, k] (page fractions, k = 1 as planned) */
  moves: () => Record<string, number[]>
}

interface Props {
  url: string
  pages: { w: number; h: number }[]
  tool: Tool
  changes: PdfChange[]
  checked: Set<string>
  focusId: string | null
  selection: AreaSelection | null
  showMarks: boolean
  onSelect: (sel: AreaSelection | null) => void
  onToggle: (id: string) => void
  onFocus: (id: string) => void
  onPage: (page: number) => void
  onZoom: (scale: number, fit: Fit) => void
  onDoc: (doc: PDFDocumentProxy | null) => void
  onError: (msg: string) => void
}

const GAP = 20
const PAD = 24
const MIN_ZOOM = 0.05
const MAX_ZOOM = 8
const MAX_PIXELS = 16e6 // whole-page picture cap; beyond it only the visible part is drawn sharp

const clamp = (v: number, a: number, b: number) => Math.min(b, Math.max(a, v))

/* ---------------------------------------------------------------- revision cloud */

/** Scalloped outline (a drafting revision cloud) around a box, in px. */
function cloudPath(x0: number, y0: number, x1: number, y1: number): string {
  const w = x1 - x0
  const h = y1 - y0
  const r = clamp(Math.min(w, h) / 3, 4, 11)
  const edge = (ax: number, ay: number, bx: number, by: number) => {
    const len = Math.hypot(bx - ax, by - ay)
    const n = Math.max(1, Math.round(len / (2 * r)))
    const pts: [number, number][] = []
    for (let i = 1; i <= n; i++) pts.push([ax + ((bx - ax) * i) / n, ay + ((by - ay) * i) / n])
    return pts
  }
  const pts = [
    ...edge(x0, y0, x1, y0),
    ...edge(x1, y0, x1, y1),
    ...edge(x1, y1, x0, y1),
    ...edge(x0, y1, x0, y0),
  ]
  let d = `M${x0.toFixed(1)} ${y0.toFixed(1)}`
  let px = x0
  let py = y0
  for (const [x, y] of pts) {
    const rr = (Math.hypot(x - px, y - py) / 2) * 1.15
    d += ` A${rr.toFixed(1)} ${rr.toFixed(1)} 0 0 1 ${x.toFixed(1)} ${y.toFixed(1)}`
    px = x
    py = y
  }
  return d + 'Z'
}

/* ---------------------------------------------------------------- one page */

interface Region { x: number; y: number; w: number; h: number } // CSS px inside the page

interface PageProps {
  doc: PDFDocumentProxy | null
  index: number
  w: number
  h: number
  scale: number
  near: boolean
  tick: number
  visible: (index: number) => Region | null
  onError: (msg: string) => void
}

const ignorable = (e: unknown) => {
  const err = e as Error
  return err?.name === 'RenderingCancelledException' || /destroy|cancel/i.test(err?.message ?? '')
}

type PdfPage = Awaited<ReturnType<PDFDocumentProxy['getPage']>>

async function paint(target: HTMLCanvasElement, page: PdfPage, rs: number, region: Region | null,
  track: (t: RenderTask) => void): Promise<boolean> {
  const vp = region
    ? page.getViewport({ scale: rs, offsetX: -region.x, offsetY: -region.y })
    : page.getViewport({ scale: rs })
  // draw off-screen first, so the old picture stays until the new one is ready (no flash)
  const tmp = document.createElement('canvas')
  tmp.width = Math.max(1, Math.floor(region ? region.w : vp.width))
  tmp.height = Math.max(1, Math.floor(region ? region.h : vp.height))
  const ctx = tmp.getContext('2d')
  if (!ctx) return false
  ctx.fillStyle = '#fff'
  ctx.fillRect(0, 0, tmp.width, tmp.height)
  const task = page.render({ canvas: tmp, canvasContext: ctx, viewport: vp })
  track(task)
  await task.promise
  target.width = tmp.width
  target.height = tmp.height
  target.getContext('2d')?.drawImage(tmp, 0, 0)
  return true
}

/** One page: a whole-page picture (resolution capped), plus, when zoomed in further than that cap,
 *  a sharp picture of just the visible part laid on top. */
const PageCanvas = memo(function PageCanvas({ doc, index, w, h, scale, near, tick, visible, onError }: PageProps) {
  const base = useRef<HTMLCanvasElement>(null)
  const detail = useRef<HTMLCanvasElement>(null)
  const painted = useRef<{ doc: PDFDocumentProxy | null; rs: number }>({ doc: null, rs: 0 })
  const [ready, setReady] = useState(false)
  // the sharp part, with the scale it was drawn at: while zooming it is stretched to stay in place
  const [box, setBox] = useState<(Region & { s: number }) | null>(null)

  const dpr = window.devicePixelRatio || 1
  const cap = Math.sqrt(MAX_PIXELS / (w * h))
  const want = scale * dpr
  const rs = Math.min(want, cap)
  const needDetail = want > cap * 1.05

  // whole page
  useEffect(() => {
    if (!doc || !near) return
    if (painted.current.doc === doc && Math.abs(painted.current.rs - rs) < 1e-6) return
    let cancelled = false
    let task: RenderTask | null = null
    const timer = window.setTimeout(async () => {
      try {
        const page = await doc.getPage(index + 1)
        if (cancelled || !base.current) return
        if (await paint(base.current, page, rs, null, (t) => (task = t))) {
          if (cancelled) return
          painted.current = { doc, rs }
          setReady(true)
        }
      } catch (e) {
        if (!cancelled && !ignorable(e)) onError(`Page ${index + 1} could not be shown.`)
      }
    }, 90)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
      task?.cancel()
    }
  }, [doc, index, rs, near, onError])

  // sharp visible part
  useEffect(() => {
    let cancelled = false
    let task: RenderTask | null = null
    const timer = window.setTimeout(async () => {
      const v = doc && near && needDetail ? visible(index) : null
      if (!doc || !v || !detail.current) {
        setBox(null)
        return
      }
      try {
        const page = await doc.getPage(index + 1)
        if (cancelled || !detail.current) return
        const k = want / scale // device px per CSS px
        const region = { x: v.x * k, y: v.y * k, w: v.w * k, h: v.h * k }
        if (await paint(detail.current, page, want, region, (t) => (task = t))) {
          if (!cancelled) setBox({ ...v, s: scale })
        }
      } catch (e) {
        if (!cancelled && !ignorable(e)) setBox(null)
      }
    }, 160)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
      task?.cancel()
    }
  }, [doc, index, scale, want, near, needDetail, tick, visible])

  return (
    <>
      <canvas ref={base} className={`pv-canvas${ready ? ' pv-canvas-ready' : ''}`} aria-hidden />
      <canvas
        ref={detail}
        className="pv-detail"
        aria-hidden
        style={box ? { left: box.x * scale / box.s, top: box.y * scale / box.s, width: box.w * scale / box.s, height: box.h * scale / box.s }
          : { display: 'none' }}
      />
    </>
  )
})

/* ---------------------------------------------------------------- viewer */

interface Drag {
  kind: 'pan' | 'select'
  x: number
  y: number
  left: number
  top: number
  page?: number
  fx?: number
  fy?: number
}

export const PdfViewer = forwardRef<ViewerHandle, Props>(function PdfViewer(props, ref) {
  const { url, pages, tool, changes, checked, focusId, selection, showMarks } = props
  const { onSelect, onToggle, onFocus, onPage, onZoom, onDoc, onError } = props
  const scroller = useRef<HTMLDivElement>(null)
  const pageEls = useRef<(HTMLDivElement | null)[]>([])
  const [doc, setDoc] = useState<PDFDocumentProxy | null>(null)
  const [scale, setScale] = useState(0.3)
  const [fit, setFit] = useState<Fit>(() => (window.innerWidth < 700 ? 'width' : 'page'))
  const [near, setNear] = useState<Set<number>>(() => new Set([0]))
  const [draft, setDraft] = useState<AreaSelection | null>(null)
  const [tick, setTick] = useState(0)
  const drag = useRef<Drag | null>(null)
  // clouds can be dragged: the change is then made where its cloud was put
  // per dragged / resized cloud: [dx, dy] moved (page fractions) and k, its size (1 = as planned)
  const [cloudOff, setCloudOff] = useState<Record<string, [number, number, number]>>({})
  const cloudOffRef = useRef(cloudOff)
  cloudOffRef.current = cloudOff
  const cloudDrag = useRef<{ id: string; x: number; y: number; ox: number; oy: number; W: number; H: number; moved: boolean } | null>(null)
  const startCloudDrag = (e: ReactPointerEvent, id: string, W: number, H: number) => {
    if (e.button !== 0) return
    e.stopPropagation()
    const [ox, oy, k = 1] = cloudOff[id] ?? [0, 0, 1]
    cloudDrag.current = { id, x: e.clientX, y: e.clientY, ox, oy, W, H, moved: false }
    const move = (ev: PointerEvent) => {
      const d = cloudDrag.current
      if (!d) return
      const dx = ev.clientX - d.x
      const dy = ev.clientY - d.y
      if (!d.moved && Math.hypot(dx, dy) < 4) return
      d.moved = true
      setCloudOff((o) => ({ ...o, [d.id]: [d.ox + dx / d.W, d.oy + dy / d.H, k] }))
    }
    const up = () => {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      // a drag is not a click: keep the cloud's on/off as it was
      setTimeout(() => { cloudDrag.current = null }, 0)
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
  }  /** The handle on a cloud's corner: drag away from its centre to make it bigger, towards it to make it smaller. */
  const startCloudResize = (e: ReactPointerEvent, id: string, cx: number, cy: number) => {
    if (e.button !== 0) return
    e.stopPropagation()
    const [ox, oy, k0 = 1] = cloudOff[id] ?? [0, 0, 1]
    const d0 = Math.max(8, Math.hypot(e.clientX - cx, e.clientY - cy))
    cloudDrag.current = { id, x: e.clientX, y: e.clientY, ox, oy, W: 1, H: 1, moved: true }
    const move = (ev: PointerEvent) => {
      const k = clamp(k0 * Math.hypot(ev.clientX - cx, ev.clientY - cy) / d0, 0.3, 4)
      setCloudOff((o) => ({ ...o, [id]: [ox, oy, k] }))
    }
    const up = () => {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      setTimeout(() => { cloudDrag.current = null }, 0)
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
  }

  const pending = useRef<null | (() => void)>(null)
  const current = useRef(1)
  const scaleRef = useRef(scale)
  scaleRef.current = scale

  /* load the file (a new version keeps the old pages on screen until it is drawn) */
  useEffect(() => {
    let alive = true
    const task = pdfjs.getDocument({ url })
    task.promise.then(
      (d) => {
        if (!alive) return
        setDoc(d)
        onDoc(d)
      },
      (e: Error) => {
        if (alive && e?.name !== 'AbortException') onError('The PDF could not be shown in the viewer.')
      },
    )
    return () => {
      alive = false
      void task.destroy()
    }
  }, [url, onDoc, onError])

  /* zoom helpers */
  const fitScale = useCallback(
    (mode: 'width' | 'page', pageNo = current.current) => {
      const el = scroller.current
      const p = pages[pageNo - 1] ?? pages[0]
      if (!el || !p) return scaleRef.current
      const sw = (el.clientWidth - 2 * PAD) / p.w
      const sh = (el.clientHeight - 2 * PAD) / p.h
      return clamp(mode === 'width' ? sw : Math.min(sw, sh), MIN_ZOOM, MAX_ZOOM)
    },
    [pages],
  )

  /** Change zoom keeping the point under (clientX, clientY) still (default: the middle of the view). */
  const zoomAt = useCallback((next: number, nextFit: Fit, clientX?: number, clientY?: number) => {
    const el = scroller.current
    if (!el) return
    next = clamp(next, MIN_ZOOM, MAX_ZOOM)
    const rect = el.getBoundingClientRect()
    // the anchor, in the scroller's own pixels from its top-left (pointer and rect are screen pixels)
    const ox = clientX === undefined ? el.clientWidth / 2 : toApp(clientX - rect.left)
    const oy = clientY === undefined ? el.clientHeight / 2 : toApp(clientY - rect.top)
    // which page point is under the anchor?
    const cx = ox + el.scrollLeft
    const cy = oy + el.scrollTop
    let idx = 0
    pageEls.current.forEach((pe, i) => {
      if (pe && pe.offsetTop <= cy) idx = i
    })
    const pe = pageEls.current[idx]
    const old = scaleRef.current
    const fx = pe ? (cx - pe.offsetLeft) / (pages[idx].w * old) : 0.5
    const fy = pe ? (cy - pe.offsetTop) / (pages[idx].h * old) : 0
    pending.current = () => {
      const p2 = pageEls.current[idx]
      if (!p2) return
      el.scrollLeft = p2.offsetLeft + fx * pages[idx].w * next - ox
      el.scrollTop = p2.offsetTop + fy * pages[idx].h * next - oy
    }
    setFit(nextFit)
    setScale(next)
  }, [pages])

  useLayoutEffect(() => {
    pending.current?.()
    pending.current = null
    onZoom(scale, fit)
  }, [scale, fit, onZoom])

  useImperativeHandle(ref, () => ({
    goToPage: (page: number) => {
      const el = scroller.current
      const pe = pageEls.current[page - 1]
      if (el && pe) el.scrollTo({ top: pe.offsetTop - PAD / 2, behavior: 'smooth' })
    },
    showBox: (page: number, box: Box) => {
      const el = scroller.current
      const p = pages[page - 1]
      if (!el || !p) return
      // zoom in until the change is comfortably big, then centre it
      const bw = Math.max((box[2] - box[0]) * p.w, (box[3] - box[1]) * p.h, 1)
      const want = Math.min(130 / bw, 4)
      const next = scaleRef.current * bw < 60 ? Math.max(scaleRef.current, want) : scaleRef.current
      pending.current = () => {
        const pe = pageEls.current[page - 1]
        if (!pe) return
        const cx = pe.offsetLeft + ((box[0] + box[2]) / 2) * p.w * next
        const cy = pe.offsetTop + ((box[1] + box[3]) / 2) * p.h * next
        el.scrollTo({ left: cx - el.clientWidth / 2, top: cy - el.clientHeight / 2, behavior: 'smooth' })
      }
      if (next === scaleRef.current) {
        pending.current()
        pending.current = null
      } else {
        setFit(null)
        setScale(next)
      }
    },
    zoomBy: (f: number) => zoomAt(scaleRef.current * f, null),
    moves: () => cloudOffRef.current,
    setZoom: (s: number) => zoomAt(s, null),
    fit: (mode) => zoomAt(fitScale(mode), mode),
  }), [pages, zoomAt, fitScale])

  /* first layout + keep a fit mode on resize */
  const fitRef = useRef(fit)
  fitRef.current = fit
  useLayoutEffect(() => {
    const el = scroller.current
    if (!el) return
    const apply = () => {
      if (fitRef.current) setScale(fitScale(fitRef.current))
    }
    apply()
    const ro = new ResizeObserver(apply)
    ro.observe(el)
    return () => ro.disconnect()
  }, [fitScale])

  /* which pages are near the view (only those are drawn) */
  useEffect(() => {
    const el = scroller.current
    if (!el) return
    const io = new IntersectionObserver(
      (entries) => {
        setNear((prev) => {
          const next = new Set(prev)
          for (const e of entries) {
            const i = Number((e.target as HTMLElement).dataset.index)
            if (e.isIntersecting) next.add(i)
            else next.delete(i)
          }
          return next
        })
      },
      { root: el, rootMargin: '600px' },
    )
    pageEls.current.forEach((pe) => pe && io.observe(pe))
    return () => io.disconnect()
  }, [pages.length])

  /** The part of page `i` on screen (plus a margin), in CSS px inside the page. */
  const visible = useCallback((i: number): Region | null => {
    const el = scroller.current
    const pe = pageEls.current[i]
    if (!el || !pe) return null
    const m = 0.25
    const vw = el.clientWidth
    const vh = el.clientHeight
    const x0 = Math.max(0, el.scrollLeft - pe.offsetLeft - vw * m)
    const y0 = Math.max(0, el.scrollTop - pe.offsetTop - vh * m)
    const x1 = Math.min(pe.offsetWidth, el.scrollLeft - pe.offsetLeft + vw * (1 + m))
    const y1 = Math.min(pe.offsetHeight, el.scrollTop - pe.offsetTop + vh * (1 + m))
    if (x1 <= x0 || y1 <= y0) return null
    return { x: Math.floor(x0), y: Math.floor(y0), w: Math.ceil(x1 - x0), h: Math.ceil(y1 - y0) }
  }, [])

  /* current page while scrolling; redraw the sharp part when scrolling stops */
  useEffect(() => {
    const el = scroller.current
    if (!el) return
    let raf = 0
    let idle = 0
    const onScroll = () => {
      window.clearTimeout(idle)
      idle = window.setTimeout(() => setTick((t) => t + 1), 140)
      cancelAnimationFrame(raf)
      raf = requestAnimationFrame(() => {
        const mid = el.scrollTop + el.clientHeight / 3
        let p = 1
        pageEls.current.forEach((pe, i) => {
          if (pe && pe.offsetTop <= mid) p = i + 1
        })
        if (p !== current.current) {
          current.current = p
          onPage(p)
        }
      })
    }
    el.addEventListener('scroll', onScroll, { passive: true })
    return () => {
      el.removeEventListener('scroll', onScroll)
      cancelAnimationFrame(raf)
      window.clearTimeout(idle)
    }
  }, [onPage])

  /* ctrl + wheel (and trackpad pinch) zooms at the cursor */
  useEffect(() => {
    const el = scroller.current
    if (!el) return
    // many wheel / pinch events arrive per frame: add them up and zoom once per frame, so it glides
    let f = 1
    let at: [number, number] = [0, 0]
    let raf = 0
    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return
      e.preventDefault()
      const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY   // lines -> px
      f *= Math.exp(-clamp(dy, -60, 60) * 0.0025)
      at = [e.clientX, e.clientY]
      if (!raf) raf = requestAnimationFrame(() => {
        raf = 0
        const k = f
        f = 1
        zoomAt(scaleRef.current * k, null, at[0], at[1])
      })
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => {
      el.removeEventListener('wheel', onWheel)
      cancelAnimationFrame(raf)
    }
  }, [zoomAt])

  /* pointer: pan with the hand, or draw a selection box */
  const pagePoint = (i: number, clientX: number, clientY: number) => {
    const pe = pageEls.current[i]
    if (!pe) return { fx: 0, fy: 0 }
    const r = pe.getBoundingClientRect()
    return { fx: clamp((clientX - r.left) / r.width, 0, 1), fy: clamp((clientY - r.top) / r.height, 0, 1) }
  }

  const onPointerDown = (e: React.PointerEvent) => {
    if (e.button !== 0 && e.button !== 1) return
    const el = scroller.current
    if (!el) return
    const target = e.target as HTMLElement
    if (target.closest('.pv-mark')) return // clicking a change toggles it
    const pageEl = target.closest<HTMLElement>('.pv-page')
    if (tool === 'select' && e.button === 0 && pageEl) {
      const i = Number(pageEl.dataset.index)
      const { fx, fy } = pagePoint(i, e.clientX, e.clientY)
      drag.current = { kind: 'select', x: e.clientX, y: e.clientY, left: 0, top: 0, page: i, fx, fy }
      setDraft({ page: i + 1, box: [fx, fy, fx, fy] })
    } else {
      drag.current = { kind: 'pan', x: e.clientX, y: e.clientY, left: el.scrollLeft, top: el.scrollTop }
    }
    ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
  }

  const onPointerMove = (e: React.PointerEvent) => {
    const d = drag.current
    const el = scroller.current
    if (!d || !el) return
    if (d.kind === 'pan') {
      el.scrollLeft = d.left - toApp(e.clientX - d.x)
      el.scrollTop = d.top - toApp(e.clientY - d.y)
    } else if (d.page !== undefined && d.fx !== undefined && d.fy !== undefined) {
      const { fx, fy } = pagePoint(d.page, e.clientX, e.clientY)
      setDraft({ page: d.page + 1, box: [Math.min(d.fx, fx), Math.min(d.fy, fy), Math.max(d.fx, fx), Math.max(d.fy, fy)] })
    }
  }

  const onPointerUp = (e: React.PointerEvent) => {
    const d = drag.current
    drag.current = null
    if (!d || d.kind !== 'select' || d.page === undefined || d.fx === undefined || d.fy === undefined) return
    const moved = Math.hypot(e.clientX - d.x, e.clientY - d.y) > 5
    const p = pages[d.page]
    if (moved && draft) {
      onSelect(draft)
    } else {
      // a click marks a spot: a small box around it (about 40 x 14 pt) for "add text here"
      const hw = 20 / p.w
      const hh = 7 / p.h
      onSelect({ page: d.page + 1, box: [clamp(d.fx - hw, 0, 1), clamp(d.fy - hh, 0, 1), clamp(d.fx + hw, 0, 1), clamp(d.fy + hh, 0, 1)] })
    }
    setDraft(null)
  }

  const shownSel = draft ?? selection
  const numbered = new Map(changes.map((c, i) => [c.id, i + 1]))

  return (
    <div
      ref={scroller}
      className={`pv-scroller pv-tool-${tool}`}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={() => {
        drag.current = null
        setDraft(null)
      }}
    >
      <div className="pv-stack" style={{ padding: PAD, gap: GAP }}>
        {pages.map((p, i) => {
          const W = p.w * scale
          const H = p.h * scale
          const marks = showMarks ? changes.filter((c) => c.page === i + 1) : []
          const sel = shownSel && shownSel.page === i + 1 ? shownSel.box : null
          return (
            <div
              key={i}
              ref={(el) => {
                pageEls.current[i] = el
              }}
              className="pv-page"
              data-index={i}
              style={{ width: W, height: H }}
              aria-label={`Page ${i + 1}`}
            >
              <PageCanvas doc={doc} index={i} w={p.w} h={p.h} scale={scale} near={near.has(i)} tick={tick} visible={visible} onError={onError} />
              {(marks.length > 0 || sel) && (
                <svg className="pv-overlay" width={W} height={H} viewBox={`0 0 ${W} ${H}`}>
                  {marks.map((c) => {
                    const pad = 7
                    const [offX, offY, k = 1] = cloudOff[c.id] ?? [0, 0, 1]
                    const mx = (c.box[0] + c.box[2]) / 2 + offX   // centre, then half size scaled by k
                    const my = (c.box[1] + c.box[3]) / 2 + offY
                    const hw = ((c.box[2] - c.box[0]) / 2) * k
                    const hh = ((c.box[3] - c.box[1]) / 2) * k
                    const x0 = (mx - hw) * W - pad
                    const y0 = (my - hh) * H - pad
                    const x1 = (mx + hw) * W + pad
                    const y1 = (my + hh) * H + pad
                    const on = checked.has(c.id)
                    const n = numbered.get(c.id) ?? 0
                    const t = 9 // delta marker half-width
                    return (
                      <g
                        key={c.id}
                        className={`pv-mark pv-${c.kind}${on ? '' : ' pv-off'}${focusId === c.id ? ' pv-focus' : ''}`}
                        onPointerDown={(e) => startCloudDrag(e, c.id, W, H)}
                        onClick={(e) => {
                          e.stopPropagation()
                          if (cloudDrag.current?.moved) return
                          onToggle(c.id)
                          onFocus(c.id)
                        }}
                      >
                        <title>{`${n}. ${c.title}${on ? '' : ' (will be kept as it is)'}. Click to ${on ? 'skip' : 'include'} it, drag it to make the change there.`}</title>
                        <path className="pv-hit" d={`M${x0} ${y0}H${x1}V${y1}H${x0}Z`} />
                        <path className="pv-cloud" d={cloudPath(x0, y0, x1, y1)} />
                        {/* resize: a small dot on the corner, shown when the pointer is on the cloud */}
                        <circle className="pv-size" cx={x1} cy={y1} r={5}
                          onPointerDown={(e) => {
                            const r = (e.currentTarget.ownerSVGElement as SVGSVGElement).getBoundingClientRect()
                            const s = r.width / W   // screen px per svg px
                            startCloudResize(e, c.id, r.left + mx * W * s, r.top + my * H * s)
                          }}>
                          <title>Drag to make the change area bigger or smaller</title>
                        </circle>
                        <g transform={`translate(${x0 - 2} ${y0 - 4})`}>
                          <path className="pv-delta" d={`M0 ${-2 * t + 2}L${t} 2L${-t} 2Z`} />
                          <text className="pv-delta-n" x={0} y={-2}>{n}</text>
                        </g>
                      </g>
                    )
                  })}
                  {sel && (
                    <rect
                      className="pv-sel"
                      x={sel[0] * W}
                      y={sel[1] * H}
                      width={Math.max(1, (sel[2] - sel[0]) * W)}
                      height={Math.max(1, (sel[3] - sel[1]) * H)}
                    />
                  )}
                </svg>
              )}
            </div>
          )
        })}
      </div>
    </div>
  )
})

/* ---------------------------------------------------------------- thumbnails */

const THUMB_W = 112

const Thumb = memo(function Thumb({ doc, index, w, h, visible }: { doc: PDFDocumentProxy | null; index: number; w: number; h: number; visible: boolean }) {
  const ref = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    if (!doc || !visible) return
    let task: RenderTask | null = null
    let cancelled = false
    ;(async () => {
      try {
        const page = await doc.getPage(index + 1)
        if (cancelled) return
        const s = ((THUMB_W * (window.devicePixelRatio || 1)) / w)
        const vp = page.getViewport({ scale: s })
        const tmp = document.createElement('canvas')
        tmp.width = Math.max(1, Math.floor(vp.width))
        tmp.height = Math.max(1, Math.floor(vp.height))
        const ctx = tmp.getContext('2d')
        if (!ctx) return
        ctx.fillStyle = '#fff'
        ctx.fillRect(0, 0, tmp.width, tmp.height)
        task = page.render({ canvas: tmp, canvasContext: ctx, viewport: vp })
        await task.promise
        const c = ref.current
        if (cancelled || !c) return
        c.width = tmp.width
        c.height = tmp.height
        c.getContext('2d')?.drawImage(tmp, 0, 0)
      } catch {
        /* a thumbnail that cannot be drawn stays blank */
      }
    })()
    return () => {
      cancelled = true
      task?.cancel()
    }
  }, [doc, index, w, visible])
  return <canvas ref={ref} style={{ width: THUMB_W, height: (THUMB_W * h) / w }} aria-hidden />
})

export function Thumbnails({ doc, pages, page, counts, onGo }: {
  doc: PDFDocumentProxy | null
  pages: { w: number; h: number }[]
  page: number
  counts: Map<number, number>
  onGo: (page: number) => void
}) {
  const box = useRef<HTMLDivElement>(null)
  const items = useRef<(HTMLButtonElement | null)[]>([])
  const [seen, setSeen] = useState<Set<number>>(() => new Set([0, 1, 2, 3]))

  useEffect(() => {
    const root = box.current
    if (!root) return
    const io = new IntersectionObserver(
      (entries) =>
        setSeen((prev) => {
          let changed = false
          const next = new Set(prev)
          for (const e of entries) {
            const i = Number((e.target as HTMLElement).dataset.index)
            if (e.isIntersecting && !next.has(i)) {
              next.add(i)
              changed = true
            }
          }
          return changed ? next : prev
        }),
      { root, rootMargin: '300px' },
    )
    items.current.forEach((el) => el && io.observe(el))
    return () => io.disconnect()
  }, [pages.length])

  useEffect(() => {
    items.current[page - 1]?.scrollIntoView({ block: 'nearest' })
  }, [page])

  return (
    <nav className="pv-thumbs" ref={box} aria-label="Pages">
      {pages.map((p, i) => (
        <button
          key={i}
          ref={(el) => {
            items.current[i] = el
          }}
          data-index={i}
          className="pv-thumb"
          aria-current={page === i + 1 ? 'page' : undefined}
          onClick={() => onGo(i + 1)}
        >
          <Thumb doc={doc} index={i} w={p.w} h={p.h} visible={seen.has(i)} />
          <span className="pv-thumb-n">
            {i + 1}
            {counts.get(i + 1) ? <b title={`${counts.get(i + 1)} change(s) on this page`}>{counts.get(i + 1)}</b> : null}
          </span>
        </button>
      ))}
    </nav>
  )
}
