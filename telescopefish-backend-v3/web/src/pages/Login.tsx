import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, session, USE_MOCK } from '../api/client'
import type { Session } from '../api/types'

const DEMO = [['worker', '복지사 웹'], ['guardian', '보호자 앱'], ['elder', '어르신 앱']] as const

export default function Login() {
  const go = useNavigate()
  const [error, setError] = useState('')
  async function login(username: string, password: string) {
    try {
      session.set(await api.post<Session>('/auth/login', { username, password }))
      go('/')
    } catch (e) {
      setError((e as Error).message)
    }
  }
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const f = new FormData(e.currentTarget)
    login(String(f.get('username')), String(f.get('password')))
  }
  return (
    <main className="login">
      <section className="login-art">
        <svg viewBox="0 0 520 420" aria-hidden="true">
          {[[40, 300, 0], [128, 214, 1], [216, 236, 0], [304, 140, 1], [392, 158, 0], [470, 60, 1]].map(([x, y, r], i) => (
            <g key={i} transform={`translate(${x} ${y}) rotate(38) scale(${r ? -0.62 : 0.62} .62)`} opacity={0.35 + i * 0.13}>
              <path d="M34 4c15 0 22 15 21 34-1 14-5 20-5 34 0 24-5 44-21 44S9 98 10 78c1-13-5-22-5-40C5 18 17 4 34 4Z" fill="#fff" />
              <path d="M5 40c0-14 8-27 20-32 18-4 30 10 30 30 0 8-1 14-2 19-16-8-32-8-46 0-1-5-2-10-2-17Z" fill="#ffb27a" />
            </g>
          ))}
        </svg>
        <h1>걸음으로 잇는 돌봄</h1>
        <p>평소와 달라진 걸음을 먼저 보고, 안부를 묻고, 필요한 지원으로 잇습니다.</p>
      </section>
      <section className="login-form">
        <form onSubmit={submit}>
          <h2>로그인</h2>
          <label>아이디<input name="username" autoComplete="username" required /></label>
          <label>비밀번호<input name="password" type="password" autoComplete="current-password" required /></label>
          {error && <p className="error" role="alert">{error}</p>}
          <button className="primary">로그인</button>
        </form>
        {USE_MOCK && (
          <div className="demo">
            <p>예시 데이터로 바로 열기</p>
            {DEMO.map(([name, label]) => <button key={name} onClick={() => login(name, '')}>{label}</button>)}
          </div>
        )}
      </section>
    </main>
  )
}
