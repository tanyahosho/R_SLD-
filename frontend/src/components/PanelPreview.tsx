import type { CSSProperties } from 'react'
import type { Bay, PanelModel } from '../describe'
import { EmptySheet } from './EmptySheet'
import type { OtherDetails } from '../types'

function BayView({ bay, order = 0 }: { bay: Bay; order?: number }) {
  const width = bay.type === 'INCOMER' ? 'bay-wide' : bay.type === 'METERING' ? 'bay-narrow' : ''
  return (
    <article className={`bay ${width} ${bay.draft ? 'bay-draft' : ''}`} aria-label={`${bay.id} ${bay.name}`}
      style={{ '--i': order } as CSSProperties}>
      <div className="nameplate">
        <b>{bay.id}</b>
        <span>{bay.name}</span>
      </div>
      <ul className="devices">
        {bay.lines.map((l, i) => (
          <li key={i}>
            <span className="qty">{l.qty && l.qty > 1 ? `${l.qty}×` : ''}</span>
            <span>{l.text}</span>
          </li>
        ))}
      </ul>
      <div className="bay-foot">{bay.draft ? 'In progress…' : bay.busbar}</div>
    </article>
  )
}

/** Front view of the panel: one door per section, copper busbar across the top. */
export function PanelPreview({ model, other }: { model: PanelModel | null; other?: OtherDetails }) {
  if (!model || model.bays.length === 0) {
    return (
      <div className="panel-view">
        {model && (
          <div className="panel-title">
            <h2>{model.title}</h2>
            {model.subtitle && <p>{model.subtitle}</p>}
          </div>
        )}
        <EmptySheet title="Your panel will appear here">
          Describe the panel on the left, or upload an Excel BOM. Each section shows up here as a panel door.
        </EmptySheet>
      </div>
    )
  }
  const coupler = model.bays.find((b) => b.type === 'BUS_COUPLER')
  const otherBay = model.bays.find((b) => b.type === 'OTHER')
  const groups = model.busbars.map((bb) => ({
    ...bb,
    bays: model.bays.filter((b) => b.type !== 'BUS_COUPLER' && b.type !== 'OTHER' && b.busbar === bb.id),
  }))
  return (
    <div className="panel-view">
      <div className="panel-title">
        <h2>{model.title}</h2>
        {model.subtitle && <p>{model.subtitle}</p>}
      </div>
      <div className="lineup">
        {groups.map((g, i) => (
          <div key={g.id} style={{ display: 'contents' }}>
            {i === 1 && (
              <div className="coupler" aria-label="Bus coupler">
                <i />
                {coupler ? coupler.lines[0]?.text ?? 'Coupler' : 'Coupler pending'}
              </div>
            )}
            <div className="busgroup">
              <div className="bus-label">{g.label}</div>
              <div className="busbar" />
              <div className="bays">
                {g.bays.length ? g.bays.map((b, j) => <BayView key={b.id} bay={b} order={j} />) : <p className="hint" style={{ padding: 12 }}>No sections yet</p>}
              </div>
            </div>
          </div>
        ))}
      </div>
      <OtherCard bay={otherBay} other={other} />
    </div>
  )
}

/** Other section of the panel: enclosure, mainbar / busbar, busduct header, testing. */
function OtherCard({ bay, other }: { bay?: Bay; other?: OtherDetails }) {
  if (!bay && !other) {
    return <p className="hint other-card">Other (enclosure, mainbar, busbar, busduct header, testing) is asked when you click Done.</p>
  }
  const rows: [string, string][] = other
    ? [
        ['Enclosure', `${other.enclosure.enclosure_type === 'COSMOS' ? 'Cosmos' : 'Switchboard columnar'}, ${other.enclosure.wp_normal === 'WP' ? 'weatherproof' : 'normal'} — ${other.enclosure.total_height_mm}H × ${other.enclosure.total_width_mm}W × ${other.enclosure.total_depth_mm}D mm, ${other.enclosure.note}, ${other.enclosure.total_cubicles} cubicles, ${other.enclosure.total_poles} poles`],
        ...other.mainbars.map((m): [string, string] => [m.name, `${m.rating_a}A, ${m.size} mm (width ${m.width_mm} mm)`]),
        ...other.busbars.map((b): [string, string] => [b.name, `incoming ${b.incoming_amp_rating}A, outgoing ${b.outgoing_busbar}${b.outgoing_amp_rating ? ` (up to ${b.outgoing_amp_rating}A)` : ''}`]),
        ['Busduct header', other.busduct_header.needed ? `${other.busduct_header.quantity} × ${other.busduct_header.cross_sectional_area_mmsq} mm²${other.busduct_header.description ? `, ${other.busduct_header.description}` : ''}` : 'None'],
        ['Testing', `EF ${other.testing.EF}, OCR ${other.testing.OCR}, EF+OCR ${other.testing.EF_OCR}, ELR ${other.testing.ELR}`],
      ]
    : (bay?.lines ?? []).map((l): [string, string] => ['', l.text])
  return (
    <section className={`other-card ${bay?.draft ? 'bay-draft' : ''}`} aria-label="Other section">
      <div className="nameplate">
        <b>{bay?.id ?? 'Other'}</b>
        <span>Other — part of this panel</span>
      </div>
      <dl>
        {rows.map(([k, v], i) => (
          <div key={i}>
            {k && <dt>{k}</dt>}
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
      {!other && <p className="hint">Sizes and test counts are worked out when you generate.</p>}
    </section>
  )
}
