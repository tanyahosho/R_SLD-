import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { confirmBox } from './ConfirmBox'
import type { SavedChatSummary } from '../types'

interface Props {
  currentId: string
  onOpen: (id: string) => void
  onClose: () => void
}

const when = (iso: string) => {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })
}

/** List of saved chats. Click one to reopen it; the bin deletes it. */
export function HistoryDialog({ currentId, onOpen, onClose }: Props) {
  const ref = useRef<HTMLDialogElement>(null)
  const [items, setItems] = useState<SavedChatSummary[] | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    ref.current?.showModal()
    api.history.list().then(setItems).catch((e: Error) => setError(e.message))
  }, [])

  const remove = async (item: SavedChatSummary) => {
    if (!(await confirmBox({ title: `Delete "${item.title}"?`, text: 'This cannot be undone.', ok: 'Delete', danger: true }))) return
    try {
      await api.history.remove(item.id)
      setItems((list) => list?.filter((x) => x.id !== item.id) ?? null)
    } catch (e) {
      setError((e as Error).message)
    }
  }

  return (
    <dialog ref={ref} className="editor history" onClose={onClose} aria-labelledby="history-title">
      <header>
        <h3 id="history-title">Saved chats</h3>
      </header>
      <div className="body">
        {error && <p className="history-note history-error">{error}</p>}
        {!error && items === null && <p className="history-note">Loading…</p>}
        {items?.length === 0 && <p className="history-note">No saved chats yet. Chats and their Excel files are saved as you work.</p>}
        {items && items.length > 0 && (
          <ul className="history-list">
            {items.map((item) => (
              <li key={item.id} className={item.id === currentId ? 'current' : undefined}>
                <button className="history-open" onClick={() => onOpen(item.id)} disabled={item.id === currentId}>
                  <span className="history-title">{item.title}</span>
                  <span className="history-meta">
                    {item.mode === 'quick' ? 'Quick' : 'Guided'} · {when(item.updated)}
                    {item.drawing_no ? ` · ${item.drawing_no}` : ''}
                    {item.id === currentId ? ' · open now' : ''}
                  </span>
                  {item.excel_file && <span className="history-xl" title="Excel BOM saved with this chat">{item.excel_file}</span>}
                </button>
                <button className="btn btn-danger history-delete" onClick={() => remove(item)} aria-label={`Delete ${item.title}`}>
                  Delete
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      <footer>
        <span />
        <button className="btn btn-quiet" onClick={() => ref.current?.close()}>Close</button>
      </footer>
    </dialog>
  )
}
