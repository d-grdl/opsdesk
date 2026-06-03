import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, ArrowRight, Copy, Download, KeyRound, Pencil, Plus, Repeat2, Trash2, Webhook } from 'lucide-react'
import { useId, useState, type FormEvent } from 'react'
import { useSearchParams } from 'react-router'
import { api, json, useData } from './api'
import { Badge, Empty, ErrorMessage, Heading, Modal, Pending, formatBytes, formatDate } from './components'
import type { Capture, CaptureDetails, CapturePage, Delivery, Hook } from './types'

type Token = Hook & { token: string }
const methods = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS']

function CopyField({ label, value }: { label: string; value: string }) {
  const id = useId()
  const [status, setStatus] = useState('')
  return <div><label htmlFor={id}>{label}</label><div className="copy-field">
    <input id={id} className="mono" readOnly value={value} onFocus={(event) => event.currentTarget.select()} />
    <button type="button" title={'Copy ' + label} aria-label={'Copy ' + label} onClick={async () => {
      try {
        await navigator.clipboard.writeText(value)
        setStatus('Copied')
      } catch {
        setStatus('Select the value to copy it')
      }
    }}><Copy size={15} /></button>
  </div>{status && <small role="status">{status}</small>}</div>
}

function HookForm({ endpoint, saved, close }: {
  endpoint?: Hook; saved: (result: Hook | Token) => void; close: () => void
}) {
  const save = useMutation({
    mutationFn: (data: object) => api<Hook | Token>('/hooks' + (endpoint ? '/' + endpoint.id : ''),
      json(endpoint ? 'PUT' : 'POST', data)),
    onSuccess: saved,
  })
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    save.mutate({
      name: fields.get('name'), enabled: fields.has('enabled'), replay_url: fields.get('replay_url') || null,
    })
  }
  return <Modal title={endpoint ? 'Edit webhook endpoint' : 'Add webhook endpoint'} close={close}>
    <form onSubmit={submit}>
      <label>Name<input name="name" required maxLength={100} defaultValue={endpoint?.name} data-initial-focus /></label>
      <label>Replay destination<input name="replay_url" type="url" maxLength={2048}
        placeholder="https://staging.example.com/webhook" defaultValue={endpoint?.replay_url ?? ''} />
        <small>Optional. Each replay requires confirmation of this URL.</small></label>
      <label className="check"><input name="enabled" type="checkbox"
        defaultChecked={endpoint?.enabled ?? true} /> Accept requests</label>
      <ErrorMessage error={save.error} />
      <div className="form-actions"><button type="button" onClick={close}>Cancel</button>
        <button className="primary" disabled={save.isPending}>Save</button></div>
    </form>
  </Modal>
}

