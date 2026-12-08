import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowUpRight, GitBranch, Play, RotateCcw, ShieldCheck } from 'lucide-react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { read, useDirectory, useSession, workspaceKey, type Schema } from '../api'
import { Badge, Code, Confirm, Empty, Failure, Heading, Pager, Panel, Skeleton, Table, useToast } from '../components/common'
import { Button } from '../components/ui/button'
import { date, label, short } from '../format'
import { EvidenceLinks } from './investigations'

export function Plans() {
  const {actor,api,path}=useSession()
  const [offset,setOffset]=useState(0)
  const [status,setStatus]=useState('')
  const directory=useDirectory()
  const list=useQuery({queryKey:workspaceKey(actor,'plans',String(offset)),queryFn:()=>read(api.GET('/agencies/{agency_slug}/recovery-plans',{params:{path,query:{offset,limit:20}}}))})
  const rows=list.data?.records.filter(row=>!status||row.status===status) ?? []
  return <><Heading title="Recovery Plans" summary="Review evidence-backed interventions before they enter execution."/>
    <Panel title="Plan registry" subtitle="Plan versions and approval readiness"><div className="filters">
      <label>Plan status<select value={status} onChange={event=>setStatus(event.target.value)}><option value="">All statuses</option>
        {[...new Set(list.data?.records.map(row=>row.status))].map(item=><option key={item} value={item}>{label(item)}</option>)}
      </select></label></div>
      {list.isPending&&<Skeleton/>}{list.isError&&<Failure error={list.error} retry={()=>void list.refetch()}/>}
      {directory.isError&&<Failure error={directory.error} retry={()=>void directory.refetch()}/>}
      {list.data&&(rows.length?<Table headers={['Job / objective','Status','Version','Actions','Approval requirements','Created']}>{rows.map(row=><tr key={row.id}>
        <td><Link className="record-link" to={row.id}>{directory.data?.records.find(item=>item.id===row.job_id)?.title??short(row.job_id)}</Link><small>{row.objective}</small></td>
        <td><Badge status={row.status}/></td><td>v{row.version}</td><td>{row.action_count}</td><td>{row.approval_count}</td><td>{date(row.created_at)}</td>
      </tr>)}</Table>:<Empty title="No recovery plans match">Generate a plan from an eligible investigation.</Empty>)}
      <Pager offset={offset} next={list.data?.next_offset} onChange={setOffset}/>
    </Panel></>
}

