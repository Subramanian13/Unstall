import { useState } from 'react'
import { ArrowRight, FlaskConical } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { read, useSession, workspaceKey, type Schema } from '../api'
import { Badge, Confirm, Empty, Failure, Heading, Panel, Skeleton, Timeline, useToast } from '../components/common'
import { Button } from '../components/ui/button'
import { date, label } from '../format'
import { approvalStatus } from '../screens/approvals'
import { ActionPayload } from '../screens/plans'
import { Decision } from './decisions'
import { actionName, inProgress, issueName, issueState, pipeline, progress, type Job } from './presentation'
import { Status } from './workspace'

const sources: Record<string,string> = {
  communication_messages:'Email correspondence', interview_events:'Interview record', interviews:'Interview record',
  tasks:'Recruiter task', client_policies:'Client policy', agency_policies:'Agency policy', activities:'Recruiter activity',
  applications:'Candidate application', jobs:'Job record', synthetic_observations:'Simulated response',
}
const observation: Record<string,string> = {
  client_feedback_delay:'The client provides feedback on the affected application.',
  interview_scheduling_delay:'An interview is scheduled for the affected candidate.',
  missed_recruiter_commitment:'The recruiter completes the promised follow-up.',
  candidate_followup_delay:'The candidate follow-up is recorded.', offer_approval_delay:'The offer decision is recorded.',
}
const explanations: Record<string,string> = {
  client_feedback_delay:'Client feedback is still pending after the agreed response window.',
  interview_scheduling_delay:'An interview still needs to be scheduled after the expected scheduling window.',
  missed_recruiter_commitment:'The recruiter’s promised follow-up was missed.',
  candidate_followup_delay:'The candidate is still waiting for a follow-up.',
  offer_approval_delay:'The offer is still waiting for a decision.',
  requirements_conflict:'The records disagree about what the role requires.',
}
function recordTitle(row: Schema['EvidenceSnapshot']) {
  const record=row.evidence
  if (record.evidence_id.includes('communication_messages')&&record.content.direction==='inbound') return 'Client or candidate email'
  return sources[record.evidence_id.split(':')[1]]??({recruitment:'Recruitment record',communication:'Email correspondence',calendar:'Interview record',knowledge:'Policy record'}[record.source_system])
}
export function SupportingRecords({records}: {records: Schema['EvidenceSnapshot'][]}) {
  if (!records.length) return <p className="muted">No supporting records are available here.</p>
  const fields=['subject','body','title','stage','status','due_at','scheduled_at','description','summary','kind']
  return <div className="supporting-records">{records.map(row=><details key={row.snapshot_hash} className="simple-details evidence-item">
    <summary><strong>{recordTitle(row)}</strong><time>{date(row.evidence.timestamp,true)}</time></summary>
    <dl className="business-record">{fields.map(key=>{
      const value=row.evidence.content[key]
      return typeof value==='string'&&value?<div key={key}><dt>{label(key)}</dt><dd>{key.endsWith('_at')&&!Number.isNaN(Date.parse(value))?date(value,true):key==='kind'?label(value):value}</dd></div>:null
    })}</dl>
  </details>)}</div>
}
export function FindingList({ job, review, evidence }: {job:Job; review?:Schema['InvestigationResult']; evidence:Schema['EvidenceSnapshot'][]}) {
  if (!job.issues.length) return <Empty title={job.health==='healthy'&&job.review_status==='completed'?'No blocker identified':job.review_status?'We need more information to confirm the issue.':'This job hasn’t been reviewed yet'}>
    {job.review_status==='partial'&&'The available records leave open questions.'}
  </Empty>
  return <div className="panel-body stack">{job.issues.map(issue=>{
    const finding=review?.findings.find(item=>item.category===issue.category)
    const snapshots=evidence.filter(row=>finding?.evidence.some(reference=>reference.snapshot_hash===row.snapshot_hash))
    return <article className="finding business-finding" key={issue.id}><div className="section-line"><h3>{issueName(issue.category,issue.outcome==='resolved')}</h3><Status state={issueState(job,issue)}/></div>
      <p>{issue.outcome==='resolved'?'The follow-up confirmed this blocker was cleared.':explanations[issue.category]??issue.summary}</p>
      {!!finding?.timestamps.length&&<p className="muted small">Relevant record {date([...finding.timestamps].sort().at(-1),true)}</p>}
      <details className="simple-details"><summary>Supporting records{snapshots.length?` (${snapshots.length})`:''}</summary><SupportingRecords records={snapshots}/></details>
    </article>
  })}
  {review?.commitments?.filter(item=>['explicitly_missed','overdue_completion_unknown'].includes(item.outcome)).map(item=><div className="commitment" key={item.id}>
    <strong>{item.promised_action}</strong><p>Promised by {date(item.promised_deadline,true)}{item.outcome==='overdue_completion_unknown'?' · Completion hasn’t been confirmed':''}</p></div>)}
  {job.review_status==='partial'&&<p className="muted">Some questions remain open. The issues above are supported by the available records.</p>}
  </div>
}

