import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowDown, ArrowUp, ArrowUpRight, CalendarClock, ClipboardCheck, FlaskConical, LayoutDashboard, LogOut, Mail, Menu, Plus, Search, Sparkles, Users } from 'lucide-react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, NavLink, Route, Routes, useLocation, useNavigate, useParams } from 'react-router-dom'
import { read, useSession, workspaceKey, type Client, type Schema } from '../api'
import { Button } from '../components/ui/button'
import { Empty, Failure, Skeleton } from '../components/common'
import { date } from '../format'
import { Approval, ChatAttachment, Execution } from './cards'
import './chat.css'

export const QUESTIONS = [
  ['Which jobs need my attention?', 'Identify stalled pipelines', Search],
  ['Where are candidates getting stuck?', 'Investigate bottlenecks', Users],
  ['Which clients need a follow-up?', 'Review pending responses', Mail],
  ['What actions need my approval?', 'Review recommended actions', ClipboardCheck],
] as const

export function Landing({send,disabled}: {send:(message:string)=>void;disabled:boolean}) {
  return <section className="chat-landing" aria-labelledby="chat-welcome">
    <div className="chat-welcome-mark"><Sparkles size={28}/></div>
    <h1 id="chat-welcome">How can I help with your recruitment pipeline?</h1>
    <p>Find bottlenecks, take action and keep your recruitment moving.</p>
    <div className="chat-starters">{QUESTIONS.map(([question,hint,Icon])=><button type="button" key={question} disabled={disabled} onClick={()=>send(question)}>
      <Icon size={22}/><strong>{question}</strong><span>{hint}</span>
    </button>)}</div>
  </section>
}

function useWorklist() {
  const {actor,api,path}=useSession()
  return useQuery({queryKey:workspaceKey(actor,'chat-worklist'),queryFn:()=>read(api.GET('/agencies/{agency_slug}/chat/worklist',{params:{path}})),refetchInterval:8000})
}

export function ChatLayout() {
  const {actor,api,path,logout}=useSession()
  const [sidebar,setSidebar]=useState(false)
  const nav=useRef<HTMLElement>(null)
  const toggle=useRef<HTMLButtonElement>(null)
  const location=useLocation()
  const work=useWorklist()
  const history=useQuery({queryKey:workspaceKey(actor,'chat-list'),queryFn:()=>read(api.GET('/agencies/{agency_slug}/chat/conversations',{params:{path}})),refetchInterval:10000})
  useEffect(()=>{document.title='Unstall · Recruitment assistant'},[])
  useEffect(()=>{setSidebar(false)},[location.pathname])
  useEffect(()=>{
    if(!sidebar) return
    nav.current?.querySelector('a')?.focus()
    function close(event:KeyboardEvent) {if(event.key==='Escape'){setSidebar(false);toggle.current?.focus()}}
    window.addEventListener('keydown',close)
    return ()=>window.removeEventListener('keydown',close)
  },[sidebar])
  return <div className="chat-shell">
    <a href="#chat-main" className="skip-link">Skip to chat</a>
    <header className="chat-header">
      <div><button type="button" ref={toggle} className="chat-mobile" aria-label="Open chat navigation" aria-expanded={sidebar} onClick={()=>setSidebar(!sidebar)}><Menu size={20}/></button>
        <Link className="chat-wordmark" to="/chat">unstall<span>.</span></Link></div>
      <div className="chat-account"><span className="chat-sandbox"><FlaskConical size={13}/> Sandbox workspace</span><span className="chat-identity"><strong>{actor.agency_name}</strong><small>{actor.actor}</small></span><button type="button" onClick={logout} aria-label="Switch credential" title="Switch credential"><LogOut size={18}/></button></div>
    </header>
    {sidebar&&<button type="button" className="chat-scrim" aria-label="Close chat navigation" onClick={()=>setSidebar(false)}/>}
    <aside className={'chat-sidebar'+(sidebar?' chat-sidebar-open':'')} ref={nav} aria-label="Chat navigation">
      <NavLink end to="/chat" className="chat-new"><Plus size={18}/> New chat</NavLink>
      <div className="chat-history"><h2>Recent conversations</h2>
        {history.isPending&&<p>Loading conversations…</p>}{history.isError&&<Button variant="ghost" onClick={()=>void history.refetch()}>Retry history</Button>}
        {history.data?.map(item=><NavLink end key={item.id} to={'/chat/'+item.id} title={item.title}>{item.title}</NavLink>)}
        {history.data?.length===0&&<p>Your conversations will appear here.</p>}
      </div>
      <nav className="chat-links" aria-label="Workspace tools">
        <NavLink to="/chat/approvals"><ClipboardCheck size={17}/> Approvals {!!work.data?.approvals?.length&&<span>{work.data.approvals.length}</span>}</NavLink>
        <NavLink to="/chat/follow-ups"><CalendarClock size={17}/> Active follow-ups</NavLink>
      </nav>
      <div className="chat-secondary"><Link to="/overview"><LayoutDashboard size={17}/> Operations Console <ArrowUpRight size={13}/></Link>
        {actor.demo&&actor.scopes.includes('write')&&<Link to="/demo"><FlaskConical size={16}/> Sandbox controls</Link>}</div>
    </aside>
    <main className="chat-main" id="chat-main"><Routes>
      <Route path="approvals" element={<Worklist mode="approvals"/>}/>
      <Route path="follow-ups" element={<Worklist mode="followups"/>}/>
      <Route path=":conversationId?" element={<Conversation/>}/>
    </Routes></main>
  </div>
}

