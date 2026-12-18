// docs/api-db-spec.md의 요청·응답 형식. 필드를 바꾸려면 명세를 먼저 고친다.
export type Role = 'worker' | 'guardian' | 'elder' | 'admin'
export type Level = 'low' | 'watch' | 'high'
export type Trend = 'sudden_drop' | 'gradual_decline' | 'stable' | 'forming'
export type Source = 'slipper' | 'replay'
export type CaseStatus = 'candidate' | 'checking' | 'escalated' | 'consulting' | 'closed'
export type CheckinAnswer = 'ok' | 'needs_help' | 'no_contact'
export type Decision = 'link' | 'monitor' | 'false_alarm' | 'no_need'
export type Items<T> = { items: T[]; next_cursor?: string | null }

export interface Session { token: string; role: Role; user_id: number; elder_id: number | null }

export interface Collection { status: 'ok' | 'stale' | 'none'; last_received_at: string | null }

export interface ElderItem {
  id: number; alias: string; age: number; dong: string
  care_score: number | null; level: Level | null; trend: Trend
  open_case_id: number | null; collection: Collection
}

export interface VirtualService { name: string; status: 'using' | 'ended' | 'unknown' }

export interface ElderDetail extends ElderItem {
  consent: { gait: boolean; guardian_alert: boolean }
  guardian: { relation: string } | null
  virtual_history: VirtualService[]
}

export interface DailyMetric {
  date: string; source: Source; valid: boolean
  steps: number | null; active_min: number | null; still_max_min: number | null; night_still_min: number | null
  stance_diff_pct: number | null; stride_diff_pct: number | null; stride_cv_pct: number | null
  heel_to_ball_ms: number | null
  /** 학습 모델이 낸 걸음새 점수 0~1. 클수록 불안정한 쪽 */
  gait_score: number | null; load_ratio_lr: number | null; stride_length: number | null
  missing_reason: Record<string, string> | null
}
export interface DailyMetrics { items: DailyMetric[]; baseline: { steps: number | null; status: 'forming' | 'ready' }; change_date: string | null }

export interface HourlyMetric { hour: number; steps: number | null }

export interface ScoreComponent { key: 'activity' | 'stability' | 'welfare_gap' | 'environment'; weight: number; points: number; evidence: string }
export interface Score { score: number | null; level: Level | null; computed_at: string; weights_version: string; components: ScoreComponent[]; missing: string[] }

export interface LiveFoot { heel: number[]; ball: number[] }
export interface Live { hz: number; window_s: number; L: LiveFoot | null; R: LiveFoot | null; received_at: string | null }

export interface HeatPoint { x: number; y: number }
export interface Heatmap { dataset: string | null; subject: string | null; hz: number; points: HeatPoint[]; frames: { L: number[]; R: number[] }[] }

export interface Checkin {
  id: number; case_id: number; target: 'guardian' | 'elder'; alias: string; message: string
  sent_at: string; deadline_at: string; answered_at: string | null
  result: CheckinAnswer | 'no_answer' | null; note: string | null
}

export interface ServiceLink {
  source: 'central' | 'local' | 'provider' | 'facility' | 'meal' | 'resource'
  service_id?: string; place_id?: number; name: string; status: 'proposed' | 'applied' | 'linked' | 'rejected'
}
export interface ConsultInput { summary: string; decision: Decision; services: ServiceLink[]; next_action: string; next_date: string | null }
export interface Consult extends ConsultInput { id: number; held_at: string }

export interface Recommendation {
  kind: 'service' | 'place'; source: ServiceLink['source']; service_id?: string; place_id?: number
  name: string; reason?: string; distance_m?: number | null
  /** first: 먼저 제안, check: 확인 뒤 제안, excluded: 이번에는 맞지 않음 */
  group: 'first' | 'check' | 'excluded'; group_reason?: string
  basis?: string; summary?: string; link?: string
  eligibility?: { text: string; status: 'needs_check' } | null
  facility_group?: string; subtype?: string | null
  apply?: string; contact?: string; usage?: 'using' | 'needs_check'
  cited_from: { tool: string; fetched_at: string }
}
export type NeedType = 'mobility' | 'outing' | 'unstable' | 'steady'
export type Fact = 'yes' | 'no' | 'unknown'
export interface Facts { ltc_grade: Fact; lives_alone: Fact; low_income: Fact }
export interface Signal { key: string; label: string; unit: string; before: number | null; after: number | null; worse: boolean }
export interface Classification {
  /** type은 복지사가 바꿀 수 있고, measured는 측정값으로 나눈 결과다. */
  type: NeedType; measured: NeedType; label: string; direction: string; questions: string[]
  safety: boolean; signals: Signal[]; agrees: boolean; rules_version: string
}
export interface AgentRun {
  run_id: number; answer: string; classification: Classification; facts: Facts; recommendations: Recommendation[]; unconfirmed: string[]
  tool_calls: { tool: string; result_count: number }[]
}

export interface CaseItem {
  id: number; elder_id: number; alias: string; age: number; dong: string
  status: CaseStatus; trigger: 'sudden_drop' | 'gradual_decline' | 'threshold' | 'edge_alert' | 'manual'
  score: number | null; level: Level | null; opened_at: string; skipped_guardian: boolean
}
export interface CaseDetail extends CaseItem {
  score_detail: Score; virtual_history: VirtualService[]
  checkins: Checkin[]; consults: Consult[]; last_run: AgentRun | null
}

export interface Today {
  alias: string; steps: number | null; source: Source; missing_reason: string | null
  slipper: { L: boolean; R: boolean; last_received_at: string | null }
  pending_checkin: Checkin | null
}

/** 보호자에게 보이는 연결된 어르신. 걸음 수와 점수는 넣지 않는다. */
export type Activity = 'usual' | 'less' | 'forming' | 'unknown'
export interface FamilyElder { id: number; alias: string; activity: Activity; source: Source | null }

export interface DongRisk { dong: string; total: number; high: number; watch: number; low: number; unscored: number }
