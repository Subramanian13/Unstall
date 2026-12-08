import { expect, test, type Page } from '@playwright/test'
import { mkdirSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'

type Credential = {agency: string; name: string; token: string}
function credential(name: string, agency = 'copperbyte-staffing') {
  const file = process.env.UNSTALL_TEST_ENV_FILE
  if (!file) throw new Error('Set UNSTALL_TEST_ENV_FILE to the isolated sandbox credential file')
  const match = readFileSync(file,'utf8').match(/^UNSTALL_CREDENTIALS='(.*)'$/m)
  const actor = match && (JSON.parse(match[1]) as Credential[]).find(item=>item.name===name&&item.agency===agency)
  if (!actor) throw new Error('Required sandbox actor is missing')
  return actor.token
}
async function login(page: Page, role: string, agency?: string) {
  await page.getByLabel('Sandbox credential').fill(credential(role,agency))
  await page.getByRole('button',{name:'Connect',exact:true}).click()
  await expect(page.getByRole('banner')).toBeVisible({timeout:35_000})
}
async function capture(page: Page, name: string) {
  const root = process.env.UNSTALL_SCREENSHOTS_DIR
  if (!root) return
  mkdirSync(root,{recursive:true})
  const dismiss=page.getByRole('button',{name:'Dismiss message'})
  if(await dismiss.isVisible()) await dismiss.click()
  await page.screenshot({path:resolve(root,name+'.png'),fullPage:true,animations:'disabled'})
}
function navigation(page: Page) { return page.getByRole('navigation',{name:'Main navigation'}) }
async function prepare(page: Page, scenario:string) {
  await page.getByRole('navigation',{name:'Secondary navigation'}).getByRole('link',{name:'Sandbox controls'}).click()
  await page.getByRole('combobox',{name:'Scenario',exact:true}).selectOption(scenario)
  await page.getByRole('button',{name:'Prepare scripted scenario'}).click()
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f-]+$/,{timeout:85_000})
  await expect(page.getByRole('heading',{name:'What’s holding up this job?'})).toBeVisible()
  return new URL(page.url()).pathname
}
async function start(page: Page) {
  await page.getByRole('button',{name:'Start recovery',exact:true}).click()
  await page.getByRole('dialog').getByRole('button',{name:'Start recovery',exact:true}).click()
  await expect(page.locator('a[href^="/demo?execution="]')).toBeVisible({timeout:105_000})
}
async function followUp(page: Page, kind: string) {
  await page.locator('a[href^="/demo?execution="]').click()
  await page.getByRole('combobox',{name:'Scheduled finding'}).selectOption({index:1})
  await page.getByRole('combobox',{name:'Fictional response'}).selectOption(kind)
  await page.getByRole('button',{name:'Record fictional response'}).click()
  await expect(page.getByRole('status').filter({hasText:'Fictional response recorded'})).toBeVisible()
  await page.getByRole('button',{name:'Advance clock and queue checks'}).click()
  await expect(page.getByText('1 checks queued',{exact:true})).toBeVisible()
  await page.getByRole('link',{name:'Return to job'}).click()
}

