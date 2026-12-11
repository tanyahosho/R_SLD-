import { useCallback, useEffect, useRef, useState } from 'react'
import * as pdfjs from 'pdfjs-dist'
import type { PDFDocumentProxy, PDFPageProxy, RenderTask } from 'pdfjs-dist'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import type { PanelRegion } from '../types'
import { ZoomPane } from './ZoomPane'

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl

/** One open document per uploaded file: several panels of the same PDF share it */
const docs = new Map<string, Promise<PDFDocumentProxy>>()
const openDoc = (url: string) => {
  let d = docs.get(url)
  if (!d) {
    d = pdfjs.getDocument({ url }).promise
    d.catch(() => docs.delete(url))
    docs.set(url, d)
  }
  return d
}

/** Long side of the rendered crop in canvas pixels: at least this, at most MAX_PX (browser canvas limits) */
const MIN_PX = 1400
const MAX_PX = 7000

interface Props {
  url: string
  region: PanelRegion
  name: string
  tall?: boolean
}

/** Shows only one panel's part of a PDF page (the box the reader found around that panel), zoomable. */
export default function PanelCrop({ url, region, name, tall }: Props) {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const pageRef = useRef<PDFPageProxy | null>(null)
  const [natural, setNatural] = useState<{ w: number; h: number } | null>(null)
  const [state, setState] = useState<'loading' | 'ok' | 'error'>('loading')
  const [want, setWant] = useState(0)      // canvas long side the drawing should have now
  const drawn = useRef(0)                  // canvas long side drawn so far

  // open the page and learn the crop's size
  useEffect(() => {
    let dead = false
    setState('loading')
    setNatural(null)
    drawn.current = 0
    ;(async () => {
      try {
        const doc = await openDoc(url)
        const page = await doc.getPage(Math.min(region.page + 1, doc.numPages))
        if (dead) return
        pageRef.current = page
        const base = page.getViewport({ scale: 1 })
        setNatural({ w: region.w * base.width, h: region.h * base.height })
      } catch {
        if (!dead) setState('error')
      }
    })()
    return () => { dead = true }
  }, [url, region])

  // the size on screen decides how sharp the canvas must be (zooming in asks for more pixels)
  const onDisplaySize = useCallback((w: number, h: number) => {
    const px = Math.max(w, h) * (window.devicePixelRatio || 1)
    setWant(Math.min(MAX_PX, Math.max(MIN_PX, Math.ceil(px / 500) * 500)))
  }, [])

  // render off screen, then copy in one step: the old picture stays until the sharper one is ready (no flicker)
  useEffect(() => {
    const page = pageRef.current
    if (!page || !natural || !want || want <= drawn.current) return
    let task: RenderTask | null = null
    let dead = false
    const timer = window.setTimeout(async () => {
      try {
        const scale = want / Math.max(natural.w, natural.h)
        const vp = page.getViewport({ scale })
        const off = document.createElement('canvas')
        off.width = Math.max(1, Math.round(natural.w * scale))
        off.height = Math.max(1, Math.round(natural.h * scale))
        const octx = off.getContext('2d')
        if (!octx) throw new Error('no canvas')
        octx.fillStyle = '#fff'
        octx.fillRect(0, 0, off.width, off.height)
        // shift the page so the panel's box lands at the canvas origin; only that part is drawn
        task = page.render({ canvas: off, canvasContext: octx, viewport: vp,
          transform: [1, 0, 0, 1, -region.x * vp.width, -region.y * vp.height] })
        await task.promise
        const canvas = canvasRef.current
        if (dead || !canvas) return
        canvas.width = off.width
        canvas.height = off.height
        canvas.getContext('2d')?.drawImage(off, 0, 0)
        drawn.current = want
        setState('ok')
      } catch (e) {
        if (!dead && (e as Error)?.name !== 'RenderingCancelledException' && !drawn.current) setState('error')
      }
    }, drawn.current ? 200 : 0)     // while zooming, wait until the wheel stops
    return () => {
      dead = true
      window.clearTimeout(timer)
      task?.cancel()
    }
  }, [natural, want, region])

  return (
    <ZoomPane
      tall={tall}
      natural={natural}
      onDisplaySize={onDisplaySize}
      message={state === 'loading' ? 'Drawing the panel…' : state === 'error' ? 'This page could not be drawn. Open the whole page instead.' : null}
      barLeft={<>
        <span className="hint">Page {region.page + 1}</span>
        <a className="link-btn" href={`${url}#page=${region.page + 1}`} target="_blank" rel="noreferrer">Whole page</a>
      </>}
    >
      <canvas ref={canvasRef} className="zoom-canvas" role="img" aria-label={`Drawing of ${name}`} />
    </ZoomPane>
  )
}
