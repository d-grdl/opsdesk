import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Globe, Pencil, Plus, RefreshCw, Server as ServerIcon, Terminal, Trash2 } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router'
import { api, json, useData } from './api'
import { Chart, type ChartMode } from './Chart'
import {
  Empty, ErrorMessage, Heading, Modal, Pending, Status, formatDate, formatUptime,
} from './components'
import { IncidentTable } from './Dashboard'
import type { Incident, Sample, Server, Target } from './types'

function TargetForm({ kind, target, servers, close, saved }: {
  kind: Target['kind']; target?: Target; servers: Server[]; close: () => void; saved: (target: Target) => void
}) {
  const cache = useQueryClient()
  const server = target?.kind === 'server' ? target : undefined
  const endpoint = target?.kind === 'http' ? target : undefined
  const [authMethod, setAuthMethod] = useState(server?.config.auth_method ?? 'key')
  const save = useMutation({
    mutationFn: (data: object) => api<Target>('/targets' + (target ? '/' + target.id : ''),
      json(target ? 'PUT' : 'POST', data)),
    onSuccess: async (result) => {
      await Promise.all(['targets', 'overview', 'incidents'].map((key) =>
        cache.invalidateQueries({ queryKey: [key] })))
      saved(result)
    },
  })
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const common = {
      kind, name: form.get('name'), enabled: form.has('enabled'), interval: Number(form.get('interval')),
    }
    save.mutate(kind === 'http' ? {
      ...common, url: form.get('url'), expected_status: Number(form.get('status')),
      server_id: form.get('server') || null,
    } : {
      ...common, host: form.get('host'), port: Number(form.get('port')), username: form.get('username'),
      host_key: form.get('host_key'), auth_method: authMethod, secret: form.get('secret') || null,
      passphrase: form.get('passphrase') || null,
    })
  }

  return <Modal title={target ? 'Edit ' + target.name : kind === 'server' ? 'Add server' : 'Add HTTP check'}
    close={close}>
    <form onSubmit={submit}>
      <label>Name<input name="name" maxLength={100} defaultValue={target?.name} required data-initial-focus /></label>
      {kind === 'server' ? <>
        <div className="form-grid">
          <label>Host<input name="host" placeholder="server.example.com" maxLength={253}
            defaultValue={server?.config.host} required /></label>
          <label>Port<input name="port" type="number" min={1} max={65535}
            defaultValue={server?.config.port ?? 22} required /></label>
          <label>SSH username<input name="username" autoComplete="off" defaultValue={server?.config.username}
            maxLength={64} required /></label>
          <label>Authentication<select value={authMethod}
            onChange={(event) => setAuthMethod(event.target.value as 'key' | 'password')}>
            <option value="key">Private key</option><option value="password">Password</option>
          </select></label>
        </div>
        <label>SSH host public key<textarea name="host_key" rows={2} required maxLength={4096}
          defaultValue={server?.config.host_key} placeholder="ssh-ed25519 AAAA…" spellCheck={false} />
          <small>Copy a verified public host key from the server.</small></label>
        <label>{authMethod === 'key' ? 'Private key' : 'Password'}
          {authMethod === 'key' ? <textarea name="secret" rows={3} maxLength={32768}
            required={!server || server.config.auth_method !== authMethod}
            autoComplete="off" spellCheck={false} /> : <input name="secret" type="password"
            maxLength={1024} autoComplete="new-password"
            required={!server || server.config.auth_method !== authMethod} />}
          {server && <small>Enter the credential again if you change the connection details.</small>}</label>
        {authMethod === 'key' && <label>Key passphrase<input name="passphrase" type="password"
          autoComplete="new-password" maxLength={1024} /></label>}
      </> : <>
        <label>URL<input name="url" type="url" maxLength={2048} required
          placeholder="https://service.example.com/health" defaultValue={endpoint?.config.url} /></label>
        <div className="form-grid">
          <label>Expected status<input name="status" type="number" min={200} max={599}
            defaultValue={endpoint?.config.expected_status ?? 200} required /></label>
          <label>Associated server<select name="server" defaultValue={endpoint?.server_id ?? ''}>
            <option value="">None</option>{servers.map((item) =>
              <option key={item.id} value={item.id}>{item.name}</option>)}
          </select></label>
        </div>
      </>}
      <div className="form-grid">
        <label>Check interval (seconds)<input name="interval" type="number" min={30}
          max={3600} defaultValue={target?.interval ?? 60} required /></label>
        <label className="check align-end"><input type="checkbox" name="enabled"
          defaultChecked={target?.enabled ?? true} /> Enable monitoring</label>
      </div>
      <ErrorMessage error={save.error} />
      <div className="form-actions"><button type="button" onClick={close}>Cancel</button>
        <button className="primary" disabled={save.isPending}>Save</button></div>
    </form>
  </Modal>
}

