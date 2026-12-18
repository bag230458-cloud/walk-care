import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, session, useApi } from '../api/client'
import type { Checkin, CheckinAnswer, FamilyElder, Items } from '../api/types'
import { Countdown, Failed, Loading } from '../components/ui'
import { ACTIVITY, ANSWER, SOURCE, time } from '../labels'

const CHOICES: CheckinAnswer[] = ['ok', 'needs_help', 'no_contact']

export default function GuardianApp() {
  const go = useNavigate()
  const { data, error, reload } = useApi<Items<Checkin>>('/checkins', 2000)
  const family = useApi<Items<FamilyElder>>('/me/elders', 60_000)
  const [pick, setPick] = useState<CheckinAnswer | null>(null)
  const [note, setNote] = useState('')
  const [sent, setSent] = useState<CheckinAnswer | null>(null)
  const [fail, setFail] = useState('')
  const checkin = data?.items[0]
  async function send() {
    try {
      await api.post(`/checkins/${checkin!.id}/answer`, { result: pick, note })
      setSent(pick)
      setPick(null)
      setNote('')
      setFail('')
    } catch (e) {
      setFail((e as Error).message)
    }
    reload()
  }
  return (
    <main className="phone">
      <header><strong>보호자</strong><button onClick={() => { session.set(null); go('/login') }}>로그아웃</button></header>
      {!data && (error ? <Failed message={error} retry={reload} /> : <Loading />)}
      {checkin && (
        <>
          <section className="call">
            <p>{time(checkin.sent_at)}에 온 안부 요청</p>
            <h1>{checkin.alias}께 안부를 물어봐 주세요</h1>
            <p>{checkin.message}</p>
            <p>남은 시간 <Countdown checkin={checkin} /></p>
          </section>
          <fieldset className="choices">
            <legend>연락해 보니 어떠셨나요?</legend>
            {CHOICES.map((r) => <button key={r} aria-pressed={pick === r} onClick={() => setPick(r)}>{ANSWER[r]}</button>)}
          </fieldset>
          <label className="memo">복지사에게 남길 말 (선택)
            <textarea rows={3} value={note} onChange={(e) => setNote(e.target.value)} placeholder="예: 요즘 외출을 못 하신다고 해요" />
          </label>
          {fail && <p className="error" role="alert">{fail}</p>}
          <button className="primary big" disabled={!pick} onClick={send}>답 보내기</button>
          <p className="muted">시간 안에 답이 없으면 담당 복지사가 직접 확인합니다.</p>
        </>
      )}
      {data && !checkin && (
        <section className="call calm">
          {sent
            ? <><h1>답을 전했습니다</h1><p>‘{ANSWER[sent]}’로 담당 복지사에게 전달했습니다.{sent !== 'ok' && ' 복지사가 이어서 확인합니다.'}</p></>
            : <><h1>새 안부 요청이 없습니다</h1><p>요청이 오면 이 화면에 바로 나타납니다.</p></>}
          {family.data?.items.map((e) => (
            <p className="activity" key={e.id}>{e.alias} 최근 활동: <b>{ACTIVITY[e.activity]}</b>{e.source === 'replay' && ` (${SOURCE.replay})`}</p>
          ))}
          {!family.data && family.error && <p className="activity">최근 활동을 불러오지 못했습니다.</p>}
        </section>
      )}
    </main>
  )
}
