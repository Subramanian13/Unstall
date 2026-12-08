import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, test, vi } from 'vitest'
import { read, ApiError, SessionRoot, useSession, workspaceKey, type Schema } from './api'
import { Confirm, Failure } from './components/common'
import { Metrics } from './screens/overview'
import { Assessment, EvidenceCards } from './screens/investigations'
import { ActionPayload, Dependencies } from './screens/plans'
import { approvalOperations, approvalStatus } from './screens/approvals'
import { Outcome, Receipt } from './screens/executions'
import { BenchmarkTable } from './screens/evaluation'
import published from '../../data/evaluation_summary.json'

afterEach(()=>vi.unstubAllGlobals())

test('renders backend dashboard counts and clear status labels',()=>{
  render(<Metrics active={3} data={{
    active_jobs:12,active_recoveries:3,at_risk_jobs:4,active_investigations:1,
    pending_approvals:2,verified_resolutions:6,executions_by_status:{},at_risk:[],next_offset:null,
  }}/>)
  expect(screen.getByText('At-risk jobs').parentElement?.parentElement).toHaveTextContent('4')
  expect(screen.getByText('Verified resolutions').parentElement?.parentElement).toHaveTextContent('6')
})

test('evidence exposes exact source record, timestamp and snapshot identity',async()=>{
  const row:Schema['EvidenceSnapshot']={
    evidence:{evidence_id:'communication:communication_messages:one',source_system:'communication',record_id:'record-1',
      timestamp:'2026-11-24T15:00:00Z',content:{body:'Historical statement <script>untrusted</script>'}},
    retrieved_at:'2026-12-01T10:00:00Z',call_id:'call',tool:'search_emails',snapshot_hash:'verified-hash',
  }
  render(<EvidenceCards records={[row]}/>)
  await userEvent.click(screen.getByText('communication · search_emails'))
  expect(screen.getByText('verified-hash')).toBeVisible()
  expect(screen.getByText('record-1')).toBeVisible()
  expect(screen.getByText(/Historical statement/)).toBeVisible()
  expect(document.querySelector('script')).toBeNull()
})

test('partial investigation explains insufficient evidence separately from confirmed findings',()=>{
  const {rerender}=render(<Assessment status="partial" findings={0}/>)
  expect(screen.getByText('Not enough evidence to confirm a blocker.')).toBeVisible()
  rerender(<Assessment status="partial" findings={1}/>)
  expect(screen.getByText('Some evidence or conclusions remain incomplete.')).toBeVisible()
})

test('renders persisted dependencies and keeps independent actions unlinked',()=>{
  const action=(id:string,action_type:string,dependencies:Schema['ActionDependency'][])=>
    ({id,action_type,dependencies}) as Schema['RecoveryAction']
  const task=action('task','CREATE_INTERNAL_TASK',[])
  const note=action('note','CREATE_INTERNAL_NOTE',[])
  const check=action('check','SCHEDULE_VERIFICATION',[{action_id:'task'}])
  const {rerender}=render(<Dependencies actions={[task,note,check]}/>)
  expect(screen.getByRole('list').textContent).toContain('Schedule verification requires Create internal task')
  expect(screen.getByRole('list').textContent).not.toContain('note')
  rerender(<Dependencies actions={[task,note]}/>)
  expect(screen.getByText('No action dependencies')).toBeVisible()
})

test('approval confirmation renders exact payload and invokes its decision once',async()=>{
  const onConfirm=vi.fn()
  const payload:Schema['EmailPayload']={kind:'email',audience:'client',recipient_record_id:'reference',recipient:'client@example.invalid',subject:'Exact target',body:'Exact proposed body.\n\nKeep this formatting.'}
  render(<Confirm open title="Approve action" description="An exact immutable payload." busy={false}
    onClose={()=>{}} onConfirm={onConfirm}><ActionPayload payload={payload}/></Confirm>)
  const dialog=screen.getByRole('dialog')
  expect(within(dialog).getByText('client@example.invalid')).toBeVisible()
  expect(within(dialog).getByText('Exact target')).toBeVisible()
  expect(dialog.querySelector('pre')?.textContent).toBe(payload.body)
  expect(within(dialog).queryByRole('textbox')).toBeNull()
  await userEvent.click(within(dialog).getByRole('button',{name:'Approve action'}))
  expect(onConfirm).toHaveBeenCalledTimes(1)
})

