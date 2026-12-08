import { expect, test, type Page } from '@playwright/test'
import { mkdirSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'

function credential(name: string, agency='copperbyte-staffing') {
  const raw=readFileSync(process.env.UNSTALL_TEST_ENV_FILE!,'utf8').match(/^UNSTALL_CREDENTIALS='(.*)'$/m)
  const item=raw && (JSON.parse(raw[1]) as Array<{name:string;agency:string;token:string}>).find(entry=>entry.name===name&&entry.agency===agency)
  if(!item) throw new Error('Test actor missing')
  return item.token
}
async function login(page:Page,role:string,agency?:string) {
  await page.getByLabel('Sandbox credential').fill(credential(role,agency))
  await page.getByRole('button',{name:'Connect',exact:true}).click()
  await expect(page.getByRole('banner')).toBeVisible({timeout:35_000})
}
async function capture(page:Page,name:string) {
  const folder=process.env.UNSTALL_CHAT_SCREENSHOTS_DIR
  if(!folder) return
  mkdirSync(folder,{recursive:true})
  await page.screenshot({path:resolve(folder,name+'.png'),fullPage:true,animations:'disabled'})
}
async function message(page:Page,text:string,expected:string) {
  const replies=page.locator('.chat-reply')
  const count=await replies.count()
  await page.getByRole('textbox',{name:'Message Unstall'}).fill(text)
  await page.getByRole('button',{name:'Send message'}).click()
  await expect(replies.nth(count)).toContainText(expected,{timeout:115_000})
}
async function runProposal(page:Page,name:string,text:string) {
  await page.getByRole('button',{name,exact:true}).last().click()
  await page.getByRole('dialog').getByRole('button',{name,exact:true}).click()
  await expect(page.locator('.chat-reply').last()).toContainText(text,{timeout:125_000})
}
async function respond(page:Page,kind:string) {
  await page.locator('.chat-reply a[href^="/demo?execution="]').last().click({timeout:105_000})
  await page.getByRole('combobox',{name:'Scheduled finding'}).selectOption({index:1})
  await page.getByRole('combobox',{name:'Fictional response'}).selectOption(kind)
  await page.getByRole('button',{name:'Record fictional response'}).click()
  await expect(page.getByRole('status').filter({hasText:'Fictional response recorded'})).toBeVisible()
  await page.getByRole('button',{name:'Advance clock and queue checks'}).click()
  await expect(page.getByText('1 checks queued',{exact:true})).toBeVisible()
  await page.getByRole('link',{name:'Return to conversation'}).click()
}

test('assistant landing, contextual recovery, independent approval and proactive verification',async({page,request})=>{
  const auth={Authorization:'Bearer '+credential('operator')}
  await page.goto('/')
  await login(page,'operator')
  await expect(page).toHaveURL(/\/chat$/)
  await expect(page.getByRole('heading',{name:'How can I help with your recruitment pipeline?'})).toBeVisible()
  for(const width of [1440,1280,768,390]) {
    await page.setViewportSize({width,height:940})
    await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    if(width===390) await capture(page,'mobile-chat')
  }
  await page.setViewportSize({width:1440,height:950})
  await capture(page,'empty-chat')
  const workspace=await request.get('/api/agencies/copperbyte-staffing/job-workspace',{headers:auth})
  const ready=(await workspace.json()).records?.some((job:{title:string;plan_status:string|null;execution_id:string|null})=>
    job.title==='Cloud FinOps Analyst'&&job.plan_status==='awaiting_approval'&&!job.execution_id)
  if(!ready) {
    const staged=await request.post('/api/agencies/copperbyte-staffing/demo/scenarios/A/prepare',{headers:auth,timeout:105_000})
    expect(staged.status()).toBe(201)
  }
  await page.getByRole('button',{name:/Which jobs need my attention/}).click()
  await expect(page.getByRole('heading',{name:'Cloud FinOps Analyst',exact:true}).first()).toBeVisible({timeout:105_000})
  const conversation=new URL(page.url()).pathname
  await capture(page,'issue-summary')
  await message(page,'Investigate the first one.', 'Review the proposed next step')
  await runProposal(page,'Review job','response window')
  await expect(page.getByText(/Supporting records/).last()).toBeVisible()
  await page.getByText(/Supporting records/).last().click()
  await capture(page,'investigation')
  await message(page,'Take care of it.', 'Review the proposed next step')
  await runProposal(page,'Start permitted recovery','The recovery is')
  await expect(page.getByText('Waiting for approval',{exact:false}).first()).toBeVisible()
  await expect(page.getByText(/^Client reminder ·/).last()).toBeVisible({timeout:45_000})
  await capture(page,'execution-progress')
  await page.getByRole('link',{name:/^Approvals/}).click()
  await page.getByRole('button',{name:'Switch credential'}).click()
  await login(page,'recovery-approver')
  await expect(page.getByText('Recruitment follow-up',{exact:true}).first()).toBeVisible({timeout:50_000})
  await page.getByRole('button',{name:'Approve reminder',exact:true}).first().click()
  await expect(page.getByRole('dialog')).toContainText('.invalid')
  await capture(page,'interactive-approval')
  await page.getByRole('dialog').getByRole('button',{name:'Approve reminder',exact:true}).click()
  await expect(page.getByRole('status').filter({hasText:'Approved. The action can now proceed.'})).toBeVisible()
  await page.getByRole('button',{name:'Switch credential'}).click()
  await login(page,'operator')
  await page.goto(conversation)
  await login(page,'operator')
  await expect(page.getByText(/Delivered in sandbox/).first()).toBeVisible({timeout:110_000})
  await page.getByRole('link',{name:'Active follow-ups'}).click()
  await expect(page.getByText(/Next check/).first()).toBeVisible({timeout:100_000})
  await capture(page,'active-followups')
  await page.getByRole('link',{name:'Open related conversation'}).first().click()
  await respond(page,'client_feedback_received')
  await expect(page.locator('.chat-reply').last()).toContainText('helped verify that a blocker cleared',{timeout:105_000})
  await capture(page,'proactive-resolution')
  await page.reload()
  await login(page,'operator')
  await expect(page.locator('.chat-reply').last()).toContainText('helped verify that a blocker cleared',{timeout:50_000})
  const id=conversation.split('/').at(-1)
  const foreign=await request.get('/api/agencies/meridian-search/chat/conversations/'+id,{headers:{Authorization:'Bearer '+credential('reader','meridian-search')}})
  expect(foreign.status()).toBe(404)
  const otherActor=await request.get('/api/agencies/copperbyte-staffing/chat/conversations/'+id,{headers:{Authorization:'Bearer '+credential('reader')}})
  expect(otherActor.status()).toBe(404)
  const approval=(await (await request.get('/api/agencies/copperbyte-staffing/approvals',{headers:auth})).json()).records[0]
  const stale=await request.post('/api/agencies/copperbyte-staffing/approvals/'+approval.id+'/approve',{
    headers:{Authorization:'Bearer '+credential('recovery-approver')},data:{expected_payload_hash:approval.payload_hash}})
  expect(stale.status()).toBe(409)
  await page.getByRole('link',{name:'Operations Console'}).click()
  await expect(page.getByRole('heading',{name:'Overview',exact:true})).toBeVisible()
  await expect(page.getByRole('heading',{name:'Jobs needing attention',exact:true})).toBeVisible({timeout:45_000})
  await capture(page,'operations-console')
})

test('no response generates two proactive updates and leaves the job open',async({page})=>{
  await page.goto('/chat')
  await login(page,'operator','meridian-search')
  await message(page,'Find the Chief Operating Officer.', 'Here are the relevant workspace records.')
  await message(page,'Investigate the first one.', 'Review the proposed next step')
  await runProposal(page,'Review job','response window')
  await message(page,'Take care of it.', 'Review the proposed next step')
  await runProposal(page,'Start permitted recovery','The recovery is')
  await respond(page,'no_response')
  await expect(page.locator('.chat-reply').last()).toContainText('Another check is scheduled.',{timeout:105_000})
  await respond(page,'no_response')
  await expect(page.getByText('Issue still open',{exact:true})).toHaveCount(2,{timeout:105_000})
  const update=page.locator('.chat-reply').last()
  await expect(update).toContainText('The issue remains open.')
  await expect(update).not.toContainText('Another check is scheduled.')
  await update.scrollIntoViewIfNeeded()
  await capture(page,'proactive-no-response')
})
