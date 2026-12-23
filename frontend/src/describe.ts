import type { Primitive, SectionType, Sld, WizardSection, WizardState } from './types'

export interface DeviceLine { qty?: number; text: string }
export interface Bay {
  id: string
  type: SectionType
  name: string
  busbar: string
  lines: DeviceLine[]
  draft?: boolean
}
export interface PanelModel {
  title: string
  subtitle: string
  busbars: { id: string; label: string }[]
  bays: Bay[]
}

const TYPE_LABEL: Record<string, string> = { FUSE_SWITCH: 'Fuse switch' }
const STARTER_LABEL: Record<string, string> = { AUTO: 'Auto starter', DOL: 'DOL', STAR_DELTA: 'Star-Delta' }
const VOLT_LABEL: Record<string, string> = { '415V_3PH': '415V 3Ph', '230V_1PH': '230V 1Ph' }
const SRC_LABEL: Record<string, string> = { TRANSFORMER: 'Transformer', LT_SUPPLY: 'LT supply', GENERATOR: 'DG / Generator' }
export const DEFAULT_NAME: Record<SectionType, string> = {
  INCOMER: 'Incoming',
  METERING: 'Incoming – Metering',
  OUTGOING: 'Outgoing',
  MOTOR_FEEDER: 'Outgoing – Motors',
  BUS_COUPLER: 'Incoming – Bus Coupler',
  OTHER: 'Other',
}
const ENCL_LABEL: Record<string, string> = { AUTO: 'Auto', COSMOS: 'Cosmos', SWITCHBOARD_COLUMNAR: 'Switchboard columnar' }

const t = (v: Primitive | undefined) => (v === undefined ? '' : TYPE_LABEL[String(v)] ?? String(v))
const EXTRA_LABEL: Record<string, string> = { ELR: 'ZCT+ELR', METERING: 'CT+DM', PROTECTION: 'IDMTL relays', LAMPS: 'lamps' }
/** True while the built-in ZCT is in components.yaml. App sets it from the config: when the ZCT is
 *  commented out, the earth leakage group is ELR only and the texts here say so. */
let builtinZct = true
/** Components the user added read by their name (ZCT), not their id; App passes them from the config. */
export function setExtraNames(items: { value: unknown; label: string }[]) {
  for (const x of items) EXTRA_LABEL[String(x.value)] = x.label
}
export function setBuiltinZct(on: boolean) {
  builtinZct = on
  EXTRA_LABEL.ELR = on ? 'ZCT+ELR' : 'ELR'
}
const END_LABEL: Record<string, string> = { DB: 'to DB', SB: 'to SB', MCC: 'to MCC', TAG: 'tag to another board' }
const endText = (v: Primitive | undefined | null) => (v && END_LABEL[String(v)] ? ` (${END_LABEL[String(v)]})` : '')
const extrasText = (v: Primitive | undefined | null) =>
  Array.isArray(v) && v.length ? ` + ${v.map((x) => EXTRA_LABEL[x] ?? x).join(', ')}` : ''
const rate = (type: Primitive | undefined, a: Primitive | undefined, trip: Primitive | undefined | null) =>
  !a ? '' : (type === 'MCCB' || type === 'ACB') && trip && trip !== a ? `${a}AF/${trip}AT` : `${a}A`

function paramLines(type: SectionType, p: Record<string, Primitive>): DeviceLine[] {
  const out: DeviceLine[] = []
  if (type === 'INCOMER' || type === 'BUS_COUPLER') {
    if (p.breaker) out.push({ text: `${p.breaker} ${rate(p.breaker, p.rating_a, p.trip_a)} ${p.poles ? `${p.poles}P` : ''}`.trim() })
  }
  if (type === 'INCOMER') {
    if (p.ct_ratio) out.push({ qty: 3, text: `CT ${p.ct_ratio}` })
    if (p.mfm === true) out.push({ text: `DM + ${p.dm_link === 'BMS' ? 'BMS' : 'EMS'}` })
    if (p.av_meters === true) out.push({ text: 'Ammeter + voltmeter (AS / VS)' })
    if (p.lamps === true) out.push({ qty: 3, text: 'Lamps L1 L2 L3' })
    if (p.spd === true) out.push({ text: 'Lightning surge arrestor' })
    if (p.protection === true) out.push({ text: 'IDMTL O/C + E/F, S/T, T/L' })
    if (p.elr === true) out.push({ text: builtinZct ? 'ZCT + ELR + S/T' : 'ELR + S/T' })
  }
  if (type === 'OTHER') {
    out.push({ text: `Enclosure: ${ENCL_LABEL[String(p.enclosure_type ?? 'AUTO')] ?? p.enclosure_type}, ${p.wp_normal === 'WP' ? 'weatherproof' : 'normal'}` })
    out.push({ text: 'Mainbar + busbar: from the Incoming rating' })
    out.push({ text: p.header ? `Busduct header ${p.header_qty ?? 1} x ${p.header_csa ?? '?'} mm²` : 'No busduct header' })
    out.push({ text: 'Testing: counted from the relays' })
  }
  if (type === 'METERING') {
    if (p.mfm === true) out.push({ text: 'MFM' })
    if (p.ammeter === true) out.push({ text: 'Ammeter + ASS' })
    if (p.voltmeter === true) out.push({ text: 'Voltmeter + VSS' })
    if (p.ct_ratio) out.push({ qty: 3, text: `CT ${p.ct_ratio}` })
  }
  return out
}

