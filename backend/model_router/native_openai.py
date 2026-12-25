"""Keep the local conversation canonical while resuming through the native upstream."""
import copy,json,re,time,uuid
from contextlib import closing
import server as core
from native_requests import conversation_messages
import native_render

def rows(app,owner,cid):
    return app.conversation(owner,cid)['messages']

def scrub_ids(value,cid):
    if isinstance(value,dict):return {k:(cid if k=='conversation_id' and isinstance(v,str) else scrub_ids(v,cid)) for k,v in value.items()}
    if isinstance(value,list):return [scrub_ids(v,cid) for v in value]
    return value

def find_cid(value):
    if isinstance(value,dict):
        found=value.get('conversation_id')
        if isinstance(found,str) and len(found)==36:return found
        for v in value.values():
            found=find_cid(v)
            if found:return found
    if isinstance(value,list):
        for v in value:
            found=find_cid(v)
            if found:return found

def preserve_render_echo(event, history):
    """The upstream may omit render data when echoing imported input messages."""
    if not isinstance(event,dict):return event
    for key in ('input_message','message'):
        message=event.get(key)
        if not isinstance(message,dict):continue
        original=history.get(message.get('id'))
        if not original or original['role']!='assistant':continue
        metadata=message.get('metadata')
        if not isinstance(metadata,dict):metadata={};message['metadata']=metadata
        metadata.update(native_render.capture({'metadata':original.get('meta',{}).get('native_render_metadata',{})})['native_render_metadata'])
        model=original.get('meta',{}).get('native_model')
        if model:metadata.update(model_slug=model,default_model_slug=model)
    return event

def context_messages(history,user,root):
    messages=[];parent=root
    for m in history:
        messages.append({'id':m['id'],'author':{'role':m['role'],'name':None,'metadata':{}},'content':{'content_type':'text','parts':[m['content']]},'status':'finished_successfully','create_time':m['created'],'update_time':None,'end_turn':True if m['role']=='assistant' else None,'weight':1,'metadata':{'parent_id':parent,'message_type':'next'},'recipient':'all','channel':'final' if m['role']=='assistant' else None})
        if m['role']=='assistant':
            messages[-1]['metadata'].update(native_render.capture({'metadata':m.get('meta',{}).get('native_render_metadata',{})})['native_render_metadata'])
            original_model=m.get('meta',{}).get('native_model')
            if original_model:messages[-1]['metadata'].update(model_slug=original_model,default_model_slug=original_model)
        parent=m['id']
    user=copy.deepcopy(user);user.setdefault('metadata',{})['parent_id']=parent
    messages.append(user)
    return messages

