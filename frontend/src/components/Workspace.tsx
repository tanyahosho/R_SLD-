import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { PanelModel } from '../describe'
import type { BomRow, Checks, ExcelPanel, GenerateResult, PanelChoice, RowMark, SetView } from '../types'
import { CheckPanel } from './CheckPanel'
import { ExcelAll, ExcelSide, type RowRequest } from './ExcelSide'
import { pickRegion, rowAt, type PanelKeys } from '../regions'
import { usePartClick } from '../partClick'
import { PanelSet } from './PanelSet'
import { PanelPreview } from './PanelPreview'
import { ZoomPane } from './ZoomPane'

export type TabId = 'panel' | 'drawing' | 'bom' | 'json'

interface Props {
  tab: TabId
  onTab: (t: TabId) => void
  model: PanelModel | null
  result: GenerateResult | null
  warnings: string[]
  checks: Checks | null
  applyFixes: boolean
  busy: boolean
  onToggleFixes: (on: boolean) => void
  onApplyNow?: () => void
  /** The Excel panel this drawing was made from: its rows are shown beside the drawing / BOM */
  excel?: ExcelPanel | null
  excelFile?: string
  /** The Excel rows were edited beside the drawing: draw that panel again from them */
  onExcelUpdate?: (header: string[], rows: string[][], marks: RowMark[], basis: (string[] | null)[]) => void
  /** undo the last Excel edit (chat or table); absent when there is nothing to undo */
  onExcelUndo?: () => void
  /** Every panel of an Excel drawn together (pages with several panels each) */
  set?: SetView | null
  panels?: PanelChoice[]
  /** every panel of the uploaded Excel with its rows: shown whole beside the All panels pages */
  excelAll?: ExcelPanel[]
  /** Drawing tab: all panels, or the one panel open on its own */
  drawView?: 'all' | 'one'
  onDrawView?: (v: 'all' | 'one') => void
  onOpenPanel?: (index: number) => void
  /** All panels view: open this panel's rows to edit them, staying on all panels */
  onEditPanel?: (index: number) => void
  onRedrawSet?: () => void
  /** Every drawing made in this chat, the one on screen marked: an earlier one opens again with its Excel */
  drawings?: { n: number; label: string; current: boolean }[]
  onOpenDrawing?: (n: number) => void
}

const DL_ICON = <svg viewBox="0 0 20 20" aria-hidden><path d="M10 3v10M5.5 8.5 10 13l4.5-4.5M4 16h12" /></svg>

const CAT_CLASS: Record<string, string> = { 'Main Device': 'cat-main', Metering: 'cat-metering', Busbar: 'cat-busbar' }

/** "3" for pieces, "6 m" / "2 Set" when the unit matters. */
const qtyText = (r: BomRow) => (r.unit && r.unit !== 'No' ? `${r.qty} ${r.unit}` : String(r.qty))

