import { useState, type FormEvent } from 'react'
import { Link, NavLink, useParams } from 'react-router-dom'
import { api, useApi } from '../../api/client'
import type { AgentRun, CaseDetail, CaseItem, Decision, Fact, Facts, Items, NeedType, Recommendation, ServiceLink } from '../../api/types'
import { Countdown, Failed, Loading, ScoreTag, StatusTag } from '../../components/ui'
import { ago, ANSWER, day, DECISION, num, TRIGGER, time } from '../../labels'
import { ScoreParts, Support } from './ElderDetail'

const ORDER = ['escalated', 'candidate', 'checking', 'consulting', 'closed']
const TOOL: Record<string, string> = {
  search_welfare_services: '복지서비스 검색', get_service_detail: '서비스 상세 조회', search_nearby_places: '인근 기관 검색',
}
const recKey = (r: Recommendation) => r.service_id ?? `place-${r.place_id}`

export default function Cases() {
  const { data, error, reload } = useApi<Items<CaseItem>>('/cases', 3000)
  const { id } = useParams()
  if (!data) return error ? <Failed message={error} retry={reload} /> : <Loading />
  const list = [...data.items].sort((a, b) => ORDER.indexOf(a.status) - ORDER.indexOf(b.status))
  const current = id ?? list[0]?.id
  return (
    <div className="cases">
      <nav className="queue" aria-label="케이스 목록">
        <h1>케이스 {list.length}건</h1>
        {list.map((c) => (
          <NavLink key={c.id} to={`/worker/cases/${c.id}`} className={String(c.id) === String(current) ? 'active' : ''}>
            <b>{c.alias}</b><StatusTag status={c.status} /><span>{TRIGGER[c.trigger]} · {ago(c.opened_at)}</span>
          </NavLink>
        ))}
      </nav>
      {current ? <Detail key={current} id={Number(current)} onChange={reload} /> : <p className="muted pad">열린 케이스가 없습니다.</p>}
    </div>
  )
}

