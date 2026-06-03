import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Activity, Bell, Boxes, Globe, LayoutDashboard, LogOut, Moon,
  Network, Server, Settings as SettingsIcon, Sun, Webhook,
} from 'lucide-react'
import { lazy, Suspense, useEffect, useState, type FormEvent } from 'react'
import { Navigate, NavLink, Route, Routes, useLocation } from 'react-router'
import { api, ApiError, json, useData, useLiveUpdates } from './api'
import { ErrorMessage, Pending } from './components'
import { Dashboard, Alerts } from './Dashboard'
import { Targets } from './Targets'
import { Hooks } from './Hooks'
import { SettingsPage } from './Settings'
import type { Overview } from './types'

const TerminalPage = lazy(() => import('./Terminal'))
const sessionKey = ['session'] as const

const nav = [
  { title: 'Overview', route: '/', icon: LayoutDashboard },
  { title: 'Servers', route: '/servers', icon: Server },
  { title: 'HTTP checks', route: '/checks', icon: Globe },
  { title: 'Webhooks', route: '/webhooks', icon: Webhook },
  { title: 'Alerts', route: '/alerts', icon: Bell },
  { title: 'Settings', route: '/settings', icon: SettingsIcon },
]

function Brand() {
  return <div className="brand"><span><Boxes size={22} strokeWidth={2.1} /></span>OpsDesk</div>
}

function Login({ themeButton }: { themeButton: React.ReactNode }) {
  const cache = useQueryClient()
  const login = useMutation({
    mutationFn: (password: string) => api<void>('/auth/login', json('POST', { password })),
    onSuccess: async () => {
      await cache.cancelQueries({ queryKey: sessionKey })
      cache.setQueryData(sessionKey, { authenticated: true })
    },
  })
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    login.mutate(String(fields.get('password')))
    event.currentTarget.reset()
  }
  return <main className="login">
    <div className="login-theme">{themeButton}</div>
    <section className="login-card">
      <Brand />
      <h1>Sign in</h1>
      <form onSubmit={submit}>
        <label>Operator password<input type="password" name="password" autoComplete="current-password"
          required autoFocus maxLength={1024} /></label>
        <ErrorMessage error={login.error} />
        <button className="primary" disabled={login.isPending}>
          {login.isPending ? 'Signing in…' : 'Sign in'}
        </button>
      </form>
    </section>
  </main>
}

function Workspace({ themeButton }: { themeButton: React.ReactNode }) {
  useLiveUpdates()
  const location = useLocation()
  const cache = useQueryClient()
  const overview = useData<Overview>(['overview'], '/overview')
  const logout = useMutation({
    mutationFn: () => api<void>('/auth/logout', json('POST')),
    onSuccess: async () => {
      await cache.cancelQueries({ queryKey: sessionKey })
      cache.setQueryData(sessionKey, { authenticated: false })
    },
  })
  const current = nav.find(({ route }) => route === location.pathname)
  return <div className="layout">
    <a className="skip-link" href="#main">Skip to content</a>
    <aside className="sidebar">
      <Brand />
      <nav aria-label="Workspace">
        {nav.map(({ title, route, icon: Icon }) => <NavLink key={route} to={route} end={route === '/'}>
          <Icon size={17} /><span>{title}</span>
          {route === '/alerts' && !!overview.data?.active_incidents &&
            <span className="nav-count">{overview.data.active_incidents}</span>}
        </NavLink>)}
      </nav>
      <div className="sidebar-footer">
        <span className="avatar">O</span><span>Operator</span>
        <button className="icon-button" title="Sign out" aria-label="Sign out"
          disabled={logout.isPending} onClick={() => logout.mutate()}><LogOut size={17} /></button>
      </div>
    </aside>
    <div className="workspace">
      <header className="topbar">
        <div className="breadcrumb"><Network size={16} /> <span>Workspace</span>
          <span className="divider">/</span><strong>{current?.title ?? 'Terminal'}</strong></div>
        <div className="row">
          <span className={'worker ' + (overview.data?.worker_online ? 'online' : '')}>
            <Activity size={15} /> {overview.isPending ? 'Checking worker' :
              overview.isError ? 'Worker status unavailable' :
              overview.data?.worker_online ? 'Worker online' : 'Worker offline'}
          </span>
          {themeButton}
        </div>
      </header>
      <main className="content" id="main" tabIndex={-1}>
        <ErrorMessage error={logout.error} />
        <Routes>
          <Route index element={<Dashboard />} />
          <Route path="servers" element={<Targets key="servers" kind="server" />} />
          <Route path="checks" element={<Targets key="checks" kind="http" />} />
          <Route path="webhooks" element={<Hooks />} />
          <Route path="alerts" element={<Alerts />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="terminal/:id" element={<Suspense fallback={<Pending />}><TerminalPage /></Suspense>} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </div>
  </div>
}

export function App() {
  const cache = useQueryClient()
  const [theme, setTheme] = useState(() => localStorage.getItem('opsdesk-theme') === 'light'
    ? 'light' : 'dark')
  const session = useQuery({
    queryKey: sessionKey,
    queryFn: async ({ signal }) => {
      try {
        return await api<{ authenticated: boolean }>('/auth/session', { signal })
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) return { authenticated: false }
        throw error
      }
    },
    refetchInterval: 30_000,
  })
  const authenticated = session.data?.authenticated
  useEffect(() => {
    if (authenticated === false) {
      cache.removeQueries({ predicate: (query) => query.queryKey[0] !== sessionKey[0] })
      cache.getMutationCache().clear()
    }
  }, [authenticated, cache])
  useEffect(() => {
    document.documentElement.dataset.theme = theme
    localStorage.setItem('opsdesk-theme', theme)
  }, [theme])
  const themeButton = <button className="icon-button theme" aria-label={theme === 'dark'
    ? 'Switch to light theme' : 'Switch to dark theme'}
    onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}>
    {theme === 'dark' ? <Sun size={18} /> : <Moon size={18} />}
  </button>
  if (session.isPending) return <div className="login"><Pending /></div>
  if (authenticated === false) return <Login themeButton={themeButton} />
  if (session.isError && !authenticated) return <div className="login"><section className="login-card">
    <Brand /><ErrorMessage error={session.error} />
    <button onClick={() => void session.refetch()}>Retry</button>
  </section></div>
  return <Workspace themeButton={themeButton} />
}