/** counts: false leaves out the line items / main devices line (shown elsewhere, e.g. Compare's Summary) */
export function BomTable({ rows, compact, counts = true }: { rows: BomRow[]; compact?: boolean; counts?: boolean }) {
  const sections = useMemo(() => {
    const map = new Map<string, BomRow[]>()
    rows.forEach((r) => map.set(r.section_id, [...(map.get(r.section_id) ?? []), r]))
    return [...map.entries()]
  }, [rows])
  const main = rows.filter((r) => r.category === 'Main Device').reduce((s, r) => s + r.qty, 0)
  // compact (Compare) with a single group: its name is already in the heading above, so it is not repeated
  const groups = !(compact && sections.length === 1)
  let sr = 0
  return (
    <>
      {counts && <p className="bom-summary">
        <span><b>{rows.length}</b> line items</span>
        <span><b>{main}</b> main devices</span>
        {groups && <span><b>{sections.length}</b> groups</span>}
        {!compact && <span>Fill in make and price in the Excel file.</span>}
      </p>}
      <div className="bom-scroll">
        <table className="bom-table">
          <thead>
            <tr>
              <th scope="col">Sr</th>
              <th scope="col">Category</th>
              <th scope="col">Item</th>
              <th scope="col">Specification</th>
              <th scope="col" style={{ textAlign: 'right' }}>Qty</th>
            </tr>
          </thead>
          <tbody>
            {sections.map(([sid, items]) => (
              <Fragment key={sid}>
                {groups && (
                  <tr className="group">
                    <td colSpan={5}>{sid} – {items[0].section_name}</td>
                  </tr>
                )}
                {items.map((r) => {
                  sr += 1
                  return (
                    <tr key={sr}>
                      <td className="num">{sr}</td>
                      <td><span className={`cat ${CAT_CLASS[r.category] ?? ''}`}>{r.category}</span></td>
                      <td>{r.item}</td>
                      <td>{r.spec}</td>
                      <td className="num">{qtyText(r)}</td>
                    </tr>
                  )
                })}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}


/** The drawing, zoomable inside its own box: zooming never changes the page. */
function DrawingZoom({ url, name, regions, hot = [], picked = [], links, onPickRow }: {
  url: string; name: string; regions?: Record<string, number[]>; hot?: string[]; picked?: string[]
  /** Excel row -> its parts: a click on a part picks its row */
  links?: Record<string, string[]>
  onPickRow?: (row: number) => void
}) {
  const [natural, setNatural] = useState<{ w: number; h: number } | null>(null)
  const part = usePartClick((fx, fy) => rowAt(regions, links, fx, fy)?.row ?? null, onPickRow)
  const find = (keys: string[]) =>
    natural && regions ? keys.map((k) => pickRegion(regions, k)).filter((b): b is number[] => Array.isArray(b) && b.length === 4) : []
  // the clicked row's parts stay marked; the row under the pointer is outlined on top
  // a clicked row: the drawing zooms in on its part(s)
  const pickedBoxes = find(picked)
  const focus = pickedBoxes.length ? pickedBoxes.reduce((u, [x, y, w, h]) => {
    const x0 = Math.min(u[0], x), y0 = Math.min(u[1], y)
    return [x0, y0, Math.max(u[0] + u[2], x + w) - x0, Math.max(u[1] + u[3], y + h) - y0]
  }) : null
  const boxes = [...find(picked).map((b) => ({ b, picked: true })), ...find(hot.filter((k) => !picked.includes(k))).map((b) => ({ b, picked: false }))]
  return (
    <ZoomPane
      tall
      natural={natural}
      focus={focus}
      message={natural ? null : 'Loading the drawing…'}
      barLeft={<a className="link-btn" href={url} target="_blank" rel="noreferrer">Open full size</a>}
    >
      <div key={url} className="plot" {...part}>
        <img className="zoom-img" src={url} alt={`Single line diagram, ${name}`} draggable={false}
          onLoad={(e) => setNatural({ w: e.currentTarget.naturalWidth, h: e.currentTarget.naturalHeight })} />
        {/* the Excel row under the pointer: what it drew */}
        {boxes.map(({ b: [x, y, w, h], picked: on }, i) => (
          <span key={i} className={`sld-hot ${on ? 'sld-picked' : ''}`} aria-hidden
            style={{ left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%` }} />
        ))}
      </div>
    </ZoomPane>
  )
}

export function Workspace({
  tab, onTab, model, result, warnings, checks, applyFixes, busy, onToggleFixes, onApplyNow, excel, excelFile = '', onExcelUpdate, onExcelUndo,
  set, panels = [], excelAll = [], drawView = 'one', onDrawView, onOpenPanel, onEditPanel, onRedrawSet, drawings = [], onOpenDrawing,
}: Props) {
  const has = Boolean(result?.ok)
  const [hideExcel, setHideExcel] = useState(false)
  // drawing parts of the Excel row under the pointer
  const [hot, setHot] = useState<string[]>([])
  const [picked, setPicked] = useState<string[]>([])
  // All panels: the Excel row (of some panel) under the pointer / clicked
  const [allHot, setAllHot] = useState<PanelKeys | null>(null)
  const [allPick, setAllPick] = useState<PanelKeys | null>(null)
  const hoverAll = useCallback((panel: string, keys: string[]) => setAllHot(keys.length ? { panel, keys } : null), [])
  const pickAll = useCallback((panel: string, keys: string[]) => setAllPick(keys.length ? { panel, keys } : null), [])
  // a part clicked on the drawing: its Excel row is picked (n: every click counts, the same row too)
  const [select, setSelect] = useState<RowRequest | null>(null)
  const clicks = useRef(0)
  const pickRow = (panel: string, row: number, keys: string[], all: boolean) => {
    if (all) setAllPick(keys.length ? { panel, keys } : null)
    else setPicked(keys)
    clicks.current += 1
    setSelect({ panel, row, n: clicks.current })
  }
  const allLinks = useMemo(() => Object.fromEntries(excelAll.map((p) => [p.name, p.links ?? {}])), [excelAll])
  const showSet = Boolean(set) && tab === 'drawing' && (drawView === 'all' || !has)
  const canSplit = Boolean(excel?.source) && tab !== 'json' && !showSet
  const split = canSplit && !hideExcel
  // All panels: the whole uploaded Excel beside the pages
  const canAll = showSet && excelAll.some((p) => p.source)
  const allSplit = canAll && !hideExcel
  // All panels: one panel's rows open to edit (Edit beside its name in Your Excel); back to all rows once it is redrawn
  const [editName, setEditName] = useState<string | null>(null)
  const editFrom = useRef<ExcelPanel | null>(null)
  useEffect(() => {
    if (!showSet) { setEditName(null); return }
    if (!editName || excel?.name !== editName) return
    if (editFrom.current === null) editFrom.current = excel
    else if (excel !== editFrom.current) { setEditName(null); editFrom.current = null }   // drawn again from the edited rows
  }, [showSet, editName, excel])
  const startEdit = (i: number) => {
    const p = excelAll[i]
    if (!p?.source || busy) return
    editFrom.current = excel?.name === p.name ? excel : null
    setEditName(p.name)
    setHideExcel(false)
    if (excel?.name !== p.name) onEditPanel?.(i)   // its rows (and drawing) are fetched first
  }
  const allEdit = allSplit && editName !== null && excel?.name === editName && Boolean(excel?.source)
  // a drawing made from an Excel BOM: its BOM is the Excel shown beside it, so no BOM tab (prompt drawings keep it)
  const bomOff = !has || Boolean(excel?.source)
  useEffect(() => { if (tab === 'bom' && bomOff && has) onTab('drawing') }, [tab, bomOff, has, onTab])
  // A drawing made from an uploaded Excel opens straight on the SLD: no Panel tab (unless it has problems to show)
  const fromExcel = (has || Boolean(set)) && (Boolean(excel?.source) || excelAll.length > 0) && !checks?.errors.length
  useEffect(() => { if (tab === 'panel' && fromExcel) onTab('drawing') }, [tab, fromExcel, onTab])
  // Only the views that have something in them are shown
  const tabs: { id: TabId; label: string; off?: boolean; quiet?: boolean }[] = [
    { id: 'panel', label: checks?.errors.length ? `Panel (${checks.errors.length} problem${checks.errors.length === 1 ? '' : 's'})` : 'Panel', off: fromExcel },
    { id: 'drawing', label: set ? `Drawing (${set.sheets.reduce((n, x) => n + x.panels.length, 0)} panels)` : 'Drawing', off: !has && !set },
    { id: 'bom', label: 'BOM', off: bomOff },
  ]
  return (
    <section className={`workspace ${drawings.length > 1 ? 'workspace-drawings' : ''}`} aria-label="Workspace">
      {drawings.length > 1 && (
        <div className="drawings-bar" role="group" aria-label="Drawings in this chat">
          <span className="drawings-label">Drawings in this chat</span>
          {drawings.map((d) => (
            <button key={d.n} aria-pressed={d.current} disabled={busy && !d.current}
              onClick={() => { if (!d.current) onOpenDrawing?.(d.n) }}
              title={d.current ? `${d.label} (on screen)` : `Open ${d.label} with its Excel`}>
              <span className="drawings-n">{d.n}</span>
              <span className="drawings-name">{d.label}</span>
            </button>
          ))}
        </div>
      )}
      <div className="tabs" role="tablist">
        {tabs.filter((t) => !t.off).map((t) => (
          <button key={t.id} role="tab" className={`tab ${t.quiet ? 'tab-quiet' : ''}`} aria-selected={tab === t.id} onClick={() => onTab(t.id)}>
            {t.label}
          </button>
        ))}
        {(canSplit || canAll) && (
          <button className="xl-toggle" aria-pressed={split || allSplit} onClick={() => setHideExcel((h) => !h)}
            title={split || allSplit ? 'Hide the uploaded Excel' : 'Show the uploaded Excel beside the drawing'}>
            <svg viewBox="0 0 20 20" aria-hidden><rect x="2" y="3" width="16" height="14" rx="2" /><path d="M2 8h16M2 12.5h16M8 3v14" /></svg>
            {split || allSplit ? 'Hide my Excel' : 'Show my Excel'}
          </button>
        )}
        {has && !showSet && (
          <div className="downloads" aria-label="Download">
            <span className="dl-label">Download</span>
            {result!.pdf_url && <a className="dl" href={result!.pdf_url} download>{DL_ICON}PDF</a>}
            <a className="dl" href={result!.image_url} download>{DL_ICON}JPG</a>
            <a className="dl" href={result!.excel_url} download>{DL_ICON}Excel</a>
          </div>
        )}
      </div>
      <div className={`pane ${split || allSplit ? 'pane-split' : ''}`} role="tabpanel">
        <div className="pane-main">
        {checks && tab !== 'json' && tab !== 'bom' && (
          <CheckPanel checks={checks} applyFixes={applyFixes} busy={busy} onToggleFixes={onToggleFixes} onApplyNow={onApplyNow} />
        )}
        {warnings.length > 0 && tab !== 'json' && (
          <div className="notice" role="status">
            <ul>{warnings.map((w) => <li key={w}>{w}</li>)}</ul>
          </div>
        )}
        {tab === 'panel' && <PanelPreview model={model} other={result?.ok ? result.other : undefined} />}
        {tab === 'drawing' && set && has && (
          <div className="pset-switch" role="group" aria-label="Show">
            <button aria-pressed={drawView === 'all'} onClick={() => onDrawView?.('all')}>All panels</button>
            <button aria-pressed={drawView === 'one'} onClick={() => onDrawView?.('one')}>
              {excel?.name ?? result!.sld.project.name} only
            </button>
          </div>
        )}
        {showSet && set && (
          <PanelSet set={set} panels={panels} busy={busy} current={has ? excel?.name : undefined}
            onOpen={(i) => onOpenPanel?.(i)} onRedraw={() => onRedrawSet?.()} hot={allHot} picked={allPick}
            links={allLinks} onPickRow={(panel, row) => pickRow(panel, row, allLinks[panel]?.[String(row)] ?? [], true)} />
        )}
        {tab === 'drawing' && has && !showSet && (
          <>
            <DrawingZoom url={result!.image_url ?? ''} name={result!.sld.project.name} regions={result!.regions} hot={hot} picked={picked}
              links={excel?.links} onPickRow={excel ? (row) => pickRow(excel.name, row, excel.links?.[String(row)] ?? [], false) : undefined} />
            <p className="drawing-meta">
              {result!.sld.project.drawing_no}, {result!.sld.page.size} {result!.sld.page.orientation}.
              Ctrl + mouse wheel (or pinch) zooms the drawing only, drag to move, double-click to zoom in.
            </p>
          </>
        )}
        {tab === 'bom' && !bomOff && <BomTable rows={result!.bom ?? []} />}
        </div>
        {split && excel && <ExcelSide panel={excel} file={excelFile} busy={busy} onUpdate={onExcelUpdate} onUndoEdit={onExcelUndo}
          onHover={setHot} onPick={setPicked} select={select} />}
        {allSplit && (
          <ExcelAll panels={excelAll} file={excelFile} busy={busy} onOpen={(i) => onOpenPanel?.(i)}
            onHover={hoverAll} onPick={pickAll} select={select} onUndo={onExcelUndo}
            onEdit={onExcelUpdate && onEditPanel ? startEdit : undefined}
            opening={editName && !allEdit ? editName : null}
            edit={allEdit && excel && onExcelUpdate
              ? { panel: excel, onUpdate: onExcelUpdate, onCancel: () => { setEditName(null); editFrom.current = null } }
              : null} />
        )}
      </div>
    </section>
  )
}
