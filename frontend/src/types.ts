export type Primitive = string | number | boolean | string[]

export interface Chip {
  value: Primitive
  label: string
  recommended?: boolean
}

export interface Step {
  id: string
  question: string
  input?: 'single' | 'multi' | 'number' | 'text' | 'quick'
  options?: Chip[]
  default?: Primitive | null
  custom?: boolean
  skip?: boolean
  section?: string | null
  index: number
  total: number
}

export type SectionType = 'INCOMER' | 'METERING' | 'OUTGOING' | 'MOTOR_FEEDER' | 'BUS_COUPLER' | 'OTHER'

export interface WizardSection {
  id: string
  type: SectionType
  name?: string
  params: Record<string, Primitive>
  groups: Record<string, Primitive>[]
  busbar_section: string | null
}

export interface WizardState {
  answers: Record<string, Primitive>
  sections: WizardSection[]
  draft: (WizardSection & { group: Record<string, Primitive> }) | null
  done: boolean
  n: number
}

export interface Feeder { id: string; type: string; rating_a: number; trip_a?: number | null; poles: number; load_name: string; load_type?: string; extras?: string[] }
export interface Motor { id: string; kw: number; starter: string; load_name: string; extras?: string[] }
export interface SldSection {
  id: string
  type: SectionType
  name: string
  busbar_section: string
  params: Record<string, Primitive> | null
  feeders: Feeder[]
  motors: Motor[]
}
export interface Sld {
  project: { name: string; drawing_no: string; date: string }
  page: { size: string; orientation: string }
  supply: { source: string; voltage: string }
  busbar_sections: { id: string; rating_a: number; material: string; neutral: string }[]
  sections: SldSection[]
}

export interface BomRow {
  section_id: string
  section_name: string
  category: string
  item: string
  spec: string
  qty: number
  unit: string
  tags: string
}

export interface GenerateResult {
  ok: boolean
  errors: string[]
  warnings: string[]
  sld: Sld
  image_url?: string
  excel_url?: string
  /** Vector PDF of the drawing at the real page size */
  pdf_url?: string
  bom?: BomRow[]
  counts?: Record<string, unknown>
  suggestion?: FixSuggestion | null
  /** Other section of the panel (mainbar, busbar, busduct header, testing, enclosure), worked out by the backend */
  other?: OtherDetails
  /** Where each part of the panel is on the JPG ("S1:BRK", "F3", "BUS"...): [x, y, w, h], fractions from the top-left */
  regions?: Record<string, number[]>
}

export interface OtherDetails {
  mainbars: { name: string; rating_a: number; width_mm: number; size: string }[]
  busbars: { name: string; incoming_amp_rating: number; outgoing_busbar: string; outgoing_amp_rating: number }[]
  busduct_header: { needed: boolean; cross_sectional_area_mmsq: number; quantity: number; description: string }
  testing: Record<'EF' | 'OCR' | 'EF_OCR' | 'ELR', number>
  enclosure: {
    enclosure_type: string; wp_normal: string; total_height_mm: number; total_width_mm: number; total_depth_mm: number
    total_columns: number; total_cubicles: number; total_poles: number; note: string
  }
}

/** Result of checking the panel before (or after) Generate. */
export interface Checks {
  errors: string[]
  warnings: string[]
  suggestion: FixSuggestion | null
  /** 'review' = before Generate in the wizard, 'edit' = a chat edit that could not be drawn */
  source: 'review' | 'edit'
  /** SLD of the last failed Generate (fixes already applied); the next Generate starts from it */
  base?: Sld
}

/** Auto-fix the backend proposes when generation is blocked by errors. */
export interface FixSuggestion {
  sld: Sld
  fixes: string[]
  remaining: string[]
}

export interface ChatResult {
  intent: string
  reply: string
  result: GenerateResult | null
  /** What the rules read from the prompt (no AI) */
  read?: { text: string; list: string[] }
}

/** The rows of one panel as they are in the uploaded Excel, shown beside its drawing. */
export interface ExcelSource {
  sheet: string
  header: string[]
  rows: string[][]
  /** rows left out of `rows` (very long panels) */
  more: number
  /** rows edited in the app: 'new' (added) or 'changed', '' as uploaded; kept to highlight them */
  marks?: RowMark[]
  /** each row's cells as last read as a part: an edited row the app cannot read stays that part, with the typed text */
  basis?: (string[] | null)[]
}

export type RowMark = '' | 'new' | 'changed'

/** The edited rows of one panel (All panels: every panel changed is sent together) */
export interface PanelRows { name: string; header: string[]; rows: string[][]; marks: RowMark[]; basis: (string[] | null)[] }

export interface ExcelPanel {
  name: string
  sld: Sld | null
  read_as: string[]
  notes: string[]
  error: string | null
  source?: ExcelSource
  /** row index in source.rows -> the parts of the drawing it made (keys of GenerateResult.regions) */
  links?: Record<string, string[]>
}

export interface ExcelResult {
  panels: ExcelPanel[]
  result: GenerateResult | null
  drawn: string | null
}

/** Every panel of an Excel BOM drawn into one multi-page PDF */
export interface SetSheet {
  image_url: string
  thumb_url: string
  panels: string[]
  /** panel name -> its parts on this sheet ({"S1:BRK": [x, y, w, h]}, fractions of the sheet), to highlight an Excel row */
  regions?: Record<string, Record<string, number[]>>
}
export interface SetResult {
  ok: boolean
  errors: string[]
  /** Panels left out because they have errors */
  skipped: { name: string; errors: string[] }[]
  drawing_no?: string
  page?: string
  pdf_url?: string
  excel_url?: string
  sheets?: SetSheet[]
}

