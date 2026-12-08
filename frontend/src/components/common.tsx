import { AlertCircle, ArrowRight, Inbox, RefreshCw, X } from 'lucide-react'
import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'
import { Button } from './ui/button'
import { Modal } from './ui/dialog'
import { date, display, label, tone } from '../format'
import { message } from '../api'

export function Badge({ status, children }: {status: string; children?: ReactNode}) {
  return <span className={'badge tone-' + tone(status)}><span aria-hidden="true"/>{children ?? label(status)}</span>
}
export function Heading({ title, summary, actions }: {title: string; summary?: string; actions?: ReactNode}) {
  useEffect(() => { document.title = title + ' · Unstall' }, [title])
  return <div className="page-heading"><div><h1>{title}</h1>{summary && <p>{summary}</p>}</div>{actions && <div className="heading-actions">{actions}</div>}</div>
}
export function Panel({ title, subtitle, actions, children, className = '' }: {
  title?: string; subtitle?: string; actions?: ReactNode; children: ReactNode; className?: string
}) {
  return <section className={'panel ' + className}>{(title || actions) && <div className="panel-head">
    <div>{title && <h2>{title}</h2>}{subtitle && <p>{subtitle}</p>}</div>{actions}
  </div>}{children}</section>
}
export function Empty({ title, children }: {title: string; children?: ReactNode}) {
  return <div className="empty"><span className="empty-icon"><Inbox size={20}/></span><strong>{title}</strong>{children && <p>{children}</p>}</div>
}
export function Skeleton() { return <div aria-label="Loading records" role="status" className="skeleton"><span/><span/><span/><span/></div> }
export function Failure({ error, retry }: { error: unknown; retry?: () => void }) {
  return <div className="failure" role="alert"><AlertCircle size={17}/><p>{message(error)}</p>{retry && <Button variant="outline" onClick={retry}><RefreshCw size={14}/>Retry</Button>}</div>
}
export function Table({ headers, children }: {headers: string[]; children: ReactNode}) {
  return <div className="table-scroll" tabIndex={0} role="region" aria-label="Records table"><table><thead><tr>{headers.map(text => <th key={text} scope="col">{text}</th>)}</tr></thead><tbody>{children}</tbody></table></div>
}
export function Pager({ offset, next, onChange }: {offset: number; next?: number | null; onChange: (offset: number) => void}) {
  return (offset > 0 || next != null) && <div className="pager"><Button variant="outline" disabled={!offset} onClick={() => onChange(Math.max(0, offset - 20))}>Previous</Button><Button variant="outline" disabled={next == null} onClick={() => onChange(next ?? offset)}>Next <ArrowRight size={14}/></Button></div>
}
export function Code({ value }: {value: unknown}) { return <pre className="code">{display(value)}</pre> }
export function Timeline({ rows }: {rows: Array<{id?: string; title: string; time?: string | null; detail?: ReactNode; status?: string}>}) {
  if (!rows.length) return <Empty title="No activity recorded"/>
  return <ol className="timeline">{rows.map((row, index) => <li key={row.id ?? index}><div className="timeline-pin"/><div className="timeline-body"><div className="timeline-head"><strong>{row.title}</strong>{row.status && <Badge status={row.status}/>}</div>{row.detail && <div className="muted">{row.detail}</div>}</div><time>{date(row.time)}</time></li>)}</ol>
}
const ToastContext = createContext<(note: string) => void>(() => {})
export function Toasts({ children }: {children: ReactNode}) {
  const [note, setNote] = useState('')
  useEffect(() => { if (note) { const timer = setTimeout(() => setNote(''), 4800); return () => clearTimeout(timer) } }, [note])
  return <ToastContext.Provider value={setNote}>{children}{note && <div role="status" className="toast"><span>{note}</span><button onClick={() => setNote('')} aria-label="Dismiss message"><X size={16}/></button></div>}</ToastContext.Provider>
}
export const useToast = () => useContext(ToastContext)
export function Confirm({ open, onClose, title, description, busy, error, onConfirm, danger, children }: {
  open: boolean; onClose: () => void; title: string; description: string; busy: boolean; error?: unknown;
  onConfirm: () => void; danger?: boolean; children?: ReactNode
}) {
  return <Modal open={open} onOpenChange={value => { if (!value && !busy) onClose() }} title={title} description={description}>
    {children}{!!error && <Failure error={error}/>}<div className="dialog-actions">
      <Button variant="outline" onClick={onClose} disabled={busy}>Cancel</Button>
      <Button variant={danger ? 'destructive' : 'default'} onClick={onConfirm} disabled={busy}>{busy ? 'Working…' : title}</Button>
    </div>
  </Modal>
}