export function Dependencies({ actions }: {actions: Schema['RecoveryAction'][]}) {
  const names=new Map(actions.map(action=>[action.id,label(action.action_type)]))
  const links=actions.flatMap(action=>action.dependencies.map(dependency=>({action,dependency})))
  return links.length?<ul className="dependency-list">{links.map(({action,dependency})=>
    <li key={action.id+dependency.action_id}><GitBranch size={16}/><span><strong>{names.get(action.id)}</strong> requires {names.get(dependency.action_id) ?? short(dependency.action_id)}</span></li>)}</ul>
    :<Empty title="No action dependencies">The actions can proceed independently when authorized.</Empty>
}
export function ActionPayload({ payload }: {payload: Schema['RecoveryAction']['payload']}) {
  if(payload.kind==='email') return <div className="message-preview">
    <dl className="facts"><div><dt>To</dt><dd>{payload.recipient}</dd></div><div><dt>Subject</dt><dd>{payload.subject}</dd></div></dl>
    <pre className="message-body">{payload.body}</pre>
  </div>
  if(payload.kind==='task') return <p>{payload.title}</p>
  if(payload.kind==='note') return <p>{payload.body}</p>
  if(payload.kind==='review') return <p>{payload.question}</p>
  return <p>{payload.condition.required_observation}</p>
}
const runnable=['ready_for_execution','awaiting_approval','partially_approved']
export function PlanDetail() {
  const id=useParams().planId ?? ''
  const [params,setParams]=useSearchParams()
  const numeric=Number(params.get('version'))
  const version=Number.isInteger(numeric)&&numeric>0?numeric:undefined
  const {actor,api,path}=useSession()
  const route={...path,plan_id:id}
  const cache=useQueryClient()
  const navigate=useNavigate()
  const toast=useToast()
  const directory=useDirectory()
  const [command,setCommand]=useState<'execute'|'cancel'|'revise'|null>(null)
  const latest=useQuery({queryKey:workspaceKey(actor,'plan',id),queryFn:()=>read(api.GET('/agencies/{agency_slug}/recovery-plans/{plan_id}',{params:{path:route}}))})
  const selected=useQuery({queryKey:workspaceKey(actor,'plan',id,String(version)),enabled:!!version && version!==latest.data?.version,queryFn:()=>
    read(api.GET('/agencies/{agency_slug}/recovery-plans/{plan_id}',{params:{path:route,query:{version}}}))})
  const detail=version && version!==latest.data?.version?selected:latest
  const plan=detail.data
  const job=directory.data?.records.find(item=>item.id===plan?.job_id)
  const queryRuns=useQuery({queryKey:workspaceKey(actor,'plan-runs',id),enabled:!!plan,
    queryFn:()=>read(api.GET('/agencies/{agency_slug}/executions',{params:{path,query:{limit:50}}}))})
  const execution=queryRuns.data?.find(item=>item.version_id===plan?.version_id)
  const actions=useQuery({queryKey:workspaceKey(actor,'plan-action-runs',execution?.id ?? ''),enabled:!!execution,
    queryFn:()=>read(api.GET('/agencies/{agency_slug}/executions/{execution_id}/actions',{params:{path:{...path, execution_id:execution!.id}}}))})
  const inbox=useQuery({queryKey:workspaceKey(actor,'plan-approvals',id),enabled:!!plan?.actions.some(item=>item.approval.required),
    queryFn:()=>read(api.GET('/agencies/{agency_slug}/approvals',{params:{path,query:{limit:50}}}))})
  const mutation=useMutation({mutationFn:async()=>{
    if(!plan) return
    if(command==='execute') {
      const result=await read(api.POST('/agencies/{agency_slug}/recovery-plans/{plan_id}/execute',{params:{path:route},body:{expected_version:plan.version}}))
      navigate('/executions/'+result.id)
    } else if(command==='revise') {
      await read(api.POST('/agencies/{agency_slug}/recovery-plans/{plan_id}/revise',{params:{path:route},body:{expected_version:plan.version}}))
      setParams({})
    } else if(command==='cancel') await read(api.POST('/agencies/{agency_slug}/recovery-plans/{plan_id}/cancel',{params:{path:route}}))
  },onSuccess:()=>{
    toast(command==='execute'?'Execution queued':command==='revise'?'Plan revised':'Plan cancelled')
    setCommand(null);void cache.invalidateQueries()
  },onError:()=>void cache.invalidateQueries()})
  const operator=actor.scopes.includes('write') && plan?.version===latest.data?.version
  const commandLabels={execute:'Execute permitted actions',cancel:'Cancel plan',revise:'Revise plan'}
  return <>
    <Heading title={job?.title??'Recovery plan'} summary={job?.client??'Review the evidence, policy and verification contract for this plan.'}
      actions={plan&&<>{execution?<Link className="button button-primary" to={'/executions/'+execution.id}><ArrowUpRight size={16}/>View execution</Link>:
        <Button disabled={!operator||!runnable.includes(plan.status)} onClick={()=>{mutation.reset();setCommand('execute')}} title={!operator?'An operator and the latest version are required':undefined}><Play size={16}/>Execute permitted actions</Button>}</>}/>
    {detail.isPending&&<Skeleton/>}{detail.isError&&<Failure error={detail.error} retry={()=>void detail.refetch()}/>}
    {plan&&<>
      <div className="detail-grid"><Panel title="Recovery objective" actions={<Badge status={plan.status}/>}>
        <div className="panel-body"><h3>{plan.objective.description}</h3><p>{plan.objective.expected_operational_outcome}</p>
          <div className="inline-status"><Badge status={plan.priority}>Priority: {label(plan.priority)}</Badge>
            <Link className="text-link" to={'/investigations/'+plan.investigation_id}>Source investigation <ArrowUpRight size={14}/></Link></div>
        </div></Panel>
      <Panel title="Plan version"><div className="panel-body">
        <label className="field">Version<select value={plan.version} onChange={event=>setParams({version:event.target.value})}>
          {Array.from({length:latest.data?.version??plan.version},(_,index)=><option key={index} value={index+1}>Version {index+1}</option>)}</select></label>
        <p className="muted small">Expires {date(plan.expires_at,true)}. Revising a plan supersedes approvals for its earlier version.</p>
        <div className="inline-status"><Button variant="outline" disabled={!operator||(!runnable.includes(plan.status)&&!['draft','validation_failed','rejected','expired'].includes(plan.status))}
          onClick={()=>{mutation.reset();setCommand('revise')}}><RotateCcw size={15}/>Revise plan</Button>
          <Button variant="ghost" disabled={!operator||(!runnable.includes(plan.status)&&!['draft','validation_failed'].includes(plan.status))}
          onClick={()=>{mutation.reset();setCommand('cancel')}}>Cancel plan</Button></div>
      </div></Panel></div>
      <Panel title="Proposed actions" subtitle="Policy, approval, evidence and operational payload"
        actions={plan.actions.some(item=>item.approval.required)&&<Link className="text-link" to={'/approvals?plan='+plan.id}><ShieldCheck size={16}/>Approval requests</Link>}>
        {plan.actions.length?<div className="action-list">{plan.actions.map(action=>{
          const run=actions.data?.find(row=>row.action_id===action.id)
          const approval=inbox.data?.records.find(row=>row.action_id===action.id)
          const target=action.payload.kind==='email'?action.payload.recipient:action.intended_target_id===job?.recruiter_id?job.recruiter:short(action.intended_target_id)
          return <details className="action-row" key={action.id}>
            <summary><span><strong>{label(action.action_type)}</strong><small>Due {date(action.due_at)}</small></span>
              <Badge status={run?.status ?? approval?.status ?? (action.approval.required?'awaiting_approval':'queued')}>{run||approval||action.approval.required?undefined:'Proposed'}</Badge></summary>
            <div className="action-content"><ActionPayload payload={action.payload}/>
            <dl className="facts"><div><dt>Responsible actor</dt><dd>{job?.recruiter??short(action.responsible_actor_id)}</dd></div>
              <div><dt>Intended target</dt><dd>{target}</dd></div><div><dt>Policy</dt><dd>{label(action.policy.outcome)}</dd></div>
              <div><dt>Approval</dt><dd>{action.approval.required?'Required':'Not required'}</dd></div></dl>
            <p>{action.policy.reasons.map(label).join(' · ')}</p>
            <details className="simple-details"><summary>Preconditions and action details</summary>
              <ul>{action.preconditions.map(item=><li key={item.kind}>{label(item.kind)} {item.satisfied_as_of ? '· checked '+date(item.satisfied_as_of) : '· rechecked before execution'}</li>)}</ul>
              <p>{action.success.action_completion}</p><p>{action.failure_handling}</p></details>
            <EvidenceLinks evidence={action.evidence} investigationId={plan.investigation_id}/>
          </div></details>})}</div>:<Empty title="No operational actions proposed"/>}
      </Panel>
      <Panel title="Action dependencies"><Dependencies actions={plan.actions}/></Panel>
      <Panel title="Verification conditions">{plan.verification.length?<div className="stack panel-body">{plan.verification.map(check=><article className="finding" key={check.finding_id}>
        <h3>{label(plan.eligibility.find(item=>item.finding_id===check.finding_id)?.category??'Finding')}</h3><p>{check.required_observation}</p>
        <p className="muted">Source {check.source} · Due {date(check.deadline,true)} · {check.max_attempts} checks</p><p>{check.escalation_condition}</p>
      </article>)}</div>:<Empty title="No verification checks proposed"/>}</Panel>
      <Panel title="Planning decisions"><details className="simple-details panel-body"><summary>Policy and validation trace</summary><Code value={plan.trace}/></details></Panel>
    </>}
    {command&&<Confirm open onClose={()=>{mutation.reset();setCommand(null)}} title={commandLabels[command]}
      description={command==='revise'?'The configured model prepares a new version. Existing approvals are superseded. This request may use API credits.':
        command==='cancel'?'Cancelling the plan revokes pending approvals and blocks future dispatch. Completed effects remain recorded.':
        'Independent authorized actions can proceed. Actions requiring approval remain gated.'}
      busy={mutation.isPending} error={mutation.error} danger={command==='cancel'} onConfirm={()=>mutation.mutate()}/>}
  </>
}
