import { fireEvent, render, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import { ChatAttachment } from './cards'
import { Landing, QUESTIONS } from './chat'

test('starter cards submit the actual natural-language prompt',()=>{
  const send=vi.fn()
  render(<Landing send={send} disabled={false}/>)
  expect(screen.getByRole('heading',{name:'How can I help with your recruitment pipeline?'})).toBeVisible()
  for (const [question] of QUESTIONS) fireEvent.click(screen.getByRole('button',{name:new RegExp(question.slice(0,-1))}))
  expect(send.mock.calls.map(([message])=>message)).toEqual(QUESTIONS.map(([question])=>question))
})

test('assistant renders an actual job reference with its reported issue',()=>{
  render(<MemoryRouter><ChatAttachment card={{kind:'job',job_id:'job-a',title:'Cloud FinOps Analyst',client:'Glassfern Systems',health:'Needs attention',issues:['Client feedback is overdue']}}
    conversationId="conversation" confirmed={false} confirm={()=>{}} busy={false} error={null}/></MemoryRouter>)
  expect(screen.getByRole('link',{name:'View job'})).toHaveAttribute('href','/jobs/job-a')
  expect(screen.getByText('Client feedback is overdue')).toBeVisible()
})

test('an explained review puts the evidence under one disclosure beside the job link',()=>{
  render(<MemoryRouter><ChatAttachment card={{kind:'review',job_id:'job-a',investigation_id:'review-a',
    title:'Cloud FinOps Analyst',status:'Needs attention',explanation:['Client feedback is overdue'],questions:[],
    records:[{source:'Email correspondence',recorded_at:'2026-11-19T13:00:00Z',excerpt:'We are waiting for two panelists.'}]}}
    conversationId="conversation" confirmed={false} confirm={()=>{}} busy={false} error={null} compactReview/></MemoryRouter>)
  expect(screen.queryByRole('heading',{name:'Review of Cloud FinOps Analyst'})).not.toBeInTheDocument()
  expect(screen.queryByText('Client feedback is overdue')).not.toBeInTheDocument()
  expect(screen.getByText('Supporting records (1)')).toBeVisible()
  expect(screen.getByRole('link',{name:'View job'})).toHaveAttribute('href','/jobs/job-a')
})

test('proactive outcome distinguishes no response from verified resolution',()=>{
  render(<ChatAttachment card={{kind:'outcome',job_id:'job-a',execution_id:'e',title:'Cloud FinOps Analyst',status:'Still open',actions:[],followup_pending:false,
    observed_at:'2026-12-07T12:00:00Z',summary:'The client did not respond.',verification_outcome:'unresolved'}}
    conversationId="conversation" confirmed={false} confirm={()=>{}} busy={false} error={null}/>)
  expect(screen.getByText('Issue still open')).toBeVisible()
  expect(screen.queryByText('Verified issue')).not.toBeInTheDocument()
})
