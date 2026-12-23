import type { ReactNode } from 'react'

const FEEDERS = [70, 118, 166, 214, 262, 310]

/** Empty workspace: a blank drawing sheet where a single line diagram draws itself once. */
export function EmptySheet({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="empty">
      <svg className="empty-art" viewBox="0 0 380 150" aria-hidden>
        {/* incoming: supply, breaker, down to the busbar */}
        <g className="ea-in">
          <circle cx="190" cy="10" r="7" />
          <path d="M190 17v10M185 27l10 6M190 33v11" />
        </g>
        <path className="ea-bus" d="M46 46H334" />
        {FEEDERS.map((x, i) => (
          <g key={x} className="ea-feeder" style={{ animationDelay: `${700 + i * 90}ms` }}>
            <path d={`M${x} 46v34M${x - 5} 80l10 6M${x} 86v40M${x - 5} 120l5 6 5-6`} />
          </g>
        ))}
      </svg>
      <div className="empty-text">
        <h3>{title}</h3>
        <p>{children}</p>
      </div>
    </div>
  )
}
