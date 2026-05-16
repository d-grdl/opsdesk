import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ArrowUpRight, Bell, Globe, Server, Webhook } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import { api, json, useData } from './api'
import { Badge, Empty, ErrorMessage, Heading, Pending, Status, formatDate } from './components'
import type { ActivityItem, Incident, Overview, Target } from './types'

export function IncidentTable({ rows, targets, actions = false }: {
  rows: Incident[]; targets: Target[]; actions?: boolean
}) {
  const cache = useQueryClient()
  const ack = useMutation({
    mutationFn: (id: string) => api<void>('/incidents/' + id + '/acknowledge', json('POST')),
    onSuccess: () => cache.invalidateQueries({ queryKey: ['incidents'] }),
  })
  return <>
    <ErrorMessage error={ack.error} />
    {rows.length === 0 ? <Empty>No incidents in this view.</Empty> : <div className="table-scroll">
      <table><thead><tr><th>Incident</th><th>Target</th><th>Opened</th><th>Status</th>
        {actions && <th scope="col">Action</th>}</tr></thead><tbody>
        {rows.map((item) => {
          const target = targets.find(({ id }) => id === item.target_id)
          return <tr key={item.id}>
            <td><strong>{item.summary}</strong></td>
            <td>{target ? <Link to={(target.kind === 'server' ? '/servers' : '/checks') +
              '?target=' + target.id}>{target.name}</Link> : '—'}</td>
            <td>{formatDate(item.opened_at)}</td>
            <td>{item.resolved_at ? <Badge tone="green">Resolved</Badge>
              : item.acknowledged_at ? <Badge tone="yellow">Acknowledged</Badge>
              : <Badge tone="red">Open</Badge>}</td>
            {actions && <td>{!item.resolved_at && !item.acknowledged_at && <button
              className="small" disabled={ack.isPending} onClick={() => ack.mutate(item.id)}>
              Acknowledge
            </button>}</td>}
          </tr>
        })}
      </tbody></table>
    </div>}
  </>
}

export function Dashboard() {
  const overview = useData<Overview>(['overview'], '/overview')
  const targets = useData<Target[]>(['targets'], '/targets')
  const incidents = useData<Incident[]>(['incidents', 'all'], '/incidents')
  const activity = useData<ActivityItem[]>(['activity'], '/activity')
  const metrics = [
    { key: 'servers', title: 'Servers', icon: Server, route: '/servers', tone: 'violet' },
    { key: 'endpoints', title: 'HTTP checks', icon: Globe, route: '/checks', tone: 'blue' },
    { key: 'hooks', title: 'Webhook endpoints', icon: Webhook, route: '/webhooks', tone: 'green' },
    { key: 'active_incidents', title: 'Active incidents', icon: Bell, route: '/alerts', tone: 'amber' },
  ] as const
  return <>
    <Heading title="Overview" />
    <ErrorMessage error={overview.error || targets.error || incidents.error} />
    <div className="metric-grid">
      {metrics.map(({ key, title, icon: Icon, route, tone }) => <Link className="metric panel"
        key={key} to={route}>
        <div className="metric-top"><span className={'metric-icon ' + tone}><Icon size={19} /></span>
          <ArrowUpRight size={16} className="muted" /></div>
        <strong>{overview.data?.[key] ?? '—'}</strong><span>{title}</span>
      </Link>)}
    </div>
    <section className="panel">
      <div className="section-header"><h2>Infrastructure status</h2>
        <div className="row"><Link className="text-link" to="/servers">Servers</Link>
          <Link className="text-link" to="/checks">HTTP checks</Link></div>
      </div>
      {targets.isPending ? <Pending /> : targets.data?.length ? <div className="table-scroll">
        <table><thead><tr><th>Target</th><th>Type</th><th>Status</th><th>Last checked</th></tr></thead>
          <tbody>{targets.data.slice(0, 12).map((item) => <tr key={item.id}>
            <td><Link className="target-link" to={(item.kind === 'server' ? '/servers' : '/checks') +
              '?target=' + item.id}>{item.kind === 'server' ? <Server size={16} /> : <Globe size={16} />}
              <span><strong>{item.name}</strong><small>{item.kind === 'server'
                ? item.config.host : item.config.url}</small></span></Link></td>
            <td>{item.kind === 'server' ? 'SSH server' : 'HTTP endpoint'}</td>
            <td><Status target={item} /></td><td>{formatDate(item.checked_at)}</td>
          </tr>)}</tbody>
        </table>
      </div> : !targets.isError && <Empty>No targets configured. <Link to="/servers?new=1">Add a server</Link>
        {' or '}<Link to="/checks?new=1">add an HTTP check</Link>.</Empty>}
    </section>
    <div className="dashboard-events">
    <section className="panel">
      <div className="section-header"><h2>Recent incidents</h2><Link to="/alerts">View history</Link></div>
      {incidents.isPending ? <Pending /> : incidents.data &&
        <IncidentTable rows={incidents.data.slice(0, 6)} targets={targets.data ?? []} />}
    </section>
    <section className="panel">
      <div className="section-header"><h2>Recent webhook activity</h2><Link to="/webhooks">Inspect</Link></div>
      <ErrorMessage error={activity.error} />
      {activity.isPending ? <Pending /> : activity.data?.length ? <div className="table-scroll">
        <table><thead><tr><th>Event</th><th>Endpoint</th><th>Time</th></tr></thead>
          <tbody>{activity.data.slice(0, 6).map((event) => <tr key={event.id}>
            <td>{event.kind === 'capture' ? <span className="method">{event.detail}</span>
              : <span className="capitalize">Replay {event.detail}</span>}</td>
            <td><Link to={'/webhooks?endpoint=' + event.hook_id}>{event.name}</Link></td>
            <td>{formatDate(event.time)}</td>
          </tr>)}</tbody>
        </table>
      </div> : !activity.isError && <Empty>No webhook traffic recorded.</Empty>}
    </section>
    </div>
  </>
}

export function Alerts() {
  const [active, setActive] = useState(false)
  const targets = useData<Target[]>(['targets'], '/targets')
  const incidents = useData<Incident[]>(['incidents', active ? 'active' : 'all'],
    active ? '/incidents?active=true' : '/incidents')
  return <>
    <Heading title="Alerts"><Link className="button" to="/settings">Alert settings</Link></Heading>
    <ErrorMessage error={incidents.error || targets.error} />
    <section className="panel">
      <div className="section-header"><h2>Incident history</h2>
        <label className="check"><input type="checkbox" checked={active}
          onChange={(event) => setActive(event.target.checked)} /> Open only</label>
      </div>
      {incidents.isPending ? <Pending /> : incidents.data &&
        <IncidentTable rows={incidents.data} targets={targets.data ?? []} actions />}
    </section>
  </>
}
