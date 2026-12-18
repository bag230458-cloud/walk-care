import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useApi } from '../../api/client'
import type { DongRisk, ElderItem, Items } from '../../api/types'
import { Failed, Loading, ScoreTag } from '../../components/ui'

// 서울 중구 15개 동을 대략의 방향만 맞춰 놓은 배치도 [동, 열, 행]
const TILES: [string, number, number][] = [
  ['중림동', 1, 1], ['소공동', 2, 1], ['명동', 3, 1], ['을지로동', 4, 1], ['광희동', 5, 1], ['신당동', 6, 1], ['황학동', 7, 1],
  ['회현동', 2, 2], ['필동', 4, 2], ['장충동', 5, 2], ['청구동', 6, 2], ['신당5동', 7, 2],
  ['다산동', 5, 3], ['약수동', 6, 3], ['동화동', 7, 3],
]
const tone = (d?: DongRisk) => (!d ? 'empty' : d.high ? 'high' : d.watch ? 'watch' : d.low ? 'low' : 'unscored')

// 좁은 화면에서는 배치도가 옆으로 넘치므로 고른 동이 보이게 민다.
const reveal = (el: HTMLElement | null) => el?.scrollIntoView({ block: 'nearest', inline: 'center' })

export default function RiskMap() {
  const risk = useApi<Items<DongRisk>>('/map/risk', 5000)
  const elders = useApi<Items<ElderItem>>('/elders?region=11140').data
  const [pick, setPick] = useState('신당동')
  if (!risk.data) return risk.error ? <Failed message={risk.error} retry={risk.reload} /> : <Loading />
  const by = new Map(risk.data.items.map((d) => [d.dong, d]))
  const chosen = by.get(pick)
  return (
    <>
      <div className="head"><div><h1>서울 중구 위험도</h1><p>동마다 가장 높은 단계의 색으로 표시합니다. 위치를 단순하게 나타낸 배치도입니다.</p></div></div>
      <div className="cols">
        <section className="wide">
          <div className="scroll"><div className="tiles">
            {TILES.map(([dong, col, row]) => {
              const d = by.get(dong)
              return (
                <button key={dong} className={`tile ${tone(d)}`} style={{ gridColumn: col, gridRow: row }} aria-pressed={pick === dong} ref={dong === pick ? reveal : undefined} onClick={() => setPick(dong)}>
                  <span>{dong}</span><b>{d ? `${d.total}명` : '없음'}</b>
                </button>
              )
            })}
          </div></div>
          <p className="legend"><i className="high" />높음<i className="watch" />주의<i className="low" />낮음<i className="unscored" />점수 없음·수집 확인<i className="empty" />대상자 없음</p>
        </section>
        <section>
          <div className="sec"><h2>{pick}</h2><span className="src">대상자 {chosen?.total ?? 0}명</span></div>
          <ul className="plain">
            {elders?.items.filter((e) => e.dong === pick).map((e) => (
              <li key={e.id}><Link to={`/worker/elders/${e.id}`}>{e.alias}</Link><ScoreTag score={e.care_score} level={e.level} collection={e.collection} /></li>
            ))}
          </ul>
          {!chosen && <p className="muted">이 동에는 참여 대상자가 없습니다.</p>}
        </section>
      </div>
    </>
  )
}