function Detail({ id, onChange }: { id: number; onChange: () => void }) {
  const { data: c, error, reload } = useApi<CaseDetail>(`/cases/${id}`, 2000)
  const [busy, setBusy] = useState('')
  const [fail, setFail] = useState('')
  const [picked, setPicked] = useState<string[] | null>(null)
  if (!c) return error ? <Failed message={error} retry={reload} /> : <Loading />

  async function run(name: string, action: () => Promise<unknown>) {
    setBusy(name)
    setFail('')
    try {
      await action()
      reload()
      onChange()
    } catch (e) {
      setFail((e as Error).message)
    } finally {
      setBusy('')
    }
  }
  const checkin = c.checkins.at(-1)
  const agent = c.last_run
  const chosen = (picked ?? agent?.recommendations.filter((r) => r.kind === 'service' && r.group === 'first').map(recKey) ?? [])
    .filter((key) => agent?.recommendations.some((r) => recKey(r) === key && r.group !== 'excluded'))
  const toggle = (key: string) => setPicked(chosen.includes(key) ? chosen.filter((k) => k !== key) : [...chosen, key])
  const ask = (target: 'guardian' | 'elder') => run('checkin', () => api.post(`/cases/${id}/checkins`, { target, deadline_min: 2 }))

  return (
    <article className="case">
      <div className="head">
        <div>
          <h1>{c.alias}</h1>
          <p>{c.age}세 · {c.dong} · <Link to={`/worker/elders/${c.elder_id}`}>보행 기록 보기</Link></p>
        </div>
        <StatusTag status={c.status} />
      </div>
      {fail && <p className="error" role="alert">{fail}</p>}

      <section>
        <div className="sec"><h2>왜 연락해야 하나요</h2><ScoreTag score={c.score} level={c.level} /></div>
        <ScoreParts score={c.score_detail} />
        <h3>이용 중인 지원 <span className="src">시연용 가상 이력</span></h3>
        <Support list={c.virtual_history} />
      </section>

      <section>
        <div className="sec"><h2>안부 확인</h2></div>
        {c.skipped_guardian && !checkin && (
          <p>{c.level === 'high' ? '돌봄 필요도가 높아 보호자 확인을 거치지 않고 바로 넘어왔습니다.' : '등록된 보호자가 없어 바로 넘어왔습니다.'}</p>
        )}
        {checkin && (
          <div className={`answer ${checkin.result ?? 'wait'}`}>
            <p><b>{checkin.target === 'guardian' ? '보호자' : '어르신'}</b>에게 {time(checkin.sent_at)}에 요청</p>
            {checkin.result
              ? <><strong>{ANSWER[checkin.result]}</strong>{checkin.note && <q>{checkin.note}</q>}</>
              : <p>답을 기다리는 중입니다. 남은 시간 <Countdown checkin={checkin} /></p>}
          </div>
        )}
        {c.status !== 'closed' && (!checkin || checkin.result) && (
          <div className="row">
            {!(c.skipped_guardian && c.level !== 'high') && <button className={c.status === 'candidate' ? 'primary' : ''} disabled={!!busy} onClick={() => ask('guardian')}>보호자에게 안부 요청</button>}
            <button disabled={!!busy} onClick={() => ask('elder')}>어르신에게 안부 요청</button>
          </div>
        )}
      </section>

      <section>
        <div className="sec"><h2>맞춤 지원 찾기</h2>{agent && <button disabled={!!busy} onClick={() => run('agent', () => api.post('/agent/ask', { case_id: id }))}>다시 찾기</button>}</div>
        {busy === 'agent' && <p className="muted" role="status">공공데이터에서 서비스와 인근 기관을 찾고 있습니다.</p>}
        {!agent && busy !== 'agent' && (
          <>
            <p>슬리퍼로 잰 변화를 나누고, 그에 맞는 복지서비스와 중구 시설을 찾습니다. 이름과 연락처는 보내지 않습니다.</p>
            <button className="primary" disabled={!!busy} onClick={() => run('agent', () => api.post('/agent/ask', { case_id: id }))}>지원 찾기</button>
          </>
        )}
        {agent && busy !== 'agent' && <Agent run={agent} chosen={chosen} toggle={toggle} locked={!!busy || c.status === 'closed'}
          change={(body) => run('match', () => api.patch(`/cases/${id}`, body)).then(() => setPicked(null))} />}
      </section>

      {c.status !== 'closed' && <ConsultForm c={c} agent={agent} chosen={chosen} busy={!!busy} save={(body) => run('consult', () => api.post(`/cases/${id}/consults`, body))} />}

      <section>
        <div className="sec"><h2>상담과 연계 이력</h2></div>
        {c.consults.length ? (
          <ul className="history">
            {c.consults.map((h) => (
              <li key={h.id}>
                <b>{day(h.held_at)} {time(h.held_at)} · {DECISION[h.decision]}</b>
                <p>{h.summary}</p>
                {h.services.length > 0 && <p>연계 제안: {h.services.map((s) => s.name).join(', ')}</p>}
                {h.next_action && <p>다음 할 일: {h.next_action}{h.next_date && ` (${day(h.next_date)})`}</p>}
              </li>
            ))}
          </ul>
        ) : <p className="muted">아직 저장한 상담이 없습니다.</p>}
      </section>
    </article>
  )
}

/** 세로는 활동량, 가로는 걸음새. 누르면 복지사가 방향을 바꿀 수 있다. */
const MAP: { type: NeedType; when: string; go: string }[] = [
  { type: 'steady', when: '걸음 그대로, 걸음새 그대로', go: '지켜보기' },
  { type: 'unstable', when: '걸음 그대로, 걸음새 불안정', go: '건강 확인과 넘어짐 예방' },
  { type: 'outing', when: '걸음 줄어듦, 걸음새 그대로', go: '밖에서 사람을 만나는 지원' },
  { type: 'mobility', when: '걸음 줄어듦, 걸음새 불안정', go: '집으로 찾아가는 지원' },
]
const FACTS: { key: keyof Facts; question: string; why: string }[] = [
  { key: 'ltc_grade', question: '장기요양등급이 있나요?', why: '있으면 재가급여, 없으면 노인맞춤돌봄서비스로 갈립니다' },
  { key: 'lives_alone', question: '혼자 사시나요?', why: '응급안전안심서비스의 기본 대상인지 봅니다' },
  { key: 'low_income', question: '기초연금이나 기초생활수급을 받으시나요?', why: '노인맞춤돌봄서비스의 소득 기준입니다' },
]
const FACT: [Fact, string][] = [['yes', '예'], ['no', '아니요'], ['unknown', '모름']]

