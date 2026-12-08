"""One bounded live chat walkthrough against a freshly seeded isolated sandbox."""
import argparse
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx


LIMITS = {'max_chat_turns': 10, 'per_chat_reservation_usd': .05, 'investigation_usd': .10, 'plan_usd': .10}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://127.0.0.1:19800')
    parser.add_argument('--env-file', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--spending-cap', type=float, required=True)
    args = parser.parse_args()
    if not .70 <= args.spending_cap <= 1 or not args.url.startswith('http://127.0.0.1:'):
        parser.error('Use the isolated loopback sandbox and an authorized cap between $0.70 and $1.00.')
    env = next(line.partition('=')[2] for line in args.env_file.read_text().splitlines() if line.startswith('UNSTALL_CREDENTIALS='))
    entries = json.loads(env.strip().strip("'"))
    agency = 'copperbyte-staffing'
    prefix = f'/agencies/{agency}'
    def credential(role):
        return next(item['token'] for item in entries if item['agency'] == agency and item['name'] == role)
    client = httpx.Client(base_url=args.url, headers={'Authorization':'Bearer '+credential('operator')}, timeout=15)
    approver = {'Authorization':'Bearer '+credential('recovery-approver')}
    identity = str(uuid4())
    route = f'{prefix}/chat/conversations/{identity}'
    result = {'mode':'live', 'started_at':datetime.now(UTC).isoformat(), 'limits':LIMITS,
              'reservation_usd':.70, 'authorized_usd':args.spending_cap, 'attempts':[], 'checks':{}, 'conversation_id':identity}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    def save():
        result['estimated_usage_usd'] = sum(attempt.get('usage',{}).get('estimated_cost_usd',0) for attempt in result['attempts'])
        args.output.write_text(json.dumps(result,indent=2)+'\n')
    def call(method,path,**kwargs):
        response=client.request(method,path,**kwargs)
        if not response.is_success:
            raise RuntimeError(f'{method} returned {response.status_code}')
        return response.json()
    def poll(path, target, seconds=155):
        till=time.monotonic()+seconds
        while time.monotonic()<till:
            data=call('GET',path)
            if current:=target(data):
                return current
            time.sleep(2)
        raise RuntimeError('Timed out waiting for persisted progress')
    def await_turn(turn, attempt):
        attempt['turn_id']=turn['id']; save()
        row=poll(route,lambda data:next((r for r in data['turns'] if r['id']==turn['id'] and r['status'] in ('completed','failed')),None))
        attempt.update(status=row['status'], response=row['answer']['text'],
                       attachments=[{'kind':card['kind'],'job_id':card.get('job_id'),'status':card.get('status')}
                                    for card in row['answer'].get('attachments',[])],
                       usage=call('GET',f"{route}/turns/{row['id']}/diagnostics"))
        save(); return row
    def turn(message):
        if sum('prompt' in entry for entry in result['attempts'])>=LIMITS['max_chat_turns']:
            raise RuntimeError('Chat reservation exhausted')
        attempt={'prompt':message}; result['attempts'].append(attempt); save()
        return await_turn(call('POST',route+'/turns',json={'message':message,'request_id':str(uuid4())}),attempt)
    def confirm(row,operation,target):
        matches=[card for card in row['answer'].get('attachments',[]) if card['kind']=='proposal' and card['operation']==operation and card['job_id']==target]
        result['checks'][f'{operation}_target_bound']=len(matches)==1
        if not matches:
            return None
        attempt={'confirmed_workflow':operation}; result['attempts'].append(attempt); save()
        return await_turn(call('POST',f"{route}/turns/{row['id']}/confirm"),attempt)
    try:
        call('POST',prefix+'/chat/conversations',json={'id':identity})
        first=turn('Find the Cloud FinOps Analyst position and tell me where things stand.')
        target=next(card['job_id'] for card in first['answer'].get('attachments',[]) if card['kind']=='job' and card['title']=='Cloud FinOps Analyst')
        result['checks']['grounded_job_retrieval']=True
        readonly=turn('What is holding that role up? Just explain what we know from existing records. Do not start any work.')
        result['checks']['read_only_no_proposal']=all(card['kind']!='proposal' for card in readonly['answer'].get('attachments',[]))
        review=confirm(turn('Investigate the first role you showed me.'),'investigate',target)
        if review is None or review['status']!='completed':
            raise RuntimeError('Live review was not completed')
        result['checks']['review_records_returned']=any(card['kind']=='review' for card in review['answer'].get('attachments',[]))
        recovered=confirm(turn('Take care of that issue. Start permitted recovery for the same role.'),'recover',target)
        if recovered is None or recovered['status']!='completed':
            raise RuntimeError('Live recovery was not completed')
        cards=recovered['answer'].get('attachments',[])
        execution=next((card for card in cards if card['kind']=='execution'),None)
        if execution is None:
            raise RuntimeError('No executable plan returned by the live planner')
        for card in (card for card in cards if card['kind']=='approval'):
            row=call('GET',f"{prefix}/chat/approvals/{card['approval_id']}")
            denied=client.post(f"{prefix}/approvals/{row['id']}/approve",json={'expected_payload_hash':row['payload_hash']})
            result['checks']['operator_cannot_approve']=denied.status_code==403
            if row['status']=='pending' and row['action_type'] in ('SEND_CLIENT_EMAIL','PREPARE_EMAIL_DRAFT','CREATE_INTERNAL_TASK'):
                decision=call('POST',f"{prefix}/approvals/{row['id']}/approve",headers=approver,json={'expected_payload_hash':row['payload_hash']})
                result['checks'][f"approved_{row['action_type'].lower()}"]=decision['status']=='approved'
        state=poll(f"{prefix}/chat/executions/{execution['execution_id']}",lambda data:data if data['next_check'] else None,95)
        result['checks']['verification_scheduled']=bool(state['next_check'])
        result['checks']['fictional_delivery_recorded']=any('Delivered in sandbox' in action for action in state['actions'])
        turn('Did the client get back to us yet?')
        schedule=call('GET',f"{prefix}/executions/{execution['execution_id']}/verification-schedule")
        if schedule:
            call('POST',f"{prefix}/demo/executions/{execution['execution_id']}/observe",json={'finding_id':schedule[0]['finding_id'],'kind':'client_feedback_received'})
            call('POST',f"{prefix}/demo/executions/{execution['execution_id']}/advance")
            notice=poll(route,lambda data:next((n for n in data['notices'] if any(card.get('verification_outcome')=='resolved'
                         for card in n['answer'].get('attachments',[]))),None),115)
            result['checks']['proactive_verified_resolution']=bool(notice)
        result['status']='completed'
    except (RuntimeError, StopIteration, httpx.HTTPError) as exc:
        result.update(status='incomplete',failure=str(exc) or type(exc).__name__)
    finally:
        result['finished_at']=datetime.now(UTC).isoformat()
        save()
        print(json.dumps({'status':result['status'],'checks':result['checks'],'estimated_usage_usd':result['estimated_usage_usd']}))
        client.close()


if __name__=='__main__':
    main()
