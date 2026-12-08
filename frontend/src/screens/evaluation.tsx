import { useQuery } from '@tanstack/react-query'
import { FlaskConical, ShieldCheck } from 'lucide-react'
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { read, useSession, workspaceKey, type Schema } from '../api'
import { Badge, Empty, Failure, Heading, Panel, Skeleton, Table } from '../components/common'
import { money, percent } from '../format'

export function BenchmarkTable({rows}:{rows:Schema['BenchmarkRun'][]}) {
  return <Table headers={['Investigation version','Dataset','Jobs','Category precision','Recall','Micro F1','Evidence supported']}>
    {rows.map(row=><tr key={row.artifact}><td><strong>{row.label}</strong></td>
      <td><Badge status={row.label.includes('held-out')?'queued':'draft'}>{row.label.includes('held-out')?'Held-out':'Development'}</Badge></td>
      <td>{row.jobs}</td><td>{percent(row.category.precision)}</td><td>{percent(row.category.recall)}</td>
      <td>{row.category.f1?.toFixed(3)??'—'}</td><td>{row.evidence_supported}/{row.evidence_predictions}</td></tr>)}</Table>
}
function MetricChart({title,rows,metric}:{title:string;rows:{name:string; value:number|null;heldOut:boolean}[];metric:'f1'|'percent'}) {
  const format=(value:number)=>metric==='f1'?value.toFixed(2):percent(value)
  return <Panel title={title}><div className="chart" role="img" aria-label={title+': '+rows.map(row=>row.name+' '+(row.value==null?'unavailable':format(row.value))).join(', ')}>
    <ResponsiveContainer width="100%" height={175}><BarChart data={rows} margin={{top:10,right:8,left:-16,bottom:0}}>
      <CartesianGrid vertical={false} stroke="#e7ecee"/><XAxis dataKey="name" tickLine={false} axisLine={false} tick={{fontSize:11}}/>
      <YAxis domain={[0,1]} ticks={[0,.25,.5,.75,1]} tickFormatter={format} tickLine={false} axisLine={false} tick={{fontSize:11}}/>
      <Tooltip formatter={value=>typeof value==='number'?format(value):'Unavailable'}/><Bar dataKey="value" name={title} radius={[4,4,0,0]} maxBarSize={38} isAnimationActive={false}>
        {rows.map(row=><Cell key={row.name} fill={row.heldOut?'#7896a0':'#16766c'}/>)}</Bar></BarChart></ResponsiveContainer></div></Panel>
}
export function Evaluation(){
  const {actor,api,path}=useSession()
  const result=useQuery({queryKey:workspaceKey(actor,'evaluation'),queryFn:()=>read(api.GET('/agencies/{agency_slug}/evaluation-summary',{params:{path}})),staleTime:300_000})
  const rows=result.data?.investigation_runs??[]
  const metric=(value:(row:Schema['BenchmarkRun'])=>number|undefined)=>rows.map(row=>({
    name:row.label.endsWith('held-out')?'V3 holdout':row.label.split(' ')[0],heldOut:row.label.endsWith('held-out'),value:value(row)??null,
  }))
  const validation=result.data?.slice5_validation
  return <>
    <Heading title="Evaluation Lab" summary="Historical synthetic benchmarks, evidence quality and execution reliability."/>
    <div className="notice"><FlaskConical size={18}/>Synthetic datasets and fictional outcomes. Category precision measures predicted categories. Evidence support is tracked separately.</div>
    {result.isPending&&<Skeleton/>}{result.isError&&<Failure error={result.error} retry={()=>void result.refetch()}/>}
    {result.data&&(rows.length?<>
      <div className="chart-grid">
        <MetricChart title="Category recall" rows={metric(row=>row.category.recall)} metric="percent"/>
        <MetricChart title="Micro F1" rows={metric(row=>row.category.f1)} metric="f1"/>
        <MetricChart title="Evidence-supported precision" rows={metric(row=>row.evidence_predictions?row.evidence_supported/row.evidence_predictions:undefined)} metric="percent"/>
      </div>
      <Panel title="Investigation benchmarks" subtitle="Development and held-out runs retain their original denominators"><BenchmarkTable rows={rows}/></Panel>
      <div className="detail-grid"><Panel title="Sandbox execution reliability" actions={<ShieldCheck size={20} className="muted"/>}>
        <div className="panel-body"><dl className="facts">
          <div><dt>Slice 5 automated tests</dt><dd>{validation?.automated_tests_passed??'—'}</dd></div>
          <div><dt>Scripted scenarios</dt><dd>{validation?.scripted_scenarios??'—'}</dd></div>
          <div><dt>Verified fictional findings</dt><dd>{validation?.scripted_verified_findings??'—'}</dd></div>
          <div><dt>Unresolved executions</dt><dd>{validation?.scripted_unresolved_executions??'—'}</dd></div>
          <div><dt>Worker crash recovery</dt><dd>{validation?.worker_crash_recovered?'Passed':'Unavailable'}</dd></div>
          <div><dt>Broker restart recovery</dt><dd>{validation?.broker_restart_recovered?'Passed':'Unavailable'}</dd></div>
        </dl><p className="muted">These checks describe specific local faults and at-least-once transport.</p></div>
      </Panel><Panel title="Live model expenditure"><div className="panel-body"><dl className="facts">
        <div><dt>Slice 4 reported estimate</dt><dd>{money(result.data.slice4_live_execution_usage.estimated_cost_usd)}</dd></div>
        <div><dt>Slice 5 reported estimate</dt><dd>{money(validation?.live_reported_usage.estimated_cost_usd)}</dd></div>
        <div><dt>Slice 5 usage unavailable</dt><dd>{validation?.live_usage_incomplete_attempts??'—'} attempt</dd></div></dl>
        <p className="muted">Provider-reported token estimates. Scripted tests and simulated responses are tracked separately.</p></div></Panel></div>
      <Panel title="What improved"><div className="panel-body"><p>Scoped corroboration and temporal validation improved development recall across V1 through V3. The held-out result shows a remaining retrieval and evidence-grounding gap.</p>
        <p className="muted">Small synthetic samples, rules for known evidence patterns, and local infrastructure limit production conclusions.</p></div></Panel>
    </>:<Empty title="No published benchmark records"/>)}
  </>
}