function Worklist({mode}: {mode:'approvals'|'followups'}) {
  const query=useWorklist()
  const {actor}=useSession()
  return <section className="chat-worklist"><h1>{mode==='approvals'?'Approvals':'Active follow-ups'}</h1>
    <p>{mode==='approvals'?'Review the exact action and decide whether it can proceed.':'See what’s in progress and when Unstall will check again.'}</p>
    {query.isPending&&<Skeleton/>}{query.isError&&<Failure error={query.error} retry={()=>void query.refetch()}/>}
    {mode==='approvals'&&query.data&&<>
      {!actor.scopes.includes('approve')&&<p className="chat-note">An independent approver can make decisions on these requests.</p>}
      {query.data.approvals?.length?query.data.approvals.map(card=>{
        const related=query.data?.approval_links?.[card.approval_id]
        return <div className="chat-followup" key={card.approval_id}><Approval card={card}/>{related&&<Link className="chat-subtle-link" to={'/chat/'+related}>Open related conversation <ArrowUpRight size={13}/></Link>}</div>
      }):<Empty title="No actions awaiting approval"/>}
    </>}
    {mode==='followups'&&query.data&&<>{query.data.appointments?.length?query.data.appointments.map(card=>{
      const conversation=query.data?.conversation_links?.[card.execution_id]
      return <div className="chat-followup" key={card.execution_id}><Execution card={card} conversationId={conversation}/>
        {conversation&&<Link className="chat-subtle-link" to={'/chat/'+conversation}>Open related conversation <ArrowUpRight size={13}/></Link>}</div>
    }):<Empty title="No active follow-ups"/>}</>}
  </section>
}

type Submission={conversationId:string; requestId:string; text:string; create:boolean}
type TimelineItem={id:string; date:string; text?:string; answer?:Schema['Answer']|null; turn?:Schema['TurnView']}
const active=(turn:Schema['TurnView'])=>['queued','dispatching','running'].includes(turn.status)

async function followTurn(api:Client, path:{agency_slug:string;conversation_id:string;turn_id:string}, signal:AbortSignal,
  update:(turn:Schema['TurnView'])=>void) {
  const stream=await read(api.GET('/agencies/{agency_slug}/chat/conversations/{conversation_id}/turns/{turn_id}/stream',
    {params:{path},parseAs:'stream',signal}))
  if(!stream) return
  const reader=stream.pipeThrough(new TextDecoderStream()).getReader()
  let buffer=''
  try {
    for (;;) {
      const {value,done}=await reader.read()
      if(done) return
      buffer+=value
      const events=buffer.split('\n\n')
      buffer=events.pop()??''
      for(const event of events) {
        if(!event.startsWith('data: ')) continue
        const turn:Schema['TurnView']=JSON.parse(event.slice(6))
        update(turn)
        if(!active(turn)) return
      }
    }
  } finally {
    await reader.cancel().catch(()=>{})
    reader.releaseLock()
  }
}

