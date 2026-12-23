import { useEffect, useRef } from 'react'
import { createRoot } from 'react-dom/client'

interface Options {
  title: string
  text?: string
  /** label of the button that goes ahead; leave out for a message with one OK button */
  ok?: string
  danger?: boolean
}

function Box({ title, text, ok, danger, done }: Options & { done: (yes: boolean) => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  const answer = useRef(false)
  useEffect(() => {
    ref.current?.showModal()
  }, [])
  const close = (yes: boolean) => {
    answer.current = yes
    ref.current?.close()
  }
  return (
    <dialog
      ref={ref}
      className={`editor confirm${danger ? ' confirm-danger' : ''}`}
      onClose={() => done(answer.current)}
      aria-labelledby="confirm-title"
      aria-describedby={text ? 'confirm-text' : undefined}
    >
      <header>
        <h3 id="confirm-title">{title}</h3>
      </header>
      {text && <p id="confirm-text" className="confirm-text">{text}</p>}
      <footer>
        {ok && <button className="btn btn-quiet btn-small" onClick={() => close(false)}>Cancel</button>}
        <button className={`btn btn-small${danger ? ' btn-danger-solid' : ''}`} onClick={() => close(true)} autoFocus>
          {ok ?? 'OK'}
        </button>
      </footer>
    </dialog>
  )
}

/** A small in-app popup in place of window.confirm: resolves true when the user presses the action button. */
export function confirmBox(options: Options): Promise<boolean> {
  return new Promise((resolve) => {
    const host = document.createElement('div')
    document.body.appendChild(host)
    const root = createRoot(host)
    root.render(
      <Box
        {...options}
        done={(yes) => {
          resolve(yes)
          setTimeout(() => {
            root.unmount()
            host.remove()
          })
        }}
      />,
    )
  })
}

/** In place of window.alert: one OK button. */
export const alertBox = (title: string, text?: string) => confirmBox({ title, text }).then(() => undefined)
