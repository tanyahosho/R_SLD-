import { Fragment, Suspense, lazy, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api'
import type { BomRow, CompareItem, CompareRow, CompareTable, PanelRegion } from '../types'

// pdf.js is large: load it only when a panel crop is shown
const PanelCrop = lazy(() => import('./PanelCrop'))
import { BomTable } from './Workspace'
import { ZoomPane } from './ZoomPane'

interface Props {
  hidden?: boolean
  maxChars: number
  /** Lets the top bar disable buttons while a file is being read */
  onBusy: (busy: boolean) => void
  /** Open one uploaded panel in the drawing workspace to edit and save it */
  onEdit?: (item: CompareItem) => void
}

interface ChatMsg { id: number; role: 'assistant' | 'user'; text: string; tone?: 'error' | 'ok' }
type Tab = 'summary' | 'panels' | 'bom' | 'side' | 'detail' | 'json'
type SideMode = 'both' | 'drawing' | 'bom'

/** An uploaded file shown on screen: a picture or a PDF (JSON files have no drawing) */
interface Doc { url: string; kind: 'image' | 'pdf' }

/** One uploaded file = one SLD. A multi-page PDF is still one SLD; its panels live inside it. */
interface SldFile { file: string; doc: Doc | null; source: CompareItem['source'] }

const MAX_SLDS = 6
const ACCEPT = '.json,.jpg,.jpeg,.png,.webp,.pdf,application/json,image/*,application/pdf'
const INTRO =
  'Upload 2 or more SLDs to compare them. Each file is one SLD: a PDF with many pages and many panels is still one SLD, ' +
  'and it is compared with the other files, never with its own panels. ' +
  'You can upload drawings (PDF, JPG, PNG) or SLD JSON files from this app. ' +
  'Drawings are read without AI: PDF text first, else free OCR for scans and pictures (about a minute per page). ' +
  'When they are read, ask me anything about the differences. For example: "Which SLD has more MCCBs?"'

let nextId = 0
const msg = (m: Omit<ChatMsg, 'id'>): ChatMsg => ({ ...m, id: ++nextId })

const STATUS: Record<CompareRow['status'], { label: string; cls: string }> = {
  same: { label: 'Same', cls: 'st-same' },
  qty: { label: 'Qty differs', cls: 'st-qty' },
  only: { label: 'Missing in some', cls: 'st-only' },
}

const SOURCE: Record<CompareItem['source'], { tag: string; read: string; hint: string }> = {
  json: { tag: 'JSON', read: 'SLD file', hint: 'Read from an SLD JSON file.' },
  pdf: { tag: 'PDF text', read: 'read from the PDF text, no AI', hint: 'Read from the PDF text by rules (no AI). Please check the values.' },
  ocr: { tag: 'OCR', read: 'read by free OCR, no AI', hint: 'Read from the picture by free OCR (no AI). OCR can misread small or blurry text. Please check the values.' },
  ai: { tag: 'AI read', read: 'read by AI, please check', hint: 'Read from the drawing by AI. Please check the values.' },
}

const fmtQty = (q: number, unit: string) => (q === 0 ? '–' : unit && unit !== 'No' ? `${q} ${unit}` : String(q))
const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? '' : 's'}`

function toBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader()
    r.onload = () => resolve(String(r.result).split(',', 2)[1] ?? '')
    r.onerror = () => reject(new Error(`${file.name}: the file could not be opened.`))
    r.readAsDataURL(file)
  })
}

/** "file.pdf · MSB 4" -> ["file.pdf", "MSB 4"]; a one-panel file shows its file name as the panel */
function splitName(name: string): [string, string] {
  const at = name.lastIndexOf(' · ')
  return at < 0 ? ['', name] : [name.slice(0, at), name.slice(at + 3)]
}

/** Panel names written differently across drawings ("MSB-1", "M.S.B 1") still line up */
const panelKey = (name: string) => splitName(name)[1].toUpperCase().replace(/[^A-Z0-9]+/g, '')

const panelsOf = (items: CompareItem[], sld: number) => items.filter((it) => it.sld_index === sld)

/** Every panel's BOM in one list, sections kept apart per panel */
function sldBom(panels: CompareItem[]): BomRow[] {
  if (panels.length === 1) return panels[0].bom
  return panels.flatMap((p, i) => {
    const panel = splitName(p.name)[1]
    return p.bom.map((r) => ({ ...r, section_id: `${i}:${r.section_id}`, section_name: `${panel} / ${r.section_name}` }))
  })
}

/** Column heading for one SLD: number, file name, panel count */
function SldHead({ i, f, panels }: { i: number; f: SldFile; panels: number }) {
  return (
    <>
      SLD {i + 1}
      <span className="cmp-th-name" title={f.file}>{f.file}</span>
      <span className="cmp-th-name">{plural(panels, 'panel')}</span>
    </>
  )
}

/* ---------------------------------------------------------- tabs */

function SummaryTable({ items, slds }: { items: CompareItem[]; slds: SldFile[] }) {
  type K = 'sections' | 'feeders' | 'motors' | 'main_devices' | 'bom_lines'
  const sum = (ps: CompareItem[], k: K) => String(ps.reduce((n, p) => n + p.summary[k], 0))
  const uniq = (xs: string[]) => [...new Set(xs.filter(Boolean))].join(', ') || '–'
  const fields: { label: string; get: (ps: CompareItem[]) => string }[] = [
    { label: 'Project', get: (ps) => uniq(ps.map((p) => p.sld.project.name)) },
    { label: 'Drawing no', get: (ps) => uniq(ps.map((p) => p.sld.project.drawing_no)) },
    { label: 'Panels', get: (ps) => String(ps.length) },
    { label: 'Supply', get: (ps) => uniq(ps.map((p) => p.summary.supply)) },
    { label: 'Incomers', get: (ps) => String(ps.reduce((n, p) => n + p.summary.incomers.length, 0)) },
    { label: 'Sections', get: (ps) => sum(ps, 'sections') },
    { label: 'Outgoing feeders', get: (ps) => sum(ps, 'feeders') },
    { label: 'Motor feeders', get: (ps) => sum(ps, 'motors') },
    { label: 'Main devices', get: (ps) => sum(ps, 'main_devices') },
    { label: 'BOM line items', get: (ps) => sum(ps, 'bom_lines') },
  ]
  return (
    <div className="bom-scroll">
      <p className="hint cmp-lead">Totals for each whole SLD: all pages and all panels added together.</p>
      <table className="bom-table cmp-table">
        <thead>
          <tr>
            <th scope="col">Detail</th>
            {slds.map((f, i) => <th scope="col" key={i}><SldHead i={i} f={f} panels={panelsOf(items, i).length} /></th>)}
          </tr>
        </thead>
        <tbody>
          {fields.map((f) => {
            const vals = slds.map((_, i) => f.get(panelsOf(items, i)))
            const differs = new Set(vals).size > 1
            return (
              <tr key={f.label} className={differs ? 'cmp-diff' : undefined}>
                <th scope="row">{f.label}{differs && <span className="sr-only"> (differs)</span>}</th>
                {vals.map((v, i) => <td key={i}>{v}</td>)}
              </tr>
            )
          })}
        </tbody>
      </table>
      <p className="hint cmp-legend"><span className="cmp-swatch" aria-hidden /> Highlighted rows are different between the SLDs.</p>
    </div>
  )
}

/** Panels lined up across SLDs by name: which panel is in which SLD, and how big it is there. */
function PanelMatrix({ items, slds, onOpen }: {
  items: CompareItem[]; slds: SldFile[]; onOpen: (sld: number, panel: number) => void
}) {
  const rows = useMemo(() => {
    const map = new Map<string, { name: string; cells: (CompareItem | null)[] }>()
    items.forEach((it) => {
      const key = panelKey(it.name)
      const row = map.get(key) ?? { name: splitName(it.name)[1], cells: slds.map(() => null) }
      if (!row.cells[it.sld_index]) row.cells[it.sld_index] = it
      map.set(key, row)
    })
    return [...map.values()]
  }, [items, slds])
  const inAll = rows.filter((r) => r.cells.every(Boolean)).length
  return (
    <div className="bom-scroll">
      <p className="bom-summary">
        <span><b>{rows.length}</b> panel names</span>
        <span><b>{inAll}</b> in every SLD</span>
        <span className="st-only-text"><b>{rows.length - inAll}</b> missing from some</span>
      </p>
      <p className="hint cmp-lead">Panels are matched by name across the SLDs. Select a panel to open it in SLD view.</p>
      <table className="bom-table cmp-table cmp-matrix">
        <thead>
          <tr>
            <th scope="col">Panel</th>
            {slds.map((f, i) => <th scope="col" key={i}><SldHead i={i} f={f} panels={panelsOf(items, i).length} /></th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            const sizes = r.cells.map((c) => (c ? `${c.summary.feeders}/${c.summary.main_devices}` : null))
            const differs = new Set(sizes).size > 1
            return (
              <tr key={r.name} className={differs ? 'cmp-diff' : undefined}>
                <th scope="row">{r.name}</th>
                {r.cells.map((c, i) => {
                  if (!c) return <td key={i} className="cmp-cell-miss">Not in this SLD</td>
                  const nth = panelsOf(items, i).indexOf(c)
                  return (
                    <td key={i}>
                      <button className="cmp-cell" onClick={() => onOpen(i, nth)} aria-label={`Open ${r.name} in SLD ${i + 1}`}>
                        <b>{plural(c.summary.feeders, 'feeder')}</b>
                        <span>{plural(c.summary.main_devices, 'device')}, {c.summary.incomers[0] ?? 'no incomer'}</span>
                      </button>
                    </td>
                  )
                })}
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function BomCompare({ slds, table }: { slds: SldFile[]; table: CompareTable }) {
  const [onlyDiff, setOnlyDiff] = useState(true)
  const [query, setQuery] = useState('')
  const rows = useMemo(() => {
    const q = query.trim().toLowerCase()
    return table.rows.filter(
      (r) => (!onlyDiff || r.status !== 'same') && (!q || `${r.category} ${r.item} ${r.spec}`.toLowerCase().includes(q)),
    )
  }, [table, onlyDiff, query])
  const groups = useMemo(() => {
    const map = new Map<string, CompareRow[]>()
    rows.forEach((r) => map.set(r.category, [...(map.get(r.category) ?? []), r]))
    return [...map.entries()]
  }, [rows])
  const cols = slds.length + 4
  const s = table.stats
  return (
    <>
      <p className="hint cmp-lead">Whole-SLD BOM: each column adds up every panel on every page of that SLD.</p>
      <p className="bom-summary">
        <span><b>{s.total}</b> components</span>
        <span><b>{s.same}</b> same</span>
        <span className="st-qty-text"><b>{s.qty}</b> qty differs</span>
        <span className="st-only-text"><b>{s.only}</b> missing in some</span>
      </p>
      <div className="cmp-tools">
        <label className="checks-toggle">
          <input type="checkbox" checked={onlyDiff} onChange={(e) => setOnlyDiff(e.target.checked)} />
          Show only differences
        </label>
        <input className="input cmp-search" type="search" placeholder="Search item or spec" value={query}
          onChange={(e) => setQuery(e.target.value)} aria-label="Search components" />
      </div>
      {rows.length === 0 ? (
        <p className="hint">{onlyDiff && !query ? 'No differences: the BOMs are the same.' : 'No components match.'}</p>
      ) : (
        <div className="bom-scroll">
          <table className="bom-table cmp-table">
            <thead>
              <tr>
                <th scope="col">Item</th>
                <th scope="col">Specification</th>
                {slds.map((f, i) => (
                  <th scope="col" key={i} style={{ textAlign: 'right' }} title={f.file}>SLD {i + 1}</th>
                ))}
                <th scope="col">Diff</th>
                <th scope="col">Status</th>
              </tr>
            </thead>
            <tbody>
              {groups.map(([cat, list]) => (
                <Fragment key={cat}>
                  <tr className="group"><td colSpan={cols}>{cat}</td></tr>
                  {list.map((r) => {
                    const max = Math.max(...r.qty)
                    const min = Math.min(...r.qty)
                    return (
                      <tr key={`${r.item}|${r.spec}|${r.unit}`} className={`cmp-row-${r.status}`}>
                        <td>{r.item}</td>
                        <td>{r.spec}</td>
                        {r.qty.map((q, i) => (
                          <td key={i} className={`num ${r.status !== 'same' && q !== max ? 'cmp-low' : ''}`}>{fmtQty(q, r.unit)}</td>
                        ))}
                        <td className="num">{max - min ? `±${max - min}` : '–'}</td>
                        <td><span className={`cat ${STATUS[r.status].cls}`}>{STATUS[r.status].label}</span></td>
                      </tr>
                    )
                  })}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  )
}

/** Shows an uploaded drawing: pictures inline, PDFs in the browser's PDF viewer. */
function DocView({ doc, name, tall, region }: { doc: Doc | null; name: string; tall?: boolean; region?: PanelRegion | null }) {
  if (!doc) {
    return (
      <div className={`cmp-doc ${tall ? 'cmp-doc-tall' : ''}`}>
        <div className="cmp-doc-bar"><span className="hint">No drawing</span></div>
        <div className="cmp-frame"><p className="hint cmp-frame-msg">This SLD came from a JSON file, so there is no drawing to show.</p></div>
      </div>
    )
  }
  // A PDF with a known panel box: show just that panel, not the whole file
  if (doc.kind === 'pdf' && region) {
    return (
      <Suspense fallback={<p className="hint">Loading the drawing…</p>}>
        <PanelCrop url={doc.url} region={region} name={name} tall={tall} />
      </Suspense>
    )
  }
  if (doc.kind === 'image') return <ImageZoom url={doc.url} name={name} tall={tall} />
  return (
    <div className={`cmp-doc ${tall ? 'cmp-doc-tall' : ''}`}>
      <div className="cmp-doc-bar">
        <span className="hint">All pages</span>
        <a className="link-btn" href={doc.url} target="_blank" rel="noreferrer">Open in new tab</a>
      </div>
      <div className="cmp-frame">
        <iframe className="cmp-doc-pdf" src={doc.url} title={`Uploaded PDF ${name}`} />
      </div>
    </div>
  )
}

/** An uploaded picture of a drawing, zoomable on its own (Ctrl + wheel / pinch, drag, double-click). */
function ImageZoom({ url, name, tall }: { url: string; name: string; tall?: boolean }) {
  const [natural, setNatural] = useState<{ w: number; h: number } | null>(null)
  return (
    <ZoomPane
      tall={tall}
      natural={natural}
      message={natural ? null : 'Loading the picture…'}
      barLeft={<>
        <span className="hint">Picture</span>
        <a className="link-btn" href={url} target="_blank" rel="noreferrer">Open in new tab</a>
      </>}
    >
      <img className="zoom-img" src={url} alt={`Uploaded drawing ${name}`} draggable={false}
        onLoad={(e) => setNatural({ w: e.currentTarget.naturalWidth, h: e.currentTarget.naturalHeight })} />
    </ZoomPane>
  )
}

/** One column per SLD. Inside each column the panels of that SLD are sheets you flip through. */
function SideBySide({ items, slds, pick, setPick }: {
  items: CompareItem[]; slds: SldFile[]; pick: number[]; setPick: (sld: number, panel: number) => void
}) {
  const [mode, setMode] = useState<SideMode>('both')
  const [full, setFull] = useState(false)
  const boxRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const on = () => setFull(document.fullscreenElement === boxRef.current)
    document.addEventListener('fullscreenchange', on)
    return () => document.removeEventListener('fullscreenchange', on)
  }, [])

  const toggleFull = () => {
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {})
    else boxRef.current?.requestFullscreen().catch(() => {})
  }

  /** Open the same-named panel in every other SLD */
  const matchAll = (from: number, name: string) => {
    const key = panelKey(name)
    slds.forEach((_, i) => {
      if (i === from) return
      const at = panelsOf(items, i).findIndex((p) => panelKey(p.name) === key)
      if (at >= 0) setPick(i, at)
    })
  }

  const modes: { id: SideMode; label: string }[] = [
    { id: 'both', label: 'Drawing + BOM' },
    { id: 'drawing', label: 'Drawing only' },
    { id: 'bom', label: 'BOM only' },
  ]
  return (
    <div className={`cmp-side ${full ? 'cmp-side-full' : ''}`} ref={boxRef}>
      <div className="cmp-side-bar">
        <div className="seg-light" role="group" aria-label="What to show">
          {modes.map((m) => (
            <button key={m.id} aria-pressed={mode === m.id} onClick={() => setMode(m.id)}>{m.label}</button>
          ))}
        </div>
        <span className="hint">{slds.length} SLDs side by side</span>
        <button className="btn btn-quiet cmp-full-btn" onClick={toggleFull}>{full ? 'Exit full screen' : 'Full screen'}</button>
      </div>
      <div className="cmp-cols" style={{ gridTemplateColumns: `repeat(${slds.length}, minmax(360px, 1fr))` }}>
        {slds.map((f, i) => {
          const ps = panelsOf(items, i)
          const at = pick[i] ?? -1
          const cur = ps.length === 1 ? ps[0] : at >= 0 ? ps[Math.min(at, ps.length - 1)] : null
          return (
            <section key={`${i}-${f.file}`} className="cmp-col" aria-label={`SLD ${i + 1}: ${f.file}`}>
              <header className="cmp-plate">
                <span className="cmp-plate-no">SLD {i + 1}</span>
                <h3 className="cmp-plate-name" title={f.file}>{f.file}</h3>
                <span className="cmp-plate-file">{plural(ps.length, 'panel')}, {SOURCE[f.source].read}</span>
              </header>
              {ps.length > 1 && (
                <nav className="cmp-sheets" aria-label={`Panels in SLD ${i + 1}`}>
                  <button aria-pressed={!cur} onClick={() => setPick(i, -1)}>Whole SLD</button>
                  {ps.map((p, j) => (
                    <button key={j} aria-pressed={cur === p} onClick={() => setPick(i, j)} title={p.name}>
                      {splitName(p.name)[1]}
                    </button>
                  ))}
                </nav>
              )}
              {cur && ps.length > 1 && slds.length > 1 && (
                <div className="cmp-sheet-bar">
                  <span>Panel <b>{splitName(cur.name)[1]}</b></span>
                  <button className="link-btn" onClick={() => matchAll(i, cur.name)}>Open this panel in every SLD</button>
                </div>
              )}
              {mode !== 'bom' && (
                <DocView doc={f.doc} name={cur?.name ?? f.file} tall={mode === 'drawing'} region={cur?.region ?? null} />
              )}
              {mode !== 'drawing' && (
                <div className="cmp-col-bom"><BomTable rows={cur ? cur.bom : sldBom(ps)} compact /></div>
              )}
            </section>
          )
        })}
      </div>
    </div>
  )
}

/* ---------------------------------------------------------- view */

/** Compare mode: upload several whole SLDs, compare them SLD against SLD and chat about the differences. */
export function CompareView({ hidden, maxChars, onBusy, onEdit }: Props) {
  /** Every panel of every SLD; `sld_index` says which SLD it belongs to */
  const [items, setItems] = useState<CompareItem[]>([])
  const [slds, setSlds] = useState<SldFile[]>([])
  const [table, setTable] = useState<CompareTable | null>(null)
  const [messages, setMessages] = useState<ChatMsg[]>([msg({ role: 'assistant', text: INTRO })])
  const [reading, setReading] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [text, setText] = useState('')
  const [tab, setTab] = useState<Tab>('summary')
  /** Panel shown per SLD in SLD view; -1 = whole SLD */
  const [pick, setPickState] = useState<number[]>([])
  const [detail, setDetail] = useState<[number, number]>([0, 0])
  const [open, setOpen] = useState<number | null>(null)
  const [dragOver, setDragOver] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)
  const listRef = useRef<HTMLDivElement>(null)

  const push = (...m: Omit<ChatMsg, 'id'>[]) => setMessages((prev) => [...prev, ...m.map(msg)])
  const working = busy || reading !== null
  const setPick = (sld: number, panel: number) =>
    setPickState((p) => slds.map((_, i) => (i === sld ? panel : p[i] ?? -1)))

  useEffect(() => onBusy(working), [working, onBusy])
  useEffect(() => {
    const id = requestAnimationFrame(() => listRef.current?.scrollTo({ top: listRef.current.scrollHeight, behavior: 'smooth' }))
    return () => cancelAnimationFrame(id)
  }, [messages, working])
  // Free image previews when the view closes
  const sldsRef = useRef(slds)
  sldsRef.current = slds
  useEffect(() => () => sldsRef.current.forEach((f) => f.doc && URL.revokeObjectURL(f.doc.url)), [])

  const recompare = async (list: CompareItem[], count: number) => {
    if (count < 2) {
      setTable(null)
      return
    }
    const out = await api.compare.run(list)
    setTable(out.table)
  }

  /* Uploads wait in a queue and are read one after another, so more files can be added while one is
     being read (a scanned PDF takes about a minute per page). Stop drops the file being read and the queue. */
  const queue = useRef<File[]>([])
  const [queued, setQueued] = useState<string[]>([])
  const running = useRef(false)
  const abortRef = useRef<AbortController | null>(null)
  const itemsRef = useRef(items)
  itemsRef.current = items

  const addFiles = (files: File[]) => {
    if (!files.length) return
    const room = MAX_SLDS - sldsRef.current.length - queue.current.length - (running.current ? 1 : 0)
    if (room <= 0) {
      push({ role: 'assistant', tone: 'error', text: `You can compare up to ${MAX_SLDS} SLDs. Remove one first.` })
      return
    }
    if (files.length > room) {
      push({ role: 'assistant', tone: 'error', text: `Only the first ${room} file(s) were taken (limit ${MAX_SLDS} SLDs).` })
      files = files.slice(0, room)
    }
    queue.current.push(...files)
    setQueued(queue.current.map((f) => f.name))
    if (!running.current) void readQueue()
  }

  const stopReading = () => {
    queue.current = []
    setQueued([])
    abortRef.current?.abort()
  }

  const readQueue = async () => {
    running.current = true
    let list = itemsRef.current
    let sets = sldsRef.current
    const read: string[] = []
    let taken = 0
    while (queue.current.length) {
      const f = queue.current.shift() as File
      setQueued(queue.current.map((q) => q.name))
      setReading(f.name)
      const ctl = new AbortController()
      abortRef.current = ctl
      try {
        // One file = one SLD, however many pages or panels it holds
        const got = (await api.compare.read(f.name, f.type, await toBase64(f), ctl.signal)).items
        if (!got.length) throw new Error(`${f.name}: no panels were found.`)
        const idx = sets.length
        const isPdf = f.type === 'application/pdf' || /\.pdf$/i.test(f.name)
        const isImg = f.type.startsWith('image/')
        const doc: Doc | null = isPdf || isImg ? { url: URL.createObjectURL(f), kind: isPdf ? 'pdf' : 'image' } : null
        sets = [...sets, { file: f.name, doc, source: got[0].source }]
        list = [...list, ...got.map((it) => ({ ...it, sld_index: idx }))]
        read.push(`SLD ${idx + 1}: ${f.name}, ${plural(got.length, 'panel')} (${SOURCE[got[0].source].read})`)
        got.forEach((it) => {
          if (got.length > 1) read.push(`  · ${splitName(it.name)[1]}`)
          it.notes.forEach((n) => read.push(`    ${n}`))
        })
        setItems(list)
        setSlds(sets)
        setPickState(sets.map(() => -1))
        taken += 1
      } catch (e) {
        if ((e as Error)?.name === 'AbortError') push({ role: 'assistant', text: `Stopped reading ${f.name}.` })
        else push({ role: 'assistant', tone: 'error', text: (e as Error).message })
      }
    }
    abortRef.current = null
    running.current = false
    setReading(null)
    if (!read.length) return
    push({ role: 'user', text: `Uploaded ${plural(taken, 'file')}` })
    try {
      setBusy(true)
      await recompare(list, sets.length)
      push({
        role: 'assistant',
        tone: sets.length >= 2 ? 'ok' : undefined,
        text: sets.length >= 2
          ? `Comparing ${sets.length} SLDs, each as a whole drawing. The Panels tab lines up same-named panels across the SLDs.`
          : 'Read 1 SLD. Upload at least one more SLD to compare against it.',
      })
      push({ role: 'assistant', text: read.join('\n') })
      setTab(sets.length >= 2 ? 'summary' : 'side')
    } catch (e) {
      push({ role: 'assistant', tone: 'error', text: (e as Error).message })
    } finally {
      setBusy(false)
    }
  }

  const remove = async (s: number) => {
    if (working) return
    const doc = slds[s].doc
    if (doc) URL.revokeObjectURL(doc.url)
    const sets = slds.filter((_, j) => j !== s)
    const list = items
      .filter((it) => it.sld_index !== s)
      .map((it) => (it.sld_index > s ? { ...it, sld_index: it.sld_index - 1 } : it))
    setItems(list)
    setSlds(sets)
    setPickState(sets.map(() => -1))
    setDetail([0, 0])
    setOpen(null)
    push({ role: 'assistant', text: `Removed ${slds[s].file}. The SLDs are renumbered.` })
    setBusy(true)
    try {
      await recompare(list, sets.length)
    } catch (e) {
      push({ role: 'assistant', tone: 'error', text: (e as Error).message })
    } finally {
      setBusy(false)
    }
  }

  const clearAll = () => {
    if (working) return
    slds.forEach((f) => f.doc && URL.revokeObjectURL(f.doc.url))
    setItems([])
    setSlds([])
    setPickState([])
    setTable(null)
    setOpen(null)
    setTab('summary')
    setMessages([msg({ role: 'assistant', text: INTRO })])
  }

  const send = async () => {
    const t = text.trim()
    if (!t || working) return
    if (slds.length < 2) {
      push({ role: 'user', text: t }, { role: 'assistant', tone: 'error', text: 'Upload at least 2 SLDs first, then ask.' })
      setText('')
      return
    }
    const past = messages.filter((m) => m.text !== INTRO).slice(-8).map((m) => ({ role: m.role, text: m.text }))
    push({ role: 'user', text: t })
    setText('')
    setBusy(true)
    try {
      const out = await api.compare.chat(t, items, past)
      push({ role: 'assistant', text: out.reply, tone: out.tone ?? undefined })
    } catch (e) {
      push({ role: 'assistant', tone: 'error', text: (e as Error).message })
    } finally {
      setBusy(false)
    }
  }

  const openPanel = (sld: number, panel: number) => {
    setPick(sld, panel)
    setTab('side')
  }

  const [chatOpen, setChatOpen] = useState(true)
  const ready = slds.length >= 2 && table !== null
  const diffs = table ? table.stats.qty + table.stats.only : 0
  const tabs: { id: Tab; label: string; off?: boolean }[] = [
    { id: 'summary', label: 'Summary', off: !slds.length },
    { id: 'panels', label: 'Panels', off: slds.length < 2 },
    { id: 'bom', label: diffs ? `BOM compare · ${diffs}` : 'BOM compare', off: !ready },
    { id: 'side', label: 'SLD view', off: !slds.length },
    { id: 'detail', label: 'Panel details', off: !slds.length },
    { id: 'json', label: 'JSON', off: !slds.length },
  ]
  const dSld = Math.min(detail[0], Math.max(slds.length - 1, 0))
  const dPanels = panelsOf(items, dSld)
  const shown = dPanels[Math.min(detail[1], dPanels.length - 1)]

  return (
    <main className={`main ${chatOpen ? '' : 'main-chat-closed'}`} hidden={hidden}>
      {!chatOpen && (
        <button className="chat-toggle chat-toggle-open" onClick={() => setChatOpen(true)} aria-label="Show chat" title="Show chat">
          ›
        </button>
      )}
      <section className="chat" aria-label="Compare chat" hidden={!chatOpen}>
        <button className="chat-toggle" onClick={() => setChatOpen(false)} aria-label="Hide chat" title="Hide chat">
          ‹
        </button>
        <div className="messages" ref={listRef} aria-live="polite">
          {messages.map((m) => (
            <div key={m.id} className={`msg msg-${m.role} ${m.tone ? `msg-${m.tone}` : ''}`} style={{ whiteSpace: 'pre-line' }}>
              {m.text}
            </div>
          ))}
          {working && (
            <div className="msg msg-assistant" aria-label="Working">
              {reading ? (
                <div className="cmp-reading">
                  <span className="hint">
                    Reading {reading}, all pages… A PDF exported from CAD takes seconds; a scanned PDF or picture is
                    read with OCR, about a minute per page.
                    {queued.length > 0 && ` Waiting: ${queued.join(', ')}.`}
                  </span>
                  <button className="link-btn" onClick={stopReading}>Stop</button>
                </div>
              ) : <span className="typing"><span /><span /><span /></span>}
            </div>
          )}
        </div>
        <div className="dock">
          <div
            className={`cmp-drop ${dragOver ? 'cmp-drop-on' : ''}`}
            onDragOver={(e) => {
              e.preventDefault()
              setDragOver(true)
            }}
            onDragLeave={() => setDragOver(false)}
            onDrop={(e) => {
              e.preventDefault()
              setDragOver(false)
              addFiles([...e.dataTransfer.files])
            }}
          >
            <input ref={fileRef} type="file" multiple accept={ACCEPT} hidden
              onChange={(e) => {
                addFiles([...(e.target.files ?? [])])
                e.target.value = ''
              }} />
            <button className="btn" onClick={() => fileRef.current?.click()}
              disabled={slds.length + queued.length + (reading ? 1 : 0) >= MAX_SLDS}
              title={reading ? 'More files wait in line and are read next' : undefined}>
              Upload SLDs
            </button>
            <span className="hint">or drop files here. One file is one SLD, all its pages included. Up to {MAX_SLDS}.</span>
          </div>
          {slds.length > 0 && (
            <ul className="cmp-sets">
              {slds.map((f, i) => {
                const ps = panelsOf(items, i)
                const expanded = open === i
                return (
                  <li key={`${i}-${f.file}`} className="cmp-set">
                    <div className="cmp-set-head">
                      <b className="cmp-set-no">SLD {i + 1}</b>
                      <span className="cmp-file-name" title={f.file}>{f.file}</span>
                      {f.source !== 'json' && <span className="cat" title={SOURCE[f.source].hint}>{SOURCE[f.source].tag}</span>}
                      <button className="link-btn" onClick={() => remove(i)} disabled={working} aria-label={`Remove ${f.file}`}>Remove</button>
                    </div>
                    <button className="cmp-set-toggle" aria-expanded={expanded} onClick={() => setOpen(expanded ? null : i)}>
                      {plural(ps.length, 'panel')} in this SLD
                    </button>
                    {expanded && (
                      <ul className="cmp-set-panels">
                        {ps.map((p, j) => (
                          <li key={j}>
                            <button className="link-btn" onClick={() => openPanel(i, j)} title={`Open ${p.name} in SLD view`}>
                              {splitName(p.name)[1]}
                            </button>
                            {onEdit && (
                              <button className="link-btn" onClick={() => onEdit(p)} disabled={working} aria-label={`Edit ${p.name}`}>Edit</button>
                            )}
                          </li>
                        ))}
                      </ul>
                    )}
                  </li>
                )
              })}
              <li className="cmp-files-foot">
                <button className="btn btn-quiet" onClick={() => setTab('side')}>View SLDs side by side</button>
                <button className="link-btn" onClick={clearAll} disabled={working}>Clear all</button>
              </li>
            </ul>
          )}
          <form className="dock-row" onSubmit={(e) => { e.preventDefault(); send() }}>
            <label className="sr-only" htmlFor="cmp-composer">Message</label>
            <textarea
              id="cmp-composer"
              className="input composer-box"
              rows={2}
              maxLength={maxChars}
              placeholder={slds.length >= 2 ? 'Ask about the differences, e.g. "Which SLD has more MCCBs?"' : 'Upload 2 or more SLDs first'}
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault()
                  send()
                }
              }}
            />
            <button className="btn" type="submit" disabled={working || !text.trim()}>Send</button>
          </form>
        </div>
      </section>

      <section className="workspace" aria-label="Comparison">
        <div className="tabs" role="tablist">
          {tabs.map((t) => (
            <button key={t.id} role="tab" className="tab" aria-selected={tab === t.id} disabled={t.off} onClick={() => setTab(t.id)}>
              {t.label}
            </button>
          ))}
        </div>
        <div className="pane" role="tabpanel">
          {!slds.length && (
            <div className="empty">
              <p>No SLDs yet. Upload 2 or more drawings on the left. Each file is compared as one whole SLD, with all its pages and panels.</p>
            </div>
          )}
          {slds.some((f) => f.source !== 'json') && tab !== 'json' && (
            <div className="notice" role="status">
              SLDs marked "PDF text", "OCR" or "AI read" were read from a drawing, not from an SLD file. Check their values in Panel details before relying on the comparison.
            </div>
          )}
          {tab === 'summary' && slds.length > 0 && <SummaryTable items={items} slds={slds} />}
          {tab === 'panels' && slds.length > 1 && <PanelMatrix items={items} slds={slds} onOpen={openPanel} />}
          {tab === 'bom' && ready && <BomCompare slds={slds} table={table!} />}
          {tab === 'side' && slds.length > 0 && <SideBySide items={items} slds={slds} pick={pick} setPick={setPick} />}
          {(tab === 'detail' || tab === 'json') && shown && (
            <>
              <div className="seg-light cmp-pick" role="group" aria-label="Choose SLD">
                {slds.map((f, i) => (
                  <button key={i} aria-pressed={i === dSld} onClick={() => setDetail([i, 0])} title={f.file}>
                    SLD {i + 1}: {f.file}
                  </button>
                ))}
              </div>
              {dPanels.length > 1 && (
                <nav className="cmp-sheets cmp-sheets-flat" aria-label={`Panels in SLD ${dSld + 1}`}>
                  {dPanels.map((p, j) => (
                    <button key={j} aria-pressed={p === shown} onClick={() => setDetail([dSld, j])} title={p.name}>
                      {splitName(p.name)[1]}
                    </button>
                  ))}
                </nav>
              )}
              {tab === 'detail' && (
                <>
                  <DocView doc={slds[dSld]?.doc ?? null} name={shown.name} region={shown.region} />
                  <BomTable rows={shown.bom} />
                </>
              )}
              {tab === 'json' && <pre className="json">{JSON.stringify(shown.sld, null, 2)}</pre>}
            </>
          )}
        </div>
      </section>
    </main>
  )
}
