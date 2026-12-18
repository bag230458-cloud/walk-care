import { Link, useParams } from 'react-router-dom'
import { useApi } from '../../api/client'
import type { DailyMetrics, ElderDetail as Elder, Heatmap, HourlyMetric, Items, Live, Score } from '../../api/types'
import { HourChart, LiveChart, PressureReplay, StepsChart } from '../../components/charts'
import { Failed, Loading, ScoreTag } from '../../components/ui'
import { ago, COLLECTION, COMPONENT, num, SOURCE, TREND, USAGE } from '../../labels'

export function ScoreParts({ score }: { score: Score }) {
  return (
    <ul className="parts">
      {score.components.map((c) => (
        <li key={c.key}>
          <span>{COMPONENT[c.key]}</span><b>{c.points}<small>/{c.weight}</small></b>
          <i><em style={{ width: `${(c.points / c.weight) * 100}%` }} /></i>
          <p>{c.evidence}</p>
        </li>
      ))}
    </ul>
  )
}

export default function ElderDetail() {
  const { id } = useParams()
  const elder = useApi<Elder>(`/elders/${id}`, 5000)
  const daily = useApi<DailyMetrics>(`/elders/${id}/metrics/daily`).data
  const hourly = useApi<Items<HourlyMetric>>(`/elders/${id}/metrics/hourly`).data
  const score = useApi<Score>(`/elders/${id}/score`).data
  const live = useApi<Live>(`/elders/${id}/live`, 1000).data
  const heat = useApi<Heatmap>(`/elders/${id}/heatmap`).data
  const e = elder.data
  if (!e) return elder.error ? <Failed message={elder.error} retry={elder.reload} /> : <Loading />
  const last = daily?.items.filter((d) => d.valid).at(-1)
  const usual = daily?.items.find((d) => d.valid)
  const stale = e.collection.status !== 'ok'
  return (
    <>
      <div className="head">
        <div>
          <Link className="back" to="/worker/elders">대상자 목록</Link>
          <h1>{e.alias}</h1>
          <p>{e.age}세 · {e.dong} · 보호자 {e.guardian ? e.guardian.relation : '없음'} · {COLLECTION[e.collection.status]}, {ago(e.collection.last_received_at)}</p>
        </div>
        {e.open_case_id && <Link className="btn primary" to={`/worker/cases/${e.open_case_id}`}>케이스 열기</Link>}
      </div>
      {stale && <div className="notice"><p><b>슬리퍼 수신이 끊겼습니다.</b> 걸음이 줄어든 것이 아니라 기록이 없는 상태일 수 있습니다. 기기와 안부를 먼저 확인하세요.</p></div>}

      <div className="cols">
        <section className="wide">
          <div className="sec"><h2>하루 걸음 수</h2><span className="src">{SOURCE.slipper}</span></div>
          {daily ? <StepsChart data={daily} /> : <Loading />}
          <p className="note">빗금은 기록이 없는 날입니다. 보행 변화: {TREND[e.trend]}</p>
        </section>
        <section>
          <div className="sec"><h2>돌봄 필요도</h2><ScoreTag score={e.care_score} level={e.level} collection={e.collection} /></div>
          {score?.components.length
            ? <><ScoreParts score={score} /><p className="note">{stale ? '수신이 끊기기 전 자료로 계산한 값입니다. ' : ''}시연용 가중치입니다. 보폭은 계산에서 빠졌습니다.</p></>
            : <p className="muted">유효한 기록이 5일 이상 쌓이면 개인 기준선을 만들고 점수를 계산합니다.</p>}
        </section>
      </div>

      <section>
        <div className="sec"><h2>걸음의 균형</h2><span className="src">{SOURCE.slipper}에서 계산</span></div>
        <dl className="figures">
          {([
            ['좌우 접지 시간 차이', last?.stance_diff_pct, usual?.stance_diff_pct, '%'],
            ['좌우 걸음 시간 차이', last?.stride_diff_pct, usual?.stride_diff_pct, '%'],
            ['걸음 시간 변동', last?.stride_cv_pct, usual?.stride_cv_pct, '%'],
            ['뒤꿈치에서 발볼까지', last?.heel_to_ball_ms, usual?.heel_to_ball_ms, 'ms'],
          ] as const).map(([name, v, before, unit]) => (
            <div key={name}><dt>{name}</dt><dd>{num(v, unit)}</dd><dd>4주 전 {num(before, unit)}</dd></div>
          ))}
          <div className="unknown"><dt>좌우 하중 비율</dt><dd>숨김</dd><dd>센서가 최대치에 닿아 비교할 수 없음</dd></div>
          <div className="unknown"><dt>보폭</dt><dd>미확인</dd><dd>현재 센서로 검증할 수 없음</dd></div>
        </dl>
      </section>

      <div className="cols even">
        <section>
          <div className="sec"><h2>지금 들어오는 하중</h2><span className="src">{SOURCE.slipper} · 최근 10초</span></div>
          {live ? <LiveChart live={live} /> : <Loading />}
        </section>
        <section>
          <div className="sec"><h2>발바닥 압력 재생</h2><span className="src">{SOURCE.replay}</span></div>
          {heat ? <PressureReplay data={heat} /> : <Loading />}
          <p className="note">{e.alias}의 기록이 아닙니다. {heat?.dataset ? `공개 인솔 기록(${heat.dataset}, ${heat.subject})입니다.` : '지금은 모양만 보여 주는 예시이며, 공개 인솔 기록을 연결하면 바뀝니다.'}</p>
        </section>
      </div>

      <div className="cols even">
        <section>
          <div className="sec"><h2>시간대별 활동</h2><span className="src">마지막 기록일</span></div>
          {hourly ? <HourChart items={hourly.items} /> : <Loading />}
        </section>
        <section>
          <div className="sec"><h2>이용 중인 지원</h2><span className="src">시연용 가상 이력</span></div>
          <Support list={e.virtual_history} />
        </section>
      </div>
    </>
  )
}

export function Support({ list }: { list: Elder['virtual_history'] }) {
  if (!list.length) return <p className="muted">등록된 이력이 없습니다. 상담에서 이용 여부를 확인하세요.</p>
  return <ul className="support">{list.map((s) => <li key={s.name}>{s.name}<span className={`tag ${s.status === 'using' ? 'on' : 'dashed'}`}>{USAGE[s.status]}</span></li>)}</ul>
}