export interface OptionItem { value: Primitive; label: string }
export interface AppConfig {
  options: Record<string, unknown> & {
    feeder_types: OptionItem[]
    feeder_extras: OptionItem[]
    /** components added from the app that can sit on the Incoming line */
    incoming_extras?: OptionItem[]
    feeder_ends: OptionItem[]
    enclosure_wp: OptionItem[]
    enclosure_types: OptionItem[]
    feeder_ratings: Record<string, number[]>
    poles: number[]
    starters: OptionItem[]
    load_names: string[]
    incomer_breakers: OptionItem[]
    incomer_ratings: number[]
    bus_coupler_breakers: OptionItem[]
    page_sizes: OptionItem[]
    orientations: OptionItem[]
    section_types: OptionItem[]
    limits: { max_input_chars: number }
  }
  templates: Record<SectionType, { default_name: string; width_mm: number; questions: { id: string; ask: string; input: string; options?: string }[] }>
}

export interface Message {
  id: number
  role: 'assistant' | 'user'
  text: string
  tone?: 'error' | 'warning' | 'ok'
  step?: Step
  list?: string[]
  fix?: FixSuggestion
  /** Excel with several panels: one button per panel */
  panels?: { index: number; name: string; error: string | null }[]
  /** All panels drawn into one PDF: sheet previews + downloads */
  set?: { pdf_url: string; excel_url: string; page: string; sheets: SetSheet[] }
}

export interface SavedChatSummary {
  id: string
  title: string
  mode: 'guided' | 'quick'
  updated: string
  drawing_no: string | null
  /** name of the Excel BOM uploaded in this chat */
  excel_file?: string | null
}

/** The chat content the frontend saves. */
export interface SavedChatData {
  messages: Message[]
  wiz: { state: WizardState; step: Step } | null
  result: GenerateResult | null
  pageOverride: string
  /** the uploaded Excel BOM of this chat: its panels, the panel on screen and all panels drawn together */
  excel?: SavedExcel | null
  /** drawings made earlier in this chat, kept when a new one was made (a new Excel, or a new prompt) */
  earlier?: EarlierDrawing[]
  /** number of the drawing on screen, counted in this chat from 1 */
  drawingN?: number
}

/** A drawing made earlier in a chat, with the Excel it came from: opened again from "Drawings in this chat". */
export interface EarlierDrawing {
  n: number
  label: string
  result: GenerateResult | null
  pageOverride: string
  excel: SavedExcel | null
}

export interface SavedExcel {
  file: string
  name: string
  panels: ExcelPanel[]
  /** name of the panel on screen, if any */
  open: string | null
  setView: SetView | null
  drawView: 'all' | 'one'
}

/** The backend stores `data` flat, next to id / title / mode / updated. */
export type SavedChat = SavedChatSummary & SavedChatData

/* ---------------------------------------------------------- compare SLDs */

export interface CompareSummary {
  incomers: string[]
  busbars: string[]
  supply: string
  sections: number
  feeders: number
  motors: number
  main_devices: number
  bom_lines: number
  enclosure: string
}

/** One uploaded SLD after the backend read it and worked out its BOM. */
/** Where one panel sits in its drawing: page (0-based) and box as fractions of the page */
export interface PanelRegion { page: number; x: number; y: number; w: number; h: number }

export interface CompareItem {
  name: string
  /** 'json' = SLD file, 'pdf' = PDF text read by rules, 'ocr' = picture read by free OCR + rules (no AI),
   *  'ai' = read by AI (only when the backend allows it), 'bom' = a BOM sheet (Excel / CSV) read as written */
  source: 'json' | 'pdf' | 'ocr' | 'ai' | 'bom'
  /** What the reader found or could not find, shown in the chat */
  notes: string[]
  /** null for an uploaded BOM sheet: it has no SLD */
  sld: Sld | null
  bom: BomRow[]
  counts: Record<string, unknown>
  summary: CompareSummary
  /** Set for panels read from a PDF or picture, so the viewer can show just that panel */
  region?: PanelRegion | null
  other: OtherDetails | null
  /** Which uploaded SLD this panel belongs to. One file = one SLD, however many pages or panels. */
  sld_index: number
}

export interface CompareRow {
  category: string
  item: string
  spec: string
  unit: string
  /** Quantity in each SLD, same order as the items */
  qty: number[]
  /** same = identical everywhere, qty = in all SLDs with different quantities, only = not in every file */
  status: 'same' | 'qty' | 'only'
}

export interface CompareTable {
  rows: CompareRow[]
  stats: { total: number; same: number; qty: number; only: number }
}

/** Components the user added from the app (My components). */
export type Placement = 'breaker' | 'on_line' | 'beside_line'

/** Symbol outline traced from a picture: centred on 0, longer side 1, y up; holes cut out even-odd. */
export interface SymbolOutline {
  paths: [number, number][][]
  depth: number[]
  aspect: number
}

export interface BomItemIn {
  item: string
  spec: string
  qty: number
  unit: string
}

export interface UserComponent {
  id: string
  name: string
  label: string
  description: string
  rating: string
  words: string[]
  category: string
  placement: Placement
  rating_style: string
  bom_items: BomItemIn[]
  symbol: SymbolOutline | null
}

export interface UserComponentIn {
  name: string
  label: string
  words: string
  description: string
  rating: string
  placement: Placement
  category: string
  rating_style: string
  bom_items: BomItemIn[]
  image: string | null
}

/** Every panel of an Excel drawn together, shown in the Drawing section */
export interface SetView {
  pdf_url: string
  excel_url: string
  page: string
  drawing_no: string
  sheets: SetSheet[]
  /** panels left out of the drawing, with why */
  skipped: string[]
}

/** One panel of the uploaded Excel, for the panel list in the Drawing section */
export interface PanelChoice { index: number; name: string; error: string | null }
