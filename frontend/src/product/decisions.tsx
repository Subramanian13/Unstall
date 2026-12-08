import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { read, useSession, workspaceKey, type Schema } from '../api'
import { Badge, Confirm, Empty, Failure, Heading, Pager, Panel, Skeleton, Table, useToast } from '../components/common'
import { Button } from '../components/ui/button'
import { date } from '../format'
import { approvalOperations, approvalStatus } from '../screens/approvals'
import { ActionPayload } from '../screens/plans'
import { useJobs } from './data'
import { actionName, issueName, type Job } from './presentation'

const decisionNames: Record<string,string> = {
  pending:'Waiting for approval', approved:'Approved to proceed', consumed:'Approval used', rejected:'Declined',
  revoked:'Approval withdrawn', expired:'Approval expired', superseded:'Replaced by a newer request',
}
type Operation = 'approve'|'reject'|'revoke'
function decisionLabel(operation: Operation, action: Schema['RecoveryAction']) {
  if (operation==='reject') return 'Decline'
  if (operation==='revoke') return 'Withdraw approval'
  if (action.payload.kind==='email') return 'Approve reminder'
  if (action.payload.kind==='task') return 'Approve task'
  return 'Approve action'
}
export function Decision({ row, job, linkToJob = false, chat = false }: {row: Schema['ApprovalResult']; job?: Job; linkToJob?: boolean; chat?: boolean}) {
  const {actor,api,path}=useSession()
  const cache=useQueryClient()
  const toast=useToast()
  const [operation,setOperation]=useState<Operation|null>(null)
  const plan=useQuery({queryKey:workspaceKey(actor,'bound-plan',row.plan_id,String(row.plan_version)),queryFn:()=>read(api.GET(
    '/agencies/{agency_slug}/recovery-plans/{plan_id}',{params:{path:{...path,plan_id:row.plan_id},query:{version:row.plan_version}}}))})
  const action=plan.data?.actions.find(candidate=>candidate.id===row.action_id&&candidate.payload_hash===row.payload_hash)
  const jobId=plan.data?.job_id??job?.id
  const fallback=useQuery({queryKey:workspaceKey(actor,'decision-job',jobId??''),enabled:!!jobId&&!job,queryFn:()=>read(api.GET(
    '/agencies/{agency_slug}/job-workspace/{job_id}',{params:{path:{...path,job_id:jobId!}}}))})
  const associated=job??fallback.data?.job
  const status=approvalStatus(row)
  const permitted=approvalOperations(status,actor.scopes.includes('approve'),actor.actor===row.requesting_actor)
  const mutation=useMutation({mutationFn:(value: Operation)=>read(api.POST('/agencies/{agency_slug}/approvals/{approval_id}/{operation}',{
    params:{path:{...path,approval_id:row.id,operation:value}},body:{expected_payload_hash:row.payload_hash},
  })),onSuccess: result=>{
    setOperation(null);toast(result.status==='approved'?'Approved. The action can now proceed.':decisionNames[result.status]??'Decision saved')
    void cache.invalidateQueries()
  },onError:()=>void cache.invalidateQueries()})
  const findingNames=plan.data?.eligibility.filter(item=>action?.finding_ids.includes(item.finding_id)).map(item=>issueName(item.category))??[]
  return <Panel title={actionName(row.action_type)} subtitle={associated?[associated.title,associated.client].join(' · '):undefined}
    actions={<Badge status={status}>{decisionNames[status]??status}</Badge>}>
    <div className="panel-body stack">
      {plan.isPending&&<Skeleton/>}{plan.isError&&<Failure error={plan.error} retry={()=>void plan.refetch()}/>}
      {fallback.isError&&<Failure error={fallback.error} retry={()=>void fallback.refetch()}/>}
      {plan.data&&!action&&<Empty title="This request changed">Refresh the request before making a decision.</Empty>}
      {action&&<><div className="decision-context"><p>{findingNames.join(' · ')||'This action requires a human decision.'}</p>
        <p className="muted">Approval deadline {date(row.expires_at,true)}</p></div>
        <ActionPayload payload={action.payload}/>
        {action.payload.kind==='email'&&<p className="small muted">Approving allows the action to proceed. Any delivery is simulated in this workspace.</p>}
        {!permitted.length&&['pending','revoked'].includes(status)&&<p className="muted">An independent approver must make this decision.</p>}
        {status==='expired'&&<p className="muted">The approval deadline has passed. This request can no longer be approved.</p>}
        <div className="inline-status">{permitted.map(value=><Button key={value} variant={value==='approve'?'default':'outline'}
          onClick={()=>{mutation.reset();setOperation(value)}}>{decisionLabel(value,action)}</Button>)}
          {linkToJob&&jobId&&<Link className="text-link" to={'/jobs/'+jobId+'#why'}>View job and supporting records</Link>}
        </div>
      </>}
      {!chat&&<details className="simple-details"><summary>Advanced approval details</summary><Link className="text-link" to={'/approvals?plan='+row.plan_id+'&request='+row.id}>Open technical approval record</Link></details>}
    </div>
    {operation&&action&&<Confirm open onClose={()=>setOperation(null)} title={decisionLabel(operation,action)}
      description="Review the exact action below. Your decision applies only to this request."
      busy={mutation.isPending} error={mutation.error} danger={operation!=='approve'} onConfirm={()=>mutation.mutate(operation)}>
      <ActionPayload payload={action.payload}/>
    </Confirm>}
  </Panel>
}
export function ActionInbox() {
  const {actor,api,path}=useSession()
  const [params,setParams]=useSearchParams()
  const [offset,setOffset]=useState(0)
  const [filter,setFilter]=useState('pending')
  const jobs=useJobs()
  const inbox=useQuery({queryKey:workspaceKey(actor,'business-decisions'),refetchInterval:12_000,queryFn:async()=>{
    let cursor:number|null=0
    const results:Schema['ApprovalResult'][]=[]
    while(cursor!==null) {
      const page:Schema['Page_ApprovalResult_']=await read(api.GET('/agencies/{agency_slug}/approvals',{
        params:{path,query:{limit:50,offset:cursor}},
      }))
      results.push(...page.records)
      cursor=page.next_offset
    }
    return results
  }})
  const rows=inbox.data?.filter(row=>!filter||(filter==='pending'?['pending','revoked'].includes(approvalStatus(row)):approvalStatus(row)!=='pending'))??[]
  const selected=inbox.data?.find(row=>row.id===params.get('request'))
  return <><Heading title="Action Inbox" summary="Review proposed actions that need a human decision."/>
    {!actor.scopes.includes('approve')&&<p className="notice">You can read requests. An independent approver can approve or decline them.</p>}
    <Panel title="Approval requests"><div className="filters"><label>Show<select value={filter} onChange={event=>{setFilter(event.target.value);setOffset(0)}}>
      <option value="pending">Needs a decision</option><option value="history">Decision history</option><option value="">All requests</option>
    </select></label></div>
      {inbox.isPending&&<Skeleton/>}{inbox.isError&&<Failure error={inbox.error} retry={()=>void inbox.refetch()}/>}
      {inbox.data&&(rows.length?<Table headers={['Action','Job / client','Recipient','Status','Deadline','Review']}>{rows.slice(offset,offset+20).map(row=>{
        const job=jobs.data?.find(item=>item.plan_id===row.plan_id)
        return <tr key={row.id}><td>{actionName(row.action_type)}</td><td>{job?<><Link className="record-link" to={'/jobs/'+job.id}>{job.title}</Link><small>{job.client}</small></>:'See request'}</td>
          <td>{row.intended_recipient??'Internal action'}</td><td><Badge status={approvalStatus(row)}>{decisionNames[approvalStatus(row)]}</Badge></td><td>{date(row.expires_at)}</td>
          <td><Button variant="outline" onClick={()=>setParams({request:row.id})}>Review request</Button></td></tr>
      })}</Table>:<Empty title="No requests match this view">New requests appear here when an action needs human approval.</Empty>)}
      <Pager offset={offset} next={rows.length>offset+20?offset+20:null} onChange={setOffset}/>
    </Panel>
    {selected&&<Decision key={selected.id} row={selected} job={jobs.data?.find(job=>job.plan_id===selected.plan_id)} linkToJob/>}
  </>
}
