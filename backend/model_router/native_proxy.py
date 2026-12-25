"""Loopback native ChatGPT UI bridge; independent API-provider history only."""
import base64, copy, hashlib, hmac, http.client, json, os, re, threading, time, uuid
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
import server as core
import native_history
import native_openai
import native_render
from native_requests import same_origin, conversation_messages

DATA=Path(os.environ.get('ROUTER_DATA','/app/backend/db/model-router'))
APP=core.App(DATA)
FIXTURE=None
ROOT=Path(__file__).parent
SECRET=os.environ.get('GATEWAY_ADMIN_SECRET','')
GATEWAY=urlsplit(os.environ.get('CHATGPT_GATEWAY_URL','http://chatgpt-mirror:40004'))

def runtime_configuration():
    c=http.client.HTTPConnection('127.0.0.1',int(os.environ.get('DJANGO_INTERNAL_PORT','8000')),timeout=5)
    try:
        c.request('POST','/0x/user/gateway-model-providers',b'{}',{'Authorization':'Bearer '+SECRET,'Content-Type':'application/json'})
        r=c.getresponse();raw=r.read(512*1024)
        if r.status!=200:raise core.Fault(503,'模型配置暂不可用')
        value=json.loads(raw)
        for provider in value['providers']:provider['_revision']=value['revision']
        return {'providers':value['providers']}
    finally:c.close()
APP.config=lambda private=False:runtime_configuration()

def config():
    c=APP.config(True)
    if FIXTURE:c['providers'].append(copy.deepcopy(FIXTURE))
    return c

def trace(data):
    # Log abnormal outcomes only; no content, IDs, keys or request headers.
    if 'error_type' in data or data.get('openai_resume_status',200) not in {200,403,409,429}:
        record={'component':'model-router','error_type':data.get('error_type'),'status':data.get('openai_resume_status')}
        if 'request_schema' in data:record['request_schema']=data['request_schema']
        print(json.dumps(record,ensure_ascii=False),flush=True)

def request_schema(value):
    incoming=value.get('messages')
    action=value.get('action');result={'messages_type':type(incoming).__name__,'action':action if isinstance(action,str) and action in {'next','variant','continue'} else 'other','keys':[key for key in value if re.fullmatch(r'[a-zA-Z_][a-zA-Z_0-9]{0,50}',key)]}
    if isinstance(incoming,list):
        result['message_count']=len(incoming);result['messages']=[]
        for item in incoming[:4]:
            if not isinstance(item,dict):result['messages'].append({'type':type(item).__name__});continue
            author=item.get('author');content=item.get('content');role=author.get('role') if isinstance(author,dict) else item.get('role')
            result['messages'].append({'role':role if isinstance(role,str) and role in {'user','assistant','system','developer','tool'} else 'other','author_type':type(author).__name__,'content_type':type(content).__name__,'keys':[key for key in item if re.fullmatch(r'[a-zA-Z_][a-zA-Z_0-9]{0,50}',key)]})
    return result

def reply(h,status,obj):
    raw=core.json_bytes(obj);h.send_response(status);h.send_header('Content-Type','application/json');h.send_header('Cache-Control','no-store');h.send_header('Content-Length',str(len(raw)));h.end_headers();h.wfile.write(raw)

def slug(pid):return 'mirror-'+pid

def message(t,parent,model):
    role=t['role'];done=t['status']=='complete'
    error=t.get('meta',{}).get('error') if t['status']=='interrupted' and role=='assistant' else None
    content=t['content']
    if error:content=(content+'\n\n请求未完成：' if content else '请求未发送：')+str(error)
    result={'id':t['id'],'author':{'role':role,'name':None,'metadata':{}},'create_time':t['created'],'update_time':t['created'],'content':{'content_type':'text','parts':[content]},'status':'finished_successfully' if done or error else 'in_progress','end_turn':True if role=='assistant' and (done or error) else None,'weight':1.,'metadata':{'model_slug':model,'default_model_slug':model,'parent_id':parent,'message_type':'next','can_save':False,'model_switcher_deny':[]},'recipient':'all','channel':'final' if role=='assistant' else None}
    if done and role=='assistant':
        result['metadata'].update(native_render.capture({'metadata':t.get('meta',{}).get('native_render_metadata',{})})['native_render_metadata'])
        original_model=t.get('meta',{}).get('native_model')
        if original_model:result['metadata'].update(model_slug=original_model,default_model_slug=original_model)
    if error:result['metadata']['is_error']=True
    return result

