import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ArrowUpRight, CalendarClock, Check, ChevronRight, FlaskConical } from 'lucide-react'
import { read, useSession, workspaceKey, type Schema } from '../api'
import { Button } from '../components/ui/button'
import { Confirm, Failure, Skeleton } from '../components/common'
import { date } from '../format'
import { Decision } from '../product/decisions'

export type Card = NonNullable<Schema['Answer']['attachments']>[number]
export const workNames = { investigate: 'Review job', plan: 'Prepare recovery plan', recover: 'Start permitted recovery' }

export function Approval({card}: {card: Schema['ApprovalCard']}) {
  const {actor,api,path}=useSession()
  const data=useQuery({queryKey:workspaceKey(actor,'chat-approval',card.approval_id),queryFn:()=>read(api.GET(
    '/agencies/{agency_slug}/chat/approvals/{approval_id}',{params:{path:{...path,approval_id:card.approval_id}}})),refetchInterval:6500})
  return <div className="chat-approval">{data.isPending&&<Skeleton/>}
    {data.isError&&<Failure error={data.error} retry={()=>void data.refetch()}/>}
    {data.data&&<Decision chat row={data.data}/>}
  </div>
}

export function Execution({card, conversationId}: {card: Schema['ExecutionCard']; conversationId?:string}) {
  const {actor,api,path}=useSession()
  const query=useQuery({queryKey:workspaceKey(actor,'chat-execution',card.execution_id),queryFn:()=>read(api.GET(
    '/agencies/{agency_slug}/chat/executions/{execution_id}',{params:{path:{...path,execution_id:card.execution_id}}})),refetchInterval:6500})
  const work=query.data
  return <div className="chat-card">
    <div className="chat-card-title"><h3>{card.title}</h3><span>{work?.status??'Checking current status'}</span></div>
    {query.isPending&&<Skeleton/>}{query.isError&&<Failure error={query.error} retry={()=>void query.refetch()}/>}
    {work&&<><ul className="chat-actions">{work.actions.map((action,index)=><li key={index}>{action}</li>)}</ul>
      {work.next_check&&<p className="chat-card-meta"><CalendarClock size={16}/> Next check {date(work.next_check,true)}</p>}
      {actor.demo&&actor.scopes.includes('write')&&work.next_check&&<Link className="chat-subtle-link"
        to={'/demo?execution='+card.execution_id+'&job='+card.job_id+(conversationId?'&chat='+conversationId:'')}><FlaskConical size={15}/> Sandbox controls</Link>}
    </>}
  </div>
}

function Workflow({card,confirmed,onConfirm,busy,error}: {card:Schema['Proposal'];confirmed:boolean;onConfirm:()=>void;busy:boolean;error:unknown}) {
  const [open,setOpen]=useState(false)
  const {actor}=useSession()
  const name=workNames[card.operation]
  const explanation={investigate:'Review the available recruitment records. A new review may use model credits.',
    plan:'Prepare recommended actions for this job. Planning may use model credits.',
    recover:'Start the permitted actions for this job. Actions requiring approval still wait for a separate decision. A new plan may use model credits.'}[card.operation]
  return <div className="chat-card"><h3>{card.title}</h3><p>{explanation}</p>
    {confirmed?<span className="chat-card-meta"><Check size={16}/> Workflow requested</span>:
      actor.scopes.includes('write')&&<Button type="button" onClick={()=>setOpen(true)} disabled={busy}>{name}<ChevronRight size={15}/></Button>}
    {open&&!confirmed&&<Confirm open onClose={()=>setOpen(false)} title={name} description={explanation} busy={busy} error={error} onConfirm={onConfirm}>
      <strong>{card.title}</strong>
    </Confirm>}
  </div>
}

export function ChatAttachment({card,conversationId,confirmed,confirm,busy,error,compactReview=false}: {
  card:Card;conversationId:string;confirmed:boolean;confirm:()=>void;busy:boolean;error:unknown;compactReview?:boolean
}) {
  switch(card.kind){
    case 'job': return <article className="chat-card"><div className="chat-card-title"><h3>{card.title}</h3><span>{card.health}</span></div>
      <p className="chat-card-meta">{card.client}</p>{!!card.issues.length&&<p>{card.issues.join(' · ')}</p>}
      <Link className="chat-subtle-link" to={'/jobs/'+card.job_id}>View job <ArrowUpRight size={14}/></Link></article>
    case 'review': return <article className={compactReview?'chat-review-sources':'chat-card'}>
      {!compactReview&&<><div className="chat-card-title"><h3>Review of {card.title}</h3><span>{card.status}</span></div>
      {!!card.explanation.length&&<ul className="chat-actions">{card.explanation.map(item=><li key={item}>{item}</li>)}</ul>}</>}
      {!!card.questions.length&&<details className="chat-support"><summary>What still needs checking</summary><ul>{card.questions.map(item=><li key={item}>{item}</li>)}</ul></details>}
      {!!card.records.length&&<details className="chat-support"><summary>Supporting records ({card.records.length})</summary><ul>{card.records.map((record,index)=><li key={index}>
        <strong>{record.source}</strong> · {date(record.recorded_at,true)}{record.excerpt&&<blockquote>{record.excerpt}</blockquote>}
      </li>)}</ul></details>}
      {compactReview&&<Link className="chat-subtle-link" to={'/jobs/'+card.job_id}>View job <ArrowUpRight size={14}/></Link>}
      </article>
    case 'recommendation': return <article className="chat-card"><h3>Recommended actions</h3>
      {card.actions.length?<ul className="chat-actions">{card.actions.map((item,index)=><li key={index}>{item}</li>)}</ul>:<p>No actions are available in the current plan.</p>}</article>
    case 'proposal': return <Workflow card={card} confirmed={confirmed} busy={busy} onConfirm={confirm} error={error}/>
    case 'approval': return <Approval card={card}/>
    case 'execution': return <Execution card={card} conversationId={conversationId}/>
    case 'outcome': return <article className="chat-card"><div className="chat-card-title"><h3>{card.title}</h3><span>
      {card.verification_outcome==='resolved'?'Verified issue':card.verification_outcome==='unresolved'?'Issue still open':'Outcome unconfirmed'}</span></div>
      <p>{card.summary}</p><p className="chat-card-meta">Checked {date(card.observed_at,true)}</p>
      {card.next_check&&<p className="chat-card-meta">Next check {date(card.next_check,true)}</p>}</article>
  }
}
