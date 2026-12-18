import { useEffect, useRef, useState } from 'react'
import type { DailyMetrics, Heatmap, HourlyMetric, Live } from '../api/types'
import { day, num } from '../labels'

function useWidth() {
  const ref = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(0)
  useEffect(() => {
    const ro = new ResizeObserver(([e]) => setWidth(Math.floor(e.contentRect.width)))
    ro.observe(ref.current!)
    return () => ro.disconnect()
  }, [])
  return [ref, width] as const
}

/** 일별 걸음. 기록이 없는 날은 0이 아니라 빗금 친 빈칸으로 그린다. */
export function StepsChart({ data }: { data: DailyMetrics }) {
  const [ref, w] = useWidth()
  const [pick, setPick] = useState<number | null>(null)
  const { items, baseline, change_date } = data
  const h = 250, top = 34, bottom = 26
  const max = Math.max(1000, baseline.steps ?? 0, ...items.map((d) => d.steps ?? 0)) * 1.08
  const y = (v: number) => top + (h - top - bottom) * (1 - v / max)
  const slot = w / items.length
  const change = items.findIndex((d) => d.date === change_date)
  const every = w < 520 ? 7 : 3
  const picked = pick == null ? null : items[pick]
  return (
    <div ref={ref} className="chart">
      <p className="readout" aria-live="polite">
        {picked ? `${day(picked.date)} ${picked.steps == null ? '기록 없음' : num(picked.steps, '걸음')}` : '막대를 가리키면 그날의 값을 볼 수 있습니다'}
      </p>
      {w > 0 && (
        <svg width={w} height={h} role="img" aria-label="최근 28일 하루 걸음 수와 개인 기준선" onPointerLeave={() => setPick(null)}>
          <defs>
            <pattern id="gap" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <line x1="0" y1="0" x2="0" y2="6" stroke="var(--line-strong)" strokeWidth="1.5" />
            </pattern>
          </defs>
          {items.map((d, i) => (
            <g key={d.date} onPointerEnter={() => setPick(i)}>
              <rect x={i * slot} y={top} width={slot} height={h - top - bottom} fill="transparent" />
              {d.steps == null
                ? <rect x={i * slot + slot * 0.14} y={top + 24} width={slot * 0.72} height={h - top - bottom - 24} fill="url(#gap)" />
                : <rect x={i * slot + slot * 0.14} y={y(d.steps)} width={slot * 0.72} height={y(0) - y(d.steps)} rx="2"
                    fill={change >= 0 && i >= change ? 'var(--high)' : 'var(--brand)'} opacity={pick == null || pick === i ? 1 : 0.45} />}
              {i % every === 0 && <text x={i * slot + slot / 2} y={h - 8} textAnchor="middle">{+d.date.slice(5, 7)}/{+d.date.slice(8)}</text>}
            </g>
          ))}
          {baseline.steps != null && (
            <>
              <line x1="0" x2={w} y1={y(baseline.steps)} y2={y(baseline.steps)} stroke="var(--ink)" strokeDasharray="4 4" />
              <text x={w} y={y(baseline.steps) - 8} textAnchor="end" className="strong">기준선 {num(baseline.steps, '걸음')}</text>
            </>
          )}
          {change >= 0 && (
            <text x={Math.min(change * slot, w - 96)} y={y(items[change].steps ?? (baseline.steps ?? max) / 2) - 22} className="strong" fill="var(--high)">변화 판정 {+change_date!.slice(5, 7)}/{+change_date!.slice(8)}</text>
          )}
        </svg>
      )}
    </div>
  )
}

export function HourChart({ items }: { items: HourlyMetric[] }) {
  if (items.every((d) => d.steps == null)) return <p className="muted">기록이 없습니다. 0걸음으로 채우지 않습니다.</p>
  const max = Math.max(1, ...items.map((d) => d.steps ?? 0))
  return (
    <div className="hours" role="img" aria-label="시간대별 걸음 수">
      {items.map((d) => (
        <div key={d.hour} title={`${d.hour}시 ${num(d.steps, '걸음')}`}>
          <i style={{ height: `${((d.steps ?? 0) / max) * 100}%` }} />
          {d.hour % 6 === 0 && <span>{d.hour}시</span>}
        </div>
      ))}
    </div>
  )
}

export function LiveChart({ live }: { live: Live }) {
  const [ref, w] = useWidth()
  const h = 92
  const line = (v: number[]) => v.map((n, i) => `${i ? 'L' : 'M'}${((i / (v.length - 1)) * w).toFixed(1)} ${(h - 4 - (n / 4095) * (h - 8)).toFixed(1)}`).join('')
  return (
    <div ref={ref} className="live">
      {([['왼발', live.L], ['오른발', live.R]] as const).map(([name, foot]) => (
        <figure key={name}>
          <figcaption>{name}</figcaption>
          {foot && w > 0
            ? <svg width={w} height={h} role="img" aria-label={`${name} 뒤꿈치와 발볼 하중`}>
                <path d={line(foot.heel)} fill="none" stroke="var(--brand)" strokeWidth="2.200" />
                <path d={line(foot.ball)} fill="none" stroke="var(--high)" strokeWidth="2.200" strokeDasharray="5 3" />
              </svg>
            : !foot && <p className="muted">받은 값이 없습니다.</p>}
        </figure>
      ))}
      <p className="key"><span className="k1">뒤꿈치</span><span className="k2">엄지 쪽 발볼</span></p>
    </div>
  )
}

const FOOT = 'M64 4c17 0 27 15 27 36 0 17-5 30-4 46 1 18 4 34-1 56-4 20-15 34-30 34s-27-13-28-34c-1-18 2-30-3-46C20 80 11 66 13 46 16 20 42 4 64 4Z'

export function PressureReplay({ data }: { data: Heatmap }) {
  const [frame, setFrame] = useState(4)
  const [playing, setPlaying] = useState(() => !matchMedia('(prefers-reduced-motion: reduce)').matches)
  useEffect(() => {
    if (!playing) return
    const t = setInterval(() => setFrame((f) => (f + 1) % data.frames.length), 1000 / data.hz)
    return () => clearInterval(t)
  }, [playing, data])
  const f = data.frames[frame]
  const foot = (values: number[], side: 'L' | 'R') => (
    <svg viewBox="0 0 100 180" role="img" aria-label={side === 'L' ? '왼발 압력' : '오른발 압력'}>
      <clipPath id={`foot${side}`}><path d={FOOT} /></clipPath>
      <g transform={side === 'R' ? 'translate(100 0) scale(-1 1)' : undefined}>
        <path d={FOOT} fill="var(--soft)" stroke="var(--line-strong)" />
        <g clipPath={`url(#foot${side})`}>
          {data.points.map((p, i) => (
            <g key={i} opacity={values[i]}>
              <circle cx={p.x * 94 + 10} cy={p.y * 172 + 4} r="17" fill="#ffb27a" opacity=".55" />
              <circle cx={p.x * 94 + 10} cy={p.y * 172 + 4} r="10" fill="#c2410c" opacity=".8" />
            </g>
          ))}
        </g>
      </g>
    </svg>
  )
  return (
    <div className="pressure">
      <div className="feet">{foot(f.L, 'L')}{foot(f.R, 'R')}</div>
      <div className="player">
        <button onClick={() => setPlaying(!playing)}>{playing ? '멈춤' : '재생'}</button>
        <input type="range" aria-label="재생 위치" min="0" max={data.frames.length - 1} value={frame} onChange={(e) => { setPlaying(false); setFrame(+e.target.value) }} />
      </div>
    </div>
  )
}