function TargetDetail({ target, targets, edit, remove }: {
  target: Target; targets: Target[]; edit: () => void; remove: () => void
}) {
  const [hours, setHours] = useState(6)
  const [metric, setMetric] = useState<ChartMode>(target.kind === 'http' ? 'latency' : 'utilization')
  const cache = useQueryClient()
  const history = useData<Sample[]>(['samples', target.id, hours],
    '/targets/' + target.id + '/samples?hours=' + hours)
  const incidents = useData<Incident[]>(['incidents', target.id],
    '/incidents?target_id=' + target.id)
  const check = useMutation({
    mutationFn: () => api<void>('/targets/' + target.id + '/check', json('POST')),
    onSuccess: () => cache.invalidateQueries({ queryKey: ['targets'] }),
  })
  const result = target.latest
  const values = target.kind === 'server' ? [
    ['CPU', result?.cpu == null ? '—' : result.cpu + '%'],
    ['RAM', result?.ram == null ? '—' : result.ram + '%'],
    ['Root disk', result?.disk == null ? '—' : result.disk + '%'],
    ['Load (1 min)', result?.load ?? '—'],
    ['Uptime', formatUptime(result?.uptime)],
  ] : [
    ['Response', result?.status_code ?? '—'],
    ['Response time', result?.duration_ms == null ? '—' : result.duration_ms + ' ms'],
    ['TLS certificate expires', formatDate(result?.tls_expires_at)],
    ['Associated server', targets.find((item) => item.id === target.server_id)?.name ?? '—'],
  ]
  return <div className="detail-stack">
    <section className="panel">
      <div className="section-header wrap"><div><h2>{target.name}</h2>
        <p className="endpoint mono">{target.kind === 'server'
          ? target.config.username + '@' + target.config.host + ':' + target.config.port : target.config.url}</p>
      </div><div className="row wrap">
        <Status target={target} />
        {target.kind === 'server' && <Link to={'/terminal/' + target.id} className="button primary">
          <Terminal size={16} /> Terminal</Link>}
        <button className="icon-button" title="Edit target" aria-label="Edit target" onClick={edit}>
          <Pencil size={16} /></button>
        <button className="icon-button" title="Delete target" aria-label="Delete target" onClick={remove}>
          <Trash2 size={16} /></button>
      </div></div>
      <dl className="reading-grid">{values.map(([label, value]) => <div key={label}>
        <dt>{label}</dt><dd>{value}</dd></div>)}</dl>
      <div className="target-footer"><span>Last checked {formatDate(target.checked_at)}</span>
        <button className="small" disabled={!target.enabled || check.isPending}
          onClick={() => check.mutate()}><RefreshCw size={14} /> Check now</button>
      </div>
      {check.isSuccess && <p className="muted inset" role="status">Check scheduled.</p>}
      {result?.error && <p className="message error inset" role="status">{result.error}</p>}
      <ErrorMessage error={check.error} />
    </section>
    <section className="panel">
      <div className="section-header wrap"><h2>Measurements</h2>
        <div className="row wrap">
        {target.kind === 'server' && <label className="inline"><span className="sr-only">Metric</span>
          <select value={metric} onChange={(event) => setMetric(event.target.value as ChartMode)}>
            <option value="utilization">Utilization</option><option value="load">System load</option>
            <option value="uptime">Uptime</option>
          </select></label>}
        <label className="inline"><span className="sr-only">History range</span>
          <select value={hours} onChange={(event) => setHours(Number(event.target.value))}>
            <option value={1}>Last hour</option><option value={6}>Last 6 hours</option>
            <option value={24}>Last 24 hours</option><option value={168}>Last 7 days</option>
          </select></label>
        </div>
      </div>
      <ErrorMessage error={history.error} />
      {history.isPending ? <Pending /> : history.data?.some(({ result }) =>
        result[({ utilization: 'cpu', load: 'load', uptime: 'uptime', latency: 'duration_ms' } as const)[metric]] !== null)
        ? <Chart data={history.data} mode={metric} />
        : !history.isError && <Empty>No measurements in this period.</Empty>}
    </section>
    <section className="panel">
      <div className="section-header"><h2>Recent incidents</h2></div>
      <ErrorMessage error={incidents.error} />
      {incidents.isPending ? <Pending /> : incidents.data &&
        <IncidentTable rows={incidents.data.slice(0, 10)} targets={targets} />}
    </section>
  </div>
}

