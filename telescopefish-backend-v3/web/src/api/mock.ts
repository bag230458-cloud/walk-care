// 서버가 준비되기 전 화면 개발용 예시 데이터. 모두 가상 대상자이며 실제 측정값이 아니다.
// localStorage에 저장하므로 복지사·보호자·어르신 화면을 서로 다른 탭에서 이어서 볼 수 있다.
import type {
  AgentRun, CaseDetail, CaseItem, CaseStatus, Checkin, Consult, DailyMetric, DailyMetrics, ElderDetail, ElderItem,
  Facts, FamilyElder, Heatmap, Live, NeedType, Score, Session, VirtualService,
} from './types'
import { classify, match } from './matching'

const DB_KEY = 'gait-mock-db-2'
const DEADLINE_MIN = 2

const kst = (d: Date) => new Date(d.getTime() + 9 * 3600e3).toISOString().slice(0, 19) + '+09:00'
const now = () => kst(new Date())
const minutesAgo = (m: number) => kst(new Date(Date.now() - m * 60e3))
const dayAgo = (n: number) => kst(new Date(Date.now() - n * 86400e3)).slice(0, 10)

type MockElder = ElderItem & { support: VirtualService[]; guardian: string | null }
type MockCase = {
  id: number; elder_id: number; status: CaseStatus; trigger: CaseItem['trigger']; opened_at: string
  skipped_guardian: boolean; consults: Consult[]; ran: boolean; facts?: Facts; need_type?: NeedType | null
}
type Db = { cases: MockCase[]; checkins: Checkin[]; seq: number }

const elders: MockElder[] = (
  [
    [1, '어르신 A', 78, '신당동', 82, 'high', 'sudden_drop', 12, 'ok', 0, '자녀', [['경로식당 급식 지원', 'using']]],
    [2, '어르신 B', 81, '황학동', 73, 'watch', 'sudden_drop', 13, 'ok', 0, '자녀', [['급식·돌봄 지원 이용 여부', 'unknown']]],
    [3, '어르신 C', 84, '약수동', 58, 'low', 'stable', null, 'stale', 190, '배우자', []],
    [4, '어르신 D', 75, '다산동', 61, 'watch', 'gradual_decline', 14, 'ok', 1, null, [['노인맞춤돌봄서비스', 'using']]],
    [5, '어르신 E', 79, '중림동', 34, 'low', 'stable', null, 'ok', 2, '자녀', []],
    [6, '어르신 F', 72, '필동', 22, 'low', 'stable', null, 'ok', 0, '형제', []],
    [7, '어르신 G', 77, '청구동', null, null, 'forming', null, 'ok', 1, '자녀', []],
    [8, '어르신 H', 83, '회현동', 41, 'low', 'stable', null, 'ok', 3, null, []],
  ] as const
).map(([id, alias, age, dong, care_score, level, trend, open_case_id, status, ago, guardian, support]) => ({
  id, alias, age, dong, care_score, level, trend, open_case_id,
  collection: { status, last_received_at: minutesAgo(ago) },
  guardian, support: support.map(([name, s]) => ({ name, status: s })),
}))

const seed = (): Db => ({
  seq: 100,
  checkins: [],
  cases: [
    { id: 12, elder_id: 1, status: 'escalated', trigger: 'sudden_drop', opened_at: minutesAgo(14), skipped_guardian: true, consults: [], ran: false },
    { id: 13, elder_id: 2, status: 'candidate', trigger: 'sudden_drop', opened_at: minutesAgo(6), skipped_guardian: false, consults: [], ran: false },
    {
      id: 14, elder_id: 4, status: 'consulting', trigger: 'gradual_decline', opened_at: minutesAgo(60 * 26), skipped_guardian: true, ran: false,
      consults: [{
        id: 51, held_at: minutesAgo(60 * 20), summary: '추워서 외출을 줄였다고 하심. 식사와 잠은 평소와 같음.', decision: 'monitor',
        services: [], next_action: '다음 주 전화로 다시 확인', next_date: dayAgo(-4),
      }],
    },
  ],
})

