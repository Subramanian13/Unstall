import type { Schema } from '../api'
import { active, label } from '../format'

export type Job = Schema['WorkspaceJob']
export type Issue = Schema['WorkspaceIssue']
export const actionNames: Record<string, string> = {
  SEND_CLIENT_EMAIL: 'Client reminder', SEND_CANDIDATE_EMAIL: 'Candidate follow-up',
  CREATE_INTERNAL_TASK: 'Recruiter task', CREATE_INTERNAL_NOTE: 'Recruiter note',
  PREPARE_EMAIL_DRAFT: 'Email draft', REQUEST_HUMAN_REVIEW: 'Team review', SCHEDULE_VERIFICATION: 'Follow-up check',
}
export function actionName(kind: string) { return actionNames[kind] ?? label(kind) }

const issueNames: Record<string, string> = {
  client_feedback_delay: 'Client feedback is overdue', interview_scheduling_delay: 'Interview scheduling is delayed',
  missed_recruiter_commitment: 'Recruiter follow-up was missed', candidate_followup_delay: 'Candidate follow-up is overdue',
  offer_approval_delay: 'Offer approval is delayed', requirements_conflict: 'Role requirements need clarification',
  other_operational_blocker: 'Recruitment issue needs attention',
}
export function issueName(category: string, resolved = false) {
  if (resolved) return label(category)
  return issueNames[category] ?? label(category)
}
export function issueState(job: Job, issue: Issue) {
  if (issue.outcome === 'resolved') return { number: 'resolved', text: 'Issue resolved' }
  if (job.execution_status === 'unresolved' && issue.outcome === 'unresolved') return { number: 'unresolved', text: 'Issue remains open' }
  if (job.execution_status === 'unresolved' && issue.outcome === 'insufficient_evidence') return { number: 'insufficient_evidence', text: 'Outcome unconfirmed' }
  return { number: 'pending', text: 'Issue open' }
}
export function needsAttention(job: Job) {
  return job.status === 'open' && job.issues.some(issue => issue.outcome !== 'resolved')
}
export function inProgress(job: Job) {
  return !!job.execution_status && active(job.execution_status, job.execution_reason ?? undefined)
}
export function progress(job: Job) {
  if (job.pending_decisions) return { number: 'pending', text: 'Waiting for approval' }
  switch (job.execution_status) {
    case 'resolved': return job.issues.some(issue => issue.outcome !== 'resolved')
      ? { number: 'unresolved', text: 'Some issues still open' } : { number: 'resolved', text: 'Issue resolved' }
    case 'unresolved': return { number: 'unresolved', text: 'Issue remains open' }
    case 'waiting_for_verification': return { number: 'waiting_for_verification', text: 'Following up' }
    case 'completed': return { number: 'completed', text: 'Actions finished' }
    case 'failed':
    case 'blocked':
    case 'expired': return { number: 'blocked', text: 'Recovery needs attention' }
    case 'cancelled': return { number: 'cancelled', text: 'Recovery cancelled' }
    default: break
  }
  if (inProgress(job)) return { number: 'running', text: 'Recovery in progress' }
  if (job.plan_status === 'ready_for_execution') return { number: 'queued', text: 'Ready to start' }
  if (['rejected', 'expired', 'validation_failed', 'cancelled'].includes(job.plan_status ?? '')) return { number: 'unresolved', text: 'Plan needs review' }
  if (job.issues.length) return { number: 'pending', text: 'Recovery not started' }
  return { number: 'inactive', text: 'No recovery in progress' }
}
export function pipeline(job: Job) {
  if (job.status === 'paused') return { number: 'paused', text: 'Pipeline paused' }
  if (job.status === 'closed') return { number: 'inactive', text: 'Job closed' }
  if (needsAttention(job)) return { number: 'pending', text: 'Needs attention' }
  if (job.health === 'healthy' && job.review_status === 'completed') return { number: 'healthy', text: 'On track' }
  if (job.issues.length && job.issues.every(issue => issue.outcome === 'resolved')) return { number: 'resolved', text: 'Previously flagged issues resolved' }
  if (job.review_status === 'running') return { number: 'running', text: 'Review in progress' }
  if (job.review_status) return { number: 'insufficient_evidence', text: 'More information needed' }
  return { number: 'inactive', text: 'Not reviewed' }
}
export function report(jobs: Job[]) {
  const issues = jobs.flatMap(job => job.issues)
  const categories = new Map<string, number>()
  for (const issue of issues) categories.set(issue.category, (categories.get(issue.category) ?? 0) + 1)
  const resolved = issues.filter(issue => issue.outcome === 'resolved').length
  const unresolved = jobs.reduce((count, job) => count + job.issues.filter(issue => job.execution_status === 'unresolved' && issue.outcome === 'unresolved').length, 0)
  return { issues: issues.length, resolved, unresolved, open: issues.length - resolved - unresolved,
    activeJobs: jobs.filter(job => job.status === 'open').length, attention: jobs.filter(needsAttention).length,
    decisions: jobs.reduce((count, job) => count + job.pending_decisions, 0),
    recoveries: jobs.filter(inProgress).length, categories: [...categories].sort((a,b)=>b[1]-a[1] || a[0].localeCompare(b[0])) }
}