export function Targets({ kind }: { kind: Target['kind'] }) {
  const cache = useQueryClient()
  const query = useData<Target[]>(['targets'], '/targets')
  const [params, setParams] = useSearchParams()
  const [mode, setMode] = useState<'new' | 'edit' | 'delete' | null>(params.has('new') ? 'new' : null)
  const all = query.data ?? []
  const items = all.filter((item) => item.kind === kind)
  const selected = items.find((item) => item.id === params.get('target')) ?? items[0]
  const Icon = kind === 'server' ? ServerIcon : Globe
  function close() {
    setMode(null)
    if (params.has('new')) setParams({}, { replace: true })
  }
  const remove = useMutation({
    mutationFn: (id: string) => api<void>('/targets/' + id, json('DELETE')),
    onSuccess: async () => {
      await cache.invalidateQueries()
      setParams({}, { replace: true })
      close()
    },
  })

  return <>
    <Heading title={kind === 'server' ? 'Servers' : 'HTTP checks'}>
      <button className="primary" onClick={() => setMode('new')}><Plus size={17} />
        {kind === 'server' ? 'Add server' : 'Add HTTP check'}</button>
    </Heading>
    <ErrorMessage error={query.error} />
    {query.isPending ? <Pending /> : items.length ? <div className="split">
      <section className="panel resource-list" aria-label={kind === 'server' ? 'Servers' : 'HTTP checks'}>
        {items.map((item) => <button className={'resource ' + (item.id === selected?.id ? 'selected' : '')}
          aria-pressed={item.id === selected?.id}
          key={item.id} onClick={() => setParams({ target: item.id }, { replace: true })}>
          <Icon size={17} /><span><strong>{item.name}</strong>
            <small>{item.kind === 'server' ? item.config.host : item.config.url}</small></span>
          <Status target={item} />
        </button>)}
      </section>
      {selected && <TargetDetail key={selected.id} target={selected} targets={all}
        edit={() => setMode('edit')} remove={() => { remove.reset(); setMode('delete') }} />}
    </div> : !query.isError && <section className="panel"><Empty>
      {kind === 'server' ? 'No SSH servers configured.' : 'No HTTP checks configured.'}
    </Empty></section>}
    {(mode === 'new' || mode === 'edit' && selected) && <TargetForm kind={kind}
      target={mode === 'edit' ? selected : undefined}
      servers={all.filter((item): item is Server => item.kind === 'server')} close={close}
      saved={(item) => { setMode(null); setParams({ target: item.id }, { replace: true }) }} />}
    {mode === 'delete' && selected && <Modal title={'Delete ' + selected.name + '?'} close={close}>
      <p>Check history and incidents for this target will be permanently deleted.</p>
      <ErrorMessage error={remove.error} />
      <div className="form-actions"><button onClick={close}>Cancel</button>
        <button className="danger" disabled={remove.isPending} onClick={() => remove.mutate(selected.id)}>
          Delete target</button></div>
    </Modal>}
  </>
}