def document(owner,cid):
    conv=APP.conversation(owner,cid);turns=conv['messages'];model=slug(next((x['provider'] for x in reversed(turns) if x['provider']),'deepseek'))
    last=next((x for x in reversed(turns) if x['role']=='assistant'),{})
    if last.get('provider')=='openai_native':model=last['model']
    root=str(uuid.uuid5(uuid.NAMESPACE_URL,'mirror-router:'+cid))
    mapping={root:{'id':root,'message':None,'parent':None,'children':[]}}
    for t in conv['all_messages']:
        parent=t['_parent'] or root
        msg=message(t,parent,t['model'] if t['provider']=='openai_native' else slug(t['provider']) if t['provider'] else model)
        mapping[parent]['children'].append(msg['id']);mapping[msg['id']]={'id':msg['id'],'message':msg,'parent':parent,'children':[]}
    messages=[mapping[t['id']]['message'] for t in turns];parent=conv['current_node'] or root
    return {'conversation_id':cid,'id':cid,'title':APP.unpack(conv['title']),'create_time':conv['created'],'update_time':conv['updated'],'current_node':parent,'default_model_slug':model,'messages':messages,'mapping':mapping,'moderation_results':[],'plugin_ids':None,'gizmo_id':None,'gizmo_type':None,'conversation_origin':None,'conversation_template_id':None,'is_archived':bool(conv.get('archived')),'is_starred':False,'is_do_not_remember':False,'is_temporary_chat':False,'is_read_only':False,'is_study_mode':False,'memory_scope':'global_enabled','safe_urls':[],'blocked_urls':[],'context_scopes':[],'disabled_tool_ids':[],'async_status':None,'atlas_mode_enabled':None,'context_truncation_continuation':None,'sugar_item_id':None,'sugar_item_visible':False,'owner':None,'pinned_time':None,'sectioned_conversation':None,'voice':None,'page_info':{'has_next_page':False,'has_previous_page':False,'start_cursor':None,'end_cursor':None}}

def append_models(data, authorized):
    if not isinstance(data,dict) or not isinstance(data.get('models'),list):return data
    conf=config();providers=[p for p in conf['providers'] if 'api:'+p['id'] in authorized]
    for p in providers:
        if not p.get('enabled',True):continue
        s=slug(p['id']);title=p['name']
        base=copy.deepcopy(next((x for x in data['models'] if not x.get('is_work_mode_model')),data['models'][0] if data['models'] else {}))
        base.update(slug=s,title=title,description='第三方模型 · '+p['model'],tags=[],default_thinking_effort=None,configurable_thinking_effort=False,thinking_efforts=[],is_work_mode_model=False,artifact_capabilities={},enabled_tools=[],product_features={})
        data['models'].append(base)
        preset={'id':0,'title':title,'selected_display_title':title,'selected_display_version':'','model_slug':s,'lane':'chat','thinking_effort':None,'preset_type':'instant','subtitle':p['model'],'service_tier_options':['default'],'default_service_tier':'default'}
        if isinstance(data.get('versions'),list):data['versions'].append({'id':s,'display_text':title,'display_text_full':title,'display_text_for_intelligence':title,'short_display_text_for_intelligence':title,'enabled':True,'slugs':[s],'intelligence_presets':[preset]})
        if isinstance(data.get('categories'),list):
            t=copy.deepcopy(data['categories'][0]) if data['categories'] else {}
            t.update(category=s,human_category_name=title,human_category_short_name=title,default_model=s,supported_models=[s],model_version=s,model_lane='chat',supported_features=[],slash_command_enabled=False,short_explainer='第三方模型',tagline=p['model']);data['categories'].append(t)
    return data