test('manager journey from overview through independent approval and verified resolution',async({page,request})=>{
  await page.goto('/overview')
  await login(page,'operator')
  await expect(page.getByRole('heading',{name:'Overview',exact:true})).toBeVisible()
  await expect(page.getByText('Sandbox workspace',{exact:true})).toBeVisible()
  await expect(navigation(page).getByRole('link')).toHaveText(['Overview','Jobs','Action Inbox','Reports'])
  await expect(page.getByText('No confirmed blockers on open jobs')).toBeVisible()
  const jobPath=await prepare(page,'A')
  await navigation(page).getByRole('link',{name:'Overview',exact:true}).click()
  await expect(page.getByRole('link',{name:'Cloud FinOps Analyst',exact:true})).toBeVisible()
  await capture(page,'overview')
  await navigation(page).getByRole('link',{name:'Jobs',exact:true}).click()
  await expect(page.getByRole('heading',{name:'Recruitment pipeline'})).toBeVisible()
  await expect(page.getByRole('table').getByRole('link',{name:'Cloud FinOps Analyst',exact:true})).toBeVisible()
  await capture(page,'jobs')
  await navigation(page).getByRole('link',{name:'Overview',exact:true}).click()
  await page.getByRole('link',{name:'Cloud FinOps Analyst',exact:true}).click()
  await expect(page).toHaveURL(new RegExp(jobPath+'$'))
  await expect(page.getByRole('heading',{name:'Client feedback is overdue'}).first()).toBeVisible()
  await expect(page.getByText('Waiting for approval',{exact:true}).first()).toBeVisible()
  await page.getByText(/^Supporting records/).first().click()
  await expect(page.locator('.supporting-records summary').first()).toBeVisible()
  await expect(page.getByText('Snapshot hash',{exact:true})).toHaveCount(0)
  await capture(page,'job-before')

  const headers={Authorization:'Bearer '+credential('operator')}
  const foreign=await request.get('/api/agencies/meridian-search/job-workspace',{headers})
  expect(foreign.status()).toBe(404)
  const hidden=await request.get('/api/agencies/meridian-search/job-workspace/'+jobPath.split('/').at(-1),{
    headers:{Authorization:'Bearer '+credential('reader','meridian-search')},
  })
  expect(hidden.status()).toBe(404)
  const detail=await request.get('/api/agencies/copperbyte-staffing/job-workspace/'+jobPath.split('/').at(-1),{headers})
  const approval=(await detail.json()).approvals[0]
  const denied=await request.post('/api/agencies/copperbyte-staffing/approvals/'+approval.id+'/approve',{
    headers,data:{expected_payload_hash:approval.payload_hash},
  })
  expect(denied.status()).toBe(403)

  await navigation(page).getByRole('link',{name:'Action Inbox'}).click()
  await page.getByRole('button',{name:'Review request'}).first().click()
  await expect(page.getByText('Recruitment follow-up',{exact:true})).toBeVisible()
  await expect(page.getByRole('button',{name:'Approve reminder',exact:true})).toHaveCount(0)
  await page.getByRole('button',{name:'Switch credential'}).click()
  await login(page,'recovery-approver')
  await expect(page.getByText('Recruitment follow-up',{exact:true})).toBeVisible()
  await capture(page,'action-inbox')
  await page.setViewportSize({width:390,height:940})
  const preview=page.locator('.message-body')
  const original=await preview.textContent()
  await preview.evaluate(element=>{element.textContent='Please review the attached candidate feedback and confirm the next step. '.repeat(12)})
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await preview.evaluate((element,text)=>{element.textContent=text},original)
  await page.setViewportSize({width:1440,height:950})
  await page.getByRole('button',{name:'Approve reminder',exact:true}).click()
  await expect(page.getByRole('dialog')).toContainText('.invalid')
  await page.getByRole('dialog').getByRole('button',{name:'Approve reminder',exact:true}).click()
  await expect(page.getByRole('status').filter({hasText:'Approved. The action can now proceed.'})).toBeVisible()
  await page.getByRole('button',{name:'Switch credential'}).click()
  await login(page,'operator')
  await page.getByRole('link',{name:'View job and supporting records'}).click()
  await expect(page).toHaveURL(new RegExp(jobPath+'#why$'))
  await start(page)
  await expect(page.getByText('Delivered in sandbox',{exact:true})).toBeVisible()
  await expect(page.getByText('Issue resolved',{exact:true})).toHaveCount(0)
  await followUp(page,'client_feedback_received')
  await expect(page).toHaveURL(new RegExp(jobPath+'$'))
  await expect(page.getByText('Verified resolved',{exact:true})).toBeVisible({timeout:105_000})
  await expect(page.getByText('Resolution verified',{exact:true})).toBeVisible()
  await expect(page.getByText('Simulated client feedback recorded',{exact:true})).toBeVisible()
  await capture(page,'job-after')
  await navigation(page).getByRole('link',{name:'Reports',exact:true}).click()
  await expect(page.getByText('Issues verified resolved',{exact:true}).locator('..')).toContainText('1')
  await capture(page,'reports')
})

