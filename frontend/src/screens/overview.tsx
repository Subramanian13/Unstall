import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Activity, ArrowDownRight, ArrowRight, CircleCheck, ClipboardCheck, Radar, SearchCheck, TriangleAlert } from 'lucide-react'
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from 'recharts'
import { read, useDirectory, useSession, workspaceKey, type Schema } from '../api'
import { Badge, Empty, Failure, Heading, Panel, Skeleton, Table, Timeline, useToast } from '../components/common'
import { Button } from '../components/ui/button'
import { date, label } from '../format'

const colors = ['#16766c', '#7b9d97', '#cc8625', '#577a9f', '#b85c5c', '#a5b1b9']
export function Metrics({ data, active }: {data: Schema['CommandCentre']; active: number}) {
  const cards = [
    {label:'At-risk jobs', value:data.at_risk_jobs, icon:TriangleAlert, color:'amber', note:'Open jobs with a confirmed blocker'},
    {label:'Active investigations', value:data.active_investigations, icon:SearchCheck, color:'blue', note:'Investigations currently running'},
    {label:'Active recoveries', value:active, icon:Activity, color:'teal', note:'Executions with work in progress'},
    {label:'Pending approvals', value:data.pending_approvals, icon:ClipboardCheck, color:'amber', note:'Decisions awaiting an approver'},
    {label:'Verified resolutions', value:data.verified_resolutions, icon:CircleCheck, color:'teal', note:'Executions verified by evidence'},
  ]
  return <div className="metrics">{cards.map(({label, value, icon:Icon, color, note}) => <div className="metric panel" key={label}>
    <div className="metric-top"><span>{label}</span><span className={'metric-icon metric-' + color}><Icon size={17}/></span></div>
    <div className="metric-value">{value}</div><div className="metric-note">{note}</div>
  </div>)}</div>
}
export function Overview() {
  const {actor, api, path} = useSession()
  const cache = useQueryClient()
  const toast = useToast()
  const directory = useDirectory()
  const [scanId, setScanId] = useState('')
  const [client, setClient] = useState('')
  const [jobStatus, setJobStatus] = useState('')
  const [risk, setRisk] = useState('')
  const [recovery, setRecovery] = useState('')
  const [offset, setOffset] = useState(0)
  const centre = useQuery({queryKey: workspaceKey(actor,'centre',String(offset)), queryFn: () =>
    read(api.GET('/agencies/{agency_slug}/command-centre',{params:{path,query:{limit:20,offset}}})), refetchInterval: 25_000})
  const runs = useQuery({queryKey: workspaceKey(actor,'overview-runs'), queryFn: () =>
    read(api.GET('/agencies/{agency_slug}/executions',{params:{path,query:{limit:50}}})), refetchInterval: 25_000})
  const plans = useQuery({queryKey: workspaceKey(actor,'overview-plans'), queryFn: () =>
    read(api.GET('/agencies/{agency_slug}/recovery-plans',{params:{path,query:{limit:50}}}))})
  const ids = centre.data?.at_risk.map(row=>row.investigation_id) ?? []
  const assessments = useQuery({queryKey: workspaceKey(actor,'risk-findings',...ids), enabled: ids.length > 0,
    queryFn: () => Promise.all(ids.map(investigation_id => read(api.GET('/agencies/{agency_slug}/investigations/{investigation_id}',
      {params:{path:{...path,investigation_id}}}))))})
  const scan = useMutation({mutationFn: () => read(api.POST('/agencies/{agency_slug}/monitoring/scan',{params:{path}})),
    onSuccess: result => { setScanId(result.scan_id); void cache.invalidateQueries({queryKey:workspaceKey(actor,'scan',result.scan_id)}); toast('Pipeline scan requested') }})
  const scanStatus = useQuery({queryKey: workspaceKey(actor,'scan',scanId), enabled: !!scanId, queryFn: () =>
    read(api.GET('/agencies/{agency_slug}/monitoring/scans/{scan_id}',{params:{path:{...path,scan_id:scanId}}})),
    refetchInterval: result => ['done','failed'].includes(result.state.data?.status ?? '') ? false : 2_500})
  const status = scanStatus.data?.status ?? scan.data?.status
  const jobs = useMemo(() => new Map(directory.data?.records.map(item => [item.id,item])), [directory.data])
  const risks = centre.data?.at_risk.flatMap(item => {
    const job = jobs.get(item.job_id)
    const investigation = assessments.data?.find(record => record.id === item.investigation_id)
    const plan = plans.data?.records.find(record => record.investigation_id === item.investigation_id)
    const execution = runs.data?.find(record => record.plan_id === plan?.id)
    return [{...item, job, investigation, plan, state: execution?.status ?? plan?.status}]
  }) ?? []
  const clientOptions = [...new Set(risks.flatMap(row=>row.job ? [row.job.client] : []))]
  const jobStatusOptions = [...new Set(risks.flatMap(row=>row.job ? [row.job.status] : []))]
  const riskOptions = [...new Set(risks.flatMap(row=>row.investigation?.findings.map(f=>f.category) ?? []))]
  const stateOptions = [...new Set(risks.flatMap(row=>row.state ? [row.state] : []))]
  const visible = risks.filter(row=>(!client||row.job?.client===client)&&(!jobStatus||row.job?.status===jobStatus)
      &&(!risk||row.investigation?.findings.some(f=>f.category===risk))&&(!recovery||row.state===recovery))
    .sort((left,right)=>Number(right.plan?.priority==='high')-Number(left.plan?.priority==='high')
      || right.investigated_at.localeCompare(left.investigated_at))
  const distribution = Object.entries(centre.data?.executions_by_status ?? {}).filter(([,value])=>value>0)
    .map(([key,value])=>({name:label(key),value}))
  const total = distribution.reduce((sum,row)=>sum+row.value,0)
  const events = [
    ...(runs.data ?? []).map(run=>({title:jobs.get(run.job_id)?.title ?? 'Recovery execution', time:run.updated_at, detail:label(run.status)})),
    ...risks.map(row=>({title:row.title,time:row.investigated_at,detail:'Blocker confirmed'})),
  ].sort((a,b)=>b.time.localeCompare(a.time)).slice(0,5)
  return <>
    <Heading title="Command Centre" summary="Track recruitment blockers, approvals and verified recovery outcomes."
      actions={<Button disabled={!actor.scopes.includes('write') || scan.isPending || (!!status && !['done','failed'].includes(status))}
        title={actor.scopes.includes('write') ? 'Scan open jobs in this agency' : 'An operator credential is required'}
        onClick={()=>scan.mutate()}><Radar size={17}/>{scan.isPending ? 'Requesting scan…' : status && !['done','failed'].includes(status) ? 'Scan in progress' : 'Run pipeline scan'}</Button>}/>
    {(scan.isError || scanStatus.isError) && <Failure error={scan.error ?? scanStatus.error} retry={()=>{ if(scanId) void scanStatus.refetch(); else scan.mutate() }}/>}
    {status==='failed'&&<div className="failure" role="alert">Recruitment sources were unavailable. Run the scan again.</div>}
    {status && <div className="inline-status"><Badge status={status}>{status==='done'?'Scan completed':label(status)}</Badge>
      {status==='done'&&Array.isArray(scanStatus.data?.result?.flagged_jobs)&&
        <span>{scanStatus.data.result.flagged_jobs.length} jobs flagged</span>}
      <Button variant="ghost" onClick={()=>void cache.invalidateQueries({queryKey:workspaceKey(actor,'centre')})}>Refresh overview</Button></div>}
    {centre.isPending && <Skeleton/>}{centre.isError && <Failure error={centre.error} retry={()=>void centre.refetch()}/>}
    {centre.data && <>
      <Metrics data={centre.data} active={centre.data.active_recoveries}/>
      <div className="overview-grid">
        <Panel title="Priority recovery queue" subtitle="Open jobs with a confirmed blocker" className="queue"
          actions={<Link className="text-link" to="/investigations">Investigations <ArrowRight size={15}/></Link>}>
          <div className="filters"><label>Client<select value={client} onChange={event=>setClient(event.target.value)}><option value="">All clients</option>{clientOptions.map(item=><option key={item}>{item}</option>)}</select></label>
            <label>Job status<select value={jobStatus} onChange={event=>setJobStatus(event.target.value)}><option value="">All job statuses</option>{jobStatusOptions.map(item=><option key={item} value={item}>{label(item)}</option>)}</select></label>
            <label>Blocker<select value={risk} onChange={event=>setRisk(event.target.value)}><option value="">All blockers</option>{riskOptions.map(item=><option key={item} value={item}>{label(item)}</option>)}</select></label>
            <label>Recovery<select value={recovery} onChange={event=>setRecovery(event.target.value)}><option value="">All statuses</option>{stateOptions.map(item=><option key={item} value={item}>{label(item)}</option>)}</select></label></div>
          {(assessments.isError || plans.isError || runs.isError || directory.isError) && <Failure error={assessments.error ?? plans.error ?? runs.error ?? directory.error}
            retry={()=>{ void assessments.refetch();void plans.refetch();void runs.refetch();void directory.refetch() }}/>}
          {visible.length ? <Table headers={['Job / client','Blocker','Priority','Recovery','Updated']}>{visible.map(row=><tr key={row.job_id}>
            <td><Link to={'/investigations/'+row.investigation_id} className="record-link">{row.title}</Link>
              <small>{[row.job?.client,row.job?.recruiter].filter(Boolean).join(' · ')}</small>
              {row.investigation && <small>Investigation {label(row.investigation.status).toLowerCase()}</small>}</td>
            <td>{row.investigation?.findings.map(item=>label(item.category)).join(', ') || '—'}</td>
            <td>{row.plan ? <Badge status={row.plan.priority}/> : '—'}</td>
            <td>{row.state ? <Badge status={row.state}/> : <span className="muted">No plan</span>}</td><td>{date(row.investigated_at)}</td>
          </tr>)}</Table> : <Empty title="No jobs match this view">Run a pipeline scan or open an existing investigation.</Empty>}
          {(offset > 0 || centre.data.next_offset != null) && <div className="pager">
            <Button variant="outline" disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-20))}>Previous</Button>
            <Button variant="outline" disabled={centre.data.next_offset==null} onClick={()=>setOffset(centre.data.next_offset ?? offset)}>Next</Button></div>}
        </Panel>
        <Panel title="Recovery outcomes" subtitle="Recorded execution states">
          {total ? <><div className="donut" role="img" aria-label={distribution.map(x=>x.name+' '+x.value).join(', ')}>
            <ResponsiveContainer width="100%" height={183}><PieChart><Pie dataKey="value" data={distribution} innerRadius={57} outerRadius={78} paddingAngle={3} isAnimationActive={false}>
              {distribution.map((item,i)=><Cell key={item.name} fill={colors[i%colors.length]}/>)}</Pie><Tooltip/></PieChart></ResponsiveContainer>
            <div className="donut-center"><strong>{total}</strong><span>Executions</span></div></div>
            <div className="legend">{distribution.map((item,i)=><div key={item.name}><i style={{background:colors[i%colors.length]}}/><span>{item.name}</span><strong>{item.value}</strong></div>)}</div></>
            : <Empty title="No executions yet">Recovery outcomes appear after work is started.</Empty>}
        </Panel>
        <Panel title="Recent activity" subtitle="Latest investigation and execution updates" className="activity-panel"
          actions={<Link to="/executions" className="text-link">Execution monitor <ArrowDownRight size={15}/></Link>}><Timeline rows={events}/></Panel>
      </div>
    </>}
  </>
}
