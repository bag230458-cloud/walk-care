import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, session, useApi } from '../api/client'
import type { CheckinAnswer, Today } from '../api/types'
import { Failed, Loading, Slipper } from '../components/ui'

const CHOICES: [CheckinAnswer, string][] = [['ok', '괜찮아요'], ['needs_help', '도움이 필요해요']]

export default function ElderApp() {
  const go = useNavigate()
  const { data: t, error, reload } = useApi<Today>('/me/today', 2000)
  const [thanks, setThanks] = useState(false)
  const [fail, setFail] = useState('')
  async function answer(result: CheckinAnswer) {
    try {
      await api.post(`/checkins/${t!.pending_checkin!.id}/answer`, { result, note: '' })
      setThanks(true)
      setFail('')
    } catch (e) {
      setFail((e as Error).message)
    }
    reload()
  }
  if (!t) return <main className="phone elder">{error ? <Failed message={error} retry={reload} /> : <Loading />}</main>

  return (
    <main className="phone elder">
      <header><strong>{t.alias}</strong><button onClick={() => { session.set(null); go('/login') }}>로그아웃</button></header>
      {t.pending_checkin ? (
        <section className="call">
          <h1>요즘 괜찮으세요?</h1>
          <p>걸음이 조금 줄어서 여쭤봐요.</p>
          <div className="choices">{CHOICES.map(([r, label]) => <button key={r} onClick={() => answer(r)}>{label}</button>)}</div>
          {fail && <p className="error" role="alert">{fail}</p>}
        </section>
      ) : thanks && <section className="call calm"><h1>답해 주셔서 고마워요</h1><p>복지사에게 전했어요.</p></section>}
      <section className="today">
        <h2>오늘 걸음</h2>
        {t.steps == null ? <p className="none">아직 기록이 없어요</p> : <p className="steps"><b>{t.steps.toLocaleString('ko-KR')}</b>걸음</p>}
      </section>
      <section>
        <h2>슬리퍼</h2>
        <div className="pair"><Slipper side="왼발" on={t.slipper.L} /><Slipper side="오른발" on={t.slipper.R} /></div>
      </section>
    </main>
  )
}