def local_items(owner, archived=False):
    with closing(APP.db()) as c:rows=c.execute('SELECT id,title,created,updated FROM conversations WHERE owner=? AND deleted=0 AND archived=? ORDER BY updated DESC LIMIT 100',(owner,int(archived))).fetchall()
    return [{'id':r['id'],'conversation_id':r['id'],'title':APP.unpack(r['title']),'create_time':r['created'],'update_time':r['updated'],'gizmo_id':None,'is_archived':bool(archived),'is_starred':False,'default_model_slug':document(owner,r['id'])['default_model_slug']} for r in rows]

def deleted_items(owner, include_archived=False):
    with closing(APP.db()) as c:
        return {r[0] for r in c.execute('SELECT id FROM conversations WHERE owner=? AND (deleted=1 OR (?=1 AND archived=1)) UNION SELECT remote_id FROM native_conversation_aliases WHERE owner=?',(owner,int(include_archived),owner))}

def safe_shape(v,d=0):
    if d>5:return '<nested>'
    if isinstance(v,dict):return {k:safe_shape(x,d+1) for k,x in v.items() if not any(w in k.lower() for w in ['token','secret','cookie'])}
    if isinstance(v,list):return [safe_shape(x,d+1) for x in v[:2]]
    if isinstance(v,str):return v if v in {'conversation','chat','project','gizmo','user','assistant','recent','recents'} else '<text>'
    return v

def merge_items(data,items,hidden_ids=()):
    if isinstance(data,dict) and isinstance(data.get('items'),list):
        excluded={i['id'] for i in items}|set(hidden_ids)
        data['items']=items+[x for x in data['items'] if (x.get('id') or x.get('conversation_id')) not in excluded]

class BoundedReader:
    def __init__(self,stream,size):self.stream,self.remaining,self.size=stream,size,size
    def read(self,n=65536):
        if self.remaining<=0:return b''
        raw=self.stream.read(min(n,self.remaining));self.remaining-=len(raw);return raw

