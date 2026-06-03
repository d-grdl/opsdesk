import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Pencil, Plus, Trash2 } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { api, json, useData } from './api'
import { Empty, ErrorMessage, Heading, Modal, Pending } from './components'
import type { Command, Settings } from './types'

const alertFields = [
  ['cpu_threshold', 'CPU usage (%)', 0, 100],
  ['ram_threshold', 'RAM usage (%)', 0, 100],
  ['disk_threshold', 'Root disk usage (%)', 0, 100],
  ['tls_warning_days', 'TLS expiry warning (days)', 0, 90],
] as const
const retentionFields = [
  ['sample_retention_days', 'Check history (days)', 1, 365],
  ['capture_retention_days', 'Webhook history (days)', 1, 90],
] as const

function Preferences({ values }: { values: Settings }) {
  const cache = useQueryClient()
  const save = useMutation({
    mutationFn: (data: Settings) => api<Settings>('/settings', json('PUT', data)),
    onSuccess: (data) => { cache.setQueryData(['settings'], data) },
  })
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    const data = { ...values, availability_alerts: fields.has('availability_alerts') }
    for (const [key] of [...alertFields, ...retentionFields]) data[key] = Number(fields.get(key))
    save.mutate(data)
  }
  return <form onSubmit={submit} className="panel settings-panel" onChange={() => {
    if (save.isSuccess || save.isError) save.reset()
  }}>
    <div className="section-header"><h2>Monitoring preferences</h2></div>
    <div className="inset settings-body">
      <label className="check"><input name="availability_alerts" type="checkbox"
        defaultChecked={values.availability_alerts} /> Open incidents when checks fail</label>
      <div><h3>Alert thresholds</h3><p className="muted">Set a threshold to 0 to disable that alert.</p>
        <div className="form-grid">
          {alertFields.map(([key, label, min, max]) => <label key={key}>{label}<input type="number"
            name={key} min={min} max={max} defaultValue={values[key]} required /></label>)}
        </div>
      </div>
      <div><h3>Retention</h3><div className="form-grid">
        {retentionFields.map(([key, label, min, max]) => <label key={key}>{label}<input type="number"
          name={key} min={min} max={max} defaultValue={values[key]} required /></label>)}
      </div></div>
      <ErrorMessage error={save.error} />
      <div className="row"><button className="primary" disabled={save.isPending}>Save settings</button>
        {save.isSuccess && <span role="status" className="muted">Settings saved.</span>}</div>
    </div>
  </form>
}

function CommandManager() {
  const cache = useQueryClient()
  const commands = useData<Command[]>(['commands'], '/commands')
  const [mode, setMode] = useState<'new' | 'edit' | 'delete' | null>(null)
  const [selected, setSelected] = useState<Command>()
  const close = () => { setMode(null); setSelected(undefined) }
  const save = useMutation({
    mutationFn: (data: { name: string; text: string }) => api<Command>(
      '/commands' + (selected ? '/' + selected.id : ''), json(selected ? 'PUT' : 'POST', data)),
    onSuccess: async () => { await cache.invalidateQueries({ queryKey: ['commands'] }); close() },
  })
  const remove = useMutation({
    mutationFn: () => api<void>('/commands/' + selected?.id, json('DELETE')),
    onSuccess: async () => { await cache.invalidateQueries({ queryKey: ['commands'] }); close() },
  })
  function start(next: typeof mode, command?: Command) {
    save.reset()
    remove.reset()
    setSelected(command)
    setMode(next)
  }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    save.mutate({ name: String(data.get('name')), text: String(data.get('text')) })
  }
  return <section className="panel">
    <div className="section-header"><h2>Saved SSH commands</h2>
      <button className="small" onClick={() => start('new')}><Plus size={15} /> Add command</button></div>
    <ErrorMessage error={commands.error} />
    {commands.isPending ? <Pending /> : commands.data?.length ? <div className="table-scroll">
      <table><thead><tr><th>Name</th><th>Command</th><th>Actions</th></tr></thead>
        <tbody>{commands.data.map((command) => <tr key={command.id}><td>{command.name}</td>
          <td className="mono break">{command.text}</td><td><div className="row">
            <button className="icon-button" aria-label={'Edit ' + command.name}
              onClick={() => start('edit', command)}><Pencil size={15} /></button>
            <button className="icon-button" aria-label={'Delete ' + command.name}
              onClick={() => start('delete', command)}><Trash2 size={15} /></button>
          </div></td></tr>)}</tbody>
      </table>
    </div> : !commands.isError && <Empty>No saved commands.</Empty>}
    {(mode === 'new' || mode === 'edit') && <Modal title={mode === 'new' ? 'Add command' : 'Edit command'}
      close={close}><form onSubmit={submit}>
      <label>Name<input name="name" required maxLength={100} defaultValue={selected?.name} data-initial-focus /></label>
      <label>Shell command<input className="mono" name="text" required maxLength={4096}
        spellCheck={false} defaultValue={selected?.text} />
        <small>Commands are inserted into the terminal for review before execution.</small></label>
      <ErrorMessage error={save.error} />
      <div className="form-actions"><button type="button" onClick={close}>Cancel</button>
        <button className="primary" disabled={save.isPending}>Save command</button></div>
    </form></Modal>}
    {mode === 'delete' && selected && <Modal title={'Delete ' + selected.name + '?'} close={close}>
      <ErrorMessage error={remove.error} />
      <div className="form-actions"><button onClick={close}>Cancel</button>
        <button className="danger" disabled={remove.isPending} onClick={() => remove.mutate()}>
          Delete command</button></div>
    </Modal>}
  </section>
}

export function SettingsPage() {
  const settings = useData<Settings>(['settings'], '/settings')
  return <>
    <Heading title="Settings" />
    <ErrorMessage error={settings.error} />
    {settings.isPending ? <Pending /> : settings.data && <Preferences values={settings.data} />}
    <CommandManager />
  </>
}