function actionState(action: Schema['RecoveryAction'], run?:Schema['ActionRun'], approval?:Schema['ApprovalResult']) {
  if (run?.status==='succeeded') return {number:'succeeded',text:run.result.response_status==='simulated_only'?'Delivered in sandbox':action.payload.kind==='email'?'Draft prepared':'Action completed'}
  if (approval&&['pending','revoked','expired','rejected'].includes(approvalStatus(approval))&&(!run||['awaiting_approval','queued'].includes(run.status))) {
    const status=approvalStatus(approval)
    return {number:status,text:status==='expired'?'Approval expired':status==='rejected'?'Declined':'Waiting for approval'}
  }
  if (!run && action.policy.outcome==='denied') return {number:'blocked',text:'Action not permitted'}
  if (!run && action.policy.outcome==='requires_review') return {number:'pending',text:'Needs a team review'}
  if (!run) return approval?.status==='approved'?{number:'approved',text:'Approved, ready to start'}:{number:'inactive',text:'Proposed'}
  if (['blocked','failed','outcome_unknown'].includes(run.status)) return {number:'blocked',text:'Needs attention'}
  if (['skipped','cancelled'].includes(run.status)) return {number:'inactive',text:'Action did not run'}
  if (run.status==='awaiting_approval') return {number:'pending',text:'Waiting for approval'}
  if (run.status==='waiting_for_dependency') return {number:'queued',text:'Waiting for another action'}
  return {number:'running',text:run.status==='queued'?'Ready to run':'In progress'}
}
export function JobDetail() {
  const id=useParams().jobId??''
  const {actor,api,path}=useSession()
  const cache=useQueryClient()
  const toast=useToast()
  const [command,setCommand]=useState<'review'|'recommend'|'start'|null>(null)
  const [decision,setDecision]=useState<string|null>(null)
  const detail=useQuery({queryKey:workspaceKey(actor,'business-job',id),queryFn:()=>read(api.GET('/agencies/{agency_slug}/job-workspace/{job_id}',{params:{path:{...path,job_id:id}}})),
    refetchInterval: state=>state.state.data && (inProgress(state.state.data.job)||state.state.data.job.review_status==='running')?3500:12_000})
  const job=detail.data?.job
  const resolved=!!job?.issues.length&&job.issues.every(issue=>issue.outcome==='resolved')
  const reviewId=job?.investigation_id
  const planId=job?.plan_id
  const executionId=job?.execution_id
  const review=useQuery({queryKey:workspaceKey(actor,'business-review',reviewId??'',job?.review_status??''),enabled:!!reviewId,queryFn:()=>read(api.GET(
    '/agencies/{agency_slug}/investigations/{investigation_id}',{params:{path:{...path,investigation_id:reviewId!}}}))})
  const evidence=useQuery({queryKey:workspaceKey(actor,'business-evidence',reviewId??'',job?.review_status??''),enabled:!!reviewId&&!!job?.issues.length,
    queryFn:async()=>{
      let offset:number|null=0
      const result:Schema['EvidenceSnapshot'][]=[]
      while(offset!==null) {
        const page:Schema['Page_EvidenceSnapshot_']=await read(api.GET('/agencies/{agency_slug}/investigations/{investigation_id}/evidence',
          {params:{path:{...path,investigation_id:reviewId!},query:{limit:50,offset}}}));result.push(...page.records);offset=page.next_offset
      }
      return result
    }})
  const planning=useQuery({queryKey:workspaceKey(actor,'business-plan',planId??'',job?.plan_status??''),enabled:!!planId,
    queryFn:()=>read(api.GET('/agencies/{agency_slug}/recovery-plans/{plan_id}',{params:{path:{...path,plan_id:planId!}}}))})
  const execution=useQuery({queryKey:workspaceKey(actor,'business-run',executionId??'',job?.execution_status??''),enabled:!!executionId,
    refetchInterval:job&&inProgress(job)?3500:false,queryFn:async()=>{
      const route={...path,execution_id:executionId!}
      const [runs,schedule,checks]=await Promise.all([
        read(api.GET('/agencies/{agency_slug}/executions/{execution_id}/actions',{params:{path:route}})),
        read(api.GET('/agencies/{agency_slug}/executions/{execution_id}/verification-schedule',{params:{path:route}})),
        read(api.GET('/agencies/{agency_slug}/executions/{execution_id}/verifications',{params:{path:route,query:{limit:50}}})),
      ]);return {runs,schedule,checks}
    }})
  const plan=planning.data
  const approvals=detail.data?.approvals??[]
  const selected=approvals.find(row=>row.id===decision)
  const operator=actor.scopes.includes('write')
  const titles={review:'Review this job',recommend:'Prepare recovery actions',start:'Start recovery'}
  const mutation=useMutation({mutationFn:async(kind:keyof typeof titles)=>{
    if(kind==='review') {
      if (job?.review_status==='recoverable_failure'&&reviewId) return read(api.POST('/agencies/{agency_slug}/investigations/{investigation_id}/resume',
        {params:{path:{...path,investigation_id:reviewId}}}))
      return read(api.POST('/agencies/{agency_slug}/investigations',{params:{path},body:{job_id:id}}))
    }
    if(kind==='recommend') return read(api.POST('/agencies/{agency_slug}/recovery-plans',{params:{path},body:{investigation_id:reviewId!}}))
    return read(api.POST('/agencies/{agency_slug}/recovery-plans/{plan_id}/execute',{params:{path:{...path,plan_id:plan!.id}},body:{expected_version:plan!.version}}))
  },onSuccess:(_,kind)=>{setCommand(null);toast(kind==='start'?'Recovery requested. Activity will update here.':kind==='review'?'Job reviewed':'Recovery actions prepared');void cache.invalidateQueries()},onError:()=>void cache.invalidateQueries()})
  const mayStart=operator&&!executionId&&plan?.actions.length&&['ready_for_execution','awaiting_approval','partially_approved'].includes(job?.plan_status??'')
  const nextApproval=approvals.find(row=>['pending','revoked'].includes(approvalStatus(row)))
  const canReview=operator&&job?.status==='open'&&(!reviewId||['recoverable_failure','failed'].includes(job.review_status??''))
  const canRecommend=operator&&!planId&&!!job?.issues.length&&['partial','completed'].includes(job.review_status??'')
  const runs=execution.data?.runs??[]
  const responses = new Map((execution.data?.checks??[]).flatMap(check=>check.evidence)
    .filter(record=>record.evidence.evidence_id.startsWith('recruitment:synthetic_observations:')&&record.evidence.content.kind==='client_feedback_received')
    .map(record=>[record.evidence.record_id,record.evidence.timestamp]))
  const activity = [
    ...Array.from(responses.values(),time=>({title:'Simulated client feedback recorded',time})),
    ...(job?.identified_at&&job.issues.length?[{title:'Issue identified',time:job.reviewed_at??job.identified_at}]:[]),
    ...approvals.filter(row=>row.decided_at&&['approved','consumed','rejected','revoked'].includes(row.status)).map(row=>({title:
      actionName(row.action_type)+(row.status==='rejected'?' declined':row.status==='revoked'?' approval withdrawn':' approved'),time:row.decided_at!})),
    ...runs.flatMap(run=>{const action=plan?.actions.find(item=>item.id===run.action_id);return run.status==='succeeded'&&run.completed_at&&action?
      [{title:actionName(action.action_type)+(run.result.response_status==='simulated_only'?' delivered in sandbox':' completed'),time:run.completed_at}]:[]}),
    ...(job?.issues??[]).flatMap(issue=>issue.checked_at?[{title:issue.outcome==='resolved'?'Resolution verified':
      issue.outcome==='unresolved'?'Follow-up found the issue still open':'Follow-up could not confirm resolution',time:issue.checked_at}]:[]),
  ].sort((a,b)=>b.time.localeCompare(a.time)).slice(0,8)
  return <><Link className="text-link back-link" to="/jobs">← All jobs</Link>
    <Heading title={job?.title??'Job'} summary={job?[job.client,job.recruiter].filter(Boolean).join(' · '):undefined}
      actions={nextApproval?<Button onClick={()=>{setDecision(nextApproval.id);requestAnimationFrame(()=>document.getElementById('decision')?.scrollIntoView())}}>Review approval <ArrowRight size={16}/></Button>:
        mayStart?<Button onClick={()=>setCommand('start')}>Start recovery</Button>:canRecommend?<Button onClick={()=>setCommand('recommend')}>Prepare recovery actions</Button>:
        canReview?<Button onClick={()=>setCommand('review')}>Review this job</Button>:undefined}/>
    {detail.isPending&&<Skeleton/>}{detail.isError&&<Failure error={detail.error} retry={()=>void detail.refetch()}/>}
    {job&&<>
      <Panel title="Current situation"><dl className="job-summary"><div><dt>Recruitment status</dt><dd>{label(job.status)}</dd></div>
        <div><dt>Pipeline health</dt><dd><Status state={pipeline(job)}/></dd></div><div><dt>Recovery progress</dt><dd><Status state={progress(job)}/></dd></div>
        <div><dt>Last activity</dt><dd>{date(job.last_activity,true)}</dd></div></dl></Panel>
      <div id="why"><Panel title={resolved?'Issues that were resolved':'What’s holding up this job?'}>
        {review.isError&&<Failure error={review.error} retry={()=>void review.refetch()}/>}{evidence.isError&&<Failure error={evidence.error} retry={()=>void evidence.refetch()}/>}
        <FindingList job={job} review={review.data} evidence={evidence.data??[]}/>
      </Panel></div>
      <Panel title="What Unstall is doing" actions={nextApproval&&mayStart&&plan?.actions.some(action=>!action.approval.required&&action.policy.outcome==='allowed')?
        <Button variant="outline" onClick={()=>setCommand('start')}>Start permitted actions</Button>:undefined}>
        {planning.isPending&&planId&&<Skeleton/>}{planning.isError&&<Failure error={planning.error} retry={()=>void planning.refetch()}/>}
        {plan?.actions.length?<ul className="business-actions">{plan.actions.map(action=>{
          const approval=approvals.find(row=>row.action_id===action.id)
          const run=runs.find(item=>item.action_id===action.id)
          const state=actionState(action,run,approval)
          const finding=job.issues.filter(item=>action.finding_ids.includes(item.id))
          const canDecide=approval&&['pending','approved','revoked'].includes(approvalStatus(approval))
          return <li key={action.id}><div><strong>{actionName(action.action_type)}</strong><p>{finding.map(issue=>issueName(issue.category,issue.outcome==='resolved')).join(' · ')}</p>
            {action.responsible_actor_id===job.recruiter_id&&<small className="muted">Responsible recruiter {job.recruiter}</small>}
            {!!action.dependencies.length&&<p className="small muted">Waits for {action.dependencies.map(dep=>actionName(plan.actions.find(item=>item.id===dep.action_id)?.action_type??'Prior action')).join(', ')}.</p>}
            <details className="simple-details"><summary>Action details</summary><ActionPayload payload={action.payload}/></details></div>
            <div className="action-state"><Status state={state}/>{canDecide&&<Button variant="outline" onClick={()=>setDecision(selected?.id===approval.id?null:approval.id)}>Review decision</Button>}</div></li>
        })}</ul>:!planning.isPending||!planId?<Empty title="No recovery actions yet">Recommendations appear here when a recovery plan is available.</Empty>:null}
      </Panel>
      <div id="decision">{selected&&<Decision key={selected.id} row={selected} job={job}/>}</div>
      <Panel title={resolved?'How the issue was resolved':'What will resolve the issue?'} actions={actor.demo&&operator&&executionId&&execution.data?.schedule.length?
        <Link className="text-link" to={'/demo?execution='+executionId+'&job='+job.id}><FlaskConical size={16}/>Sandbox controls</Link>:undefined}>
        {execution.isError&&<Failure error={execution.error} retry={()=>void execution.refetch()}/>}
        {plan?.verification.length?<div className="panel-body stack">{plan.verification.map(check=>{
          const issue=job.issues.find(item=>item.id===check.finding_id)
          const next=execution.data?.schedule.find(item=>item.finding_id===check.finding_id)
          const latest=execution.data?.checks.filter(item=>item.finding_id===check.finding_id).at(-1)
          const outcome=issue?.outcome==='resolved'?'Verified resolved':job.execution_status==='unresolved'&&latest?.outcome==='unresolved'?'Issue remains open':
            job.execution_status==='unresolved'?'Outcome could not be confirmed':next?'Following up':executionId&&!inProgress(job)?'Outcome not confirmed':'Waiting for recovery to progress'
          return <article className="finding" key={check.finding_id}><div className="section-line"><h3>{issue?issueName(issue.category,issue.outcome==='resolved'):'Follow-up'}</h3><strong>{outcome}</strong></div>
            <p>{observation[issue?.category??'']??check.required_observation}</p>
            {next&&<p className="muted">Next follow-up {date(next.due_at,true)}</p>}
            {!next&&latest&&<p className="muted">Last checked {date(latest.created_at,true)}</p>}
            {latest&&<details className="simple-details"><summary>Records checked</summary><SupportingRecords records={latest.evidence}/></details>}
          </article>
        })}</div>:<Empty title="No follow-up has been scheduled"/>}
      </Panel>
      <Panel title="What’s happened so far?"><Timeline rows={activity}/></Panel>
      <details className="panel panel-body simple-details advanced-job"><summary>Advanced details</summary>
        <div className="inline-status">{reviewId&&<Link className="text-link" to={'/investigations/'+reviewId}>Review trace</Link>}
          {planId&&<Link className="text-link" to={'/recovery-plans/'+planId}>Plan details</Link>}
          {executionId&&<Link className="text-link" to={'/executions/'+executionId}>Run details</Link>}
          <Link className="text-link" to="/developer">Developer Console</Link></div>
        {plan?.model==='scripted-demo'&&<p className="muted">Run provenance: deterministic scenario. Communications and external responses are simulated.</p>}
      </details>
    </>}
    {command&&<Confirm open onClose={()=>{mutation.reset();setCommand(null)}} title={titles[command]}
      description={command==='start'?'Permitted actions can proceed. Any restricted action still requires approval.':
        'Unstall will review records using the configured model. This may use API credits.'}
      busy={mutation.isPending} error={mutation.error} onConfirm={()=>mutation.mutate(command)}/>}
  </>
}
