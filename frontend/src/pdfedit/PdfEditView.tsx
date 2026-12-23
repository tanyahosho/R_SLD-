import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { PDFDocumentProxy } from 'pdfjs-dist'
import { pdfApi, type AreaSelection, type PdfChange, type PdfInfo, type PdfPlan } from './api'
import { PdfViewer, Thumbnails, type Fit, type Tool, type ViewerHandle } from './PdfViewer'
import './pdfedit.css'

const LAST_KEY = 'pdfedit.last'
const ACCEPT = '.pdf,application/pdf,.png,.jpg,.jpeg'

const EXAMPLES = [
  'Replace ammeter with voltmeter',
  'Remove the ammeter',
  'Change 630A to 800A',
  'Add a voltmeter next to the ammeter',
]
const AREA_EXAMPLES = ['Erase the selected area', 'Add text "SPARE"', 'Remove the ammeter']


const KIND_LABEL: Record<PdfChange['kind'], string> = {
  remove: 'Remove',
  replace: 'Change',
  add: 'Add',
  text: 'Add text',
  erase: 'Erase',
}

const store = {
  get: () => {
    try {
      return localStorage.getItem(LAST_KEY)
    } catch {
      return null
    }
  },
  set: (id: string | null) => {
    try {
      if (id) localStorage.setItem(LAST_KEY, id)
      else localStorage.removeItem(LAST_KEY)
    } catch {
      /* private window: the file just is not offered again after a reload */
    }
  },
}

