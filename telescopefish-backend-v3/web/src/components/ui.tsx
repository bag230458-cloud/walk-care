import { useEffect, useState } from 'react'
import type { CaseStatus, Checkin, Collection, Level } from '../api/types'
import { LEVEL, STATUS } from '../labels'

/** 수신이 끊기면 점수보다 수집 상태를 먼저 보여 준다. */
export function ScoreTag({ score, level, collection }: { score: number | null; level: Level | null; collection?: Collection }) {
  if (collection && collection.status !== 'ok') return <span className="tag dashed">수집 상태 확인 필요</span>
  if (score == null || !level) return <span className="tag dashed">기준선 형성 중</span>
  return (
    <span className={`score ${level}`}>
      <b>{score}</b> {LEVEL[level]}
    </span>
  )
}

export const StatusTag = ({ status }: { status: CaseStatus }) => <span className={`tag st-${status}`}>{STATUS[status]}</span>

export const Failed = ({ message, retry }: { message: string; retry: () => void }) => (
  <div className="notice" role="alert">
    <p>{message}</p>
    <button onClick={retry}>다시 불러오기</button>
  </div>
)

export const Loading = () => <p className="muted pad">불러오는 중</p>

export function Countdown({ checkin }: { checkin: Checkin }) {
  const [left, setLeft] = useState(0)
  useEffect(() => {
    const tick = () => setLeft(Math.max(0, Math.round((new Date(checkin.deadline_at).getTime() - Date.now()) / 1000)))
    tick()
    const t = setInterval(tick, 1000)
    return () => clearInterval(t)
  }, [checkin.deadline_at])
  return <b className="count">{Math.floor(left / 60)}분 {String(left % 60).padStart(2, '0')}초</b>
}

export function Slipper({ on, side }: { on: boolean; side: '왼발' | '오른발' }) {
  return (
    <div className={`slipper ${on ? 'on' : ''}`}>
      <svg viewBox="0 0 60 120" aria-hidden="true" style={side === '오른발' ? { transform: 'scaleX(-1)' } : undefined}>
        <path className="sole" d="M34 4c15 0 22 15 21 34-1 14-5 20-5 34 0 24-5 44-21 44S9 98 10 78c1-13-5-22-5-40C5 18 17 4 34 4Z" />
        <path className="strap" d="M5 40c0-14 8-27 20-32 18-4 30 10 30 30 0 8-1 14-2 19-16-8-32-8-46 0-1-5-2-10-2-17Z" />
      </svg>
      <span>{side}</span>
      <b>{on ? '연결됨' : '연결 안 됨'}</b>
    </div>
  )
}
