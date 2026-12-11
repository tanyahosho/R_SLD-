import { useEffect, useRef, useState } from 'react'
import * as pdfjs from 'pdfjs-dist'
import type { PDFDocumentProxy, RenderTask } from 'pdfjs-dist'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import type { PanelRegion } from '../types'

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

const ZOOMS = [1, 1.5, 2, 3]
/** Long side of the crop in canvas pixels at zoom 1 */
const BASE_PX = 1400

interface Props {
  url: string
  region: PanelRegion
  name: string
  tall?: boolean
}

/** Shows only one panel's part of a PDF page: the box the reader found around that panel. */
export default function PanelCrop({ url, region, name, tall }: Props) {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const [zoom, setZoom] = useState(0)
  const [state, setState] = useState<'loading' | 'ok' | 'error'>('loading')

  useEffect(() => {
    let task: RenderTask | null = null
    let dead = false
    setState('loading')
    ;(async () => {
      try {
        const doc = await openDoc(url)
        const page = await doc.getPage(Math.min(region.page + 1, doc.numPages))
        const base = page.getViewport({ scale: 1 })
        const cw = region.w * base.width
        const ch = region.h * base.height
        const scale = (BASE_PX * ZOOMS[zoom]) / Math.max(cw, ch)
        const vp = page.getViewport({ scale })
        const canvas = canvasRef.current
        if (!canvas || dead) return
        canvas.width = Math.max(1, Math.round(cw * scale))
        canvas.height = Math.max(1, Math.round(ch * scale))
        const ctx = canvas.getContext('2d')
        if (!ctx) throw new Error('no canvas')
        ctx.fillStyle = '#fff'
        ctx.fillRect(0, 0, canvas.width, canvas.height)
        // Shift the page so the panel's box lands at the canvas origin; only that part is drawn
        task = page.render({
          canvas,
          canvasContext: ctx,
          viewport: vp,
          transform: [1, 0, 0, 1, -region.x * vp.width, -region.y * vp.height],
        })
        await task.promise
        if (!dead) setState('ok')
      } catch (e) {
        if (!dead && (e as Error)?.name !== 'RenderingCancelledException') setState('error')
      }
    })()
    return () => {
      dead = true
      task?.cancel()
    }
  }, [url, region, zoom])

  return (
    <div className={`cmp-doc cmp-crop ${tall ? 'cmp-doc-tall' : ''}`}>
      <div className="cmp-doc-bar">
        <span className="hint">Page {region.page + 1}</span>
        <a className="link-btn" href={`${url}#page=${region.page + 1}`} target="_blank" rel="noreferrer">Whole page</a>
        <div className="zoom" role="group" aria-label="Zoom">
          <button onClick={() => setZoom((z) => Math.max(0, z - 1))} disabled={zoom === 0} aria-label="Zoom out">−</button>
          <output aria-live="polite">{Math.round(ZOOMS[zoom] * 100)}%</output>
          <button onClick={() => setZoom((z) => Math.min(ZOOMS.length - 1, z + 1))} disabled={zoom === ZOOMS.length - 1} aria-label="Zoom in">+</button>
        </div>
      </div>
      <div className={`cmp-frame ${zoom ? 'cmp-frame-zoomed' : ''}`}>
        {state === 'loading' && <p className="hint cmp-frame-msg">Drawing the panel…</p>}
        {state === 'error' && <p className="hint cmp-frame-msg">This page could not be drawn. Open the whole page instead.</p>}
        <canvas ref={canvasRef} className="cmp-crop-canvas" hidden={state !== 'ok'}
          style={zoom ? { width: `${ZOOMS[zoom] * 100}%` } : undefined} role="img" aria-label={`Drawing of ${name}`} />
      </div>
    </div>
  )
}
