import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import { FindingList } from './job-detail'
import { Developer } from './workspace'
import { issueState, needsAttention, pipeline, progress, report, type Issue, type Job } from './presentation'

const issue: Issue={id:'feedback',category:'client_feedback_delay',summary:'The client has not sent feedback.',outcome:null,checked_at:null}
const candidate: Job={id:'job-a',title:'Lead Specialist',client:'Glassfern Systems',recruiter:'Noor',recruiter_id:'r1',status:'open',
  last_activity:'2026-12-07T10:00:00Z',updated_at:'2026-12-07T10:00:00Z',identified_at:'2026-12-07T10:00:00Z',
  investigation_id:'review-1',review_status:'completed',reviewed_at:'2026-12-07T10:00:00Z',health:'blocked',issues:[issue],
  plan_id:'plan-1',plan_status:'ready_for_execution',execution_id:null,execution_status:null,execution_reason:null,pending_decisions:0}

test('a job can have independent blockers with distinct outcomes',()=>{
  const job={...candidate,execution_status:'unresolved',issues:[{...issue,outcome:'resolved'},
    {...issue,id:'schedule',category:'interview_scheduling_delay',summary:'The interview still needs a time.',outcome:'unresolved'}]}
  render(<FindingList job={job} evidence={[]}/>)
  expect(screen.getByText('Delayed client feedback')).toBeVisible()
  expect(screen.getByText('Interview scheduling is delayed')).toBeVisible()
  expect(screen.getByText('Issue resolved')).toBeVisible()
  expect(screen.getByText('Issue remains open')).toBeVisible()
  expect(needsAttention(job)).toBe(true)
})

test('partial findings leave uncertainty visible, while healthy reviews remain distinct',()=>{
  const job={...candidate,review_status:'partial',health:'uncertain',issues:[]}
  render(<FindingList job={job} evidence={[]}/>)
  expect(screen.getByText('We need more information to confirm the issue.')).toBeVisible()
  expect(pipeline(job).text).toBe('More information needed')
  expect(pipeline({...job,health:'healthy',review_status:'completed'}).text).toBe('On track')
})

test('actions finishing, awaiting approval and verified outcomes have different wording',()=>{
  expect(progress({...candidate,execution_status:'completed'}).text).toBe('Actions finished')
  expect(progress({...candidate,execution_status:'waiting_for_verification'}).text).toBe('Following up')
  expect(progress({...candidate,pending_decisions:1}).text).toBe('Waiting for approval')
  expect(issueState({...candidate,execution_status:'waiting_for_verification'},{...issue,outcome:'unresolved'}).text).toBe('Issue open')
  expect(issueState({...candidate,execution_status:'unresolved'},{...issue,outcome:'insufficient_evidence'}).text).toBe('Outcome unconfirmed')
})

test('reports count findings separately from jobs and count only verified resolutions',()=>{
  const job={...candidate,issues:[{...issue,outcome:'resolved'},{...issue,id:'second',outcome:null}]}
  const other={...candidate,id:'job-b',status:'paused',issues:[],pending_decisions:1}
  const totals=report([job,other])
  expect(totals).toMatchObject({issues:2,resolved:1,open:1,activeJobs:1,attention:1,decisions:1,unresolved:0})
  expect(totals.categories).toEqual([['client_feedback_delay',2]])
})

test('technical screens remain accessible from a separate developer directory',()=>{
  render(<MemoryRouter><Developer/></MemoryRouter>)
  expect(screen.getByRole('link',{name:/Investigations/})).toHaveAttribute('href','/investigations')
  expect(screen.getByRole('link',{name:/Approval records/})).toHaveAttribute('href','/approvals')
  expect(screen.getByRole('link',{name:/Evaluation Lab/})).toHaveAttribute('href','/evaluation')
})
