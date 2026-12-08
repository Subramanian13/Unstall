import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowUpRight, FlaskConical, RotateCcw } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'
import { read, useDirectory, useSession, workspaceKey, type Schema } from '../api'
import { Badge, Code, Confirm, Empty, Failure, Heading, Pager, Panel, Skeleton, Table, Timeline, useToast } from '../components/common'
import { Button } from '../components/ui/button'
import { active, date, label, short } from '../format'
import { EvidenceCards } from './investigations'

export function Outcome({ status }: {status: string}) {
  const text:Record<string,string> = {
    resolved:'Blocker resolved', unresolved:'Blocker unresolved', completed:'Actions completed', waiting_for_verification:'Verification pending',
    insufficient_evidence:'Insufficient evidence',
  }
  return <Badge status={status}>{text[status]??label(status)}</Badge>
}
export function Executions() {
  const {actor,api,path}=useSession()
  const [offset,setOffset]=useState(0)
  const [status,setStatus]=useState('')
  const directory=useDirectory()
  const data=useQuery({queryKey:workspaceKey(actor,'executions',String(offset)),
    queryFn:()=>read(api.GET('/agencies/{agency_slug}/executions',{params:{path,query:{offset,limit:21}}})),
    refetchInterval:result=>result.state.data?.some(e=>active(e.status,e.reason))?7000:false})
  const rows=(data.data??[]).slice(0,20).filter(row=>!status||row.status===status)
  return <><Heading title="Executions" summary="Follow operational actions through dispatch, completion and outcome verification."/>
    <Panel title="Execution register" subtitle="Durable recovery work and its current disposition"><div className="filters">
      <label>Execution status<select value={status} onChange={event=>setStatus(event.target.value)}><option value="">All statuses</option>
      {[...new Set(data.data?.map(row=>row.status))].map(item=><option key={item} value={item}>{label(item)}</option>)}</select></label></div>
      {data.isPending&&<Skeleton/>}{data.isError&&<Failure error={data.error} retry={()=>void data.refetch()}/>}
      {data.data&&(rows.length?<Table headers={['Job','Recovery plan','Execution state','Actions','Verification','Last activity']}>{rows.map(row=><tr key={row.id}>
        <td><Link className="record-link" to={row.id}>{directory.data?.records.find(item=>item.id===row.job_id)?.title??short(row.job_id)}</Link></td>
        <td><Link className="text-link" to={'/recovery-plans/'+row.plan_id}>Plan {row.plan_version ? 'v'+row.plan_version : short(row.plan_id)}</Link></td>
        <td><Badge status={row.status}/></td><td>{row.action_count==null?'—':(row.succeeded_actions??0)+' / '+row.action_count}</td>
        <td>{['resolved','unresolved','completed','waiting_for_verification'].includes(row.status)?<Outcome status={row.status}/>:row.verification_checks?row.verification_checks+' checks':'—'}</td>
        <td>{date(row.updated_at)}</td></tr>)}</Table>:<Empty title="No executions match">Start an eligible plan to see its operational actions here.</Empty>)}
      <Pager offset={offset} next={data.data&&data.data.length>20?offset+20:null} onChange={setOffset}/>
    </Panel></>
}

export function Receipt({ run }: {run: Schema['ActionRun']}) {
  const receipt=run.result.response_status==='simulated_only'
  return <div className="receipt">
    {receipt&&<div className="notice"><FlaskConical size={16}/><strong>Simulated delivery</strong> · Fictional receipt</div>}
    <dl className="facts"><div><dt>Operation</dt><dd>{typeof run.result.operation==='string'?label(run.result.operation):'—'}</dd></div>
      <div><dt>Attempts</dt><dd>{run.attempts}</dd></div><div><dt>Dispatched</dt><dd>{date(run.dispatched_at)}</dd></div>
      <div><dt>Completed</dt><dd>{date(run.completed_at)}</dd></div></dl>
    {Object.keys(run.result).length>0&&<details className="simple-details"><summary>Receipt references</summary><Code value={run.result}/></details>}
  </div>
}

