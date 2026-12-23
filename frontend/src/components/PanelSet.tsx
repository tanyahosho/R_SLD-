import { useCallback, useEffect, useRef, useState } from 'react'
import type { PanelChoice, SetView } from '../types'
import { boxesOf, rowAt, type PanelKeys } from '../regions'
import { usePartClick } from '../partClick'
import { ZoomPane } from './ZoomPane'

interface Props {
  set: SetView
  panels: PanelChoice[]
  busy: boolean
  /** the panel open on its own, if any */
  current?: string
  onOpen: (index: number) => void
  onRedraw: () => void
  /** the Excel row under the pointer / the row clicked: its parts are marked on the page, a clicked one zoomed to */
  hot?: PanelKeys | null
  picked?: PanelKeys | null
  /** panel -> its Excel rows -> their parts: a click on a part picks its row */
  links?: Record<string, Record<string, string[]>>
  onPickRow?: (panel: string, row: number) => void
}

const DL_ICON = <svg viewBox="0 0 20 20" aria-hidden><path d="M10 3v10M5.5 8.5 10 13l4.5-4.5M4 16h12" /></svg>
const REDRAW_ICON = <svg viewBox="0 0 20 20" aria-hidden><path d="M15.5 6.5A6 6 0 1 0 16 11M15.5 3v3.5H12" /></svg>

/**
 * One page, zoomable inside its own box (Ctrl + wheel / pinch, drag, double-click): never the whole screen.
 * It starts with the small picture and switches to the full-size one once zoomed past it, so it stays sharp.
 */
