import { NavLink, Outlet, useNavigate } from 'react-router-dom'
import { api, session, USE_MOCK, useApi } from '../../api/client'
import type { CaseItem, Items } from '../../api/types'

export default function WorkerLayout() {
  const go = useNavigate()
  const { data } = useApi<Items<CaseItem>>('/cases', 3000)
  const waiting = data?.items.filter((c) => c.status === 'escalated' || c.status === 'candidate').length
  return (
    <div className="worker">
      <header className="side">
        <strong className="brand"><img src="/icon.svg" alt="" width="30" height="30" />걸음으로 잇는 돌봄</strong>
        <nav aria-label="주 메뉴">
          <NavLink to="/worker/elders">대상자</NavLink>
          <NavLink to="/worker/cases">케이스{waiting ? <b aria-label={`확인할 케이스 ${waiting}건`}>{waiting}</b> : null}</NavLink>
          <NavLink to="/worker/map">위험도 지도</NavLink>
        </nav>
        <div className="side-foot">
          <p>서울 중구 담당 복지사</p>
          {USE_MOCK && <button onClick={async () => { await api.post('/demo/scenario/A'); location.reload() }}>시연 초기화</button>}
          <button onClick={() => { session.set(null); go('/login') }}>로그아웃</button>
        </div>
      </header>
      <main className="work">
        {USE_MOCK && <p className="mockline">예시 데이터로 표시 중입니다. 모두 가상 대상자이며 실제 측정값이 아닙니다.</p>}
        <Outlet />
      </main>
    </div>
  )
}