test('expired and self-requested approvals have no available mutation',()=>{
  const row={status:'pending',expires_at:'2026-11-20T00:00:00Z'} as Schema['ApprovalResult']
  const status=approvalStatus(row,Date.parse('2026-11-21T00:00:00Z'))
  expect(status).toBe('expired')
  expect(approvalOperations(status,true,false)).toEqual([])
  expect(approvalOperations('pending',true,true)).toEqual([])
  expect(approvalOperations('pending',false,false)).toEqual([])
  expect(approvalOperations('approved',true,false)).toEqual(['revoke'])
})

test('execution displays simulated receipt and completion separately from resolution',()=>{
  render(<><Receipt run={{id:'1',action_id:'1',status:'succeeded',reason:'receipt',attempts:2,
    result:{response_status:'simulated_only',operation:'SIMULATED_DELIVERY'},updated_at:'2026-11-24T12:00:00Z',
    dispatched_at:null,completed_at:null}}/><Outcome status="completed"/><Outcome status="unresolved"/></>)
  expect(screen.getAllByText('Simulated delivery').length).toBeGreaterThan(0)
  expect(screen.getByText('Actions completed')).toBeVisible()
  expect(screen.getByText('Blocker unresolved')).toBeVisible()
  expect(screen.queryByText('Blocker resolved')).toBeNull()
})

test('published metrics preserve all synthetic denominators',()=>{
  render(<BenchmarkTable rows={published.investigation_runs.map(row=>({
    ...row, category:{precision:row.category.precision,recall:row.category.recall,f1:row.category.f1},
  }))}/>)
  const body=screen.getAllByRole('row').slice(1)
  expect(body.map(row=>within(row).getAllByRole('cell').map(cell=>cell.textContent))).toEqual([
    ['V1 development','Development','24','100%','25%','0.400','4/5'],
    ['V2 development','Development','24','100%','40%','0.571','7/8'],
    ['V3 development','Development','24','100%','85%','0.919','14/17'],
    ['V3 held-out','Held-out','30','100%','68.8%','0.815','7/11'],
  ])
})

test('permission denial and connection loss retain explicit recoverable errors',async()=>{
  await expect(read(Promise.resolve({response:new Response('',{status:403})}))).rejects.toMatchObject({status:403})
  await expect(read(Promise.reject(new TypeError('network down')))).rejects.toMatchObject({status:503})
  const retry=vi.fn()
  render(<Failure error={new ApiError(403)} retry={retry}/>)
  expect(screen.getByRole('alert')).toHaveTextContent('does not have permission')
  fireEvent.click(screen.getByRole('button',{name:'Retry'}))
  expect(retry).toHaveBeenCalledOnce()
})

test('agency switch clears the old workspace and uses a distinct cache namespace',async()=>{
  const connectActor=(agency_slug:string):Schema['ConsoleSession']=>({agency_slug,agency_name:agency_slug,actor:'reader',scopes:['read'],demo:false})
  vi.stubGlobal('fetch',vi.fn(async (request:Request)=>{
    return new Response(JSON.stringify(connectActor(request.headers.get('Authorization')?.endsWith('first')?'first':'second')),
      {headers:{'Content-Type':'application/json'}})
  }))
  function Identity(){const {actor,logout}=useSession();return <><p>{actor.agency_name}</p><button onClick={logout}>Logout</button></>}
  render(<MemoryRouter><SessionRoot login={connect=><><button onClick={()=>void connect('first')}>First agency</button>
    <button onClick={()=>void connect('second')}>Second agency</button></>}><Identity/></SessionRoot></MemoryRouter>)
  await userEvent.click(screen.getByText('First agency'))
  expect(await screen.findByText('first',{exact:true})).toBeVisible()
  await userEvent.click(screen.getByText('Logout'))
  await userEvent.click(screen.getByText('Second agency'))
  expect(await screen.findByText('second',{exact:true})).toBeVisible()
  expect(screen.queryByText('first',{exact:true})).toBeNull()
  expect(workspaceKey(connectActor('first'),'approvals')).not.toEqual(workspaceKey(connectActor('second'),'approvals'))
})