function PageZoom({ thumb, full, alt, regions, hot, picked, links, onPickRow }: {
  thumb: string; full: string; alt: string
  /** this sheet's parts, by panel */
  regions?: Record<string, Record<string, number[]>>
  hot?: PanelKeys | null
  picked?: PanelKeys | null
  links?: Record<string, Record<string, string[]>>
  onPickRow?: (panel: string, row: number) => void
}) {
  const [natural, setNatural] = useState<{ w: number; h: number } | null>(null)
  // a click on a part: the row of whichever panel on this page drew it (the smallest part when they overlap)
  const part = usePartClick((fx, fy) => {
    let best: { panel: string; row: number; area: number } | null = null
    for (const [panel, r] of Object.entries(regions ?? {})) {
      const hit = rowAt(r, links?.[panel], fx, fy)
      if (hit && (!best || hit.area < best.area)) best = { panel, ...hit }
    }
    return best
  }, onPickRow ? (hit) => onPickRow(hit.panel, hit.row) : undefined)
  const on = (pk?: PanelKeys | null) => (natural && pk ? boxesOf(regions?.[pk.panel], pk.keys) : { boxes: [], union: null })
  const pick = on(picked)
  const hotKeys = hot && picked && hot.panel === picked.panel ? { ...hot, keys: hot.keys.filter((k) => !picked.keys.includes(k)) } : hot
  const marks = [...pick.boxes.map((b) => ({ b, picked: true })), ...on(hotKeys).boxes.map((b) => ({ b, picked: false }))]
  const [sharp, setSharp] = useState(false)
  const onDisplaySize = useCallback((w: number) => {
    if (natural && w > natural.w * 1.1) setSharp(true)
  }, [natural])
  return (
    <ZoomPane
      tall
      natural={natural}
      focus={pick.union}
      onDisplaySize={onDisplaySize}
      message={natural ? null : 'Loading the page…'}
      barLeft={<a className="link-btn" href={full} target="_blank" rel="noreferrer">Open full size</a>}
    >
      <div className="plot" {...part}>
        <img className="zoom-img" src={sharp ? full : thumb} alt={alt} draggable={false}
          onLoad={(e) => { if (!natural) setNatural({ w: e.currentTarget.naturalWidth, h: e.currentTarget.naturalHeight }) }} />
        {/* the Excel row under the pointer / clicked: what it drew */}
        {marks.map(({ b: [x, y, w, h], picked: p }, i) => (
          <span key={i} className={`sld-hot ${p ? 'sld-picked' : ''}`} aria-hidden
            style={{ left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%` }} />
        ))}
      </div>
    </ZoomPane>
  )
}

/** All panels of an Excel BOM, drawn on one or more pages (several panels per page). */
export function PanelSet({ set, panels, busy, current, onOpen, onRedraw, hot, picked, links, onPickRow }: Props) {
  // a row clicked in Your Excel: bring the page with that panel into view (it zooms to the part itself)
  const pageRefs = useRef<(HTMLElement | null)[]>([])
  const pickedKey = picked ? `${picked.panel}|${picked.keys.join(',')}` : ''
  useEffect(() => {
    if (!picked?.keys.length) return
    const i = set.sheets.findIndex((sh) => sh.panels.includes(picked.panel))
    pageRefs.current[i]?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pickedKey, set])
  const drawn = set.sheets.reduce((n, s) => n + s.panels.length, 0)
  const pages = set.sheets.length
  const bad = panels.filter((p) => p.error)
  const byName = new Map(panels.map((p) => [p.name, p]))
  const chip = (p: PanelChoice) => (
    <button key={p.index} className={`pset-chip ${p.error ? 'pset-chip-bad' : ''}`} aria-pressed={p.name === current} disabled={busy || !!p.error}
      title={p.error ?? `Open ${p.name} on its own`} onClick={() => onOpen(p.index)}>
      {p.name}
    </button>
  )
  return (
    <div className="pset">
      {/* the drawing's title strip: what was drawn, then what can be done with it */}
      <div className="pset-block">
        <header className="pset-head">
          <div className="pset-title">
            <h3>{drawn} {drawn === 1 ? 'panel' : 'panels'} on {pages} {set.page} {pages === 1 ? 'sheet' : 'sheets'}</h3>
            <p>Drawing {set.drawing_no}</p>
          </div>
          <div className="pset-actions">
            <a className="dl" href={set.pdf_url} download>{DL_ICON}PDF</a>
            <a className="dl" href={set.excel_url} download>{DL_ICON}Excel BOM</a>
            <button className="dl dl-btn" disabled={busy} onClick={onRedraw}
              title="Draw all panels again, on the page size chosen in the top bar">{REDRAW_ICON}Draw again</button>
          </div>
        </header>

        {/* the panels as they sit on the pages: open one to see it alone and edit its rows */}
        <div className="pset-panels" role="group" aria-label="Open one panel">
          {set.sheets.map((sh, i) => (
            <div key={sh.image_url} className="pset-row">
              <span className="pset-row-label">{pages > 1 ? `Page ${i + 1}` : 'Panels'}</span>
              <div className="pset-chips">
                {sh.panels.map((n) => { const p = byName.get(n); return p ? chip(p) : <span key={n} className="pset-chip pset-chip-plain">{n}</span> })}
              </div>
            </div>
          ))}
          {bad.length > 0 && (
            <div className="pset-row">
              <span className="pset-row-label">Not drawn</span>
              <div className="pset-chips">{bad.map(chip)}</div>
            </div>
          )}
          <p className="pset-hint">Open a panel to see it on its own. Its rows can be edited in Your Excel.</p>
        </div>
      </div>

      {(bad.length > 0 || set.skipped.length > 0) && (
        <div className="notice" role="status">
          <ul>
            {bad.map((p) => <li key={p.index}>{p.name}: not drawn. {p.error}</li>)}
            {set.skipped.filter((s) => !bad.some((p) => s.includes(p.name))).map((s) => <li key={s}>{s}</li>)}
          </ul>
        </div>
      )}

      <div className="pset-pages">
        {set.sheets.map((sh, i) => (
          <figure key={sh.image_url} className="pset-page" ref={(el) => { pageRefs.current[i] = el }}>
            {/* only the page number: the panel names are already in the list above and on the page itself */}
            <figcaption><b>Page {i + 1} of {pages}</b></figcaption>
            <PageZoom thumb={sh.thumb_url} full={sh.image_url} alt={`Page ${i + 1}: ${sh.panels.join(', ')}`}
              regions={sh.regions} hot={hot && sh.panels.includes(hot.panel) ? hot : null}
              picked={picked && sh.panels.includes(picked.panel) ? picked : null} links={links} onPickRow={onPickRow} />
          </figure>
        ))}
      </div>
    </div>
  )
}
