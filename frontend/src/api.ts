import type { AppConfig, ChatResult, CompareItem, ExcelPanel, ExcelResult, CompareTable, FixSuggestion, GenerateResult, Primitive, SavedChat, SavedChatData, SavedChatSummary, SetResult, Sld, Step, SymbolOutline, UserComponent, UserComponentIn, WizardState } from './types'

async function request<T>(method: string, url: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  let res: Response
  try {
    res = await fetch(url, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    })
  } catch (e) {
    if ((e as Error)?.name === 'AbortError') throw e   // stopped on purpose: the caller handles it
    throw new Error('Could not reach the server. Is the backend running on port 8000?')
  }
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Something went wrong. Try again.')
  return data as T
}

const post = <T,>(url: string, body?: unknown) => request<T>('POST', url, body)

/** The backend re-derives BOMs from the SLD, so only send what it needs. */
const slim = (it: CompareItem) => (it.source === 'bom'
  ? { name: it.name, source: it.source, bom: it.bom, sld_index: it.sld_index }   // a BOM sheet: its rows are the data
  : { name: it.name, source: it.source, sld: it.sld, sld_index: it.sld_index })

type WizardOut = { state: WizardState; step: Step }

export const api = {
  config: async (): Promise<AppConfig> => {
    const res = await fetch('/api/config')
    if (!res.ok) throw new Error('Could not load the app settings.')
    return res.json()
  },
  start: () => post<WizardOut>('/api/wizard/start'),
  answer: (state: WizardState, step_id: string, value: Primitive | null) =>
    post<WizardOut>('/api/wizard/answer', { state, step_id, value }),
  text: (state: WizardState, step_id: string, text: string) =>
    post<WizardOut & { value: Primitive }>('/api/wizard/text', { state, step_id, text }),
  step: (state: WizardState) => post<WizardOut>('/api/wizard/step', { state }),
  /** Uploaded or generated SLD -> editable sections at review (no AI) */
  fromSld: (sld: Sld) => post<WizardOut>('/api/wizard/from_sld', { sld }),
  build: (state: WizardState) => post<{ sld: Sld }>('/api/wizard/build', { state }),
  check: (state: WizardState) =>
    post<{ errors: string[]; warnings: string[]; suggestion: FixSuggestion | null }>('/api/wizard/check', { state }),
  generate: (sld: Sld) => post<GenerateResult>('/api/generate', { sld }),
  chat: (message: string, sld: Sld | null) => post<ChatResult>('/api/chat', { message, sld }),
  /** Excel / CSV BOM (Qty + Description) -> SLD, read by rules (no AI) */
  excel: (name: string, data: string, page: string) =>
    post<ExcelResult>('/api/generate/excel', { name, data, page: page || 'AUTO' }),
  /** The rows of one Excel panel, edited beside its drawing -> that panel again, drawn */
  excelRows: (panel: string, sheet: string, header: string[], rows: string[][], page: string, basis?: (string[] | null)[]) =>
    post<{ panel: ExcelPanel; result: GenerateResult | null }>('/api/generate/excel_rows', { panel, sheet, header, rows, page: page || 'AUTO', basis }),
  /** A chat edit on an Excel drawing: made in its rows, then that panel read again and drawn */
  excelEdit: (b: { panel: string; sheet: string; header: string[]; rows: string[][]; marks: string[]; links: Record<string, string[]>; message: string; page: string }) =>
    post<{ reply: string; panel: ExcelPanel | null; result: GenerateResult | null; page: string }>('/api/excel/edit', { ...b, page: b.page || 'AUTO' }),
  /** Several panels -> one multi-page PDF (small panels share a sheet) + one BOM Excel */
  /** drawingNo: the same set drawn again keeps its number */
  drawSet: (slds: Sld[], page: string, name: string, drawingNo = '') =>
    post<SetResult>('/api/generate/set', { slds, page: page || 'AUTO', name, drawing_no: drawingNo }),
  compare: {
    /** signal: Stop reading (the upload is dropped) */
    read: (name: string, mime: string, data: string, signal?: AbortSignal) =>
      request<{ items: CompareItem[] }>('POST', '/api/compare/read', { name, mime, data }, signal),
    run: (items: CompareItem[]) =>
      post<{ items: CompareItem[]; table: CompareTable }>('/api/compare', { items: items.map(slim) }),
    chat: (message: string, items: CompareItem[], past: { role: string; text: string }[]) =>
      post<{ reply: string; tone: 'error' | null }>('/api/compare/chat', { message, items: items.map(slim), past }),
  },
  /** Components the user adds without code (config/user_components.yaml) */
  userComponents: {
    list: () => request<UserComponent[]>('GET', '/api/user-components'),
    trace: (image: string) => post<SymbolOutline>('/api/user-components/trace', { image }),
    add: (body: UserComponentIn) => post<UserComponent>('/api/user-components', body),
    update: (id: string, body: UserComponentIn) => request<UserComponent>('PUT', `/api/user-components/${encodeURIComponent(id)}`, body),
    remove: (id: string) => request<{ deleted: boolean }>('DELETE', `/api/user-components/${encodeURIComponent(id)}`),
  },
  history: {
    list: () => request<SavedChatSummary[]>('GET', '/api/history'),
    get: (id: string) => request<SavedChat>('GET', `/api/history/${id}`),
    save: (id: string, title: string, mode: string, data: SavedChatData) =>
      request<SavedChatSummary>('PUT', `/api/history/${id}`, { title, mode, data }),
    remove: (id: string) => request<{ deleted: boolean }>('DELETE', `/api/history/${id}`),
  },
}