class Proxy(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.0'
    def log_message(self,*args):pass
    def gateway(self,method,path,body=b'',incoming=True,timeout=180):
        connection=http.client.HTTPSConnection if GATEWAY.scheme=='https' else http.client.HTTPConnection
        c=connection(GATEWAY.hostname,GATEWAY.port,timeout=timeout)
        h={k:v for k,v in self.headers.items() if incoming and k.lower() not in {'connection','proxy-connection','transfer-encoding','host','accept-encoding','content-length','content-type','x-gateway-secret','x-model-router-internal'}}
        h.update({'Accept-Encoding':'identity','Host':self.headers.get('Host',''),'x-model-router-internal':'1','x-gateway-secret':SECRET})
        if isinstance(body,BoundedReader):h['Content-Length']=str(body.size)
        if not incoming:h.update({'Cookie':self.headers.get('Cookie',''),'Accept':'application/json'})
        if path.startswith('/api/provider-'):h.pop('x-model-router-internal',None)
        if body and not isinstance(body,BoundedReader):h['Content-Type']=self.headers.get('Content-Type','application/json')
        c.request(method,path,body,h);return c,c.getresponse()
    def admit(self,provider,request_id):
        key=str(uuid.uuid5(uuid.NAMESPACE_URL,request_id+':'+provider['id']))
        c,r=self.gateway('POST','/api/provider-admission',core.json_bytes({'model':'api:'+provider['id'],'request_id':key,'revision':provider['_revision']}),incoming=False)
        try:
            raw=r.read(8192)
            if r.status!=200:
                try:message=json.loads(raw).get('message','模型用量检查失败')
                except ValueError:message='模型用量检查失败'
                raise core.Fault(r.status if r.status in {401,403,409,429,503} else 503,message)
        finally:c.close()
    def identity(self):
        cached=getattr(self,'provider_context',None)
        if cached:return cached['owner']
        c,r=self.gateway('POST','/api/provider-context',b'{}',incoming=False);raw=r.read(65536);c.close()
        if r.status!=200:raise core.Fault(r.status if r.status in {401,403,503} else 503,'模型授权检查暂不可用，请重新进入对话')
        try:
            v=json.loads(raw);subject=v['subject'];models=v['models']
            if not isinstance(subject,str) or not subject or not isinstance(models,list) or any(not isinstance(x,str) for x in models):raise ValueError()
        except Exception:raise core.Fault(401,'mirror_subject_unavailable')
        self.provider_context={'owner':'mirror:'+hashlib.sha256(subject.encode()).hexdigest(),'models':set(models)}
        return self.provider_context['owner']
    def provider_configuration(self):
        self.identity();conf=config()
        conf['providers']=[p for p in conf['providers'] if 'api:'+p['id'] in self.provider_context['models']]
        return conf
    def local_id(self,cid):
        with closing(APP.db()) as c:return bool(c.execute('SELECT 1 FROM conversations WHERE id=? UNION SELECT 1 FROM native_conversation_aliases WHERE remote_id=?',(cid,cid)).fetchone())
    def import_native(self,owner,cid):
        c,r=self.gateway('GET','/__codex-api/conversations/'+cid,incoming=False);raw=r.read(4*1024*1024);c.close()
        if r.status!=200:raise core.Fault(404,'conversation_not_found')
        original=json.loads(raw);old=conversation_messages(original);turns=[]
        for m in old:
            if m.get('author',{}).get('role') not in {'user','assistant'} or m.get('channel') not in {None,'final'} or m.get('metadata',{}).get('is_visually_hidden_from_conversation'):continue
            if m.get('content',{}).get('content_type') in {'thoughts','reasoning_recap','reasoning','user_editable_context','model_editable_context'}:continue
            parts=m.get('content',{}).get('parts',[])
            if m.get('content',{}).get('content_type')!='text' or any(not isinstance(p,str) for p in parts) or m.get('metadata',{}).get('attachments'):
                trace({'error_type':'file_context_requires_native_provider','request_schema':{'role':m.get('author',{}).get('role'),'content_type':m.get('content',{}).get('content_type'),'part_types':[type(p).__name__ for p in parts[:4]],'has_attachments':bool(m.get('metadata',{}).get('attachments'))}})
                raise core.Fault(422,'file_context_requires_native_provider')
            turns.append((m,'\n'.join(parts)))
        if sum(len(text.encode()) for _,text in turns)>core.MAX_CONTEXT:raise core.Fault(413,'context_too_large_no_silent_truncation')
        with APP.db() as c:
            c.execute('BEGIN IMMEDIATE')
            existing=c.execute('SELECT owner,deleted FROM conversations WHERE id=?',(cid,)).fetchone()
            if existing:
                if existing['owner']!=owner or existing['deleted']:raise core.Fault(404,'conversation_not_found')
                return
            now=time.time()
            c.execute('INSERT INTO conversations(id,owner,title,created,updated) VALUES(?,?,?,?,?)',(cid,owner,APP.pack(original.get('title','API 对话')),now,now))
            for i,(m,text) in enumerate(turns):
                mid=str(uuid.uuid5(uuid.NAMESPACE_URL,'native-import:'+cid+':'+str(m['id'])))
                c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?,?,?,?,?)',(mid,cid,owner,m['author']['role'],APP.pack(text),'complete','','',APP.pack({'source':'native_import','original_id':m['id'],**native_render.capture(m,cid)}),now+i*.00001))
    def native_send(self,owner,body):
        v=json.loads(body);s=v.get('model','')
        if v.get('conversation_id'):v['conversation_id']=APP.resolve_native_id(owner,v['conversation_id'])
        incoming=v.get('messages',[]);regenerate=v.get('action')=='variant' and incoming==[];parent=None;operation=None
        if regenerate:
            cid=v.get('conversation_id')
            if not cid:raise core.Fault(409,'请先发送问题，再重新生成回答。')
            if not self.local_id(cid):self.import_native(owner,cid)
            conv=APP.conversation(owner,cid)
            target=APP.resolve_message(conv,v['parent_message_id']) if v.get('parent_message_id') else conv['current_node']
            branch=APP.branch(conv,target);question=next((item for item in reversed(branch) if item['role']=='user'),None)
            if question is None:raise core.Fault(409,'原问题尚未保存，请刷新页面后重新发送。')
            parent=question['id'];nonce=self.headers.get('X-Mirror-Operation-ID') or hashlib.sha256(body).hexdigest()
            operation=str(uuid.uuid5(uuid.NAMESPACE_URL,'variant:'+owner+':'+cid+':'+nonce))
            v['messages']=[{'id':question['id'],'author':{'role':'user'},'content':{'content_type':'text','parts':[question['content']]},'metadata':{}}]
        if not s.startswith('mirror-'):
            native_openai.send(self,APP,owner,v,trace,regenerate=regenerate,operation_id=operation,parent_message_id=parent);return
        pid=s[7:]
        if pid=='auto':raise core.Fault(400,'自动路由已移除，请选择具体模型')
        conf=self.provider_configuration();p=next((p for p in conf['providers'] if p['id']==pid),None)
        if not p:raise core.Fault(403,'此用户未获准使用该模型服务')
        if p and p.get('auth','bearer')!='none' and not p.get('api_key'):raise core.Fault(412,'selected_route_not_configured')
        incoming=v.get('messages',[])
        if not isinstance(incoming,list) or len(incoming)!=1 or not isinstance(incoming[0],dict) or not isinstance(incoming[0].get('author'),dict) or incoming[0]['author'].get('role')!='user':
            trace({'error_type':'native_text_turn_required','request_schema':request_schema(v)})
            raise core.Fault(422,'native_text_turn_required')
        msg=incoming[0];content=msg.get('content');metadata=msg.get('metadata',{})
        if not isinstance(content,dict) or not isinstance(metadata,dict):raise core.Fault(422,'native_text_turn_required')
        parts=content.get('parts',[])
        if content.get('content_type')!='text' or not isinstance(parts,list) or not parts or any(not isinstance(x,str) for x in parts) or metadata.get('attachments'):raise core.Fault(422,'file_turn_requires_native_provider')
        text='\n'.join(parts);cid=v.get('conversation_id')
        if cid and not self.local_id(cid):self.import_native(owner,cid)
        if not cid:cid=APP.new_conversation(owner)
        if not regenerate and v.get('parent_message_id'):
            conv=APP.conversation(owner,cid)
            if conv['all_messages']:parent=APP.resolve_message(conv,v['parent_message_id'])
        APP.owner_conversation(owner,cid);app=APP
        if FIXTURE and pid==FIXTURE['id']:
            conf=APP.config(True);conf['providers'].append(copy.deepcopy(FIXTURE));app=core.App.__new__(core.App);app.__dict__=APP.__dict__.copy();app.config=lambda private=False:conf;app.local_fixtures=True
        stream=app.complete(owner,cid,text,pid,operation or msg['id'],admission=self.admit,configuration=conf,parent_message_id=parent,regenerate=regenerate);route=next(stream);actual_slug=slug(route['provider'])
        with closing(APP.db()) as c:a=c.execute("SELECT id,created FROM turns WHERE conversation=? AND owner=? AND role='assistant' ORDER BY created DESC LIMIT 1",(cid,owner)).fetchone()
        assistant={'id':a['id'],'role':'assistant','created':a['created'],'status':'generating','content':''}
        self.send_response(200);self.send_header('Content-Type','text/event-stream; charset=utf-8');self.send_header('Cache-Control','no-store');self.send_header('X-Accel-Buffering','no');self.end_headers();self.stream_started=True
        def emit(data):self.wfile.write(b'data: '+core.json_bytes(data)+b'\n\n');self.wfile.flush()
        try:
            emit({'type':'conversation_id','conversation_id':cid})
            for event in stream:
                if event['type']=='route':actual_slug=slug(event['provider'])
                elif event['type']=='delta':
                    assistant['content']+=event['text'];m=message(assistant,msg['id'],actual_slug);m['metadata']['default_model_slug']=s;emit({'message':m,'conversation_id':cid,'error':None})
                elif event['type']=='done':
                    assistant['status']='complete';m=message(assistant,msg['id'],actual_slug);m['metadata']['default_model_slug']=s;m['metadata']['provider_model']=event['meta']['actual_model'];emit({'message':m,'conversation_id':cid,'error':None})
            emit({'type':'message_stream_complete','conversation_id':cid});self.wfile.write(b'data: [DONE]\n\n');self.wfile.flush();trace({'native_stream':'complete','provider':pid})
        except core.Fault as e:emit({'error':{'message':e.code,'type':'provider_error'},'conversation_id':cid})
        finally:stream.close()
    def run_proxy(self):
        c=None
        try:
            host=self.headers.get('Host','')
            if not SECRET or not hmac.compare_digest(self.headers.get('x-gateway-secret',''),SECRET):raise core.Fault(401,'service_auth_required')
            if self.command not in {'GET','HEAD','OPTIONS'} and not same_origin(self.headers):raise core.Fault(403,'origin_rejected')
            path=urlsplit(self.path).path;size=int(self.headers.get('Content-Length','0'))
            api=re.sub(r'^/(?:__codex-api|backend-api)/','',path)
            if size>1024*1024 and api in {'conversation','f/conversation','conversation/prepare','f/conversation/prepare'}:raise core.Fault(413,'request_too_large')
            body=self.rfile.read(size) if size<=1024*1024 else BoundedReader(self.rfile,size)
            try:v=json.loads(body) if isinstance(body,bytes) and body and api!=path and self.headers.get_content_type()=='application/json' and not self.headers.get('Content-Encoding') else {}
            except (ValueError,UnicodeError):raise core.Fault(400,'request_json_invalid')
            if not isinstance(v,dict):raise core.Fault(400,'request_json_object_required')
            selected=v.get('model',v.get('requested_default_model','')) or '';cid=v.get('conversation_id')
            if not isinstance(selected,str) or cid is not None and not isinstance(cid,str):raise core.Fault(400,'request_model_or_conversation_invalid')
            m=re.fullmatch(r'(?:conversations|conversation|conversation/id)/([a-f0-9-]{36})/?',api);resume=re.fullmatch(r'/c/([a-f0-9-]{36})',path)
            if self.command=='GET' and path=='/__router/native-bootstrap.js':
                raw=(ROOT/'native-bootstrap.js').read_bytes();self.send_response(200);self.send_header('Content-Type','text/javascript');self.end_headers();self.wfile.write(raw);return
            local=bool(cid and self.local_id(cid))
            if self.command=='POST' and api in {'conversation','f/conversation'} and (selected.startswith('mirror-') or local):self.native_send(self.identity(),body);return
            if self.command=='POST' and api in {'conversation/prepare','f/conversation/prepare'} and (selected.startswith('mirror-') or local):
                owner=self.identity()
                if local:APP.owner_conversation(owner,cid)
                reply(self,200,{'status':'success','conversation_id':cid,'model':selected,'available':True});return
            if self.command=='POST' and api=='conversation/init' and local:
                APP.owner_conversation(self.identity(),cid);v['conversation_id']=None;v['requested_default_model']=None;body=core.json_bytes(v)
            if m and self.local_id(m[1]):
                owner=self.identity();target=APP.resolve_native_id(owner,m[1])
                if self.command=='DELETE':
                    APP.delete_conversation(owner,target)
                    trace({'local_conversation_delete':'complete'})
                    reply(self,200,{'success':True,'conversation_id':target});return
                if self.command=='GET':
                    native_render.restore_legacy(self,APP,owner,target)
                    reply(self,200,document(owner,target));return
                if self.command=='PATCH':
                    APP.patch_conversation(owner,target,v)
                    reply(self,200,{'success':True});return
            if api.startswith('settings/') and self.command in {'POST','PATCH'} and isinstance(body,bytes) and b'mirror-' in body:self.identity();reply(self,200,{});return
            if api=='conversation/gen_title' and local:reply(self,200,{'title':document(self.identity(),cid)['title']});return
            forward=self.path;resume_id=None
            if resume and self.local_id(resume[1]):
                owner=self.identity();resume_id=APP.resolve_native_id(owner,resume[1]);APP.owner_conversation(owner,resume_id);forward='/'
            c,r=self.gateway(self.command,forward,body);mime=r.getheader('Content-Type','')
            mutable='text/html' in mime or ('json' in mime and api.rstrip('/') in {'models','tpp/models','conversations','pins/content'})
            raw=r.read(24*1024*1024) if mutable else None
            if raw is not None and 'json' in mime:
                data=json.loads(raw)
                if api.rstrip('/') in {'models','tpp/models'}:
                    self.identity();data=append_models(data,self.provider_context['models'])
                elif api in {'pins/content','conversations'}:
                    owner=self.identity();archived=api=='conversations' and parse_qs(urlsplit(self.path).query).get('is_archived',['false'])[-1].lower() in {'true','1'}
                    merge_items(data,local_items(owner,archived),deleted_items(owner,include_archived=not archived))
                raw=core.json_bytes(data)
            if raw is not None and 'text/html' in mime and r.status==200:
                owner=self.identity();raw,count=native_history.rewrite(raw,local_items(owner),deleted_items(owner,include_archived=True));trace({'history_arrays_modified':count})
                marker=('<script src="/__router/native-bootstrap.js"'+(' data-resume="'+resume_id+'"' if resume_id else '')+'></script>').encode();raw=raw.replace(b'<head>',b'<head>'+marker,1)
            self.send_response(r.status)
            for k,val in r.getheaders():
                if k.lower() not in {'connection','transfer-encoding','content-length','content-encoding'}:self.send_header(k,val)
            self.send_header('Cache-Control','no-store');self.end_headers()
            if raw is not None:self.wfile.write(raw);return
            while True:
                chunk=r.read1(65536)
                if not chunk:break
                self.wfile.write(chunk);self.wfile.flush()
        except core.Fault as e:
            code='model_cap_exceeded' if e.status==429 else 'provider_request_error'
            if getattr(self,'stream_started',False):
                self.wfile.write(b'data: '+core.json_bytes({'error':{'message':e.code,'type':code}})+b'\n\ndata: [DONE]\n\n');self.wfile.flush()
            else:reply(self,e.status,{'message':e.code,'error':e.code,'error_code':code,'detail':{'message':e.code,'code':code,'type':code,'param':None}})
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception as e:
            trace({'path':urlsplit(self.path).path,'error_type':type(e).__name__})
            if getattr(self,'stream_started',False):
                try:self.wfile.write(b'data: '+core.json_bytes({'error':{'message':'请求中断，请重试；已保存的历史仍然保留。','type':'provider_error'}})+b'\n\ndata: [DONE]\n\n');self.wfile.flush()
                except (BrokenPipeError,ConnectionResetError):pass
            else:reply(self,502,{'message':'native_provider_bridge_error'})
        finally:
            if c:c.close()
    do_GET=do_POST=do_PATCH=do_PUT=do_DELETE=do_HEAD=do_OPTIONS=run_proxy

if __name__=='__main__':
    os.umask(0o077)
    ThreadingHTTPServer((os.environ.get('MODEL_ROUTER_BIND_HOST','0.0.0.0'),8002),Proxy).serve_forever()
