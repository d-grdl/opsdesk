import { FitAddon } from '@xterm/addon-fit'
import { Terminal } from '@xterm/xterm'
import { ArrowLeft, Plug, TerminalSquare, Unplug } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router'
import { socketUrl, useData } from './api'
import { Badge, ErrorMessage, Heading, Pending } from './components'
import type { Command, Target } from './types'
import '@xterm/xterm/css/xterm.css'

function Session({ id, ended, ready, terminal }: {
  id: string; ended: (reason: string) => void; ready: (value: boolean) => void
  terminal: React.RefObject<Terminal | null>
}) {
  const node = useRef<HTMLDivElement>(null)
  const callbacks = useRef({ ended, ready })
  useEffect(() => { callbacks.current = { ended, ready } }, [ended, ready])
  useEffect(() => {
    const view = node.current
    if (!view) return
    const instance = new Terminal({
      cursorBlink: true, fontSize: 14, scrollback: 3000,
      fontFamily: '"Cascadia Code", "JetBrains Mono", Consolas, monospace',
      theme: { background: '#0a0e17', foreground: '#e5eaf5', cursor: '#a89bff',
        selectionBackground: '#3d3767' },
    })
    terminal.current = instance
    const fit = new FitAddon()
    instance.loadAddon(fit)
    instance.open(view)
    let active = false
    let reason = ''
    const socket = new WebSocket(socketUrl('/terminal/' + id))
    socket.binaryType = 'arraybuffer'
    function send(data: object) {
      if (active && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(data))
    }
    function resize() {
      fit.fit()
      send({ type: 'resize', cols: instance.cols, rows: instance.rows })
    }
    socket.onmessage = (event) => {
      if (event.data instanceof ArrayBuffer) instance.write(new Uint8Array(event.data))
      else {
        const message: { ready?: boolean; error?: string } = JSON.parse(String(event.data))
        if (message.ready) {
          active = true
          callbacks.current.ready(true)
          resize()
          instance.focus()
        }
        if (message.error) { reason = message.error; instance.writeln('\r\n' + reason) }
      }
    }
    socket.onclose = () => {
      active = false
      callbacks.current.ready(false)
      callbacks.current.ended(reason || 'Connection closed.')
    }
    const input = instance.onData((value) => {
      const characters = Array.from(value)
      for (let offset = 0; offset < characters.length; offset += 8192) {
        send({ type: 'input', data: characters.slice(offset, offset + 8192).join('') })
      }
    })
    const observer = new ResizeObserver(resize)
    observer.observe(view)
    resize()
    return () => {
      observer.disconnect()
      socket.onclose = null
      socket.close()
      input.dispose()
      instance.dispose()
      terminal.current = null
    }
  }, [id, terminal])
  return <div className="terminal" ref={node} aria-label="Remote terminal" />
}

function ServerTerminal({ target }: { target: Extract<Target, { kind: 'server' }> }) {
  const commands = useData<Command[]>(['commands'], '/commands')
  const instance = useRef<Terminal>(null)
  const [selected, setSelected] = useState('')
  const [session, setSession] = useState<{ key: string; closed: boolean }>()
  const [connected, setConnected] = useState(false)
  const [notice, setNotice] = useState('')
  const command = commands.data?.find(({ id }) => id === selected)
  function end(reason: string) {
    setNotice(reason)
    setSession((value) => value && { ...value, closed: true })
    setConnected(false)
  }
  return <>
    <Heading title={target.name}><Link className="button" to={'/servers?target=' + target.id}>
      <ArrowLeft size={16} /> Server details</Link></Heading>
    <section className="panel terminal-panel">
      <div className="section-header wrap"><div className="row wrap">
        <TerminalSquare size={19} /><span className="mono">{target.config.username}@{target.config.host}</span>
        <Badge tone={connected ? 'green' : 'neutral'}>{connected ? 'Connected'
          : session && !session.closed ? 'Connecting' : 'Disconnected'}</Badge>
      </div>{session && !session.closed ? <button onClick={() => {
        setSession(undefined); end('Disconnected.')
      }}><Unplug size={16} /> Disconnect</button> : <button className="primary" onClick={() => {
        setNotice(''); setSession({ key: crypto.randomUUID(), closed: false })
      }}><Plug size={16} /> Connect</button>}</div>
      <div className="terminal-actions row wrap">
        <label className="inline"><span className="sr-only">Saved command</span><select value={selected}
          onChange={(event) => setSelected(event.target.value)}>
          <option value="">Saved commands</option>
          {commands.data?.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select></label>
        <button disabled={!connected || !command} onClick={() => {
          if (command) { instance.current?.paste(command.text); instance.current?.focus() }
        }}>Insert command</button>
        <Link to="/settings">Manage commands</Link>
      </div>
      <ErrorMessage error={commands.error} />
      {session ? <Session key={session.key} id={target.id} ready={setConnected}
        ended={end} terminal={instance} /> : <div className="terminal terminal-empty">
        <TerminalSquare size={28} /><span>Connect to open an SSH session.</span></div>}
      {notice && <p className="inset muted" role="status">{notice}</p>}
    </section>
  </>
}

export default function TerminalPage() {
  const { id } = useParams()
  const targets = useData<Target[]>(['targets'], '/targets')
  const target = targets.data?.find((item) => item.id === id)
  if (targets.isPending) return <Pending />
  if (targets.isError && !targets.data) return <ErrorMessage error={targets.error} />
  if (target?.kind !== 'server') return <ErrorMessage error={new Error('Server not found')} />
  return <ServerTerminal key={target.id} target={target} />
}