test('no client response keeps the job issue open after its follow-ups',async({page})=>{
  await page.goto('/overview')
  await login(page,'operator','meridian-search')
  const jobPath=await prepare(page,'D')
  await start(page)
  for(let check=0;check<2;check++){
    if(check) await expect(page.locator('a[href^="/demo?execution="]')).toBeVisible({timeout:105_000})
    await followUp(page,'no_response')
    await expect(page).toHaveURL(new RegExp(jobPath+'$'))
    if(!check) await expect(page.getByText('Follow-up found the issue still open',{exact:true})).toBeVisible({timeout:105_000})
  }
  await expect(page.getByText('Issue remains open',{exact:true}).first()).toBeVisible({timeout:105_000})
  await expect(page.getByText('Verified resolved',{exact:true})).toHaveCount(0)
  await capture(page,'job-unresolved')
})

test('business screens fit four viewport widths and technical screens remain accessible',async({page})=>{
  await page.goto('/overview')
  await login(page,'operator')
  for(const width of [1440,1280,768,390]){
    await page.setViewportSize({width,height:940})
    for(const name of ['Overview','Jobs','Action Inbox','Reports']){
      if(width<851) await page.getByRole('button',{name:'Open navigation'}).click()
      await navigation(page).getByRole('link',{name,exact:true}).click()
      await expect(page.getByRole('heading',{name,exact:true}).first()).toBeVisible()
      await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    }
  }
  await page.setViewportSize({width:1440,height:940})
  await page.getByRole('navigation',{name:'Secondary navigation'}).getByRole('link',{name:'Developer Console'}).click()
  await expect(page.getByRole('heading',{name:'Developer Console',exact:true})).toBeVisible()
  await capture(page,'developer-console')
  for(const [title,heading] of [['Investigations','Investigations'],['Recovery Plans','Recovery Plans'],['Approval records','Approval Inbox'],['Executions','Executions'],['Evaluation Lab','Evaluation Lab']]){
    await page.getByRole('link',{name:new RegExp(title)}).last().click()
    await expect(page.getByRole('heading',{name:heading,exact:true}).first()).toBeVisible()
    await page.getByRole('navigation',{name:'Secondary navigation'}).getByRole('link',{name:'Developer Console'}).click()
  }
  await page.getByRole('button',{name:'Switch credential'}).click()
  await login(page,'reader','meridian-search')
  await expect(page.getByText('Meridian Lantern Search',{exact:true})).toBeVisible()
  await navigation(page).getByRole('link',{name:'Action Inbox'}).click()
  await expect(page.getByText('You can read requests.',{exact:false})).toBeVisible()
  await expect(page.getByText('panel@glassfern-systems.invalid',{exact:true})).toHaveCount(0)
})


test('a job can show two blockers and recover visibly from a failed read',async({page})=>{
  await page.goto('/overview')
  await login(page,'operator','meridian-search')
  const jobPath=await prepare(page,'C')
  const issues=page.locator('#why .business-finding')
  await expect(issues).toHaveCount(2)
  await expect(issues.getByRole('heading',{name:'Client feedback is overdue'})).toBeVisible()
  await expect(issues.getByRole('heading',{name:'Interview scheduling is delayed'})).toBeVisible()
  await capture(page,'job-two-issues')
  await page.setViewportSize({width:390,height:940})
  const heading=page.locator('h1')
  await heading.evaluate(element=>{element.textContent='Senior Enterprise Customer Success and Platform Reliability Programme Lead'})
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await page.route('**/api/agencies/meridian-search/job-workspace/*',route=>route.fulfill({status:503,json:{detail:'test outage'}}))
  await page.goto(jobPath)
  await login(page,'operator','meridian-search')
  await expect(page.getByRole('alert')).toContainText('temporarily unavailable')
  await page.unroute('**/api/agencies/meridian-search/job-workspace/*')
  await page.getByRole('button',{name:'Retry',exact:true}).click()
  await expect(issues).toHaveCount(2)
})
