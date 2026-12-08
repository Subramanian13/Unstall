import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, ShieldCheck } from 'lucide-react'
import { Link, useSearchParams } from 'react-router-dom'
import { read, useDirectory, useSession, workspaceKey, type Schema } from '../api'
import { Badge, Confirm, Empty, Failure, Heading, Pager, Panel, Skeleton, Table, useToast } from '../components/common'
import { Button } from '../components/ui/button'
import { date, label } from '../format'
import { EvidenceLinks } from './investigations'
import { ActionPayload } from './plans'

export function approvalStatus(row: Schema['ApprovalResult'], now=Date.now()) {
  return ['approved','pending','revoked'].includes(row.status)&&Date.parse(row.expires_at)<=now?'expired':row.status
}
export function approvalOperations(status:string, scoped:boolean, selfRequested:boolean) {
  if(!scoped||selfRequested)return []
  if(status==='pending'||status==='revoked')return ['approve','reject'] as const
  if(status==='approved')return ['revoke'] as const
  return []
}
export function Approvals() {
  const {actor,api,path}=useSession()
  const [params,setParams]=useSearchParams()
  const [offset,setOffset]=useState(0)
  const [filter,setFilter]=useState('')
  const scope=params.get('plan')
  const page=useQuery({queryKey:workspaceKey(actor,'approvals',String(offset)),queryFn:()=>read(api.GET('/agencies/{agency_slug}/approvals',{params:{path,query:{limit:20,offset}}})),refetchInterval:15_000})
  const rows=page.data?.records.filter(row=>(!scope||scope===row.plan_id)&&(!filter||approvalStatus(row)===filter))??[]
  const selected=rows.find(item=>item.id===params.get('request'))
  return <><Heading title="Approval Inbox" summary="Decide on exact action payloads with a separate approver credential."/>
    {!actor.scopes.includes('approve')&&<div className="notice"><ShieldCheck size={17}/>This credential can inspect approvals. Switch to an approver to make decisions.</div>}
    <Panel title="Approval requests" actions={scope&&<Button variant="ghost" onClick={()=>setParams({})}>Clear plan filter</Button>}>
      <div className="filters"><label>Approval status<select value={filter} onChange={event=>setFilter(event.target.value)}>
        <option value="">All statuses</option>{['pending','approved','consumed','rejected','expired','superseded','revoked'].map(value=>
          <option key={value} value={value}>{label(value)}</option>)}</select></label></div>
      {page.isPending&&<Skeleton/>}{page.isError&&<Failure error={page.error} retry={()=>void page.refetch()}/>}
      {page.data&&(rows.length?<Table headers={['Action','Exact recipient','Status','Plan version','Expires','Review']}>{rows.map(row=><tr key={row.id}>
        <td><strong>{label(row.action_type)}</strong><small>Requested by {row.requesting_actor}</small></td><td>{row.intended_recipient??'Internal action'}</td>
        <td><Badge status={approvalStatus(row)}/></td><td>v{row.plan_version}</td><td>{date(row.expires_at)}</td>
        <td><Button variant="outline" onClick={()=>setParams(current=>{current.set('request',row.id);return current})}>Review request <ArrowRight size={14}/></Button></td></tr>)}</Table>:
        <Empty title="No approvals match">Requests appear as plans reach an approval gate.</Empty>)}
      <Pager offset={offset} next={page.data?.next_offset} onChange={setOffset}/>
    </Panel>
    {selected&&<ApprovalDetail key={selected.id} row={selected}/>}
  </>
}
type Operation='approve'|'reject'|'revoke'
function ApprovalDetail({row}:{row:Schema['ApprovalResult']}) {
  const {actor,api,path}=useSession()
  const toast=useToast()
  const cache=useQueryClient()
  const directory=useDirectory()
  const [operation,setOperation]=useState<Operation|null>(null)
  const plan=useQuery({queryKey:workspaceKey(actor,'bound-plan',row.plan_id,String(row.plan_version)),queryFn:()=>read(api.GET('/agencies/{agency_slug}/recovery-plans/{plan_id}',
    {params:{path:{...path,plan_id:row.plan_id},query:{version:row.plan_version}}}))})
  const action=plan.data?.actions.find(item=>item.id===row.action_id&&item.payload_hash===row.payload_hash)
  const job=directory.data?.records.find(item=>item.id===plan.data?.job_id)
  const status=approvalStatus(row)
  const mutation=useMutation({mutationFn:(value:Operation)=>read(api.POST('/agencies/{agency_slug}/approvals/{approval_id}/{operation}',
    {params:{path:{...path,approval_id:row.id,operation:value}},body:{expected_payload_hash:row.payload_hash}})),
    onSuccess:result=>{setOperation(null);toast('Approval '+label(result.status).toLowerCase());void cache.invalidateQueries()},
    onError:()=>void cache.invalidateQueries()})
  const permitted=approvalOperations(status,actor.scopes.includes('approve'),actor.actor===row.requesting_actor)
  return <Panel title={label(row.action_type)} subtitle={job?[job.title,job.client].join(' · '):'Exact action binding'} actions={<Badge status={status}/>}>
    <div className="panel-body stack"><div className="inline-status"><Link className="text-link" to={'/recovery-plans/'+row.plan_id+'?version='+row.plan_version}>Recovery plan v{row.plan_version}</Link><span className="muted">Expires {date(row.expires_at,true)}</span></div>
      {plan.isPending&&<Skeleton/>}{plan.isError&&<Failure error={plan.error} retry={()=>void plan.refetch()}/>}
      {plan.data&&!action&&<Empty title="The exact action binding is unavailable">Refresh before making a decision.</Empty>}
      {action&&plan.data&&<><ActionPayload payload={action.payload}/><p>{action.approval.reasons.map(label).join(' · ')}</p>
        <EvidenceLinks evidence={action.evidence} investigationId={plan.data.investigation_id}/></>}
      <p className="muted small">Approval authorizes the bound action. Execution and any simulated receipt are recorded separately.</p>
      {action&&permitted.length>0&&<div className="inline-status">{permitted.map(value=><Button key={value} variant={value==='approve'?'default':'outline'}
        onClick={()=>{mutation.reset();setOperation(value)}}>{label(value)}</Button>)}</div>}
      {status==='expired'&&<p className="muted">This approval has expired. A new plan version is needed for a new request.</p>}
    </div>
    {operation&&<Confirm open onClose={()=>setOperation(null)} title={label(operation)+' action'}
      description="This decision applies to this exact payload and plan version."
      busy={mutation.isPending} error={mutation.error} danger={operation!=='approve'} onConfirm={()=>mutation.mutate(operation)}>
      {action&&<ActionPayload payload={action.payload}/>}
    </Confirm>}
  </Panel>
}
