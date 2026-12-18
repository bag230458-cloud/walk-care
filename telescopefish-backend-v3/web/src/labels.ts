import type { Activity, CaseItem, CaseStatus, CheckinAnswer, Collection, Decision, Level, Source, Trend, VirtualService } from './api/types'

export const LEVEL: Record<Level, string> = { high: '높음', watch: '주의', low: '낮음' }
export const TREND: Record<Trend, string> = { sudden_drop: '급락', gradual_decline: '점진 하락', stable: '변화 없음', forming: '기준선 형성 중' }
export const TRIGGER: Record<CaseItem['trigger'], string> = {
  sudden_drop: '보행 급락', gradual_decline: '보행 점진 하락', threshold: '점수 기준 초과', edge_alert: '슬리퍼 무동작 신호', manual: '직접 등록',
}
export const STATUS: Record<CaseStatus, string> = {
  candidate: '발굴 후보', checking: '안부 확인 중', escalated: '복지사 확인 필요', consulting: '상담 중', closed: '종결',
}
export const ANSWER: Record<CheckinAnswer | 'no_answer', string> = {
  ok: '괜찮으세요', needs_help: '도움이 필요해요', no_contact: '연락이 안 돼요', no_answer: '마감까지 응답 없음',
}
export const DECISION: Record<Decision, string> = { link: '서비스 연계', monitor: '관찰 유지', false_alarm: '오탐', no_need: '필요 없음' }
export const SOURCE: Record<Source, string> = { slipper: '슬리퍼 실측', replay: '공개 데이터 재생' }
export const COLLECTION: Record<Collection['status'], string> = { ok: '수신 중', stale: '수신 끊김', none: '기기 없음' }
export const ACTIVITY: Record<Activity, string> = { usual: '평소와 비슷함', less: '평소보다 줄어듦', forming: '평소 활동을 파악하는 중', unknown: '최근 기록 없음' }
export const USAGE: Record<VirtualService['status'], string> = { using: '이용 중', ended: '종료', unknown: '확인 필요' }
export const COMPONENT = { activity: '활동 변화', stability: '보행 안정성', welfare_gap: '복지 공백', environment: '한파·폭염' }

export const num = (v: number | null | undefined, unit = '') => (v == null ? '미확인' : `${v.toLocaleString('ko-KR')}${unit}`)
export const time = (iso: string) => iso.slice(11, 16)
export const day = (iso: string) => `${+iso.slice(5, 7)}월 ${+iso.slice(8, 10)}일`
export function ago(iso: string | null) {
  if (!iso) return '기록 없음'
  const min = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60e3))
  return min < 1 ? '방금' : min < 60 ? `${min}분 전` : min < 1440 ? `${Math.floor(min / 60)}시간 전` : `${Math.floor(min / 1440)}일 전`
}
