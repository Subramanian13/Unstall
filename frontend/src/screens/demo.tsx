import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Clock3, FlaskConical } from 'lucide-react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { read, useSession, workspaceKey } from '../api'
import { Badge, Code, Confirm, Empty, Failure, Heading, Panel, Skeleton, useToast } from '../components/common'
import { Button } from '../components/ui/button'
import { date, label } from '../format'
import { useJobs } from '../product/data'
import { issueName } from '../product/presentation'

export function Demo() {
  const { actor, api, path }=useSession()
  const cache=useQueryClient()
  const jobs=useJobs()
  const navigate=useNavigate()
  const toast=useToast()
  const [params,setParams]=useSearchParams()
  const id=params.get('execution')??''
  const jobId=params.get('job')??''
  const chatId=params.get('chat')??''
  const returnChat=/^[0-9a-f-]{36}$/i.test(chatId)
  const [scenario,setScenario]=useState('')
  const [finding,setFinding]=useState('')
  const [kind,setKind]=useState('')
  const [confirm,setConfirm]=useState<'pause'|'reset'|null>(null)
  const operator=actor.scopes.includes('write')
  const scenarios=useQuery({queryKey:workspaceKey(actor,'demo-scenarios'),enabled:operator,
    queryFn:()=>read(api.GET('/agencies/{agency_slug}/demo/scenarios',{params:{path}}))})
  const executions=useQuery({queryKey:workspaceKey(actor,'demo-executions'),enabled:operator,
    queryFn:()=>read(api.GET('/agencies/{agency_slug}/executions',{params:{path,query:{limit:50}}}))})
  const kinds=useQuery({queryKey:workspaceKey(actor,'demo-kinds'),enabled:operator,
    queryFn:()=>read(api.GET('/agencies/{agency_slug}/demo/observation-kinds',{params:{path}}))})
  const schedule=useQuery({queryKey:workspaceKey(actor,'demo-schedule',id),enabled:operator&&!!id,
    refetchInterval: result=>result.state.data?.length?2500:false,
    queryFn:()=>read(api.GET('/agencies/{agency_slug}/executions/{execution_id}/verification-schedule',{params:{path:{...path,execution_id:id}}}))})
  const prepare=useMutation({mutationFn:()=>read(api.POST('/agencies/{agency_slug}/demo/scenarios/{key}/prepare',{params:{path:{...path,key:scenario}}})),
    onSuccess:async result=>{
      const review=await read(api.GET('/agencies/{agency_slug}/investigations/{investigation_id}',{params:{path:{...path,investigation_id:result.investigation_id}}}))
      toast('Sample job is ready');void cache.invalidateQueries();navigate('/jobs/'+review.job_id)
    }})
  const observe=useMutation({mutationFn:()=>read(api.POST('/agencies/{agency_slug}/demo/executions/{execution_id}/observe',{
    params:{path:{...path,execution_id:id}},body:{finding_id:finding,kind}})),
    onSuccess:()=>toast('Fictional response recorded')})
  const advance=useMutation({mutationFn:()=>read(api.POST('/agencies/{agency_slug}/demo/executions/{execution_id}/advance',{params:{path:{...path,execution_id:id}}})),
    onSuccess:result=>{toast(result.checks_queued ? result.checks_queued+' due checks queued' : 'No pending checks to advance');void schedule.refetch()}})
  const pause=useMutation({mutationFn:()=>read(api.POST('/agencies/{agency_slug}/demo/pause-fixture',{params:{path}})),
    onSuccess:()=>{setConfirm(null);toast('Stale-context fixture paused');void cache.invalidateQueries()}})
  const returnJobId=jobId||executions.data?.find(row=>row.id===id)?.job_id
  const selectedJob=jobs.data?.find(job=>job.id===returnJobId)
  return <><Heading title="Sandbox controls" summary="Prepare scripted scenarios and control fictional outcome evidence."/>
    <div className="notice demo-notice"><FlaskConical size={18}/>Local development only. These controls use synthetic sources and a controlled verification clock.</div>
    {!operator?<Empty title="An operator credential is required">Connect with the operator for the selected scenario’s agency.</Empty>:<>
      <Panel title="Prepare scenario" subtitle="Scripted reasoning uses the real MCP, policy and persistence services without provider calls.">
        <div className="panel-body stack">{scenarios.isPending&&<Skeleton/>}{scenarios.isError&&<Failure error={scenarios.error} retry={()=>void scenarios.refetch()}/>}
          <label className="field">Scenario<select value={scenario} onChange={event=>setScenario(event.target.value)}>
            <option value="">Choose a scenario</option>{Object.entries(scenarios.data??{}).map(([key,name])=><option value={key} key={key}>{name}</option>)}</select></label>
          <div className="inline-status"><Button disabled={!scenario||prepare.isPending} onClick={()=>prepare.mutate()}>{prepare.isPending?'Preparing…':'Prepare scripted scenario'}</Button>
            {scenarios.data?.F&&<Button variant="outline" onClick={()=>setConfirm('pause')}>Pause stale-context fixture</Button>}</div>
          {prepare.isError&&<Failure error={prepare.error}/>}<p className="muted">Copperbyte hosts feedback recovery, Meridian hosts the commitment, multi-blocker, no-response and healthy cases, and Shiftbridge hosts stale context.</p>
        </div>
      </Panel>
      <Panel title="Fictional response and controlled clock"><div className="panel-body stack">
        <label className="field">Execution<select value={id} onChange={event=>{setParams(event.target.value?{execution:event.target.value}:{});setFinding('')}}>
          <option value="">Select an execution</option>{executions.data?.map(row=><option key={row.id} value={row.id}>{jobs.data?.find(job=>job.id===row.job_id)?.title??'Recruitment job'} · {date(row.updated_at)}</option>)}</select></label>
        {executions.isError&&<Failure error={executions.error} retry={()=>void executions.refetch()}/>}
        {id&&<><Link className="text-link" to={returnChat ? '/chat/'+chatId : returnJobId ? '/jobs/'+returnJobId : '/jobs'}>{returnChat?'Return to conversation':'Return to job'}</Link>
          <div className="filters demo-fields"><label>Scheduled finding<select value={finding} onChange={event=>setFinding(event.target.value)}>
            <option value="">Choose a finding</option>{schedule.data?.map(item=>{
              const issue=selectedJob?.issues.find(entry=>entry.id===item.finding_id)
              return <option value={item.finding_id} key={item.id}>{issue?issueName(issue.category):'Follow-up '+item.attempt} · {date(item.due_at)}</option>
            })}</select></label>
          <label>Fictional response<select value={kind} onChange={event=>setKind(event.target.value)}><option value="">Choose an observation</option>
            {kinds.data?.map(item=><option key={item} value={item}>{label(item)}</option>)}</select></label></div>
          {schedule.isError&&<Failure error={schedule.error} retry={()=>void schedule.refetch()}/>}
          {kinds.isError&&<Failure error={kinds.error} retry={()=>void kinds.refetch()}/>}
          <div className="inline-status"><Button disabled={!finding||!kind||observe.isPending} onClick={()=>observe.mutate()}>Record fictional response</Button>
            <Button variant="outline" disabled={advance.isPending||!schedule.data?.length} onClick={()=>advance.mutate()}><Clock3 size={16}/>Advance clock and queue checks</Button></div>
          {(observe.isError||advance.isError)&&<Failure error={observe.error??advance.error}/>}
          {advance.data&&<Badge status="queued">{advance.data.checks_queued} checks queued</Badge>}
        </>}
      </div></Panel>
      <Panel title="Reset demo data"><div className="panel-body"><p>The local reset command recreates the isolated demo volumes and leaves the primary sandbox and saved evaluations intact.</p>
        <Button variant="outline" onClick={()=>setConfirm('reset')}>Review reset command</Button></div></Panel>
    </>}
    {confirm==='pause'&&<Confirm open onClose={()=>setConfirm(null)} title="Pause demo job" description="This changes the designated Shiftbridge fixture so preflight can detect stale evidence."
      busy={pause.isPending} error={pause.error} onConfirm={()=>pause.mutate()}/>}
    {confirm==='reset'&&<Confirm open onClose={()=>setConfirm(null)} title="Copy reset command" description="Running this command deletes the isolated demo records. The console cannot delete volumes."
      busy={false} danger onConfirm={()=>{void navigator.clipboard?.writeText('sh scripts/demo_compose.sh reset --delete-demo-data').then(()=>toast('Reset command copied'),()=>toast('Select and copy the command manually'))}}>
      <Code value="sh scripts/demo_compose.sh reset --delete-demo-data"/>
    </Confirm>}
  </>
}