function Agent({ run, chosen, toggle, change, locked }: {
  run: AgentRun; chosen: string[]; toggle: (key: string) => void; change: (body: object) => void; locked: boolean
}) {
  const k = run.classification
  const services = run.recommendations.filter((r) => r.kind === 'service')
  const places = run.recommendations.filter((r) => r.kind === 'place')
  const pick = (r: Recommendation) => <input type="checkbox" aria-label={`${r.name} 고르기`} disabled={locked} checked={chosen.includes(recKey(r))} onChange={() => toggle(recKey(r))} />
  const card = (r: Recommendation) => (
    <li key={recKey(r)}>
      <label>{pick(r)}<b>{r.name}</b>{r.group === 'check' && <span className="tag dashed">{r.group_reason}</span>}</label>
      <p>{r.reason}. {r.basis}.</p>
      {r.eligibility && <p>지원 대상: “{r.eligibility.text}”</p>}
      <p>문의 {r.contact ?? '확인 필요'}{r.apply && ` · 신청 ${r.apply}`} · <a href={r.link} target="_blank" rel="noreferrer">복지로에서 원문 보기</a></p>
      <small>근거 {r.service_id} · {TOOL[r.cited_from.tool]} · {day(r.cited_from.fetched_at)} 조회{!r.eligibility && ' · 지원 대상 원문 미수집'}</small>
    </li>
  )
  const first = services.filter((r) => r.group === 'first')
  const check = services.filter((r) => r.group === 'check')
  const excluded = services.filter((r) => r.group === 'excluded')
  const groups = [...new Set(places.map((p) => p.facility_group!))]
  return (
    <>
      <h3 className="found">{k.label}</h3>
      <p>{run.answer}</p>
      {k.safety && <p className="warn"><b>안전부터 확인하세요.</b> 오래 움직이지 않은 시간이 크게 늘었습니다.</p>}
      <div className="why">
        <div>
          <h4>슬리퍼로 잰 변화</h4>
          <table className="signals">
            <thead><tr><th scope="col"><span className="sr">지표</span></th><th scope="col">평소</th><th scope="col">최근 7일</th></tr></thead>
            <tbody>
              {k.signals.map((s) => (
                <tr key={s.key} className={s.worse ? 'worse' : ''}>
                  <th scope="row">{s.label}</th><td>{num(s.before, s.unit)}</td><td>{num(s.after, s.unit)}<span>{s.worse ? '변화 큼' : '비슷함'}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="note">걸음새 점수는 공개 보행 기록 152명으로 학습한 모델이 냅니다. 잘못 잡을 수 있으니 나머지 변화와 함께 보세요.{!k.agrees && ' 이번에는 모델과 평소 비교의 결과가 서로 다릅니다.'}</p>
        </div>
        <div>
          <h4>그래서 먼저 볼 지원</h4>
          <div className="quad" role="group" aria-label="지원 방향">
            {MAP.map((m) => (
              <button key={m.type} disabled={locked} aria-pressed={m.type === k.type} onClick={() => change({ need_type: m.type === k.measured ? null : m.type })}>
                <b>{m.go}</b><span>{m.when}</span>{m.type === k.measured && <em>측정 결과</em>}
              </button>
            ))}
          </div>
          <p className="note">상황이 다르면 눌러서 바꾸세요. 측정값은 바뀌지 않습니다.</p>
        </div>
      </div>

      <h4>세 가지를 확인하면 후보가 좁혀집니다</h4>
      <ul className="facts">
        {FACTS.map((f) => (
          <li key={f.key}>
            <p><b>{f.question}</b><span>{f.why}</span></p>
            <div className="seg" role="group" aria-label={f.question}>
              {FACT.map(([v, label]) => <button key={v} disabled={locked} aria-pressed={run.facts[f.key] === v} onClick={() => change({ facts: { [f.key]: v } })}>{label}</button>)}
            </div>
          </li>
        ))}
      </ul>

      {services.length === 0 && <p className="muted pad">새로 제안할 서비스가 없습니다. 다음 측정까지 지켜보세요.</p>}
      {first.length > 0 && <><h4>먼저 제안 {first.length}</h4><ul className="recs">{first.map(card)}</ul></>}
      {check.length > 0 && <><h4>확인한 뒤 제안 {check.length}</h4><ul className="recs">{check.map(card)}</ul></>}
      {excluded.length > 0 && (
        <details>
          <summary>이번에는 맞지 않는 서비스 {excluded.length}</summary>
          <ul className="plain">{excluded.map((r) => <li key={recKey(r)}><b>{r.name}</b><span>{r.group_reason}</span></li>)}</ul>
        </details>
      )}

      {groups.length > 0 && (
        <>
          <h4>중구에서 연락할 수 있는 곳</h4>
          {groups.map((g) => {
            const list = places.filter((p) => p.facility_group === g)
            return (
              <details key={g} open={list[0].group === 'first' && list.length <= 3}>
                <summary>{g} {list.length}곳{list[0].group !== 'first' && <span>{list[0].group_reason}</span>}</summary>
                {list[0].group !== 'excluded' && (
                  <ul className="places">{list.map((p) => <li key={p.place_id}><label>{pick(p)}{p.name}</label>{p.subtype && <span>{p.subtype}</span>}</li>)}</ul>
                )}
              </details>
            )
          })}
          <p className="note">추천 순위가 아닙니다. 방문요양·주야간보호는 이름에 적힌 곳만 표시했고, 주소와 거리는 아직 받지 못했습니다.</p>
        </>
      )}
      <h4>상담 때 여쭤볼 말</h4>
      <ul className="ask">{k.questions.map((q) => <li key={q}>{q}</li>)}</ul>
      <p className="note"><b>확인 필요:</b> {run.unconfirmed.join(', ')}</p>
      <p className="note">보행 변화는 확인할 단서이며 진단이 아닙니다. 이용 자격은 복지사와 기관이 확인합니다.</p>
    </>
  )
}

function ConsultForm({ c, agent, chosen, busy, save }: {
  c: CaseDetail; agent: AgentRun | null; chosen: string[]; busy: boolean; save: (body: object) => Promise<void>
}) {
  const [decision, setDecision] = useState<Decision>('link')
  const services: ServiceLink[] = decision !== 'link' ? [] : (agent?.recommendations ?? [])
    .filter((r) => chosen.includes(recKey(r)))
    .map((r) => ({ source: r.source, name: r.name, status: 'proposed', ...(r.service_id ? { service_id: r.service_id } : { place_id: r.place_id }) }))
  const note = c.checkins.at(-1)?.note
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const form = e.currentTarget
    const f = new FormData(form)
    await save({ summary: f.get('summary'), decision, services, next_action: f.get('next_action'), next_date: f.get('next_date') || null })
    form.reset()
  }
  return (
    <section>
      <div className="sec"><h2>상담 기록</h2></div>
      <form className="consult" onSubmit={submit}>
        <label>상담 내용
          <textarea key={note ?? ''} name="summary" rows={3} required defaultValue={note ? `보호자 응답: ${note}` : ''} placeholder="식당까지 오시는 길이 불편해지셨는지 물어보세요" />
        </label>
        <fieldset>
          <legend>결과</legend>
          <div className="seg">
            {(Object.keys(DECISION) as Decision[]).map((d) => <button type="button" key={d} aria-pressed={d === decision} onClick={() => setDecision(d)}>{DECISION[d]}</button>)}
          </div>
        </fieldset>
        {decision === 'link' && (
          <p className="picked">{services.length ? <>함께 저장할 지원: <b>{services.map((s) => s.name).join(', ')}</b></> : '위에서 지원을 찾아 고르면 여기에 자동으로 채워집니다.'}</p>
        )}
        <div className="two">
          <label>다음 할 일<input name="next_action" defaultValue="신청 서류 안내 전화" /></label>
          <label>다시 연락할 날<input name="next_date" type="date" /></label>
        </div>
        <button className="primary" disabled={busy}>상담 기록 저장</button>
      </form>
    </section>
  )
}