function groupLine(type: SectionType, g: Record<string, Primitive>): DeviceLine {
  const qty = Number(g.quantity ?? 1)
  if (type === 'OUTGOING') {
    const spec = [t(g.type), rate(g.type, g.rating_a, g.trip_a), g.poles ? `${g.poles}P` : ''].filter(Boolean).join(' ') + extrasText(g.extras)
    return { qty, text: g.load_name ? `${spec}, ${g.load_name}${endText(g.load_type)}` : spec }
  }
  const spec = [g.kw ? `${g.kw} kW` : '', g.starter ? STARTER_LABEL[String(g.starter)] : ''].filter(Boolean).join(' ') + extrasText(g.extras)
  return { qty, text: g.load_name ? `${spec}, ${g.load_name} CP` : spec }
}

export function wizardSectionLines(sec: WizardSection, partialGroup?: Record<string, Primitive>): DeviceLine[] {
  if (sec.type === 'OUTGOING' || sec.type === 'MOTOR_FEEDER') {
    const lines = sec.groups.map((g) => groupLine(sec.type, g))
    if (partialGroup && Object.keys(partialGroup).length) lines.push(groupLine(sec.type, partialGroup))
    return lines
  }
  return paramLines(sec.type, sec.params)
}

export function sectionName(sec: WizardSection): string {
  if (sec.name) return sec.name
  const loads = new Set(sec.groups.map((g) => g.load_name))
  if (loads.size === 1 && (sec.type === 'OUTGOING' || sec.type === 'MOTOR_FEEDER')) {
    return `Outgoing – ${[...loads][0]}`
  }
  return DEFAULT_NAME[sec.type]
}

export function fromWizard(state: WizardState): PanelModel {
  const a = state.answers
  const bays: Bay[] = state.sections.map((s) => ({
    id: s.id,
    type: s.type,
    name: sectionName(s),
    busbar: s.busbar_section ?? 'BS1',
    lines: wizardSectionLines(s),
  }))
  if (state.draft) {
    const d = state.draft
    bays.push({
      id: d.id,
      type: d.type,
      name: DEFAULT_NAME[d.type],
      busbar: d.busbar_section ?? 'BS1',
      lines: wizardSectionLines(d, d.group),
      draft: true,
    })
  }
  const count = a.busbar_count === 2 ? 2 : 1
  const rating = a.busbar_rating ? `${a.busbar_rating}A` : ''
  const mat = a.material === 'AL' ? 'Al' : a.material === 'CU' ? 'Cu' : ''
  const busbars = ['BS1', 'BS2'].slice(0, count).map((id) => ({ id, label: [id, rating, mat].filter(Boolean).join(' ') }))
  return {
    title: String(a.project_name || 'New panel'),
    subtitle: [SRC_LABEL[String(a.source)], VOLT_LABEL[String(a.voltage)], a.page_size && `${a.page_size} ${a.orientation ?? ''}`]
      .filter(Boolean)
      .join(', '),
    busbars,
    bays,
  }
}

export function fromSld(sld: Sld): PanelModel {
  const bays: Bay[] = sld.sections.map((s) => {
    let lines: DeviceLine[]
    if (s.type === 'OUTGOING') {
      const groups = new Map<string, { qty: number; text: string }>()
      for (const f of s.feeders) {
        const text = `${t(f.type)} ${rate(f.type, f.rating_a, f.trip_a)} ${f.poles}P${extrasText(f.extras)}, ${f.load_name}${endText(f.load_type)}`
        groups.set(text, { qty: (groups.get(text)?.qty ?? 0) + 1, text })
      }
      lines = [...groups.values()]
    } else if (s.type === 'MOTOR_FEEDER') {
      const groups = new Map<string, { qty: number; text: string }>()
      for (const m of s.motors) {
        const text = `${m.kw} kW ${STARTER_LABEL[m.starter]}${extrasText(m.extras)}, ${m.load_name} CP`
        groups.set(text, { qty: (groups.get(text)?.qty ?? 0) + 1, text })
      }
      lines = [...groups.values()]
    } else {
      lines = paramLines(s.type, s.params ?? {})
    }
    return { id: s.id, type: s.type, name: s.name, busbar: s.busbar_section, lines }
  })
  return {
    title: sld.project.name,
    subtitle: [SRC_LABEL[sld.supply.source], VOLT_LABEL[sld.supply.voltage], `${sld.page.size} ${sld.page.orientation}`].join(', '),
    busbars: sld.busbar_sections.map((b) => ({ id: b.id, label: `${b.id} ${b.rating_a}A ${b.material === 'AL' ? 'Al' : 'Cu'}` })),
    bays,
  }
}
