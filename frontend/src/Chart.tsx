import { useEffect, useRef } from 'react'
import { formatDate, formatUptime } from './components'
import type { Reading, Sample } from './types'

interface Series { key: keyof Reading; label: string; color: string }
const utilization: Series[] = [
  { key: 'cpu', label: 'CPU', color: '--chart-one' },
  { key: 'ram', label: 'RAM', color: '--chart-two' },
  { key: 'disk', label: 'Disk', color: '--chart-three' },
]
const latency: Series[] = [{ key: 'duration_ms', label: 'Response time', color: '--chart-one' }]
const load: Series[] = [{ key: 'load', label: 'Load average (1 min)', color: '--chart-two' }]
const uptime: Series[] = [{ key: 'uptime', label: 'Uptime', color: '--chart-three' }]

export type ChartMode = 'utilization' | 'latency' | 'load' | 'uptime'
const charts = { utilization, latency, load, uptime }

export function Chart({ data, mode }: { data: Sample[]; mode: ChartMode }) {
  const node = useRef<HTMLCanvasElement>(null)
  const series = charts[mode]
  useEffect(() => {
    const canvas = node.current
    if (!canvas) return
    const context = canvas.getContext('2d')
    if (!context) return
    const points = data.map(({ time, result }) => ({ x: Date.parse(time), result }))
    const start = points[0]?.x ?? 0
    const end = points.at(-1)?.x ?? start
    const steps = { utilization: 25, latency: 100, load: 1, uptime: 3600 }
    const unit = steps[mode]
    const maxValue = Math.max(...data.map(({ result }) => Number(result[series[0].key] ?? 0)))
    const maximum = mode === 'utilization' ? 100 : Math.max(unit, Math.ceil(maxValue / unit) * unit)
    const formatTick = (value: number) => mode === 'uptime' ? formatUptime(value)
      : mode === 'latency' ? Math.round(value) + ' ms'
      : mode === 'utilization' ? Math.round(value) + '%' : value.toFixed(1)
    function draw() {
      if (!canvas || !context) return
      const width = canvas.clientWidth
      const height = canvas.clientHeight
      if (!width || !height) return
      const density = window.devicePixelRatio || 1
      canvas.width = width * density
      canvas.height = height * density
      context.scale(density, density)
      const styles = getComputedStyle(canvas)
      const color = (name: string) => styles.getPropertyValue(name).trim()
      const left = 58
      const right = width - 16
      const top = 15
      const bottom = height - 29
      context.font = '11px system-ui'
      for (let tick = 0; tick <= 4; tick++) {
        const y = top + (bottom - top) * tick / 4
        context.beginPath()
        context.strokeStyle = color('--border')
        context.lineWidth = 1
        context.moveTo(left, y)
        context.lineTo(right, y)
        context.stroke()
        context.textAlign = 'right'
        context.fillStyle = color('--muted')
        context.fillText(formatTick(maximum * (4 - tick) / 4), left - 8, y + 4)
      }
      for (const item of series) {
        context.strokeStyle = color(item.color)
        context.fillStyle = context.strokeStyle
        context.lineWidth = 2
        let previous: [number, number] | undefined
        for (const point of points) {
          const value = point.result[item.key]
          if (typeof value !== 'number') { previous = undefined; continue }
          const x = start === end ? (left + right) / 2 : left + (right - left) * (point.x - start) / (end - start)
          const y = bottom - (bottom - top) * value / maximum
          context.beginPath()
          if (previous) {
            context.moveTo(...previous)
            context.lineTo(x, y)
            context.stroke()
          } else {
            context.arc(x, y, 3, 0, Math.PI * 2)
            context.fill()
          }
          previous = [x, y]
        }
      }
      const ticks = start === end ? 0 : width < 450 ? 2 : 4
      for (let tick = 0; tick <= ticks; tick++) {
        const date = new Date(ticks ? start + (end - start) * tick / ticks : start)
        const text = end - start > 86_400_000
          ? date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
          : date.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', hour12: false })
        context.textAlign = tick === 0 ? 'left' : tick === ticks ? 'right' : 'center'
        context.fillStyle = color('--muted')
        context.fillText(text, ticks ? left + (right - left) * tick / ticks : left, height - 7)
      }
    }
    const resize = new ResizeObserver(draw)
    const theme = new MutationObserver(draw)
    resize.observe(canvas)
    theme.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
    draw()
    return () => { resize.disconnect(); theme.disconnect() }
  }, [data, mode, series])

  return <>
    <canvas ref={node} className="history-chart" role="img"
      aria-label={mode === 'utilization' ? 'CPU, memory and disk utilization history' : series[0].label + ' history'} />
    <div className="chart-legend">
      {series.map(({ label, color }) => <span key={label}><i style={{ background: 'var(' + color + ')' }} />
        {label}</span>)}
    </div>
    <details className="inset">
      <summary>View chart data</summary>
      <div className="table-scroll">
        <table>
          <caption className="sr-only">Measurements shown in the history chart</caption>
          <thead><tr><th scope="col">Time</th>{series.map(({ key, label }) =>
            <th scope="col" key={key}>{label}{mode === 'utilization' ? ' (%)' : mode === 'latency' ? ' (ms)' : ''}</th>
          )}</tr></thead>
          <tbody>{data.map(({ time, result }) => <tr key={time}>
            <th scope="row"><time dateTime={time}>{formatDate(time)}</time></th>
            {series.map(({ key }) => {
              const value = result[key]
              return <td key={key}>{typeof value === 'number'
                ? mode === 'uptime' ? formatUptime(value) : value
                : 'Unavailable'}</td>
            })}
          </tr>)}</tbody>
        </table>
      </div>
    </details>
  </>
}
