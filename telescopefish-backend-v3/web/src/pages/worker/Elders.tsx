import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useApi } from '../../api/client'
import type { ElderItem, Items } from '../../api/types'
import { Failed, Loading, ScoreTag } from '../../components/ui'
import { ago, COLLECTION, TREND } from '../../labels'

const FILTERS: [string, (e: ElderItem) => boolean][] = [
  ['전체', () => true],
  ['발굴 후보', (e) => e.collection.status === 'ok' && (e.level === 'high' || e.level === 'watch')],
  ['수집 확인', (e) => e.collection.status !== 'ok'],
]

export default function Elders() {
  const { data, error, reload } = useApi<Items<ElderItem>>('/elders?sort=care_score&region=11140', 5000)
  const [filter, setFilter] = useState(0)
  const [q, setQ] = useState('')
  if (!data) return error ? <Failed message={error} retry={reload} /> : <Loading />
  const list = data.items.filter((e) => FILTERS[filter][1](e) && `${e.alias} ${e.dong}`.includes(q.trim()))
  const first = data.items.filter(FILTERS[1][1])
  return (
    <>
      <div className="head">
        <div>
          <h1>먼저 연락할 분 {first.length}명</h1>
          <p>돌봄 필요도가 높은 순서입니다. 점수는 진단이 아니라 확인 순서를 정하는 참고값입니다.</p>
        </div>
      </div>
      <div className="toolbar">
        <div className="seg" role="group" aria-label="목록 거르기">
          {FILTERS.map(([name, fn], i) => (
            <button key={name} aria-pressed={i === filter} onClick={() => setFilter(i)}>{name} {data.items.filter(fn).length}</button>
          ))}
        </div>
        <input type="search" aria-label="가명이나 동으로 찾기" placeholder="가명이나 동으로 찾기" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <table className="list">
        <thead>
          <tr><th scope="col">대상자</th><th scope="col">돌봄 필요도</th><th scope="col">보행 변화</th><th scope="col">마지막 수신</th><th scope="col"><span className="sr">할 일</span></th></tr>
        </thead>
        <tbody>
          {list.map((e) => (
            <tr key={e.id}>
              <th scope="row"><Link to={`/worker/elders/${e.id}`}>{e.alias}</Link><span>{e.age}세 · {e.dong}</span></th>
              <td><ScoreTag score={e.care_score} level={e.level} collection={e.collection} /></td>
              <td className={e.trend === 'sudden_drop' ? 'bad' : e.trend === 'stable' ? 'muted' : ''}>{TREND[e.trend]}</td>
              <td>{COLLECTION[e.collection.status]}<span>{ago(e.collection.last_received_at)}</span></td>
              <td>{e.open_case_id ? <Link className="btn" to={`/worker/cases/${e.open_case_id}`}>케이스 열기</Link> : null}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {!list.length && <p className="muted pad">조건에 맞는 대상자가 없습니다.</p>}
    </>
  )
}
