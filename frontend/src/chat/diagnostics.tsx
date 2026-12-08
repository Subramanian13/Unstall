import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { read, useSession, workspaceKey } from '../api'
import { Empty, Failure, Heading, Panel, Skeleton } from '../components/common'

export function ChatDiagnostics() {
  const {actor,api,path}=useSession()
  const [conversation,setConversation]=useState('')
  const [turn,setTurn]=useState('')
  const allowed=actor.scopes.includes('write')||actor.scopes.includes('catalog')
  const list=useQuery({queryKey:workspaceKey(actor,'chat-list'),enabled:allowed,queryFn:()=>read(api.GET('/agencies/{agency_slug}/chat/conversations',{params:{path}}))})
  const thread=useQuery({queryKey:workspaceKey(actor,'chat-diagnostics-thread',conversation),enabled:allowed&&!!conversation,
    queryFn:()=>read(api.GET('/agencies/{agency_slug}/chat/conversations/{conversation_id}',{params:{path:{...path,conversation_id:conversation}}}))})
  const usage=useQuery({queryKey:workspaceKey(actor,'chat-diagnostics-turn',conversation,turn),enabled:allowed&&!!turn,
    queryFn:()=>read(api.GET('/agencies/{agency_slug}/chat/conversations/{conversation_id}/turns/{turn_id}/diagnostics',
      {params:{path:{...path,conversation_id:conversation,turn_id:turn}}}))})
  return <><Heading title="Conversation diagnostics" summary="Inspect provenance, metered usage and response time for your saved conversations."/>
    {!allowed?<Empty title="An operator credential is required"/>:<Panel title="Turn diagnostics">
      <div className="filters"><label>Conversation<select value={conversation} onChange={e=>{setConversation(e.target.value);setTurn('')}}>
        <option value="">Choose a conversation</option>{list.data?.map(item=><option key={item.id} value={item.id}>{item.title}</option>)}
      </select></label><label>Message<select value={turn} onChange={e=>setTurn(e.target.value)} disabled={!thread.data}>
        <option value="">Choose a completed message</option>{thread.data?.turns.filter(item=>item.answer).map(item=><option key={item.id} value={item.id}>{item.message.slice(0,85)}</option>)}
      </select></label></div>
      {list.isPending&&<Skeleton/>}{list.isError&&<Failure error={list.error} retry={()=>void list.refetch()}/>}
      {thread.isError&&<Failure error={thread.error} retry={()=>void thread.refetch()}/>}
      {usage.isError&&<Failure error={usage.error} retry={()=>void usage.refetch()}/>}
      {usage.data&&<dl className="facts panel-body">
        <div><dt>Provenance</dt><dd>{usage.data.provenance}</dd></div><div><dt>Model calls</dt><dd>{usage.data.model_calls??0}</dd></div>
        <div><dt>Tool calls</dt><dd>{usage.data.tool_calls??0}</dd></div><div><dt>Input / output tokens</dt><dd>{usage.data.input_tokens??0} / {usage.data.output_tokens??0}</dd></div>
        <div><dt>Estimated expenditure</dt><dd>{usage.data.metering_complete===false?'Incomplete metering':`$${(usage.data.estimated_cost_usd??0).toFixed(4)}`}</dd></div>
        <div><dt>Processing time</dt><dd>{usage.data.elapsed_ms===undefined?'—':`${(usage.data.elapsed_ms/1000).toFixed(2)} s`}</dd></div>
        {usage.data.error&&<div><dt>Reported status</dt><dd>{usage.data.error}</dd></div>}
      </dl>}
    </Panel>}</>
}