export function ExecutionDetail() {
  const id=useParams().executionId??''
  const {actor,api,path}=useSession()
  const route={...path,execution_id:id}
  const cache=useQueryClient()
  const toast=useToast()
  const directory=useDirectory()
  const [command,setCommand]=useState<'retry'|'cancel'|null>(null)
  const [traceOffset,setTraceOffset]=useState(0)
  const [verificationOffset,setVerificationOffset]=useState(0)
  const data=useQuery({queryKey:workspaceKey(actor,'execution-detail',id,String(traceOffset),String(verificationOffset)),
    queryFn:async()=>{
      const [execution,actions,trace,verifications,schedule]=await Promise.all([
        read(api.GET('/agencies/{agency_slug}/executions/{execution_id}',{params:{path:route}})),
        read(api.GET('/agencies/{agency_slug}/executions/{execution_id}/actions',{params:{path:route}})),
        read(api.GET('/agencies/{agency_slug}/executions/{execution_id}/trace',{params:{path:route,query:{limit:20,offset:traceOffset}}})),
        read(api.GET('/agencies/{agency_slug}/executions/{execution_id}/verifications',{params:{path:route,query:{limit:20,offset:verificationOffset}}})),
        read(api.GET('/agencies/{agency_slug}/executions/{execution_id}/verification-schedule',{params:{path:route}})),
      ])
      return {execution,actions,trace,verifications,schedule}
    },refetchInterval:state=>state.state.data&&active(state.state.data.execution.status,state.state.data.execution.reason)?5000:false})
  const entry=data.data
  const execution=entry?.execution
  const job=directory.data?.records.find(item=>item.id===execution?.job_id)
  const plan=useQuery({queryKey:workspaceKey(actor,'execution-plan',execution?.plan_id??'',String(execution?.plan_version??'')),enabled:!!execution,
    queryFn:()=>read(api.GET('/agencies/{agency_slug}/recovery-plans/{plan_id}',{params:{path:{...path,plan_id:execution!.plan_id},query:{version:execution?.plan_version??undefined}}}))})
  const mutation=useMutation({mutationFn:()=>command==='cancel'
    ? read(api.POST('/agencies/{agency_slug}/executions/{execution_id}/cancel',{params:{path:route}}))
    : read(api.POST('/agencies/{agency_slug}/executions/{execution_id}/retry',{params:{path:route}})),
    onSuccess:()=>{toast(command==='cancel'?'Execution cancelled':'Retry requested');setCommand(null);void cache.invalidateQueries()},
    onError:()=>void data.refetch()})
  const operator=actor.scopes.includes('write')
  const running=execution&&active(execution.status,execution.reason)
  const isBoundPlan=plan.data?.version_id===execution?.version_id
  const actionNames=new Map(isBoundPlan?plan.data?.actions.map(action=>[action.id,label(action.action_type)]):undefined)
  const checks=new Map(isBoundPlan?plan.data?.verification.map(check=>[check.finding_id,check]):undefined)
  const findingNames=new Map(isBoundPlan?plan.data?.eligibility.map(finding=>[finding.finding_id,label(finding.category)]):undefined)
  return <>
    <Heading title={job?.title??'Execution monitor'} summary={job?job.client:'Follow action attempts, receipts and verified outcomes.'}
      actions={execution&&<>
        <Button variant="outline" disabled={!operator||!entry?.actions.some(row=>row.status==='retry_scheduled')} onClick={()=>{mutation.reset();setCommand('retry')}}><RotateCcw size={15}/>Retry eligible actions</Button>
        <Button variant="ghost" disabled={!operator||!running} onClick={()=>{mutation.reset();setCommand('cancel')}}>Cancel execution</Button>
      </>}/>
    {data.isPending&&<Skeleton/>}{data.isError&&<Failure error={data.error} retry={()=>void data.refetch()}/>}
    {entry&&execution&&<>
      <div className="detail-grid"><Panel title="Recovery lifecycle" actions={<Outcome status={execution.status}/>}>
        <div className="panel-body"><h3>{label(execution.reason)}</h3><dl className="facts">
          <div><dt>Actions succeeded</dt><dd>{entry.actions.filter(row=>row.status==='succeeded').length} / {entry.actions.length}</dd></div>
          <div><dt>Recovery cycle</dt><dd>{execution.cycle}</dd></div><div><dt>Last activity</dt><dd>{date(execution.updated_at)}</dd></div>
          <div><dt>Follow-up</dt><dd>{typeof execution.followup.status==='string'?label(execution.followup.status):'—'}</dd></div></dl>
          <Link className="text-link" to={'/recovery-plans/'+execution.plan_id+(execution.plan_version?'?version='+execution.plan_version:'')}>Recovery plan <ArrowUpRight size={15}/></Link>
        </div></Panel>
      <Panel title="Verification schedule" actions={actor.demo&&operator&&<Link className="text-link" to={'/demo?execution='+id}>Demo controls <FlaskConical size={15}/></Link>}>
        {entry.schedule.length?<ul className="dependency-list">{entry.schedule.map(item=><li key={item.id}><div><strong>{findingNames.get(item.finding_id)??'Finding '+short(item.finding_id)}</strong>
          <small>Check {item.attempt} · {date(item.due_at,true)}</small>
          {checks.has(item.finding_id)&&<small>{checks.get(item.finding_id)?.required_observation} · {checks.get(item.finding_id)?.source}</small>}
          </div><Badge status={item.status}/></li>)}</ul>:
          <Empty title="No checks scheduled"/>}
      </Panel></div>
      <Panel title="Action receipts" subtitle="Operational success and verified outcomes are recorded separately">
        {entry.actions.length?<div className="action-list">{entry.actions.map(run=><details className="action-row" key={run.id}>
          <summary><span><strong>{actionNames.get(run.action_id)??'Action '+short(run.action_id)}</strong><small>{label(run.reason)}</small></span><Badge status={run.status}/></summary>
          <div className="action-content"><Receipt run={run}/>{isBoundPlan&&<small className="break-anywhere muted">Idempotency key {plan.data?.actions.find(action=>action.id===run.action_id)?.idempotency_key}</small>}</div>
        </details>)}</div>:<Empty title="No action attempts recorded"/>}
      </Panel>
      <Panel title="Verification evidence" subtitle="Fresh observations for each finding and check">
        {entry.verifications.length?<div className="stack panel-body">{entry.verifications.map(row=><article className="finding" key={row.id}>
          <div className="section-line"><h3>{findingNames.get(row.finding_id)??'Finding '+short(row.finding_id)}</h3><Outcome status={row.outcome}/></div>
          <p>Check {row.attempt} · {date(row.created_at,true)}</p><details className="simple-details"><summary>Retrieved evidence ({row.evidence.length})</summary><EvidenceCards records={row.evidence}/></details>
        </article>)}</div>:<Empty title="No verification result yet">A completed intervention alone does not establish resolution.</Empty>}
        <Pager offset={verificationOffset} next={entry.verifications.length===20?verificationOffset+20:null} onChange={setVerificationOffset}/>
      </Panel>
      <Panel title="Execution timeline" subtitle="Observed lifecycle stages and attempt history"><Timeline rows={entry.trace.map(event=>({
        id:event.id,title:label(event.event),time:event.created_at,status:typeof event.details.status==='string'?event.details.status:undefined,
        detail:<details className="simple-details"><summary>Event details</summary><Code value={event.details}/></details>,
      }))}/><Pager offset={traceOffset} next={entry.trace.length===20?traceOffset+20:null} onChange={setTraceOffset}/></Panel>
    </>}
    {command&&<Confirm open onClose={()=>setCommand(null)} title={command==='cancel'?'Cancel execution':'Retry eligible actions'}
      description={command==='cancel'?'This stops permitted future work. Completed operational effects remain recorded.':'Only eligible transient attempts are retried with their original identity.'}
      busy={mutation.isPending} error={mutation.error} danger={command==='cancel'} onConfirm={()=>mutation.mutate()}/>}
  </>
}
