export interface Reading {
  ok: boolean
  error: string | null
  cpu: number | null
  ram: number | null
  disk: number | null
  load: number | null
  uptime: number | null
  duration_ms: number | null
  status_code: number | null
  tls_expires_at: string | null
}

interface BaseTarget {
  id: string
  name: string
  checked_at: string | null
  enabled: boolean
  interval: number
  latest: Reading | null
  server_id: string | null
}

export interface Server extends BaseTarget {
  kind: 'server'
  config: {
    host: string
    port: number
    username: string
    host_key: string
    auth_method: 'password' | 'key'
  }
}

export interface Endpoint extends BaseTarget {
  kind: 'http'
  config: { url: string; expected_status: number }
}

export type Target = Server | Endpoint

export interface Sample { time: string; result: Reading }

export interface Incident {
  id: string
  target_id: string
  rule: string
  summary: string
  opened_at: string
  resolved_at: string | null
  acknowledged_at: string | null
}

export interface Overview {
  servers: number
  endpoints: number
  hooks: number
  active_incidents: number
  worker_online: boolean
}

export interface Command { id: string; name: string; text: string }

export interface Hook {
  id: string
  name: string
  enabled: boolean
  replay_url: string | null
  created_at: string
}

export interface Capture {
  id: string
  hook_id: string
  method: string
  content_type: string
  size: number
  received_at: string
}

export interface CapturePage { items: Capture[]; next_cursor: string | null }

export interface Delivery {
  id: string
  destination: string
  state: 'pending' | 'delivered' | 'failed' | 'unknown'
  status_code: number | null
  duration_ms: number | null
  error: string | null
  created_at: string
}

export interface CaptureDetails extends Capture {
  headers: [string, string][]
  query: string
  body_base64: string
  deliveries: Delivery[]
}

export interface Settings {
  availability_alerts: boolean
  cpu_threshold: number
  ram_threshold: number
  disk_threshold: number
  tls_warning_days: number
  sample_retention_days: number
  capture_retention_days: number
}

export interface ActivityItem {
  id: string
  time: string
  hook_id: string
  name: string
  kind: 'capture' | 'delivery'
  detail: string
}