function load(): Db {
  const raw = localStorage.getItem(DB_KEY)
  const db = raw ? (JSON.parse(raw) as Db) : seed()
  // 마감이 지난 안부 요청은 no_answer로 닫고 복지사에게 넘긴다.
  for (const c of db.checkins) {
    if (!c.result && new Date(c.deadline_at).getTime() < Date.now()) {
      c.result = 'no_answer'
      const target = db.cases.find((x) => x.id === c.case_id)
      if (target?.status === 'checking') target.status = 'escalated'
    }
  }
  save(db)
  return db
}
const save = (db: Db) => localStorage.setItem(DB_KEY, JSON.stringify(db))
export const resetMock = () => save(seed())

const STEPS: Record<number, (number | null)[]> = {
  1: [4310, 4120, 4405, 4050, null, 4230, 4180, 4360, 3990, 4275, 4140, 4420, 4200, 4090, 2480, 2110, 1890, 1720, 1650, null, 1540, 1700, 1480, 1630, 1590, 1420, 1680, 1840],
  2: [3820, 3650, 3910, 3700, 3580, 3760, null, 3690, 3840, 3610, 3730, 3880, 3640, 3700, 2260, 1940, 1710, 1560, 1480, 1390, 1510, null, 1450, 1360, 1470, 1420, 1530, 1490],
  4: [3900, 3840, 3880, 3760, 3800, 3700, 3650, 3690, 3560, 3600, 3480, 3510, 3400, 3350, 3380, 3260, 3200, 3240, 3100, 3140, 3020, 2980, 3010, 2900, 2860, 2890, 2800, 2760],
}
const CHANGE_DAY: Record<number, number> = { 1: 12, 2: 12, 4: 8 }
const BASE: Record<number, number> = { 1: 4200, 2: 3700, 4: 3700 }

function daily(id: number): DailyMetrics {
  const base = BASE[id] ?? 2600 + id * 180
  const forming = id === 7
  const steps = STEPS[id] ?? Array.from({ length: 28 }, (_, i) =>
    (forming && i < 24) || (id === 3 && i > 26) || (i * 7 + id) % 23 === 5 ? null : Math.round(base * (1 + 0.07 * Math.sin(i * 2.3 + id))))
  const drop = id === 1 || id === 2
  const items = steps.map((s, i): DailyMetric => ({
    date: dayAgo(28 - i), source: 'slipper', valid: s !== null, steps: s,
    active_min: s && Math.round(s / 35), still_max_min: s && (drop && i > 13 ? 210 : 95), night_still_min: s && 380,
    stance_diff_pct: s && (drop && i > 13 ? 7.4 : 3.2), stride_diff_pct: s && (drop && i > 13 ? 3.1 : 1.9),
    stride_cv_pct: s && (drop && i > 13 ? 4.8 : 3.1), heel_to_ball_ms: s && (drop && i > 13 ? 142 : 118),
    gait_score: s && (drop && i > 13 ? 0.62 : 0.31), load_ratio_lr: null, stride_length: null,
    missing_reason: s === null ? { all: 'no_data' } : { load_ratio_lr: 'saturated', stride_length: 'unverified' },
  }))
  return {
    items, baseline: { steps: forming ? null : base, status: forming ? 'forming' : 'ready' },
    change_date: CHANGE_DAY[id] ? dayAgo(CHANGE_DAY[id]) : null,
  }
}

function hourly(id: number) {
  const shape = [0, 0, 0, 0, 0, 1, 4, 9, 11, 8, 10, 12, 9, 6, 5, 7, 6, 4, 3, 2, 2, 1, 0, 0]
  const last = daily(id).items.at(-1)?.steps
  const sum = shape.reduce((a, b) => a + b, 0)
  return { items: shape.map((v, hour) => ({ hour, steps: last == null ? null : Math.round((last * v) / sum) })) }
}