function Conversation() {
  const id=useParams().conversationId
  const {actor,api,path}=useSession()
  const navigate=useNavigate()
  const cache=useQueryClient()
  const [draft,setDraft]=useState('')
  const [pending,setPending]=useState<Submission|null>(null)
  const [older,setOlder]=useState<Schema['TurnView'][]>([])
  const [cursor,setCursor]=useState<string|null>(null)
  const [streamed,setStreamed]=useState<Schema['TurnView']>()
  const bottom=useRef<HTMLDivElement>(null)
  const position=useRef(true)
  const body=useRef<HTMLDivElement>(null)
  const input=useRef<HTMLTextAreaElement>(null)
  const key=workspaceKey(actor,'chat-view',id??'')
  const query=useQuery({queryKey:key,enabled:!!id,queryFn:()=>read(api.GET('/agencies/{agency_slug}/chat/conversations/{conversation_id}',
    {params:{path:{...path,conversation_id:id!}}})),refetchInterval:s=>s.state.data?.turns.some(active)?1000:6000, staleTime:0})
  useEffect(()=>{setOlder([]);setCursor(null);setDraft('');position.current=true},[id])
  const readOlder=useMutation({mutationFn:(before:string)=>read(api.GET('/agencies/{agency_slug}/chat/conversations/{conversation_id}',
    {params:{path:{...path,conversation_id:id!},query:{before}}})),onSuccess:page=>{setOlder(previous=>[...page.turns,...previous]);setCursor(page.older_than??null)}})
  const submit=useMutation({mutationFn:async(request:Submission)=>{
    if(request.create) await read(api.POST('/agencies/{agency_slug}/chat/conversations',{params:{path},body:{id:request.conversationId}}))
    return read(api.POST('/agencies/{agency_slug}/chat/conversations/{conversation_id}/turns',{params:{path:{...path,conversation_id:request.conversationId}},body:{request_id:request.requestId,message:request.text}}))
  },onSuccess:(turn,request)=>{
    const target=workspaceKey(actor,'chat-view',request.conversationId)
    cache.setQueryData<Schema['ChatView']>(target,current=>current ? {...current,turns:current.turns.some(item=>item.id===turn.id)?current.turns:[...current.turns,turn]}:{conversation:{id:request.conversationId,title:'New conversation',updated_at:turn.created_at},turns:[turn],notices:[]})
    setPending(null);setDraft('');position.current=true
    if(!id) navigate('/chat/'+request.conversationId)
    void cache.invalidateQueries({queryKey:target});void cache.invalidateQueries({queryKey:workspaceKey(actor,'chat-list')})
  }})
  const confirmation=useMutation({mutationFn:(turnId:string)=>read(api.POST('/agencies/{agency_slug}/chat/conversations/{conversation_id}/turns/{turn_id}/confirm',
    {params:{path:{...path,conversation_id:id!,turn_id:turnId}}})),onSuccess:turn=>{
      cache.setQueryData<Schema['ChatView']>(key,current=>current?{...current,turns:current.turns.some(item=>item.id===turn.id)?current.turns:[...current.turns,turn]}:current)
      position.current=true;void query.refetch()
    }})
  const recent=query.data?.turns??[]
  const activeTurn=recent.find(active)
  const turnId=activeTurn?.id
  const agency=path.agency_slug
  useEffect(()=>{
    if(!id||!turnId) return
    const controller=new AbortController()
    void followTurn(api,{agency_slug:agency,conversation_id:id,turn_id:turnId},controller.signal,turn=>{
      if(controller.signal.aborted) return
      setStreamed(turn)
      if(!active(turn)) {
        const target=workspaceKey(actor,'chat-view',id)
        void cache.cancelQueries({queryKey:target})
        cache.setQueryData<Schema['ChatView']>(target,current=>current?{...current,
          turns:current.turns.map(row=>row.id===turn.id?turn:row)}:current)
        void cache.invalidateQueries({queryKey:target})
      }
    }).catch(()=>{}) // The existing transcript refresh also recovers interrupted streams.
    return ()=>controller.abort()
  },[id,turnId,api,agency,actor,cache])
  const currentTurn=streamed?.id===turnId?streamed:activeTurn
  const activeProgress=currentTurn?.progress
  const preview=currentTurn?.preview
  const notices=query.data?.notices??[]
  const timeline:TimelineItem[]=[...older,...recent].flatMap(turn=>[
    {id:turn.id+'-user',date:turn.created_at,text:turn.message},
    ...(turn.answer?[{id:turn.id+'-answer',date:turn.completed_at??turn.created_at,answer:turn.answer,turn}]:[]),
  ])
  timeline.push(...notices.map(notice=>({id:notice.id,date:notice.created_at,answer:notice.answer})))
  timeline.sort((a,b)=>a.date.localeCompare(b.date))
  useEffect(()=>{if(position.current) bottom.current?.scrollIntoView({block:'end'})},[timeline.at(-1)?.id,activeProgress,preview,pending?.requestId])
  function send(message:string) {
    const text=message.trim()
    if(!text||submit.isPending||activeTurn||pending) return
    const entry={conversationId:id??crypto.randomUUID(),requestId:crypto.randomUUID(),text,create:!id}
    setPending(entry);position.current=true;submit.mutate(entry)
  }
  const disabled=submit.isPending||!!activeTurn||!!pending||confirmation.isPending||(!!id&&query.isPending)
  function formSubmit(event:FormEvent<HTMLFormElement>) {event.preventDefault();send(draft)}
  const firstPage=older.length===0 ? query.data?.older_than : cursor
  return <div className={'chat-thread'+(!timeline.length&&!pending&&!id?' chat-thread-empty':'')}>
    <div ref={body} className="chat-scroll" onScroll={()=>{
      const element=body.current
      if(element) position.current=element.scrollHeight-element.scrollTop-element.clientHeight<150
    }}>
      <div className="chat-content">
        {!timeline.length&&!id&&!pending&&<Landing send={send} disabled={disabled}/>}
        {id&&query.isPending&&!timeline.length&&<Skeleton/>}
        {query.isError&&<Failure error={query.error} retry={()=>void query.refetch()}/>}
        {!timeline.length&&id&&query.data&&!pending&&<Landing send={send} disabled={disabled}/>}
        {firstPage&&<Button variant="ghost" className="chat-load-older" disabled={readOlder.isPending} onClick={()=>readOlder.mutate(firstPage)}>Load earlier messages</Button>}
        {readOlder.isError&&<Failure error={readOlder.error}/>}
        {timeline.map(item=>item.text!==undefined?<div className="chat-user" key={item.id}>{item.text}</div>:<section className="chat-reply" key={item.id} aria-label="Unstall response">
          <div className="chat-avatar"><Sparkles size={18}/></div><div className="chat-reply-body">
            <p className="chat-reply-text">{item.answer?.text}</p>
            {item.answer?.attachments?.filter(card=>!item.answer?.review_explained||!['job','recommendation'].includes(card.kind)
              || !item.answer.attachments?.some(review=>review.kind==='review'&&review.job_id===card.job_id))
              .map((card,index)=><ChatAttachment key={`${card.kind}-${index}`} card={card} conversationId={id??''}
              compactReview={item.answer?.review_explained}
              confirmed={recent.some(row=>row.confirms_turn_id===item.turn?.id)||older.some(row=>row.confirms_turn_id===item.turn?.id)}
              confirm={()=>{if(item.turn)confirmation.mutate(item.turn.id)}} busy={confirmation.isPending||!!activeTurn} error={confirmation.error}/>)}
            {item.id===timeline.at(-1)?.id&&item.answer?.suggestions?.map(suggestion=><Button type="button" variant="outline"
              className="chat-suggestion" key={suggestion} disabled={disabled} onClick={()=>send(suggestion)}>{suggestion}</Button>)}
            {!!item.answer?.unreviewed_open_jobs&&<p className="chat-note">{item.answer.unreviewed_open_jobs===1
              ? '1 open job is still waiting for its first review.'
              : `${item.answer.unreviewed_open_jobs} open jobs are still waiting for their first review.`}</p>}
          </div>
        </section>)}
        {pending&&<div className="chat-user">{pending.text}</div>}
        {preview?<section className="chat-reply" aria-label="Unstall is writing" aria-busy="true">
          <div className="chat-avatar"><Sparkles size={18}/></div><div className="chat-reply-body"><p className="chat-reply-text">{preview}</p></div>
        </section>:(activeTurn||submit.isPending)&&<div className="chat-progress" role="status"><span><Sparkles size={15}/></span>{activeProgress??'Submitting your message'}…</div>}
        {submit.isError&&pending&&<div className="chat-send-error"><Failure error={submit.error}/><div><Button variant="outline" onClick={()=>submit.mutate(pending)}>Retry delivery</Button>
          <Button variant="ghost" onClick={()=>{setDraft(pending.text);setPending(null);submit.reset();input.current?.focus()}}>Edit message</Button></div></div>}
        <div ref={bottom}/>
      </div>
    </div>
    <div className="chat-composer-wrap">
      {!!timeline.length&&<button type="button" className="chat-jump" title="Scroll to latest message" aria-label="Scroll to latest message" onClick={()=>bottom.current?.scrollIntoView({block:'end',behavior:'smooth'})}><ArrowDown size={16}/></button>}
      <form className="chat-composer" onSubmit={formSubmit}>
        <textarea ref={input} rows={2} maxLength={2000} aria-label="Message Unstall" placeholder="Ask about your recruitment pipeline…" value={draft}
          onChange={event=>setDraft(event.target.value)} onKeyDown={event=>{if(event.key==='Enter'&&!event.shiftKey&&!event.nativeEvent.isComposing){event.preventDefault();send(draft)}}}/>
        <div><span>Recruitment assistant</span><button type="submit" aria-label="Send message" disabled={disabled||!draft.trim()}><ArrowUp size={21}/></button></div>
      </form>
      <p className="chat-footnote">Sandbox workspace · Fictional recruitment data</p>
    </div>
  </div>
}