def send(proxy,app,owner,payload,trace,regenerate=False,operation_id=None,parent_message_id=None):
    cid=payload['conversation_id'];conv=app.conversation(owner,cid)
    incoming=payload.get('messages',[])
    if not isinstance(incoming,list) or len(incoming)!=1 or not isinstance(incoming[0],dict) or not isinstance(incoming[0].get('author'),dict) or incoming[0]['author'].get('role')!='user':raise core.Fault(422,'native_text_turn_required')
    user=incoming[0];content=user.get('content');metadata=user.get('metadata',{})
    if not isinstance(content,dict) or not isinstance(metadata,dict):raise core.Fault(422,'native_text_turn_required')
    parts=content.get('parts',[])
    if content.get('content_type')!='text' or not isinstance(parts,list) or not parts or any(not isinstance(x,str) for x in parts):raise core.Fault(422,'native_text_turn_required')
    if metadata.get('attachments'):raise core.Fault(422,'file_turn_requires_native_provider')
    if not isinstance(user.get('id'),str) or not re.fullmatch(r'[a-f0-9-]{36}',user['id']):raise core.Fault(400,'request_id_invalid')
    selected=parent_message_id
    if not selected and payload.get('parent_message_id') and conv['all_messages']:
        selected=app.resolve_message(conv,payload['parent_message_id'])
    branch=app.branch(conv,selected) if selected else conv['messages']
    model=payload['model'];history=[m for m in branch if m['status']=='complete' and (not regenerate or m['id']!=user['id'])]
    if model.endswith('-wm'):
        raise core.Fault(422,'当前 Work 模式未采用传入的第三方历史上下文，请选择 OpenAI 即时模式接续；原始对话保留。')
    root=str(uuid.uuid4());messages=context_messages(history,user,root)
    if len(core.json_bytes(messages))>256*1024:raise core.Fault(413,'context_too_large_no_silent_truncation')
    request=copy.deepcopy(payload);request.pop('conversation_id',None);request['messages']=messages;request['parent_message_id']=root;request['supported_encodings']=[]
    with app.active_lock:
        app.owner_conversation(owner,cid)
        if cid in app.active:raise core.Fault(409,'conversation_busy')
        if not app.limit.acquire(blocking=False):raise core.Fault(429,'router_busy')
        app.active.add(cid)
    connection=None;remote=None;started=time.monotonic();saved=False;partial='';partial_id=None
    try:
        with app.db() as c:
            if regenerate:app.reserve_generation(c,owner,cid,operation_id)
            elif c.execute('SELECT 1 FROM turns WHERE id=?',(user['id'],)).fetchone():raise core.Fault(409,'request_already_submitted')
        connection,response=proxy.gateway('POST','/__codex-api/f/conversation',core.json_bytes(request))
        if response.status!=200:
            body=response.read(512*1024)
            quota_message=None
            try:
                error=json.loads(body);detail=error.get('detail') or error.get('message') or error.get('error')
                if response.status==429:
                    quota_message=error.get('message') or (detail.get('message') if isinstance(detail,dict) else None) or '当前模型或用户总额度已用完'
                if isinstance(detail,dict):detail={k:v for k,v in detail.items() if k in {'code','type'}}
                elif not isinstance(detail,(str,list)):detail=None
                if isinstance(detail,list):detail=[{k:v for k,v in e.items() if k in {'loc','type'}} for e in detail if isinstance(e,dict)]
                # The complete response stays encrypted, for local diagnostic use only.
                with app.db() as c:
                    c.execute('CREATE TABLE IF NOT EXISTS native_diagnostics(id TEXT PRIMARY KEY,payload TEXT)')
                    c.execute('INSERT OR REPLACE INTO native_diagnostics VALUES(?,?)',('openai-last-error',app.pack({'status':response.status,'body':error})))
                trace({'openai_resume_status':response.status,'error_shape':list(error) if isinstance(error,dict) else type(error).__name__})
            except Exception:trace({'openai_resume_status':response.status})
            if quota_message:
                quota_message=str(quota_message)[:500]
                with app.db() as c:
                    now=time.time()
                    if not regenerate:c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?,?,?,?,?)',(user['id'],cid,owner,'user',app.pack('\n'.join(parts)),'interrupted','','',app.pack({'parent_id':branch[-1]['id'] if branch else None}),now))
                    failed_id=str(uuid.uuid4())
                    c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?,?,?,?,?)',(failed_id,cid,owner,'assistant',app.pack(''),'interrupted','openai_native',model,app.pack({'error':quota_message,'parent_id':user['id']}),now+0.00001))
                    c.execute('UPDATE conversations SET current_node=?,updated=? WHERE id=? AND owner=?',(failed_id,now,cid,owner))
                raise core.Fault(429,quota_message)
            raise core.Fault(502,'openai_resume_http_'+str(response.status))
        now=time.time()
        with app.db() as c:
            if not regenerate:c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?,?,?,?,?)',(user['id'],cid,owner,'user',app.pack('\n'.join(parts)),'pending','','',app.pack({'parent_id':branch[-1]['id'] if branch else None}),now))
            c.execute('UPDATE conversations SET updated=?,current_node=? WHERE id=? AND owner=?',(now,user['id'],cid,owner))
        saved=True
        proxy.send_response(200);proxy.send_header('Content-Type','text/event-stream; charset=utf-8');proxy.send_header('Cache-Control','no-store');proxy.send_header('X-Accel-Buffering','no');proxy.end_headers();proxy.stream_started=True
        wire_size=0;history_by_id={m['id']:m for m in history}
        while True:
            raw=response.readline(2*1024*1024)
            if not raw:break
            wire_size+=len(raw)
            if wire_size>16*1024*1024 or len(raw)>=2*1024*1024:raise core.Fault(502,'openai_resume_stream_too_large')
            if time.monotonic()-started>180:raise core.Fault(504,'openai_resume_total_timeout')
            if raw.startswith(b'data:'):
                chunk=raw[5:].strip()
                if chunk==b'[DONE]':continue
                try:
                    event=json.loads(chunk);found=find_cid(event)
                    if found and found!=remote:app.bind_native_copy(owner,cid,found)
                    remote=found or remote;event=preserve_render_echo(scrub_ids(event,cid),history_by_id)
                    snapshot=event.get('message') if isinstance(event,dict) else None
                    if isinstance(snapshot,dict) and snapshot.get('author',{}).get('role')=='assistant' and snapshot.get('channel') in {None,'final'}:
                        snapshot_parts=snapshot.get('content',{}).get('parts',[])
                        if snapshot.get('content',{}).get('content_type')=='text' and all(isinstance(p,str) for p in snapshot_parts):
                            partial='\n'.join(snapshot_parts);partial_id=snapshot.get('id')
                    if len(partial.encode())>core.MAX_OUTPUT:raise core.Fault(502,'openai_resume_answer_too_large')
                    proxy.wfile.write(b'data: '+core.json_bytes(event)+b'\n\n');proxy.wfile.flush()
                except (ValueError,UnicodeError):raise core.Fault(502,'openai_resume_stream_invalid')
            elif raw.startswith(b'event:'):
                proxy.wfile.write(raw);proxy.wfile.flush()
        connection.close();connection=None
        if not remote:raise core.Fault(502,'openai_resume_conversation_id_missing')
        c,r=proxy.gateway('GET','/__codex-api/conversations/'+remote,incoming=False)
        original=json.loads(r.read(8*1024*1024));c.close()
        if r.status!=200:raise core.Fault(502,'openai_resume_history_unavailable')
        original_messages=conversation_messages(original)
        old_ids={m['id'] for m in history}
        candidates=[m for m in original_messages if m.get('author',{}).get('role')=='assistant' and m.get('channel') in {None,'final'} and m.get('id') not in old_ids and m.get('content',{}).get('content_type')=='text' and m.get('status')=='finished_successfully']
        if not candidates:raise core.Fault(502,'openai_resume_final_message_missing')
        assistant=candidates[-1];answer='\n'.join(p for p in assistant['content']['parts'] if isinstance(p,str))
        meta={'route_mode':model,'actual_model':assistant.get('metadata',{}).get('model_slug',model),'native_upstream':True,'total_ms':round((time.monotonic()-started)*1000),'imported_messages':len(history),'native_saved_messages':len(original_messages),'parent_id':user['id'],**native_render.capture(assistant,remote)}
        with app.db() as c:
            c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?,?,?,?,?)',(assistant['id'],cid,owner,'assistant',app.pack(answer),'complete','openai_native',meta['actual_model'],app.pack(meta),time.time()))
            c.execute('UPDATE turns SET status=? WHERE id=? AND owner=?',('complete',user['id'],owner))
            c.execute('UPDATE conversations SET current_node=? WHERE id=? AND owner=?',(assistant['id'],cid,owner))
        trace({'openai_resume':'complete','imported_messages':len(history),'native_saved_messages':len(original_messages)})
        proxy.wfile.write(b'data: [DONE]\n\n');proxy.wfile.flush()
    except BaseException as exc:
        if saved:
            with app.db() as c:
                if not regenerate:c.execute("UPDATE turns SET status='interrupted' WHERE id=? AND owner=? AND status='pending'",(user['id'],owner))
                error=exc.code if isinstance(exc,core.Fault) else 'OpenAI 请求中断，请重试；原始历史已保留。'
                failed_id=partial_id or str(uuid.uuid4())
                c.execute('INSERT OR IGNORE INTO turns VALUES(?,?,?,?,?,?,?,?,?,?)',(failed_id,cid,owner,'assistant',app.pack(partial),'interrupted','openai_native',model,app.pack({'error':error,'parent_id':user['id']}),time.time()))
                c.execute('UPDATE conversations SET current_node=? WHERE id=? AND owner=?',(failed_id,cid,owner))
        raise
    finally:
        if connection:connection.close()
        with app.active_lock:app.active.discard(cid);app.limit.release()
