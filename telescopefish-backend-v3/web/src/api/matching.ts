// 예시 데이터용 매칭. 규칙은 data/service-matching.json에 있고, 서버도 같은 파일로 같은 결과를 내야 한다.
import rules from '../../../data/service-matching.json'
import gaitModel from '../../../ml/gait_model.json'
import samples from '../../../data/public-samples.json'
import type { Classification, DailyMetrics, Facts, NeedType, Recommendation, VirtualService } from './types'

const T = rules.thresholds
const median = (v: (number | null)[]) => {
  const s = v.filter((x): x is number => x != null).sort((a, b) => a - b)
  return s.length ? s[s.length >> 1] : null
}

/** 최근 7유효일의 중앙값을 평소 값과 비교한다. 예시 자료에는 MAD가 없어 변화율만 본다. */
export function classify({ items, baseline }: DailyMetrics, chosen: NeedType | null): Classification {
  const valid = items.filter((d) => d.valid)
  const compare = (key: 'steps' | 'stance_diff_pct' | 'stride_cv_pct' | 'heel_to_ball_ms' | 'still_max_min', label: string, unit: string) => {
    const before = key === 'steps' ? baseline.steps : median(valid.slice(0, 14).map((d) => d[key]))
    const after = median(valid.slice(-T.recent_days).map((d) => d[key]))
    const change = before && after != null ? ((after - before) / before) * 100 : 0
    const worse = key === 'steps' ? change <= -T.min_change_pct
      : key === 'still_max_min' ? change >= T.still_change_pct && (after ?? 0) >= T.still_min : change >= T.min_change_pct
    return { key, label, unit, before, after, worse }
  }
  const gait = [
    compare('stance_diff_pct', '좌우 발이 닿는 시간 차이', '%'),
    compare('stride_cv_pct', '걸음 간격의 들쭉날쭉함', '%'),
    compare('heel_to_ball_ms', '뒤꿈치에서 발볼까지 걸린 시간', 'ms'),
  ]
  const steps = compare('steps', '하루 걸음 수', '걸음')
  const still = compare('still_max_min', '가장 오래 움직이지 않은 시간', '분')
  const pct = (v: number | null) => v == null ? null : Math.round(v * 100)
  const score = median(valid.slice(-T.recent_days).map((d) => d.gait_score))
  const unstable = score != null && score >= gaitModel.threshold
  const model = { key: 'gait_score', label: '걸음새 점수 (학습 모델)', unit: '점', before: pct(median(valid.slice(0, 14).map((d) => d.gait_score))), after: pct(score), worse: unstable }
  // 모델과 본인 기준선 비교가 어긋나면 복지사에게 알린다.
  const agrees = unstable === (gait.filter((g) => g.worse).length >= T.unstable_metrics)
  const measured = (Object.keys(rules.types) as NeedType[]).find((k) => rules.types[k].activity_down === steps.worse && rules.types[k].unstable === unstable)!
  const type = chosen ?? measured
  const { label, direction, questions } = rules.types[type]
  return { type, measured, label, direction, questions, safety: still.worse, signals: [steps, model, ...gait, still], agrees, rules_version: rules.version }
}

const REASON: Record<string, Record<string, string>> = {
  ltc_grade: { unknown: '장기요양등급 확인 필요', yes: '장기요양등급이 있어 함께 이용할 수 없음', no: '장기요양등급이 없음. 필요하면 등급 신청부터 안내' },
  lives_alone: { unknown: '혼자 사시는지 확인 필요', no: '함께 사는 가족이 있어 기본 대상이 아님' },
  low_income: { unknown: '기초연금·수급 여부 확인 필요', no: '소득 기준이 맞는지 동 주민센터 확인 필요' },
  worker_judgement: { unknown: '상담 뒤 복지사가 판단' },
}

export function match(c: Classification, facts: Facts, history: VirtualService[]): Recommendation[] {
  const at = samples.fetched_at
  const judge = (requires: Record<string, string>): Pick<Recommendation, 'group' | 'group_reason'> => {
    const state = Object.entries(requires).map(([k, want]) => ({ k, want, have: (facts as unknown as Record<string, string>)[k] ?? 'unknown' }))
    const no = state.find((s) => s.have !== 'unknown' && s.have !== s.want)
    // 소득은 '아니요'라고 답해도 다른 기준이 있을 수 있어 빼지 않고 확인으로 남긴다.
    if (no && no.k !== 'low_income') return { group: 'excluded', group_reason: REASON[no.k][no.have] }
    const open = state.filter((s) => s.have !== s.want)
    return open.length ? { group: 'check', group_reason: open.map((s) => REASON[s.k][s.have]).join(', ') } : { group: 'first' }
  }
  const { services, facilities } = rules.types[c.type]
  const ids = [...new Set([...(c.safety ? rules.safety_services : []), ...services])]
  const using = (name: string) => history.some((h) => h.status === 'using' && h.name === name)
  const fromServices = ids.map((id): Recommendation => {
    const rule = rules.services[id as keyof typeof rules.services]
    const s = samples.services[id as keyof typeof samples.services]
    return {
      kind: 'service', source: s.source as 'central' | 'local', service_id: id, name: s.name, reason: rule.why, basis: rule.basis, link: s.link,
      eligibility: s.target ? { text: s.target, status: 'needs_check' } : null, summary: s.summary, contact: s.contact ?? undefined, apply: s.apply ?? undefined,
      ...(using(s.name) ? { group: 'excluded' as const, group_reason: '이미 이용 중', usage: 'using' as const } : { ...judge(rule.requires), usage: 'needs_check' as const }),
      cited_from: { tool: s.target ? 'get_service_detail' : 'search_welfare_services', fetched_at: at },
    }
  })
  const fromFacilities = facilities.flatMap((g) => samples.facilities.filter((f) => f.group === g)).map((f): Recommendation => ({
    kind: 'place', source: 'facility', place_id: f.id, name: f.name, facility_group: f.group, subtype: f.subtype, distance_m: null,
    ...judge((rules.facility_requires as Record<string, Record<string, string>>)[f.group] ?? {}),
    cited_from: { tool: 'search_nearby_places', fetched_at: at },
  }))
  return [...fromServices, ...fromFacilities]
}
