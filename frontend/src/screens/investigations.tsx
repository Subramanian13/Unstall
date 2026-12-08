import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, BookOpen, Clock3, FileSearch, ListChecks } from 'lucide-react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { read, useDirectory, useSession, workspaceKey, type Schema } from '../api'
import { Badge, Code, Confirm, Empty, Failure, Heading, Pager, Panel, Skeleton, Table, Timeline, useToast } from '../components/common'
import { Button } from '../components/ui/button'
import { date, label, money, short } from '../format'

export function Investigations() {
  const { actor, api, path } = useSession()
  const [offset, setOffset] = useState(0)
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('')
  const directory = useDirectory()
  const query = useQuery({ queryKey: workspaceKey(actor,'investigations',String(offset)),
    queryFn: () => read(api.GET('/agencies/{agency_slug}/investigations',{params:{path,query:{offset,limit:20}}})),
    refetchInterval: state => state.state.data?.records.some(row=>row.status==='running') ? 5_000 : false,
  })
  const jobs = new Map(directory.data?.records.map(item=>[item.id,item]))
  const rows = (query.data?.records ?? []).filter(row => {
    const job = jobs.get(row.job_id)
    return (!status || row.status===status) && (!search || (job?.title+' '+job?.client).toLowerCase().includes(search.toLowerCase()))
  })
  return <><Heading title="Investigations" summary="Review pipeline assessments and the evidence behind each confirmed blocker."/>
    <Panel title="Investigation history" subtitle="Search and filter the current page">
      <div className="filters"><label>Search jobs<input value={search} onChange={event=>setSearch(event.target.value)} placeholder="Job or client"/></label>
        <label>Investigation status<select value={status} onChange={event=>setStatus(event.target.value)}><option value="">All statuses</option>
          {[...new Set(query.data?.records.map(row=>row.status))].map(value=><option key={value} value={value}>{label(value)}</option>)}</select></label></div>
      {query.isPending && <Skeleton/>}{query.isError && <Failure error={query.error} retry={()=>void query.refetch()}/>}
      {directory.isError && <Failure error={directory.error} retry={()=>void directory.refetch()}/>}
      {query.data && (rows.length ? <Table headers={['Job / client','Status','Assessment','Findings','Started','Completed / updated','Model']}>{rows.map(row=><tr key={row.id}>
        <td><Link className="record-link" to={row.id}>{jobs.get(row.job_id)?.title ?? short(row.job_id)}</Link><small>{jobs.get(row.job_id)?.client}</small></td>
        <td><Badge status={row.status}/></td><td><Badge status={row.health}/></td><td>{row.finding_count}</td>
        <td>{date(row.created_at)}</td><td>{row.status==='running'?'—':date(row.updated_at)}</td><td>{row.model ?? '—'}</td>
      </tr>)}</Table> : <Empty title="No investigations match">Use the local demo controls to prepare a scenario in this agency.</Empty>)}
      <Pager offset={offset} next={query.data?.next_offset} onChange={setOffset}/>
    </Panel></>
}

export function EvidenceCards({ records, focus }: {records: Schema['EvidenceSnapshot'][]; focus?: string | null}) {
  if (!records.length) return <Empty title="No evidence retrieved"/>
  return <div className="evidence-list">{records.map(row => {
    const source = row.evidence
    return <details className="evidence-item" key={source.evidence_id+row.snapshot_hash} open={focus===row.snapshot_hash || undefined}>
      <summary><BookOpen size={17}/><span><strong>{source.source_system} · {row.tool}</strong><small>{source.evidence_id}</small></span><time>{date(source.timestamp)}</time></summary>
      <div className="evidence-content"><dl className="facts"><div><dt>Record ID</dt><dd>{source.record_id}</dd></div>
        <div><dt>Captured</dt><dd>{date(row.retrieved_at,true)}</dd></div><div><dt>Snapshot hash</dt><dd className="break-anywhere">{row.snapshot_hash}</dd></div></dl><Code value={source.content}/></div>
    </details>
  })}</div>
}
export function EvidenceLinks({ evidence, investigationId }: {evidence: Schema['EvidenceReference'][]; investigationId: string}) {
  return <div className="evidence-links">{evidence.map(ref=><Link key={ref.evidence_id+ref.snapshot_hash}
    to={'/investigations/'+investigationId+'?snapshot='+encodeURIComponent(ref.snapshot_hash)+'#evidence'}
    title={ref.evidence_id}><BookOpen size={13}/>{ref.evidence_id.split(':').slice(0,2).join(' · ')} · {short(ref.snapshot_hash)}</Link>)}</div>
}
export function Assessment({ status, findings }: { status:string; findings:number }) {
  return <div className="inline-status"><Badge status={status}/>
    {status==='partial' && <span className="muted">{findings ? 'Some evidence or conclusions remain incomplete.' : 'Not enough evidence to confirm a blocker.'}</span>}
  </div>
}