function scoreOf(id: number): Score {
  const e = elders.find((x) => x.id === id)!
  const points: Record<number, [number, number, number, number]> = {
    1: [36, 11, 27, 8], 2: [36, 11, 18, 8], 3: [18, 8, 24, 8], 4: [27, 8, 18, 8], 5: [6, 5, 15, 8], 6: [3, 2, 9, 8], 8: [9, 6, 18, 8],
  }
  const p = points[id]
  const drop = id === 1 || id === 2
  const evidence = [
    drop ? '최근 14일 걸음 수가 기준선 대비 60% 감소' : id === 4 ? '4주 동안 걸음 수가 조금씩 줄어듦' : '평소 범위 안',
    drop ? '좌우 접지 시간 차이가 기준선보다 커짐' : '기준선과 큰 차이 없음',
    id === 1 ? '이용 중인 급식 지원 외 이동 지원 서비스 없음' : id === 2 ? '기존 지원 이용 여부를 확인하지 못함' : '가상 이력 기준',
    '한파주의보 발효 중',
  ]
  const keys = ['activity', 'stability', 'welfare_gap', 'environment'] as const
  const weights = [40, 20, 30, 10]
  return {
    score: e.care_score, level: e.level, computed_at: now(), weights_version: 'demo-1',
    components: p ? keys.map((key, i) => ({ key, weight: weights[i], points: p[i], evidence: evidence[i] })) : [],
    missing: ['stride_length'],
  }
}

function live(id: number): Live {
  const ok = elders.find((e) => e.id === id)?.collection.status === 'ok'
  if (!ok) return { hz: 50, window_s: 10, L: null, R: null, received_at: null }
  const t0 = Date.now() / 1000
  const wave = (shift: number, at: number, width: number, peak: number) =>
    Array.from({ length: 200 }, (_, i) => {
      const phase = (((t0 - 10 + i / 20) / 1.3 + shift) % 1 + 1) % 1
      return Math.round(60 + peak * Math.exp(-(((phase - at) / width) ** 2)))
    })
  return {
    hz: 20, window_s: 10, received_at: now(),
    L: { heel: wave(0, 0.2, 0.1, 2500), ball: wave(0, 0.42, 0.11, 2100) },
    R: { heel: wave(0.5, 0.2, 0.09, 2250), ball: wave(0.5, 0.4, 0.1, 1900) },
  }
}

function heatmap(): Heatmap {
  // 왼발 기준 0~1 좌표(x는 안쪽이 1, y는 발끝이 0)
  const points = [
    [.72, .07], [.5, .09], [.35, .13], [.24, .18], [.7, .25], [.52, .25], [.36, .28], [.22, .33],
    [.62, .38], [.42, .41], [.25, .46], [.3, .57], [.24, .66], [.42, .7], [.36, .81], [.56, .81], [.36, .91], [.56, .91],
  ].map(([x, y]) => ({ x, y }))
  const foot = (phase: number) =>
    points.map((p) => {
      if (phase > 0.62) return 0
      const front = 0.95 - (phase / 0.62) * 0.85
      const inner = p.y > 0.4 && p.y < 0.72 ? 0.45 : 1
      return +(inner * Math.exp(-(((p.y - front) / 0.2) ** 2))).toFixed(2)
    })
  return {
    dataset: null, subject: null, hz: 20, points,
    frames: Array.from({ length: 26 }, (_, i) => ({ L: foot(i / 26), R: foot((i / 26 + 0.5) % 1) })),
  }
}

const FACTS: Record<number, Facts> = {
  12: { ltc_grade: 'unknown', lives_alone: 'yes', low_income: 'yes' },
  13: { ltc_grade: 'unknown', lives_alone: 'unknown', low_income: 'unknown' },
  14: { ltc_grade: 'no', lives_alone: 'yes', low_income: 'yes' },
}
const ANSWER: Record<number, string> = {
  12: '경로식당 급식을 이용 중이지만 최근 2주 동안 걷기가 불안정해지고 걸음이 크게 줄었습니다. 식당까지 오가기 어려운지 묻고, 집에서 받을 수 있는 지원을 먼저 확인해 보세요.',
  13: '걷기가 불안정해지고 걸음이 크게 줄었지만, 지금 받고 있는 지원을 확인하지 못했습니다. 새로 권하기 전에 급식과 돌봄 서비스를 이용 중인지 먼저 물어보세요.',
  14: '걸음새는 평소와 같은데 걸음이 4주 동안 조금씩 줄었습니다. 노인맞춤돌봄서비스는 이미 이용 중이니, 밖에서 사람을 만날 기회를 함께 찾아보세요.',
}

