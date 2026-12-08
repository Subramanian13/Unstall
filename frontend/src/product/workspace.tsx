import { useState } from 'react'
import { ArrowRight, ChartNoAxesCombined, ClipboardCheck, FileSearch, Radar, ShieldCheck, Workflow } from 'lucide-react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { read, useSession, workspaceKey } from '../api'
import { Badge, Empty, Failure, Heading, Panel, Skeleton, Table, Timeline, useToast } from '../components/common'
import { Button } from '../components/ui/button'
import { date, label } from '../format'
import { useJobs } from './data'
import { inProgress, issueName, needsAttention, pipeline, progress, report, type Job } from './presentation'

export function Status({ state }: {state: {number: string; text: string}}) {
  return <Badge status={state.number}>{state.text}</Badge>
}
function stats(rows: [string, number][]) {
  return <dl className="business-metrics">{rows.map(([name,value])=><div className="panel" key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>
}
function jobIssue(job: Job) {
  const open = job.issues.filter(issue=>issue.outcome!=='resolved')
  if (open.length) return issueName(open[0].category)+(open.length>1?' + '+(open.length-1)+' more':'')
  return job.issues.length ? 'Previously flagged issues resolved' : '—'
}
function JobRows({ jobs, full = false }: {jobs: Job[]; full?: boolean}) {
  return <Table headers={full?['Job / client','Recruitment status','Pipeline health','Main issue','Recovery progress','Last activity']:
    ['Job / client','Main issue','Recovery progress','Last activity']}>{jobs.map(job=><tr key={job.id}>
    <td><Link className="record-link" to={'/jobs/'+job.id}>{job.title}</Link><small>{job.client}{job.recruiter?' · '+job.recruiter:''}</small></td>
    {full&&<><td>{label(job.status)}</td><td><Status state={pipeline(job)}/></td></>}
    <td>{jobIssue(job)}</td><td><Status state={progress(job)}/></td><td>{date(job.last_activity)}</td>
  </tr>)}</Table>
}

export function BusinessOverview() {
  const { actor, api, path } = useSession()
  const query = useJobs()
  const cache = useQueryClient()
  const toast = useToast()
  const [scanId,setScanId] = useState('')
  const scan = useMutation({mutationFn:()=>read(api.POST('/agencies/{agency_slug}/monitoring/scan',{params:{path}})),
    onSuccess: result=>{setScanId(result.scan_id);void cache.invalidateQueries({queryKey:workspaceKey(actor,'business-scan',result.scan_id)});toast('Pipeline check requested')}})
  const check = useQuery({queryKey:workspaceKey(actor,'business-scan',scanId),enabled:!!scanId,queryFn:()=>read(api.GET(
    '/agencies/{agency_slug}/monitoring/scans/{scan_id}',{params:{path:{...path,scan_id:scanId}}})),
    refetchInterval: result=>['done','failed'].includes(result.state.data?.status??'')?false:2500})
  const loadingScan = scan.isPending || (!!scanId && !check.isError && !['done','failed'].includes(check.data?.status??''))
  const flagged = Array.isArray(check.data?.result?.flagged_jobs) ? check.data.result.flagged_jobs : []
  const jobs = query.data ?? []
  const totals = report(jobs)
  const attention = jobs.filter(needsAttention).sort((a,b)=>Number(b.pending_decisions>0)-Number(a.pending_decisions>0)||b.last_activity.localeCompare(a.last_activity))
  const events = jobs.filter(job=>job.reviewed_at).sort((a,b)=>b.last_activity.localeCompare(a.last_activity)).slice(0,5)
  return <><Heading title="Overview" summary="See which roles need attention and what’s being done to move them forward."
    actions={actor.scopes.includes('write')&&<Button disabled={loadingScan} onClick={()=>scan.mutate()}><Radar size={17}/>{loadingScan?'Checking pipeline…':'Check pipeline'}</Button>}/>
    {scan.isError&&<Failure error={scan.error} retry={()=>scan.mutate()}/>} {check.isError&&<Failure error={check.error} retry={()=>void check.refetch()}/>}
    {check.data?.status==='failed'&&<p className="notice">Recruitment records were temporarily unavailable. You can check again.</p>}
    {check.data?.status==='done'&&<Panel title="Pipeline check complete" subtitle={`${flagged.length} ${flagged.length===1?'job may':'jobs may'} need a closer look. A review confirms whether there is a blocker.`}>
      {flagged.length>0&&<ul className="scan-links">{jobs.filter(job=>flagged.includes(job.id)).map(job=><li key={job.id}><Link className="text-link" to={'/jobs/'+job.id}>{job.title}</Link></li>)}</ul>}
    </Panel>}
    {query.isPending&&<Skeleton/>}{query.isError&&<Failure error={query.error} retry={()=>void query.refetch()}/>}
    {query.data&&<>
      {stats([['Active jobs',totals.activeJobs],['Jobs needing attention',totals.attention],['Actions awaiting approval',totals.decisions],['Verified resolved issues',totals.resolved]])}
      <Panel title="Jobs needing attention" actions={<Link to="/jobs?view=attention" className="text-link">See all jobs <ArrowRight size={16}/></Link>}>
        {attention.length?<JobRows jobs={attention.slice(0,8)}/>:<Empty title="No confirmed blockers on open jobs">Open Jobs to see the full pipeline, including roles awaiting their first review.</Empty>}
      </Panel>
      <Panel title="Recent activity"><Timeline rows={events.map(job=>({id:job.id,title:job.title,time:job.last_activity,detail:
        <Link className="text-link" to={'/jobs/'+job.id}>{job.issues.length?progress(job).text:pipeline(job).text}</Link>}))}/></Panel>
    </>}
  </>
}

const filters: Record<string,[string,(job: Job)=>boolean]> = {
  all:['All jobs',()=>true], attention:['Needs attention',needsAttention], approval:['Waiting for approval',job=>job.pending_decisions>0],
  recovery:['Recovery in progress',inProgress], resolved:['Resolved issues',job=>job.issues.some(issue=>issue.outcome==='resolved')],
  healthy:['Healthy or paused jobs',job=>job.status==='paused'||(job.status==='open'&&job.health==='healthy'&&job.review_status==='completed')],
}
export function Jobs() {
  const query = useJobs()
  const [parameters,setParameters] = useSearchParams()
  const [search,setSearch] = useState('')
  const filter = Object.hasOwn(filters,parameters.get('view')??'') ? parameters.get('view')! : 'all'
  const jobs = query.data?.filter(job=>filters[filter][1](job)&&[job.title,job.client,job.recruiter].join(' ').toLowerCase().includes(search.trim().toLowerCase())) ?? []
  return <><Heading title="Jobs" summary="Review every role, from its recruitment status to the issues holding it up."/>
    <Panel title="Recruitment pipeline">
      <div className="filters"><label>View<select value={filter} onChange={event=>setParameters(event.target.value==='all'?{}:{view:event.target.value})}>
        {Object.entries(filters).map(([key,[name]])=><option key={key} value={key}>{name}</option>)}</select></label>
        <label>Search jobs<input type="search" value={search} onChange={event=>setSearch(event.target.value)} placeholder="Job, client, or recruiter"/></label></div>
      {query.isPending&&<Skeleton/>}{query.isError&&<Failure error={query.error} retry={()=>void query.refetch()}/>}
      {query.data&&(jobs.length?<JobRows jobs={jobs} full/>:<Empty title="No jobs match this view">Try a different filter or search.</Empty>)}
    </Panel></>
}

export function Reports() {
  const query=useJobs()
  const totals=report(query.data??[])
  return <><Heading title="Reports" summary="Review open issues, verified outcomes and approval workload for this sandbox workspace."/>
    {query.isPending&&<Skeleton/>}{query.isError&&<Failure error={query.error} retry={()=>void query.refetch()}/>}
    {query.data&&<><p className="report-period"><strong>Current snapshot</strong> · {date(new Date(query.dataUpdatedAt).toISOString(),true)} · {query.data.length} jobs across all recruitment statuses</p>
      {stats([['Issues identified',totals.issues],['Issues verified resolved',totals.resolved],['Issues still open',totals.issues-totals.resolved],['Jobs in recovery',totals.recoveries]])}
      <div className="detail-grid"><Panel title="What is holding up jobs" subtitle="Confirmed issues from the latest reliable review of each job">
        {totals.categories.length?<Table headers={['Common blocker','Issues','Share of identified issues']}>{totals.categories.map(([category,count])=><tr key={category}><td>{label(category)}</td><td>{count}</td><td>{Math.round(count/totals.issues*100)}%</td></tr>)}</Table>:<Empty title="No confirmed issues yet"/>}
      </Panel><Panel title="Work still to do"><dl className="facts panel-body"><div><dt>Pending decisions</dt><dd>{totals.decisions}</dd></div><div><dt>Issues still open after checks</dt><dd>{totals.unresolved}</dd></div><div><dt>Other open issues or outcomes unconfirmed</dt><dd>{totals.open}</dd></div></dl></Panel></div>
      <p className="muted small">A job can have more than one issue. A verified resolution records a cleared blocker. Recruitment close or fill status is tracked separately.</p>
    </>}
  </>
}

const tools = [
  ['Conversation diagnostics','Model provenance, usage and response time.','/developer/chat',FileSearch],
  ['Investigations','Source records, hypotheses, validation and tool activity.','/investigations',FileSearch],
  ['Recovery Plans','Versions, approval policy and action dependencies.','/recovery-plans',Workflow],
  ['Approval records','Payload bindings, expiry and approval metadata.','/approvals',ShieldCheck],
  ['Executions','Action attempts, delivery receipts and verification evidence.','/executions',ClipboardCheck],
  ['Evaluation Lab','Benchmarks, model usage, cost and reliability results.','/evaluation',ChartNoAxesCombined],
] as const
export function Developer() {
  return <><Heading title="Developer Console" summary="Inspect how Unstall reached decisions and carried out recovery work."/>
    <div className="developer-grid">{tools.map(([title,summary,to,Icon])=><Link className="panel developer-card" to={to} key={to}>
      <Icon size={21}/><div><h2>{title}</h2><p>{summary}</p></div><ArrowRight size={17}/></Link>)}</div></>
}
