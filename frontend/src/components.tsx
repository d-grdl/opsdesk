import { AlertCircle, X } from 'lucide-react'
import { useLayoutEffect, useRef, type ReactNode } from 'react'
import type { Target } from './types'

export function Heading({ title, children }: { title: string; children?: ReactNode }) {
  return <header className="heading"><h1>{title}</h1>{children}</header>
}

export function ErrorMessage({ error }: { error: unknown }) {
  if (!error) return null
  return <p className="message error" role="alert"><AlertCircle size={16} />
    {error instanceof Error ? error.message : 'Something went wrong'}
  </p>
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>
}

export function Pending() {
  return <p className="muted" role="status">Loading…</p>
}

export function Badge({ children, tone = 'neutral' }: {
  children: ReactNode; tone?: 'neutral' | 'green' | 'red' | 'yellow'
}) {
  return <span className={'badge ' + tone}><span aria-hidden="true" />{children}</span>
}

export function Status({ target }: { target: Target }) {
  if (!target.enabled) return <Badge>Paused</Badge>
  if (!target.latest || !target.checked_at) return <Badge>Pending</Badge>
  if (Date.now() - Date.parse(target.checked_at) > (target.interval * 2 + 45) * 1000) {
    return <Badge tone="yellow">Stale</Badge>
  }
  return target.latest.ok ? <Badge tone="green">Healthy</Badge> : <Badge tone="red">Degraded</Badge>
}

export function Modal({ title, close, children }: {
  title: string; close: () => void; children: ReactNode
}) {
  const node = useRef<HTMLDialogElement>(null)
  useLayoutEffect(() => {
    const dialog = node.current
    if (!dialog) return
    const opener = document.activeElement
    dialog.showModal()
    dialog.querySelector<HTMLElement>('[data-initial-focus]')?.focus()
    return () => {
      dialog.close()
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus()
    }
  }, [])
  return <dialog ref={node} onCancel={(event) => { event.preventDefault(); close() }}
    aria-label={title}>
    <div className="modal-heading"><h2>{title}</h2>
      <button className="icon-button" onClick={close} aria-label="Close"><X size={18} /></button>
    </div>
    {children}
  </dialog>
}

export function formatDate(date: string | null | undefined) {
  return date ? new Date(date).toLocaleString(undefined, {
    month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false,
  }) : '—'
}

export function formatUptime(seconds?: number | null) {
  if (seconds == null) return '—'
  const days = Math.floor(seconds / 86400)
  const hours = Math.floor(seconds / 3600) % 24
  return days > 0 ? days + 'd ' + hours + 'h' : hours + 'h ' + Math.floor(seconds / 60) % 60 + 'm'
}

export function formatBytes(bytes: number) {
  return bytes < 1024 ? bytes + ' B' : (bytes / 1024).toFixed(1) + ' KiB'
}