function agentRun(c: MockCase): AgentRun {
  const classification = classify(daily(c.elder_id), c.need_type ?? null)
  const facts = c.facts ?? FACTS[c.id]
  const recommendations = match(classification, facts, elders.find((e) => e.id === c.elder_id)!.support)
  const count = (kind: string) => recommendations.filter((r) => r.kind === kind).length
  return {
    run_id: 29 + c.id, classification, facts, recommendations,
    answer: classification.type === classification.measured ? ANSWER[c.id] : `복지사가 방향을 '${classification.direction}'(으)로 바꿨습니다. 측정값은 그대로 두고 후보만 다시 골랐습니다.`,
    unconfirmed: [...(c.id === 13 ? ['기존 지원 이용 여부'] : []), '소득 기준 충족 여부', '시설별 주소와 거리', '식사 배달 가능 기관 (중구 급식소 자료에 운영 중인 곳 없음)'],
    tool_calls: [
      { tool: 'search_welfare_services', result_count: count('service') },
      { tool: 'get_service_detail', result_count: recommendations.filter((r) => r.eligibility).length },
      { tool: 'search_nearby_places', result_count: count('place') },
    ],
  }
}

class MockError extends Error {
  code = 'NOT_FOUND'
}

export async function mockRequest(method: string, fullPath: string, body: any, me: Session | null): Promise<unknown> {
  await new Promise((r) => setTimeout(r, 80))
  const [path] = fullPath.split('?')
  const query = new URLSearchParams(fullPath.split('?')[1])
  const db = load()
  const is = (m: string, pattern: RegExp) => (method === m ? path.match(pattern) : null)
  const elder = (id: number) => {
    const e = elders.find((x) => x.id === id)
    if (!e) throw new MockError('대상자를 찾을 수 없습니다.')
    return e
  }
  const elderItem = ({ support: _s, guardian: _g, ...e }: MockElder): ElderItem => ({
    ...e, open_case_id: db.cases.find((c) => c.elder_id === e.id && c.status !== 'closed')?.id ?? null,
  })
  const caseItem = (c: MockCase): CaseItem => {
    const e = elder(c.elder_id)
    return {
      id: c.id, elder_id: e.id, alias: e.alias, age: e.age, dong: e.dong, status: c.status, trigger: c.trigger,
      score: e.care_score, level: e.level, opened_at: c.opened_at, skipped_guardian: c.skipped_guardian,
    }
  }
  const findCase = (id: string) => {
    const c = db.cases.find((x) => x.id === Number(id))
    if (!c) throw new MockError('케이스를 찾을 수 없습니다.')
    return c
  }
  const pending = () =>
    db.checkins.filter((c) => !c.result && c.target === me?.role && findCase(String(c.case_id)).elder_id === me?.elder_id)
  let m: RegExpMatchArray | null

  if (is('POST', /^\/auth\/login$/)) {
    const role = (['guardian', 'elder', 'admin'].find((r) => String(body.username).startsWith(r)) ?? 'worker') as Session['role']
    return { token: 'mock', role, user_id: 1, elder_id: role === 'guardian' || role === 'elder' ? 2 : null }
  }
  if (is('POST', /^\/demo\/scenario\//)) return resetMock(), { ok: true }
  if (is('GET', /^\/elders$/))
    return { items: elders.map(elderItem).sort((a, b) => (b.care_score ?? -1) - (a.care_score ?? -1)), next_cursor: null }
  if ((m = is('GET', /^\/elders\/(\d+)$/))) {
    const e = elder(+m[1])
    const detail: ElderDetail = {
      ...elderItem(e), consent: { gait: true, guardian_alert: !!e.guardian },
      guardian: e.guardian ? { relation: e.guardian } : null, virtual_history: e.support,
    }
    return detail
  }
  if ((m = is('GET', /^\/elders\/(\d+)\/metrics\/daily$/))) return daily(+m[1])
  if ((m = is('GET', /^\/elders\/(\d+)\/metrics\/hourly$/))) return hourly(+m[1])
  if ((m = is('GET', /^\/elders\/(\d+)\/score$/))) return scoreOf(+m[1])
  if ((m = is('GET', /^\/elders\/(\d+)\/live$/))) return live(+m[1])
  if (is('GET', /^\/elders\/\d+\/heatmap$/)) return heatmap()

  if (is('GET', /^\/map\/risk$/)) {
    const dongs = new Map<string, ElderItem[]>()
    for (const e of elders) dongs.set(e.dong, [...(dongs.get(e.dong) ?? []), e])
    return {
      items: [...dongs].map(([dong, list]) => ({
        dong, total: list.length,
        high: list.filter((e) => e.level === 'high' && e.collection.status === 'ok').length,
        watch: list.filter((e) => e.level === 'watch' && e.collection.status === 'ok').length,
        low: list.filter((e) => e.level === 'low' && e.collection.status === 'ok').length,
        unscored: list.filter((e) => !e.level || e.collection.status !== 'ok').length,
      })),
    }
  }

  if (is('GET', /^\/cases$/)) {
    const status = query.get('status')
    return { items: db.cases.filter((c) => !status || c.status === status).map(caseItem), next_cursor: null }
  }
  if ((m = is('GET', /^\/cases\/(\d+)$/))) {
    const c = findCase(m[1])
    const detail: CaseDetail = {
      ...caseItem(c), score_detail: scoreOf(c.elder_id), virtual_history: elder(c.elder_id).support,
      checkins: db.checkins.filter((x) => x.case_id === c.id), consults: c.consults, last_run: c.ran ? agentRun(c) : null,
    }
    return detail
  }
  if ((m = is('PATCH', /^\/cases\/(\d+)$/))) {
    const c = findCase(m[1])
    if (body.status) c.status = body.status
    if (body.facts) c.facts = { ...(c.facts ?? FACTS[c.id]), ...body.facts }
    if ('need_type' in body) c.need_type = body.need_type
    save(db)
    return caseItem(c)
  }
  if ((m = is('POST', /^\/cases\/(\d+)\/checkins$/))) {
    const c = findCase(m[1])
    const checkin: Checkin = {
      id: ++db.seq, case_id: c.id, target: body.target, alias: elder(c.elder_id).alias, message: '최근 보행 활동량이 줄었습니다.',
      sent_at: now(), deadline_at: kst(new Date(Date.now() + (body.deadline_min ?? DEADLINE_MIN) * 60e3)), answered_at: null, result: null, note: null,
    }
    db.checkins.push(checkin)
    if (c.status !== 'consulting') c.status = 'checking'
    save(db)
    return { id: checkin.id, status: 'sent', deadline_at: checkin.deadline_at }
  }
  if ((m = is('POST', /^\/cases\/(\d+)\/consults$/))) {
    const c = findCase(m[1])
    const consult: Consult = { ...body, id: ++db.seq, held_at: now() }
    c.consults.unshift(consult)
    c.status = body.decision === 'false_alarm' || body.decision === 'no_need' ? 'closed' : 'consulting'
    save(db)
    return consult
  }
  if (is('POST', /^\/agent\/ask$/)) {
    await new Promise((r) => setTimeout(r, 900))
    const fresh = load()
    const target = fresh.cases.find((c) => c.id === body.case_id)!
    target.ran = true
    save(fresh)
    return agentRun(target)
  }

  if (is('GET', /^\/checkins$/)) return { items: pending() }
  if ((m = is('POST', /^\/checkins\/(\d+)\/answer$/))) {
    const checkin = db.checkins.find((c) => c.id === Number(m![1]))
    if (!checkin) throw new MockError('안부 요청을 찾을 수 없습니다.')
    if (checkin.result) throw Object.assign(new MockError('이미 마감된 요청입니다.'), { code: 'CONFLICT' })
    Object.assign(checkin, { result: body.result, note: body.note || null, answered_at: now() })
    const c = findCase(String(checkin.case_id))
    if (body.result !== 'ok' && c.status === 'checking') c.status = 'escalated'
    save(db)
    return checkin
  }
  if (is('GET', /^\/me\/elders$/)) {
    const e = elder(me?.elder_id ?? 2)
    const activity = e.collection.status !== 'ok' ? 'unknown' : e.trend === 'forming' ? 'forming' : e.trend === 'stable' ? 'usual' : 'less'
    const item: FamilyElder = { id: e.id, alias: e.alias, activity, source: activity === 'unknown' ? null : 'slipper' }
    return { items: [item] }
  }
  if (is('GET', /^\/me\/today$/)) {
    const e = elder(me?.elder_id ?? 2)
    const last = daily(e.id).items.at(-1)!
    return {
      alias: e.alias, steps: last.steps, source: 'slipper', missing_reason: null,
      slipper: { L: true, R: true, last_received_at: minutesAgo(0) }, pending_checkin: pending()[0] ?? null,
    }
  }

  throw new MockError(`예시 데이터에 없는 경로입니다: ${method} ${path}`)
}