export function InvestigationDetail() {
  const id = useParams().investigationId ?? ''
  const [search] = useSearchParams()
  const snapshot = search.get('snapshot')
  const { actor, api, path } = useSession()
  const route = {...path,investigation_id:id}
  const directory = useDirectory()
  const cache = useQueryClient()
  const navigate = useNavigate()
  const toast = useToast()
  const [generate, setGenerate] = useState(false)
  const [evidenceOffset,setEvidenceOffset] = useState(0)
  const [traceOffset,setTraceOffset] = useState(0)
  const detail = useQuery({queryKey:workspaceKey(actor,'investigation',id),
    queryFn:()=>read(api.GET('/agencies/{agency_slug}/investigations/{investigation_id}',{params:{path:route}})),
    refetchInterval:state=>state.state.data?.status==='running'?5_000:false})
  const trace = useQuery({queryKey:workspaceKey(actor,'investigation-trace',id,String(traceOffset)),
    enabled:!!detail.data, queryFn:()=>read(api.GET('/agencies/{agency_slug}/investigations/{investigation_id}/trace',
      {params:{path:route,query:{limit:20,offset:traceOffset}}})),refetchInterval:detail.data?.status==='running'?5_000:false})
  const evidence = useQuery({queryKey:workspaceKey(actor,'evidence',id,String(evidenceOffset),snapshot ?? ''),
    enabled:!!detail.data, queryFn:async()=>{
      if (!snapshot) return read(api.GET('/agencies/{agency_slug}/investigations/{investigation_id}/evidence',{params:{path:route,query:{limit:20,offset:evidenceOffset}}}))
      let offset:number|null=0
      while(offset!==null) {
        const page:Schema['Page_EvidenceSnapshot_'] = await read(api.GET('/agencies/{agency_slug}/investigations/{investigation_id}/evidence',{params:{path:route,query:{limit:50,offset}}}))
        if(page.records.some(row=>row.snapshot_hash===snapshot)) return {records:page.records.filter(row=>row.snapshot_hash===snapshot),next_offset:null}
        offset=page.next_offset
      }
      return {records:[],next_offset:null}
    }})
  useEffect(() => {
    if (snapshot && evidence.data) document.getElementById('evidence')?.scrollIntoView({block:'start'})
  }, [snapshot, evidence.data])
  const plans = useQuery({queryKey:workspaceKey(actor,'investigation-plans'), queryFn:()=>read(api.GET('/agencies/{agency_slug}/recovery-plans',{params:{path,query:{limit:50}}}))})
  const creation = useMutation({mutationFn:()=>read(api.POST('/agencies/{agency_slug}/recovery-plans',
    {params:{path},body:{investigation_id:id}})),onSuccess:plan=>{
      toast('Recovery plan created');void cache.invalidateQueries();navigate('/recovery-plans/'+plan.id)
    },onError:()=>void plans.refetch()})
  const resume = useMutation({mutationFn:()=>read(api.POST('/agencies/{agency_slug}/investigations/{investigation_id}/resume',{params:{path:route}})),
    onSuccess:()=>{toast('Investigation resumed');void cache.invalidateQueries()}})
  const data=detail.data
  const job=directory.data?.records.find(row=>row.id===data?.job_id)
  const plan=plans.data?.records.find(row=>row.investigation_id===id)
  const mayPlan=actor.scopes.includes('write') && !!data && ['partial','completed'].includes(data.status)
  return <>
    <Heading title={job?.title ?? 'Investigation'} summary={job ? [job.client,job.recruiter].join(' · ') : 'Assessment, supporting records and observable activity.'}
      actions={plan ? <Link className="button button-primary" to={'/recovery-plans/'+plan.id}><ListChecks size={17}/>Open recovery plan</Link> :
      <Button disabled={!mayPlan || plans.isPending} title={!mayPlan?'An operator and a completed or partial investigation are required':undefined} onClick={()=>setGenerate(true)}><ListChecks size={17}/>Generate recovery plan</Button>}/>
    {detail.isPending && <Skeleton/>}{detail.isError && <Failure error={detail.error} retry={()=>void detail.refetch()}/>}
    {plans.isError && <Failure error={plans.error} retry={()=>void plans.refetch()}/>}
    {data && <>
      <div className="detail-grid"><Panel title="Pipeline assessment" actions={<Badge status={data.health}/>}>
        <div className="panel-body"><Assessment status={data.status} findings={data.findings.length}/>
          {!(data.status==='partial' && data.findings.length===0) && <p>{label(data.termination_reason)}</p>}
          <p className="muted small"><Clock3 size={14}/> Fixture reference {date(data.reference_time,true)}</p>
          {data.status==='recoverable_failure' && <Button variant="outline" disabled={resume.isPending} onClick={()=>resume.mutate()}>Resume investigation</Button>}
          {resume.isError && <Failure error={resume.error}/>}
        </div>
      </Panel><Panel title="Investigation details"><dl className="facts panel-body">
        <div><dt>Model</dt><dd>{trace.data?.model ?? '—'}</dd></div><div><dt>Prompt version</dt><dd>{trace.data?.prompt_version ?? '—'}</dd></div>
        <div><dt>Source reads</dt><dd>{data.metrics.initial_tool_calls + data.metrics.tool_calls}</dd></div><div><dt>Duration</dt><dd>{(data.metrics.duration_ms/1000).toFixed(2)} s</dd></div>
        <div><dt>Tokens in / out</dt><dd>{data.metrics.usage_complete ? data.metrics.input_tokens.toLocaleString()+' / '+data.metrics.output_tokens.toLocaleString():'Unavailable'}</dd></div>
        <div><dt>Estimated cost</dt><dd>{money(data.metrics.estimated_cost_usd)}</dd></div></dl></Panel></div>
      <Panel title="Confirmed blockers" actions={<FileSearch size={19} className="muted"/>}>{data.findings.length ? <div className="stack panel-body">{data.findings.map(finding=><article key={finding.category} className="finding">
        <div className="section-line"><h3>{finding.summary}</h3><Badge status={finding.severity}/></div><p>{finding.explanation}</p>
        <EvidenceLinks evidence={finding.evidence} investigationId={id}/>
      </article>)}</div> : <Empty title="No confirmed blockers"/>}</Panel>
      <Panel title="Hypotheses and contradictions">{(data.hypotheses?.length ?? 0) || data.contradictions.length ? <div className="stack panel-body">
        {data.hypotheses?.map(row=><details className="simple-details" key={row.id}><summary>{label(row.category)} <Badge status={row.status}/></summary>
          {row.missing.length>0 && <p>Missing corroboration: {row.missing.join(', ')}</p>}<EvidenceLinks evidence={[...(row.supporting ?? []),...(row.contradictory ?? [])]} investigationId={id}/></details>)}
        {data.contradictions.map((row,index)=><article className="finding" key={index}><strong>{row.summary}</strong><EvidenceLinks evidence={row.evidence} investigationId={id}/></article>)}
      </div>:<Empty title="No hypotheses or contradictions recorded"/>}</Panel>
      <div id="evidence"><Panel title="Evidence explorer" subtitle="Source records and exact snapshot identities"
        actions={snapshot && <Link className="text-link" to={'/investigations/'+id+'#evidence'}>All evidence <ArrowRight size={14}/></Link>}>
        {evidence.isPending && <Skeleton/>}{evidence.isError && <Failure error={evidence.error} retry={()=>void evidence.refetch()}/>}
        {evidence.data && <EvidenceCards records={evidence.data.records} focus={snapshot}/>}
        <Pager offset={evidenceOffset} next={evidence.data?.next_offset} onChange={setEvidenceOffset}/>
      </Panel></div>
      <Panel title="Agent activity" subtitle="Tool calls, validation and observable decisions">
        {trace.isPending && <Skeleton/>}{trace.isError && <Failure error={trace.error} retry={()=>void trace.refetch()}/>}
        {trace.data && <Timeline rows={trace.data.records.map(row=>({
          title:label(String(row.tool ?? row.node ?? 'activity')), time:typeof row.timestamp==='string'?row.timestamp:undefined,
          detail:[row.phase,row.duration_ms!=null?row.duration_ms+' ms':undefined,
            Array.isArray(row.failure_types)?row.failure_types.map(x=>label(String(x))).join(', '):undefined].filter(Boolean).join(' · '),
          status:String(row.outcome ?? 'recorded'),
        }))}/>}<Pager offset={traceOffset} next={trace.data?.next_offset} onChange={setTraceOffset}/>
        {data.validation_errors.length>0 && <details className="simple-details panel-body"><summary>Validation details</summary><Code value={data.validation_errors}/></details>}
      </Panel>
    </>}
    <Confirm open={generate} onClose={()=>setGenerate(false)} title="Generate recovery plan"
      description="The planner uses the configured model and the current evidence. This request may use API credits."
      busy={creation.isPending} error={creation.error} onConfirm={()=>creation.mutate()}/>
  </>
}
