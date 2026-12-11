import { Fragment, useMemo } from 'react'
import type { PanelModel } from '../describe'
import type { BomRow, Checks, GenerateResult } from '../types'
import { CheckPanel } from './CheckPanel'
import { PanelPreview } from './PanelPreview'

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
}

const CAT_CLASS: Record<string, string> = { 'Main Device': 'cat-main', Metering: 'cat-metering', Busbar: 'cat-busbar' }

/** "3" for pieces, "6 m" / "2 Set" when the unit matters. */
const qtyText = (r: BomRow) => (r.unit && r.unit !== 'No' ? `${r.qty} ${r.unit}` : String(r.qty))

export function BomTable({ rows, compact }: { rows: BomRow[]; compact?: boolean }) {
  const sections = useMemo(() => {
    const map = new Map<string, BomRow[]>()
    rows.forEach((r) => map.set(r.section_id, [...(map.get(r.section_id) ?? []), r]))
    return [...map.entries()]
  }, [rows])
  const main = rows.filter((r) => r.category === 'Main Device').reduce((s, r) => s + r.qty, 0)
  let sr = 0
  return (
    <>
      <p className="bom-summary">
        <span><b>{rows.length}</b> line items</span>
        <span><b>{main}</b> main devices</span>
        <span><b>{sections.length}</b> groups</span>
        {!compact && <span>Fill in make and price in the Excel file.</span>}
      </p>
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
                <tr className="group">
                  <td colSpan={5}>{sid} – {items[0].section_name}</td>
                </tr>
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

export function Workspace({ tab, onTab, model, result, warnings, checks, applyFixes, busy, onToggleFixes, onApplyNow }: Props) {
  const has = Boolean(result?.ok)
  const tabs: { id: TabId; label: string; off?: boolean }[] = [
    { id: 'panel', label: checks?.errors.length ? `Panel ⚠ ${checks.errors.length}` : 'Panel' },
    { id: 'drawing', label: 'Drawing', off: !has },
    { id: 'bom', label: 'BOM', off: !has },
    { id: 'json', label: 'JSON', off: !result },
  ]
  return (
    <section className="workspace" aria-label="Workspace">
      <div className="tabs" role="tablist">
        {tabs.map((t) => (
          <button key={t.id} role="tab" className="tab" aria-selected={tab === t.id} disabled={t.off} onClick={() => onTab(t.id)}>
            {t.label}
          </button>
        ))}
        {has && (
          <div className="downloads">
            {result!.pdf_url && <a className="dl" href={result!.pdf_url} download>Download PDF</a>}
            <a className="dl" href={result!.image_url} download>Download JPG</a>
            <a className="dl" href={result!.excel_url} download>Download Excel</a>
          </div>
        )}
      </div>
      <div className="pane" role="tabpanel">
        {checks && tab !== 'json' && tab !== 'bom' && (
          <CheckPanel checks={checks} applyFixes={applyFixes} busy={busy} onToggleFixes={onToggleFixes} onApplyNow={onApplyNow} />
        )}
        {warnings.length > 0 && tab !== 'json' && (
          <div className="notice" role="status">
            <ul>{warnings.map((w) => <li key={w}>{w}</li>)}</ul>
          </div>
        )}
        {tab === 'panel' && <PanelPreview model={model} other={result?.ok ? result.other : undefined} />}
        {tab === 'drawing' && has && (
          <>
            <a href={result!.image_url} target="_blank" rel="noreferrer" title="Open full size">
              <img className="drawing" src={result!.image_url} alt={`Single line diagram, ${result!.sld.project.name}`} />
            </a>
            <p className="drawing-meta">
              {result!.sld.project.drawing_no}, {result!.sld.page.size} {result!.sld.page.orientation}. Click the image to open it at full size.
            </p>
          </>
        )}
        {tab === 'bom' && has && <BomTable rows={result!.bom ?? []} />}
        {tab === 'json' && result && <pre className="json">{JSON.stringify(result.sld, null, 2)}</pre>}
      </div>
    </section>
  )
}