function Payload({ capture }: { capture: CaptureDetails }) {
  if (!capture.body_base64) return <Empty>No request body.</Empty>
  const bytes = Uint8Array.from(atob(capture.body_base64), (value) => value.charCodeAt(0))
  let display = ''
  try {
    display = new TextDecoder('utf-8', { fatal: true }).decode(bytes)
    if (Array.from(display).some((character) =>
      character.charCodeAt(0) < 32 && !['\t', '\n', '\r'].includes(character))) display = ''
    if (display && capture.content_type.includes('json')) {
      try { display = JSON.stringify(JSON.parse(display), null, 2) } catch { /* View raw text. */ }
    }
  } catch { /* Offer the original bytes for binary payloads. */ }
  function download() {
    const url = URL.createObjectURL(new Blob([bytes], { type: 'application/octet-stream' }))
    const link = document.createElement('a')
    link.href = url
    link.download = capture.id + '.bin'
    link.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  return <>
    <div className="payload-toolbar"><span>{formatBytes(capture.size)}</span>
      <button className="small" onClick={download}><Download size={15} /> Download body</button></div>
    {display ? <pre className="payload">{display}</pre> : <Empty>Binary request body.</Empty>}
  </>
}

function CaptureInspector({ hook, capture, close }: { hook: Hook; capture: Capture; close: () => void }) {
  const cache = useQueryClient()
  const [tab, setTab] = useState<'Payload' | 'Headers' | 'Deliveries'>('Payload')
  const [confirmation, setConfirmation] = useState<{ delivery_id: string; destination: string } | null>(null)
  const root = '/hooks/' + hook.id + '/captures/' + capture.id
  const details = useData<CaptureDetails>(['capture', hook.id, capture.id], root)
  const replay = useMutation({
    mutationFn: (data: NonNullable<typeof confirmation>) => api<Delivery>(root + '/replay', json('POST', data)),
    onSuccess: async () => {
      await cache.invalidateQueries({ queryKey: ['capture', hook.id, capture.id] })
      setConfirmation(null)
      setTab('Deliveries')
    },
  })
  return <Modal title="Captured request" close={close}>
    <div className="capture-summary row wrap"><span className="method">{capture.method}</span>
      <span>{formatDate(capture.received_at)}</span><span>{capture.content_type || 'No content type'}</span>
    </div>
    <ErrorMessage error={details.error} />
    <div className="tabs" aria-label="Request details">
      {(['Payload', 'Headers', 'Deliveries'] as const).map((value) =>
        <button key={value} className={tab === value ? 'selected' : ''}
          aria-pressed={tab === value} onClick={() => setTab(value)}>{value}</button>)}
    </div>
    {details.isPending && <Pending />}
    {details.data && tab === 'Payload' && <Payload capture={details.data} />}
    {details.data && tab === 'Headers' && <div className="table-scroll">
      {details.data.query && <p className="mono break">Query string: {details.data.query}</p>}
      <table><thead><tr><th>Header</th><th>Value</th></tr></thead>
        <tbody>{details.data.headers.map(([key, value], index) => <tr key={key + index}>
          <td className="mono">{key}</td><td className="mono break">{value}</td></tr>)}</tbody></table>
    </div>}
    {details.data && tab === 'Deliveries' && (details.data.deliveries.length
      ? <div className="delivery-list">{details.data.deliveries.map((item) => <div key={item.id}>
        <div className="row wrap">
          <Badge tone={item.state === 'delivered' ? 'green' : item.state === 'failed' ? 'red' : 'yellow'}>
            {item.state}</Badge>
          <span>{formatDate(item.created_at)}</span>
          {item.status_code !== null && <span>HTTP {item.status_code}</span>}
          {item.duration_ms !== null && <span>{item.duration_ms} ms</span>}
        </div><p className="mono break">{item.destination}</p>
        {item.error && <p className="muted">{item.error}</p>}
      </div>)}</div> : <Empty>No replay deliveries.</Empty>)}
    {hook.replay_url && hook.enabled && !confirmation && <div className="form-actions">
      <button disabled={!details.data} onClick={() => {
        replay.reset()
        if (hook.replay_url) setConfirmation({ delivery_id: crypto.randomUUID(), destination: hook.replay_url })
      }}><Repeat2 size={16} /> Replay request</button>
    </div>}
    {confirmation && <section className="confirmation" aria-label="Confirm replay">
      <strong>Send {capture.method} to this destination?</strong>
      <p className="mono break">{confirmation.destination}</p>
      <p className="muted">The destination may make changes when it receives this request.</p>
      <ErrorMessage error={replay.error} />
      <div className="row wrap">
        <button onClick={() => setConfirmation(null)} disabled={replay.isPending}>Cancel</button>
        <button className="primary" disabled={replay.isPending}
          onClick={() => replay.mutate(confirmation)}>{replay.isPending ? 'Sending…' : 'Confirm replay'}</button>
      </div>
    </section>}
  </Modal>
}

function History({ hook }: { hook: Hook }) {
  const [method, setMethod] = useState('')
  const [contentType, setContentType] = useState('')
  const [cursors, setCursors] = useState<string[]>([])
  const [capture, setCapture] = useState<Capture>()
  const args = new URLSearchParams()
  if (method) args.set('method', method)
  if (contentType) args.set('content_type', contentType)
  if (cursors.length) args.set('cursor', cursors.at(-1)!)
  const history = useData<CapturePage>(['captures', hook.id, args.toString()],
    '/hooks/' + hook.id + '/captures?' + args)
  const next = history.data?.next_cursor
  return <section className="panel">
    <div className="section-header wrap"><h2>Request history</h2><div className="row wrap filters">
      <label className="inline"><span className="sr-only">HTTP method</span>
        <select value={method} onChange={(event) => { setMethod(event.target.value); setCursors([]) }}>
          <option value="">All methods</option>{methods.map((value) => <option key={value}>{value}</option>)}
        </select></label>
      <label className="inline"><span className="sr-only">Filter content type</span>
        <input placeholder="Filter content type" value={contentType} maxLength={100}
          onChange={(event) => { setContentType(event.target.value); setCursors([]) }} /></label>
    </div></div>
    <ErrorMessage error={history.error} />
    {history.isPending ? <Pending /> : history.data?.items.length ? <div className="table-scroll">
      <table><thead><tr><th>Method</th><th>Content type</th><th>Size</th><th>Received</th></tr></thead>
        <tbody>{history.data.items.map((item) => <tr key={item.id}>
          <td><button className="plain method" onClick={() => setCapture(item)}>{item.method}</button></td>
          <td>{item.content_type || '—'}</td><td>{formatBytes(item.size)}</td>
          <td>{formatDate(item.received_at)}</td>
        </tr>)}</tbody>
      </table>
    </div> : !history.isError && <Empty>No requests match this view.</Empty>}
    {(!!cursors.length || next) && <div className="pager row">
      <button className="small" disabled={!cursors.length}
        onClick={() => setCursors(cursors.slice(0, -1))}><ArrowLeft size={14} /> Newer</button>
      <button className="small" disabled={!next}
        onClick={() => next && setCursors([...cursors, next])}>Older <ArrowRight size={14} /></button>
    </div>}
    {capture && <CaptureInspector hook={hook} capture={capture} close={() => setCapture(undefined)} />}
  </section>
}

export function Hooks() {
  const cache = useQueryClient()
  const hooks = useData<Hook[]>(['hooks'], '/hooks')
  const [params, setParams] = useSearchParams()
  const [mode, setMode] = useState<'new' | 'edit' | 'rotate' | 'delete' | null>(null)
  const [token, setToken] = useState<Token>()
  const selected = hooks.data?.find(({ id }) => id === params.get('endpoint')) ?? hooks.data?.[0]
  async function saved(result: Hook | Token) {
    if ('token' in result) setToken(result)
    setMode(null)
    setParams({ endpoint: result.id }, { replace: true })
    await cache.invalidateQueries()
  }
  const rotate = useMutation({
    mutationFn: (id: string) => api<Token>('/hooks/' + id + '/rotate', json('POST')),
    onSuccess: saved,
  })
  const remove = useMutation({
    mutationFn: (id: string) => api<void>('/hooks/' + id, json('DELETE')),
    onSuccess: async () => { setMode(null); setParams({}); await cache.invalidateQueries() },
  })
  const path = (id: string) => location.origin + '/hooks/' + id
  return <>
    <Heading title="Webhooks"><button className="primary" onClick={() => setMode('new')}>
      <Plus size={17} /> Add endpoint</button></Heading>
    <ErrorMessage error={hooks.error} />
    {hooks.isPending ? <Pending /> : selected ? <div className="split">
      <section className="panel resource-list" aria-label="Webhook endpoints">
        {hooks.data?.map((hook) => <button className={'resource ' + (hook.id === selected.id ? 'selected' : '')}
          key={hook.id} aria-pressed={hook.id === selected.id}
          onClick={() => setParams({ endpoint: hook.id }, { replace: true })}>
          <Webhook size={17} /><span><strong>{hook.name}</strong></span>
          <Badge tone={hook.enabled ? 'green' : 'neutral'}>{hook.enabled ? 'Enabled' : 'Paused'}</Badge>
        </button>)}
      </section>
      <div className="detail-stack">
        <section className="panel">
          <div className="section-header wrap"><h2>{selected.name}</h2><div className="row">
            <button className="icon-button" aria-label="Edit endpoint" title="Edit endpoint"
              onClick={() => setMode('edit')}><Pencil size={16} /></button>
            <button className="icon-button" aria-label="Rotate token" title="Rotate token"
              onClick={() => { rotate.reset(); setMode('rotate') }}><KeyRound size={16} /></button>
            <button className="icon-button" aria-label="Delete endpoint" title="Delete endpoint"
              onClick={() => { remove.reset(); setMode('delete') }}><Trash2 size={16} /></button>
          </div></div>
          <div className="inset hook-config">
            <CopyField label="Ingest URL" value={path(selected.id)} />
            <p className="muted">Send the endpoint token in the <code>X-OpsDesk-Token</code> header.</p>
            {selected.replay_url && <p className="break">Replay destination <code>{selected.replay_url}</code></p>}
          </div>
        </section>
        <History key={selected.id} hook={selected} />
      </div>
    </div> : !hooks.isError && <section className="panel"><Empty>No webhook endpoints configured.</Empty></section>}
    {(mode === 'new' || mode === 'edit' && selected) && <HookForm endpoint={mode === 'edit' ? selected : undefined}
      close={() => setMode(null)} saved={(result) => void saved(result)} />}
    {token && <Modal title="Webhook token" close={() => setToken(undefined)}>
      <p>Copy this token now and send it as the <code>X-OpsDesk-Token</code> header.</p>
      <div className="hook-config"><CopyField label="Ingest URL" value={path(token.id)} />
        <CopyField label="Endpoint token" value={token.token} /></div>
      <div className="form-actions"><button className="primary" onClick={() => setToken(undefined)}>Done</button></div>
    </Modal>}
    {selected && mode === 'rotate' && <Modal title="Rotate endpoint token?" close={() => setMode(null)}>
      <p>The current token will stop working immediately.</p><ErrorMessage error={rotate.error} />
      <div className="form-actions"><button onClick={() => setMode(null)}>Cancel</button>
        <button className="primary" disabled={rotate.isPending} onClick={() => rotate.mutate(selected.id)}>Rotate</button>
      </div>
    </Modal>}
    {selected && mode === 'delete' && <Modal title={'Delete ' + selected.name + '?'} close={() => setMode(null)}>
      <p>Captured requests and replay deliveries will be permanently deleted.</p><ErrorMessage error={remove.error} />
      <div className="form-actions"><button onClick={() => setMode(null)}>Cancel</button>
        <button className="danger" disabled={remove.isPending} onClick={() => remove.mutate(selected.id)}>Delete endpoint</button>
      </div>
    </Modal>}
  </>
}
