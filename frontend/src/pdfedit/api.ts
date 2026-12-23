/** Edit an uploaded SLD PDF: types + calls to /api/pdf (backend/pdf_editor.py). */

export interface PdfVersion {
  n: number
  label: string
  prompt: string
  changes: number
  at: string
}

export interface PdfInfo {
  id: string
  name: string
  current: number
  versions: PdfVersion[]
  pages: { w: number; h: number; ocr: boolean }[]
  can_undo: boolean
  can_redo: boolean
}

export type Box = [number, number, number, number] // x0, y0, x1, y1 as 0..1 of the page as displayed

export type ChangeKind = 'remove' | 'replace' | 'add' | 'text' | 'erase'

export interface PdfChange {
  id: string
  page: number // 1-based
  kind: ChangeKind
  title: string
  detail: string
  box: Box
}

export interface PdfPlan {
  plan_id: string
  summary: string
  changes: PdfChange[]
}

export interface AreaSelection {
  page: number // 1-based
  box: Box
}

async function call<T>(method: string, url: string, body?: unknown): Promise<T> {
  let res: Response
  try {
    res = await fetch(url, {
      method,
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new Error('Could not reach the server. Is the backend running on port 8000?')
  }
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Something went wrong. Try again.')
  return data as T
}

function toBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader()
    r.onload = () => resolve(String(r.result).split(',', 2)[1] ?? '')
    r.onerror = () => reject(new Error(`${file.name} could not be opened.`))
    r.readAsDataURL(file)
  })
}

export const pdfApi = {
  open: async (file: File) => call<PdfInfo>('POST', '/api/pdf/open', { name: file.name, data: await toBase64(file) }),
  info: (id: string) => call<PdfInfo>('GET', `/api/pdf/${id}`),
  plan: (id: string, prompt: string, selection: AreaSelection | null, page: number) =>
    call<PdfPlan>('POST', `/api/pdf/${id}/plan`, { prompt, selection, page }),
  apply: (id: string, planId: string, ids: string[], prompt: string, moves: Record<string, number[]> = {}) =>
    call<PdfInfo>('POST', `/api/pdf/${id}/apply`, { plan_id: planId, ids, prompt, moves }),
  undo: (id: string) => call<PdfInfo>('POST', `/api/pdf/${id}/undo`),
  redo: (id: string) => call<PdfInfo>('POST', `/api/pdf/${id}/redo`),
  goto: (id: string, version: number) => call<PdfInfo>('POST', `/api/pdf/${id}/goto`, { version }),
  fileUrl: (id: string, version: number) => `/api/pdf/${id}/file?v=${version}`,
  downloadUrl: (id: string) => `/api/pdf/${id}/download`,
}
