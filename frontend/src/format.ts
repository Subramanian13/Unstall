import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'
export function cn(...inputs: ClassValue[]) { return twMerge(clsx(inputs)) }

const names: Record<string, string> = {
  ready_for_execution: 'Ready to execute', waiting_for_verification: 'Verification pending',
  awaiting_approval: 'Awaiting approval', insufficient_evidence: 'Insufficient evidence',
  requires_reinvestigation: 'Needs a fresh investigation', requires_human_review: 'Needs human review',
  client_feedback_delay: 'Delayed client feedback', interview_scheduling_delay: 'Interview scheduling delay',
  missed_recruiter_commitment: 'Missed recruiter commitment', offer_approval_delay: 'Offer approval delay',
  candidate_followup_delay: 'Delayed candidate follow-up', no_confirmed_blocker: 'No confirmed blocker',
  create_internal_task: 'Create internal task', create_internal_note: 'Create internal note',
  send_client_email: 'Simulate client email', send_candidate_email: 'Simulate candidate email',
  prepare_email_draft: 'Prepare local email draft', simulated_only: 'Simulated delivery',
  simulated_delivery: 'Simulated delivery', partially_completed: 'Partially completed',
  current_job_or_sources_changed: 'The job or its source records changed', ok: 'Succeeded',
}
export function label(value: string) {
  return names[value.toLowerCase()] ?? value.toLowerCase().replace(/_/g, ' ').replace(/^./, letter => letter.toUpperCase())
}
export function date(value?: string | null, full = false) {
  if (!value) return '—'
  return new Intl.DateTimeFormat('en', { month: 'short', day: 'numeric', ...(full ? { year: 'numeric' } : {}),
    hour: 'numeric', minute: '2-digit', timeZone: 'UTC', timeZoneName: 'short' }).format(new Date(value))
}
export function money(value?: number | null) { return value == null ? 'Unavailable' : '$' + value.toFixed(4) }
export function percent(value?: number) { return value === undefined ? '—' : new Intl.NumberFormat('en', { style: 'percent', maximumFractionDigits: 1 }).format(value) }
export function short(value: string) { return value.slice(0, 8) }
export function display(value: unknown) { return typeof value === 'string' ? value : JSON.stringify(value, null, 2) ?? '—' }

const green = new Set(['resolved', 'succeeded', 'completed', 'healthy', 'approved', 'consumed', 'supported', 'simulated_only', 'allowed'])
const red = new Set(['blocked', 'failed', 'rejected', 'denied', 'contradicted', 'validation_failed', 'contradictory'])
const amber = new Set(['awaiting_approval', 'waiting_for_approval', 'pending', 'high', 'unresolved', 'partial', 'partially_completed', 'insufficient_evidence', 'partially_supported', 'uncertain', 'requires_human_review', 'approval_required'])
const blue = new Set(['running', 'queued', 'ready_for_execution', 'waiting_for_verification', 'waiting_for_dependency', 'preflight_running', 'executing', 'retry_scheduled', 'published'])
export function tone(status: string) { return green.has(status) ? 'green' : red.has(status) ? 'red' : amber.has(status) ? 'amber' : blue.has(status) ? 'blue' : 'gray' }
export function active(status: string, reason?: string) {
  return ['queued','running','waiting_for_approval','waiting_for_dependency','waiting_for_verification'].includes(status)
    || (status === 'partially_completed' && reason !== 'some_actions_could_not_finish')
}