const time = (iso: string) => {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

/** fresh: opened again by New drawing (top bar): starts empty */
export function PdfEditView({ hidden, fresh = false }: { hidden: boolean; fresh?: boolean }) {
  const [info, setInfo] = useState<PdfInfo | null>(null)
  const [opening, setOpening] = useState(false)
  const [error, setError] = useState('')
  const [dragOver, setDragOver] = useState(false)
  const [resume, setResume] = useState<PdfInfo | null>(null)

  const [prompt, setPrompt] = useState('')
  const [busy, setBusy] = useState<'' | 'plan' | 'apply' | 'version'>('')
  const [plan, setPlan] = useState<PdfPlan | null>(null)
  const [planPrompt, setPlanPrompt] = useState('')
  const [checked, setChecked] = useState<Set<string>>(new Set())
  const [focusId, setFocusId] = useState<string | null>(null)
  const [notice, setNotice] = useState('')

  const [tool, setTool] = useState<Tool>('pan')
  const [selection, setSelection] = useState<AreaSelection | null>(null)
  const [page, setPage] = useState(1)
  const [zoom, setZoom] = useState<{ scale: number; fit: Fit }>({ scale: 1, fit: 'page' })
  const [doc, setDoc] = useState<PDFDocumentProxy | null>(null)
  const [before, setBefore] = useState(false)

  const viewer = useRef<ViewerHandle>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const promptRef = useRef<HTMLTextAreaElement>(null)

  /* offer the last file again after a reload */
  useEffect(() => {
    if (fresh) {
      store.set(null)   // opened again by New drawing: start empty, without offering the last file
      return
    }
    const id = store.get()
    if (!id) return
    pdfApi.info(id).then(setResume, () => store.set(null))
  }, [fresh])

  const open = async (file: File | undefined) => {
    if (!file) return
    setOpening(true)
    setError('')
    try {
      const out = await pdfApi.open(file)
      start(out)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setOpening(false)
    }
  }

  const start = (out: PdfInfo) => {
    setInfo(out)
    store.set(out.id)
    setResume(null)
    setPlan(null)
    setSelection(null)
    setPage(1)
    setBefore(false)
    setNotice('')
    setPrompt('')
  }

  /* ---------------------------------------------------------- prompt -> preview -> apply */

  const preview = async (text = prompt) => {
    if (!info || busy) return
    const p = text.trim()
    if (!p) {
      setError('Type what to change, for example: Replace ammeter with voltmeter.')
      promptRef.current?.focus()
      return
    }
    setBusy('plan')
    setError('')
    setNotice('')
    setBefore(false)
    try {
      const out = await pdfApi.plan(info.id, p, selection, page)
      setPlan(out)
      setPlanPrompt(p)
      setChecked(new Set(out.changes.map((c) => c.id)))
      setFocusId(out.changes[0]?.id ?? null)
      if (out.changes.length === 1) viewer.current?.showBox(out.changes[0].page, out.changes[0].box)
      else if (out.changes.length > 1 && !out.changes.some((c) => c.page === page)) viewer.current?.goToPage(out.changes[0].page)
    } catch (e) {
      setPlan(null)
      setError((e as Error).message)
    } finally {
      setBusy('')
    }
  }

  const apply = async () => {
    if (!info || !plan || busy) return
    const ids = plan.changes.filter((c) => checked.has(c.id)).map((c) => c.id)
    if (!ids.length) {
      setError('Tick at least one change to apply.')
      return
    }
    setBusy('apply')
    setError('')
    try {
      const out = await pdfApi.apply(info.id, plan.plan_id, ids, planPrompt, viewer.current?.moves() ?? {})
      setInfo(out)
      setPlan(null)
      setPrompt('')
      setSelection(null)
      setNotice(`${ids.length} change${ids.length === 1 ? '' : 's'} applied. Download the PDF when you are done.`)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy('')
    }
  }

  const discard = () => {
    setPlan(null)
    setFocusId(null)
  }

  const version = useCallback(async (fn: () => Promise<PdfInfo>) => {
    setBusy('version')
    setError('')
    try {
      const out = await fn()
      setInfo(out)
      setPlan(null)
      setNotice('')
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy('')
    }
  }, [])

  const undo = useCallback(() => {
    if (info?.can_undo && !busy) void version(() => pdfApi.undo(info.id))
  }, [info, busy, version])
  const redo = useCallback(() => {
    if (info?.can_redo && !busy) void version(() => pdfApi.redo(info.id))
  }, [info, busy, version])

  /* keyboard: undo / redo / zoom / tools, when not typing */
  useEffect(() => {
    if (hidden || !info) return
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement
      if (t.closest('input, textarea, select, [contenteditable]')) return
      const mod = e.ctrlKey || e.metaKey
      if (mod && e.key.toLowerCase() === 'z' && !e.shiftKey) {
        e.preventDefault()
        undo()
      } else if (mod && (e.key.toLowerCase() === 'y' || (e.key.toLowerCase() === 'z' && e.shiftKey))) {
        e.preventDefault()
        redo()
      } else if (mod && (e.key === '=' || e.key === '+')) {
        e.preventDefault()
        viewer.current?.zoomBy(1.25)
      } else if (mod && e.key === '-') {
        e.preventDefault()
        viewer.current?.zoomBy(0.8)
      } else if (!mod && e.key.toLowerCase() === 'v') setTool('pan')
      else if (!mod && e.key.toLowerCase() === 's') setTool('select')
      else if (e.key === 'Escape') setSelection(null)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [hidden, info, undo, redo])

  /* ---------------------------------------------------------- viewer callbacks (stable) */

  const onZoom = useCallback((scale: number, fit: Fit) => setZoom({ scale, fit }), [])
  const onViewerError = useCallback((m: string) => setError(m), [])
  const onToggle = useCallback((id: string) => {
    setChecked((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }, [])
  const onSelect = useCallback((sel: AreaSelection | null) => {
    setSelection(sel)
    setPlan(null)
  }, [])

  const counts = useMemo(() => {
    const m = new Map<number, number>()
    for (const c of plan?.changes ?? []) m.set(c.page, (m.get(c.page) ?? 0) + 1)
    return m
  }, [plan])

  /* ---------------------------------------------------------- empty state */

  if (!info) {
    return (
      <main className="main pe-main pe-empty-main" hidden={hidden}>
        {/* A blank drawing sheet: the drop area on top, a revision block below listing what you can ask for */}
        <div
          className={`pe-sheet${dragOver ? ' pe-sheet-on' : ''}`}
          onDragOver={(e) => {
            e.preventDefault()
            setDragOver(true)
          }}
          onDragLeave={(e) => {
            if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragOver(false)
          }}
          onDrop={(e) => {
            e.preventDefault()
            setDragOver(false)
            void open(e.dataTransfer.files[0])
          }}
        >
          <div className="pe-sheet-drop">
            <div className="pe-sheet-text">
              <h2>Edit an SLD PDF</h2>
              <p>
                Upload the drawing and write the change in plain words. Each change is marked on the drawing
                for you to check before it is applied. Then download the new PDF.
              </p>
              <div className="pe-sheet-actions">
                <button className="btn" onClick={() => fileRef.current?.click()} disabled={opening}>
                  {opening ? 'Opening…' : 'Choose PDF'}
                </button>
                <span className="pe-sheet-hint">{dragOver ? 'Drop to open the file' : 'or drop the file here'}</span>
              </div>
              <p className="pe-sheet-limits">PDF, PNG or JPG, up to 80 MB.</p>
            </div>
            <svg className="pe-sheet-art" viewBox="0 0 150 96" aria-hidden>
              <path className="pe-art-bus" d="M4 52H59M91 52H146" />
              <circle cx="75" cy="52" r="16" />
              <text x="75" y="58">V</text>
              <path className="pe-art-cloud" pathLength={1} d="M50 30a9 9 0 0 1 16-4a9 9 0 0 1 16 0a9 9 0 0 1 16 4a9 9 0 0 1 3 14a9 9 0 0 1 0 16a9 9 0 0 1-3 14a9 9 0 0 1-16 4a9 9 0 0 1-16 0a9 9 0 0 1-16-4a9 9 0 0 1-3-14a9 9 0 0 1 0-16a9 9 0 0 1 3-14Z" />
              <path className="pe-art-delta" d="M108 14L119 32H97Z" />
              <text className="pe-art-delta-no" x="108" y="29.5">1</text>
            </svg>
          </div>

          {resume && (
            <div className="pe-sheet-resume">
              <p>
                Last opened: <b title={resume.name}>{resume.name}</b>
                <span>{resume.pages.length === 1 ? '1 page' : `${resume.pages.length} pages`}{resume.versions.length > 1 ? `, ${resume.versions.length} versions` : ''}</span>
              </p>
              <button className="btn btn-quiet btn-small" onClick={() => start(resume)} disabled={opening}>Continue editing</button>
            </div>
          )}

          {error && <p className="pe-alert pe-sheet-alert" role="alert">{error}</p>}
          <input ref={fileRef} type="file" accept={ACCEPT} hidden onChange={(e) => void open(e.target.files?.[0] ?? undefined)} />
        </div>
      </main>
    )
  }

  /* ---------------------------------------------------------- editor */

  const fileVersion = before ? 0 : info.current
  const versionPos = info.versions.findIndex((v) => v.n === info.current) + 1
  const ocrHere = info.pages[page - 1]?.ocr
  const selected = plan ? plan.changes.filter((c) => checked.has(c.id)).length : 0
  const examples = selection ? AREA_EXAMPLES : EXAMPLES

  return (
    <main className={`main pe-main${info.pages.length > 1 ? ' pe-has-thumbs' : ''}`} hidden={hidden}>
      {info.pages.length > 1 && (
        <Thumbnails doc={doc} pages={info.pages} page={page} counts={counts} onGo={(p) => viewer.current?.goToPage(p)} />
      )}

      <section className="pe-stage" aria-label="Drawing">
        <div className="pe-toolbar" role="toolbar" aria-label="View">
          <div className="pe-group" role="group" aria-label="Tool">
            <button className="pe-tool" aria-pressed={tool === 'pan'} onClick={() => setTool('pan')} title="Move around the drawing (V)">
              <svg viewBox="0 0 20 20" aria-hidden><path d="M10 2v16M2 10h16M10 2l-2.5 2.5M10 2l2.5 2.5M10 18l-2.5-2.5M10 18l2.5-2.5M2 10l2.5-2.5M2 10l2.5 2.5M18 10l-2.5-2.5M18 10l-2.5 2.5" /></svg>
              Move
            </button>
            <button className="pe-tool" aria-pressed={tool === 'select'} onClick={() => setTool('select')} title="Drag a box (or click a spot) to limit the change to one place (S)">
              <svg viewBox="0 0 20 20" aria-hidden><path d="M3 3h4M9 3h2M13 3h4v4M17 9v2M17 13v4h-4M11 17H9M7 17H3v-4M3 11V9M3 7V3" /></svg>
              Select area
            </button>
          </div>

          <div className="pe-group" role="group" aria-label="Page">
            <button className="pe-icon" onClick={() => viewer.current?.goToPage(Math.max(1, page - 1))} disabled={page <= 1} aria-label="Previous page">‹</button>
            <span className="pe-readout">Page {page} of {info.pages.length}</span>
            <button className="pe-icon" onClick={() => viewer.current?.goToPage(Math.min(info.pages.length, page + 1))} disabled={page >= info.pages.length} aria-label="Next page">›</button>
          </div>

          <div className="pe-group" role="group" aria-label="Zoom">
            <button className="pe-icon" onClick={() => viewer.current?.zoomBy(0.8)} aria-label="Zoom out">−</button>
            <button className="pe-readout pe-zoom" onClick={() => viewer.current?.setZoom(1)} title="Actual size (100%)">
              {Math.round(zoom.scale * 100)}%
            </button>
            <button className="pe-icon" onClick={() => viewer.current?.zoomBy(1.25)} aria-label="Zoom in">+</button>
            <button className="pe-text" aria-pressed={zoom.fit === 'width'} onClick={() => viewer.current?.fit('width')}>Fit width</button>
            <button className="pe-text" aria-pressed={zoom.fit === 'page'} onClick={() => viewer.current?.fit('page')}>Fit page</button>
          </div>

          {info.current !== 0 && (
            <div className="pe-group pe-compare" role="group" aria-label="Compare with the upload">
              <button className="pe-text" aria-pressed={before} onClick={() => setBefore(true)}>Original</button>
              <button className="pe-text" aria-pressed={!before} onClick={() => setBefore(false)}>Edited</button>
            </div>
          )}
        </div>

        {before && <div className="pe-banner">Showing the original upload. Switch to Edited to keep working.</div>}

        <PdfViewer
          ref={viewer}
          url={pdfApi.fileUrl(info.id, fileVersion)}
          pages={info.pages}
          tool={tool}
          changes={plan?.changes ?? []}
          checked={checked}
          focusId={focusId}
          selection={before ? null : selection}
          showMarks={!before}
          onSelect={onSelect}
          onToggle={onToggle}
          onFocus={setFocusId}
          onPage={setPage}
          onZoom={onZoom}
          onDoc={setDoc}
          onError={onViewerError}
        />
      </section>

      <aside className="pe-panel" aria-label="Edit">
        <header className="pe-file">
          <div className="pe-file-text">
            <h2 title={info.name}>{info.name}</h2>
            <p>
              {info.pages.length} page{info.pages.length === 1 ? '' : 's'},{' '}
              {info.current === 0 ? 'no changes yet' : `version ${versionPos} of ${info.versions.length}`}
            </p>
          </div>
          <a className="btn pe-download" href={pdfApi.downloadUrl(info.id)} download>
            <svg viewBox="0 0 20 20" aria-hidden><path d="M10 3v10M5.5 8.5 10 13l4.5-4.5M4 16h12" /></svg>
            Download PDF
          </a>
        </header>

        <div className="pe-scroll">
          <section className="pe-block">
            <label className="pe-label" htmlFor="pe-prompt">What should change?</label>
            <div className="pe-composer">
              <textarea
                id="pe-prompt"
                ref={promptRef}
                className="input"
                rows={3}
                maxLength={600}
                value={prompt}
                placeholder="For example: Replace ammeter with voltmeter"
                onChange={(e) => setPrompt(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault()
                    void preview()
                  }
                }}
              />
              <button className="btn" onClick={() => void preview()} disabled={!!busy}>
                {busy === 'plan' ? 'Finding…' : 'Preview changes'}
              </button>
            </div>

            <div className="pe-scope">
              {selection ? (
                <>
                  <span className="pe-scope-dot" aria-hidden />
                  <span>Only the selected area on page {selection.page} is searched.</span>
                  <button className="link-btn" onClick={() => setSelection(null)}>Clear area</button>
                </>
              ) : (
                <span>
                  Searches every page. To change one place only, use <b>Select area</b> and drag a box around it.
                </span>
              )}
            </div>

            <div className="pe-examples" aria-label="Examples">
              {examples.map((ex) => (
                <button
                  key={ex}
                  className="pe-chip"
                  onClick={() => {
                    setPrompt(ex)
                    promptRef.current?.focus()
                  }}
                >
                  {ex}
                </button>
              ))}
            </div>

            {busy === 'plan' && ocrHere && (
              <p className="pe-note">This page has no text layer, so its text is read with free OCR. The first search can take up to a minute.</p>
            )}
            {error && <p className="pe-alert" role="alert">{error}</p>}
            {notice && !error && <p className="pe-ok" role="status">{notice}</p>}
          </section>

          {plan && (
            <section className="pe-block pe-plan" aria-label="Preview">
              <div className="pe-plan-head">
                <h3>Preview</h3>
                {plan.changes.length > 1 && (
                  <div className="pe-plan-all">
                    <button className="link-btn" onClick={() => setChecked(new Set(plan.changes.map((c) => c.id)))}>All</button>
                    <button className="link-btn" onClick={() => setChecked(new Set())}>None</button>
                  </div>
                )}
              </div>
              <p className="pe-plan-summary">{plan.summary}</p>

              {plan.changes.length > 0 && (
                <ol className="pe-changes">
                  {plan.changes.map((c, i) => (
                    <li key={c.id} className={`pe-change pe-k-${c.kind}${focusId === c.id ? ' pe-change-focus' : ''}`}>
                      <label>
                        <input type="checkbox" checked={checked.has(c.id)} onChange={() => onToggle(c.id)} />
                        <span className="pe-change-n" aria-hidden>{i + 1}</span>
                        <span className="pe-change-text">
                          <span className="pe-change-title"><i>{KIND_LABEL[c.kind]}</i>{c.title.replace(/^(Remove|Add|Erase)\s+/i, '')}</span>
                          <span className="pe-change-detail">{c.detail}</span>
                        </span>
                      </label>
                      <button
                        className="pe-show"
                        onClick={() => {
                          setFocusId(c.id)
                          viewer.current?.showBox(c.page, c.box)
                        }}
                        aria-label={`Show change ${i + 1} on the drawing`}
                      >
                        Show
                      </button>
                    </li>
                  ))}
                </ol>
              )}

              <div className="pe-plan-actions">
                {plan.changes.length > 0 && (
                  <button className="btn btn-go" onClick={() => void apply()} disabled={!!busy || selected === 0}>
                    {busy === 'apply' ? 'Applying…' : `Apply ${selected} change${selected === 1 ? '' : 's'}`}
                  </button>
                )}
                <button className="btn btn-quiet" onClick={discard} disabled={busy === 'apply'}>
                  {plan.changes.length ? 'Discard' : 'Close'}
                </button>
              </div>
            </section>
          )}

          <section className="pe-block pe-history" aria-label="Versions">
            <div className="pe-plan-head">
              <h3>Versions</h3>
              <div className="pe-undo">
                <button className="btn btn-quiet" onClick={undo} disabled={!info.can_undo || !!busy} title="Undo (Ctrl+Z)">Undo</button>
                <button className="btn btn-quiet" onClick={redo} disabled={!info.can_redo || !!busy} title="Redo (Ctrl+Y)">Redo</button>
              </div>
            </div>
            <ol className="pe-versions" reversed>
              {[...info.versions].reverse().map((v) => {
                const isCur = v.n === info.current
                const ahead = v.n > info.current
                return (
                  <li key={v.n} className={`${isCur ? 'pe-v-cur' : ''}${ahead ? ' pe-v-ahead' : ''}`}>
                    <button
                      className="pe-v"
                      onClick={() => !isCur && void version(() => pdfApi.goto(info.id, v.n))}
                      disabled={!!busy}
                      aria-current={isCur ? 'true' : undefined}
                      title={isCur ? 'You are here' : 'Go back to this version'}
                    >
                      <span className="pe-v-label">{v.label}</span>
                      {v.prompt && <span className="pe-v-prompt">“{v.prompt}”</span>}
                      <span className="pe-v-meta">
                        {isCur ? 'Current, ' : ahead ? 'Undone, ' : ''}
                        {time(v.at)}
                      </span>
                    </button>
                  </li>
                )
              })}
            </ol>
            <button
              className="link-btn pe-new"
              onClick={() => {
                setInfo(null)
                setDoc(null)
                store.set(null)
                setResume(null)
              }}
            >
              Open another PDF
            </button>
          </section>
        </div>
      </aside>
    </main>
  )
}
