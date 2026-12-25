import sys, tempfile, unittest, json, threading
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
sys.path.insert(0,str(Path(__file__).parent))
import server

class Provider(BaseHTTPRequestHandler):
    calls=0
    requests=[]
    def log_message(self,*args):pass
    def do_POST(self):
        type(self).calls+=1
        value=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        type(self).requests.append(value)
        assert self.headers.get('Cookie') is None
        if self.path=='/fail':self.send_response(503);self.end_headers();return
        self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers()
        self.wfile.write(b'data: {"choices":[{"delta":{"content":"Budget-test reply"},"finish_reason":null}]}\n\ndata: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
class RuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.http=ThreadingHTTPServer(('127.0.0.1',0),Provider);threading.Thread(target=cls.http.serve_forever,daemon=True).start()
    @classmethod
    def tearDownClass(cls):cls.http.shutdown();cls.http.server_close()
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.app=server.App(self.tmp.name,True);self.cid=self.app.new_conversation('alice');Provider.calls=0;Provider.requests=[]
        self.app.config=lambda private=False:{'providers':[{'id':'deepseek','name':'Test','model':'fixture','api_key':'synthetic','auth':'bearer','protocol':'openai_chat','endpoint':f'http://127.0.0.1:{self.http.server_port}/chat','enabled':True,'max_tokens':64}]}
    def tearDown(self):self.tmp.cleanup()
    def render_bridge(self):
        import os,importlib.util
        from unittest.mock import patch
        with patch.dict(os.environ,{'ROUTER_DATA':self.tmp.name+'/render-bridge','GATEWAY_ADMIN_SECRET':'synthetic-service-proof'}):
            spec=importlib.util.spec_from_file_location('render_bridge_test',Path(__file__).parent/'native_proxy.py')
            native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
        native.APP=self.app
        return native
    def test_native_render_projection_is_independent_and_excludes_credentials(self):
        import native_render
        original={'metadata':{'model_slug':'gpt-native-instant','model_dil_v2':{'program':'<ClockWidget/>','state':{'value':1}},'view_state':{'index':0},'access_token':'private','profile':{'email':'private@example.invalid'},'parent_id':'old'}}
        saved=native_render.capture(original)
        self.assertEqual(set(saved['native_render_metadata']),{'model_dil_v2','view_state'})
        self.assertEqual(saved['native_model'],'gpt-native-instant')
        saved['native_render_metadata']['model_dil_v2']['state']['value']=2
        self.assertEqual(original['metadata']['model_dil_v2']['state']['value'],1)
    def test_native_input_echo_restores_only_owned_history_render_data(self):
        import native_openai
        history={'owned':{'role':'assistant','meta':{'native_model':'gpt-native-instant','native_render_metadata':{'model_dil_v2':{'program':'widget'},'access_token':'not-allowed'}}}}
        event={'type':'input_message','input_message':{'id':'owned','metadata':{'parent_id':'parent'}}}
        self.assertIs(native_openai.preserve_render_echo(event,history),event)
        self.assertEqual(event['input_message']['metadata'],{'parent_id':'parent','model_slug':'gpt-native-instant','default_model_slug':'gpt-native-instant','model_dil_v2':{'program':'widget'}})
        other={'type':'input_message','input_message':{'id':'other','metadata':{}}}
        self.assertEqual(native_openai.preserve_render_echo(other,history),other)
        self.assertEqual(other['input_message']['metadata'],{})
    def test_native_render_import_preserves_ui_without_sending_render_data_to_provider(self):
        native=self.render_bridge()
        doc={'title':'Clock','messages':[{'id':'render-user','author':{'role':'user'},'content':{'content_type':'text','parts':['time?']}},{'id':'render-assistant','author':{'role':'assistant'},'content':{'content_type':'text','parts':['<ClockWidget/>']},'metadata':{'model_slug':'gpt-native-instant','model_dil_v2':{'program':'RENDER-ONLY-SENTINEL'},'view_state':{'value':7}}}]}
        class Connection:
            def close(self):pass
        class Response:
            status=200
            def read(self,*a):return server.json_bytes(doc)
        proxy=native.Proxy.__new__(native.Proxy);proxy.gateway=lambda *a,**k:(Connection(),Response())
        cid='44444444-4444-4444-8444-444444444444';proxy.import_native('alice',cid)
        rendered=native.document('alice',cid)['messages'][-1]
        self.assertEqual(rendered['metadata']['model_dil_v2'],doc['messages'][-1]['metadata']['model_dil_v2'])
        self.assertEqual(rendered['metadata']['model_slug'],'gpt-native-instant')
        list(self.app.complete('alice',cid,'followup','deepseek',admission=lambda p,r:None))
        self.assertEqual(Provider.requests[-1]['messages'],[{'role':'user','content':'time?'},{'role':'assistant','content':'<ClockWidget/>'},{'role':'user','content':'followup'}])
        self.assertNotIn('RENDER-ONLY-SENTINEL',json.dumps(Provider.requests[-1]))
    def test_legacy_render_backfill_preserves_history_and_checks_owner_before_network(self):
        import native_render
        native=self.render_bridge()
        list(self.app.complete('alice',self.cid,'first','deepseek',admission=lambda p,r:None))
        before=self.app.conversation('alice',self.cid);assistant=before['messages'][-1]
        with self.app.db() as db:db.execute('UPDATE turns SET meta=? WHERE id=?',(self.app.pack({**assistant['meta'],'source':'native_import','original_id':'original-assistant'}),assistant['id']))
        calls=[]
        class Connection:
            def close(self):pass
        class Response:
            status=200
            def read(self,*a):return server.json_bytes({'messages':[{'id':'original-assistant','author':{'role':'assistant'},'metadata':{'model_dil_v2':{'program':'widget'},'access_token':'not-saved'}}]})
        class Proxy:
            def gateway(self,*args,**kwargs):calls.append((args,kwargs));return Connection(),Response()
        with self.assertRaises(server.Fault):native_render.restore_legacy(Proxy(),self.app,'bob',self.cid)
        self.assertEqual(calls,[])
        native_render.restore_legacy(Proxy(),self.app,'alice',self.cid)
        native_render.restore_legacy(Proxy(),self.app,'alice',self.cid)
        self.assertEqual(len(calls),1);self.assertLessEqual(calls[0][1]['timeout'],3)
        after=self.app.conversation('alice',self.cid)
        self.assertEqual([(m['id'],m['content'],m['status'],m['_parent']) for m in after['all_messages']],[(m['id'],m['content'],m['status'],m['_parent']) for m in before['all_messages']])
        self.assertEqual((after['title'],after['updated'],after['current_node']),(before['title'],before['updated'],before['current_node']))
        self.assertEqual(after['messages'][-1]['meta']['native_render_metadata'],{'model_dil_v2':{'program':'widget'}})
        self.assertEqual(Provider.calls,1)
    def test_legacy_render_network_failure_retains_text_and_throttles_recheck(self):
        import native_render
        list(self.app.complete('alice',self.cid,'first','deepseek',admission=lambda p,r:None))
        before=self.app.conversation('alice',self.cid)
        assistant=before['messages'][-1]
        with self.app.db() as db:db.execute('UPDATE turns SET meta=? WHERE id=?',(self.app.pack({**assistant['meta'],'native_upstream':True}),assistant['id']))
        calls=[]
        class Proxy:
            def gateway(self,*a,**k):calls.append(1);raise TimeoutError('synthetic')
        native_render.restore_legacy(Proxy(),self.app,'alice',self.cid)
        native_render.restore_legacy(Proxy(),self.app,'alice',self.cid)
        self.assertEqual(len(calls),1)
        after=self.app.conversation('alice',self.cid)
        self.assertEqual([m['content'] for m in after['messages']],[m['content'] for m in before['messages']])
        self.assertEqual(after['current_node'],before['current_node'])
    def test_request_cannot_bypass_admission(self):
        with self.assertRaises(server.Fault) as e:list(self.app.complete('alice',self.cid,'hello','deepseek'))
        self.assertEqual(e.exception.status,503);self.assertEqual(Provider.calls,0)
    def test_exhausted_quota_prevents_provider_request_and_retains_previous_turn(self):
        list(self.app.complete('alice',self.cid,'first','deepseek',admission=lambda p,r:None))
        previous=self.app.conversation('alice',self.cid)['messages']
        def deny(p,r):raise server.Fault(429,'quota exceeded')
        with self.assertRaises(server.Fault) as e:list(self.app.complete('alice',self.cid,'second','deepseek',admission=deny))
        self.assertEqual(e.exception.status,429);self.assertEqual(Provider.calls,1)
        self.assertEqual(self.app.conversation('alice',self.cid)['messages'][:2],previous)
    def test_success_is_counted_once_and_duplicate_send_does_not_bill_twice(self):
        admissions=[];rid='11111111-1111-4111-8111-111111111111'
        events=list(self.app.complete('alice',self.cid,'first','deepseek',rid,admission=lambda p,r:admissions.append((p['id'],r))))
        self.assertEqual(events[-1]['type'],'done');self.assertEqual(len(admissions),1)
        with self.assertRaises(server.Fault):list(self.app.complete('alice',self.cid,'first','deepseek',rid,admission=lambda p,r:admissions.append((p['id'],r))))
        self.assertEqual(len(admissions),1);self.assertEqual(Provider.calls,1)
    def test_foreign_user_never_reaches_admission_or_provider(self):
        admissions=[]
        with self.assertRaises(server.Fault):list(self.app.complete('bob',self.cid,'hello','deepseek',admission=lambda p,r:admissions.append(r)))
        self.assertEqual(admissions,[]);self.assertEqual(Provider.calls,0)
    def test_native_aliases_keep_one_owned_thread_and_remain_deleted(self):
        self.app.bind_native_copy('alice',self.cid,'22222222-2222-4222-8222-222222222222')
        self.assertEqual(self.app.resolve_native_id('alice','22222222-2222-4222-8222-222222222222'),self.cid)
        with self.assertRaises(server.Fault):self.app.resolve_native_id('bob','22222222-2222-4222-8222-222222222222')
        self.app.delete_conversation('alice',self.cid)
        with self.assertRaises(server.Fault):self.app.conversation('alice',self.app.resolve_native_id('alice','22222222-2222-4222-8222-222222222222'))
    def test_native_context_rebuilds_parent_links_without_mutating_original_message(self):
        import native_openai
        old=[{'id':'first','role':'user','content':'marker','created':1},{'id':'second','role':'assistant','content':'reply','created':2,'meta':{'native_model':'gpt-native-instant','native_render_metadata':{'model_dil_v2':{'program':'widget'},'access_token':'not-allowed','parent_id':'old-parent'}}}]
        user={'id':'third','author':{'role':'user'},'metadata':{'parent_id':'failed-turn'},'content':{'parts':['question']}}
        messages=native_openai.context_messages(old,user,'new-root')
        self.assertEqual([m['metadata']['parent_id'] for m in messages],['new-root','first','second'])
        self.assertEqual(user['metadata']['parent_id'],'failed-turn')
        self.assertEqual([m['author']['role'] for m in messages],['user','assistant','user'])
        self.assertEqual(messages[1]['metadata']['model_dil_v2'],{'program':'widget'})
        self.assertEqual(messages[1]['metadata']['model_slug'],'gpt-native-instant')
        self.assertNotIn('access_token',messages[1]['metadata'])
        messages[1]['metadata']['model_dil_v2']['program']='changed'
        self.assertEqual(old[1]['meta']['native_render_metadata']['model_dil_v2']['program'],'widget')
    def test_internal_headers_are_not_duplicated_and_admission_keeps_its_service_proof(self):
        import os,importlib.util
        from email.message import Message
        from unittest.mock import patch
        with patch.dict(os.environ,{'ROUTER_DATA':self.tmp.name+'/bridge','GATEWAY_ADMIN_SECRET':'synthetic-service-proof'}):
            spec=importlib.util.spec_from_file_location('bridge_test',Path(__file__).parent/'native_proxy.py')
            native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
        calls=[]
        class Connection:
            def __init__(self,*a,**k):pass
            def request(self,method,path,body,headers):calls.append(headers)
            def getresponse(self):return object()
        proxy=native.Proxy.__new__(native.Proxy);proxy.headers=Message()
        proxy.headers['content-type']='application/json';proxy.headers['Host']='local.example';proxy.headers['Cookie']='mirror_token=synthetic';proxy.headers['Authorization']='Bearer mirror-display-only'
        with patch.object(native.http.client,'HTTPConnection',Connection):
            proxy.gateway('POST','/__codex-api/f/conversation',b'{}')
            proxy.gateway('POST','/api/provider-admission',b'{}',incoming=False)
        self.assertEqual(sum(k.lower()=='content-type' for k in calls[0]),1)
        self.assertNotIn('x-model-router-internal',calls[1]);self.assertEqual(calls[1]['x-gateway-secret'],'synthetic-service-proof')
        self.assertNotIn('Authorization',calls[1])
    def test_work_mode_cannot_silently_discard_external_history(self):
        import native_openai
        list(self.app.complete('alice',self.cid,'first','deepseek',admission=lambda p,r:None))
        class NoNetwork:
            def gateway(self,*a,**k):raise AssertionError('Work continuation must stop before any upstream request')
        with self.assertRaises(server.Fault) as e:native_openai.send(NoNetwork(),self.app,'alice',{'conversation_id':self.cid,'model':'gpt-6-2-thinking-wm','messages':[{'id':'33333333-3333-4333-8333-333333333333','author':{'role':'user'},'content':{'content_type':'text','parts':['question']}}]},lambda _:None)
        self.assertEqual(e.exception.status,422)
    def test_https_origin_default_ports_ipv6_and_csrf_rejection(self):
        from native_requests import same_origin
        for host,origin in [('mirror.example','https://mirror.example'),('mirror.example:443','https://mirror.example'),('localhost:40010','http://localhost:40010'),('[::1]:443','https://[::1]')]:
            with self.subTest(host=host):self.assertTrue(same_origin({'Host':host,'Origin':origin,'Sec-Fetch-Site':'same-origin'}))
        for origin in ['null','https://evil.example','https://mirror.example.evil','https://user@mirror.example','https://mirror.example/path','https://mirror.example:444','file://mirror.example','https://mirror.example?x=1','https://mirror.example\\evil']:
            with self.subTest(origin=origin):self.assertFalse(same_origin({'Host':'mirror.example','Origin':origin}))
        self.assertFalse(same_origin({'Host':'mirror.example','Origin':'https://mirror.example','Sec-Fetch-Site':'cross-site'}))
        self.assertFalse(same_origin({'Host':'mirror.example'}))
        self.assertTrue(same_origin({'Host':'mirror.example','Sec-Fetch-Site':'same-origin'}))
    def test_current_branch_excludes_superseded_messages_and_rejects_cycles(self):
        from native_requests import conversation_messages
        node=lambda mid,parent:{'message':{'id':mid},'parent':parent}
        doc={'current_node':'new','mapping':{'root':{'message':None,'parent':None},'ask':node('ask','root'),'old':node('old','ask'),'new':node('new','ask')}}
        self.assertEqual([m['id'] for m in conversation_messages(doc)],['ask','new'])
        doc['mapping']['ask']['parent']='new'
        with self.assertRaises(server.Fault):conversation_messages(doc)
        with self.assertRaises(server.Fault):conversation_messages({'mapping':doc['mapping']})
    def test_removed_auto_mode_stops_before_admission_and_provider(self):
        admissions=[]
        with self.assertRaises(server.Fault) as error:list(self.app.complete('alice',self.cid,'hello','auto',admission=lambda p,r:admissions.append(p['id'])))
        self.assertEqual(error.exception.status,400);self.assertEqual(admissions,[]);self.assertEqual(Provider.calls,0)
        self.assertEqual(self.app.conversation('alice',self.cid)['messages'],[])
    def test_manual_provider_failure_never_falls_back_to_another_model(self):
        original=self.app.config(True)['providers'][0]
        cheap={**original,'id':'cheap','endpoint':f'http://127.0.0.1:{self.http.server_port}/fail'}
        strong={**original,'id':'strong'}
        conf={'providers':[cheap,strong],'cheap':'cheap','strong':'strong','fallback':True}
        admissions=[]
        with self.assertRaises(server.Fault):list(self.app.complete('alice',self.cid,'hello','cheap',admission=lambda p,r:admissions.append(p['id']),configuration=conf))
        self.assertEqual(admissions,['cheap']);self.assertEqual(Provider.calls,1)
        self.assertEqual(self.app.conversation('alice',self.cid)['messages'][-1]['provider'],'cheap')
    def test_old_auto_history_uses_actual_model_and_picker_has_no_auto(self):
        import os,importlib.util
        from unittest.mock import patch
        with patch.dict(os.environ,{'ROUTER_DATA':self.tmp.name+'/picker-bridge','GATEWAY_ADMIN_SECRET':'synthetic-service-proof'}):
            spec=importlib.util.spec_from_file_location('picker_bridge_test',Path(__file__).parent/'native_proxy.py')
            native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
        native.APP=self.app
        list(self.app.complete('alice',self.cid,'hello','deepseek',admission=lambda p,r:None))
        with self.app.db() as db:db.execute("UPDATE turns SET meta=? WHERE conversation=? AND role='assistant'",(self.app.pack({'route_mode':'auto'}),self.cid))
        self.assertEqual(native.document('alice',self.cid)['default_model_slug'],'mirror-deepseek')
        models=native.append_models({'models':[{'slug':'gpt-native'}],'versions':[],'categories':[]},{'api:deepseek'})
        self.assertEqual([item['slug'] for item in models['models']],['gpt-native','mirror-deepseek'])
    def test_native_partial_response_survives_interruption_without_entering_successful_context(self):
        import io,native_openai
        list(self.app.complete('alice',self.cid,'first','deepseek',admission=lambda p,r:None))
        event={'conversation_id':'22222222-2222-4222-8222-222222222222','message':{'id':'partial-assistant','author':{'role':'assistant'},'channel':'final','content':{'content_type':'text','parts':['Partial answer retained']}}}
        class Response:
            status=200
            sent=False
            def readline(self,*a):
                if self.sent:raise OSError('synthetic disconnect')
                self.sent=True;return b'data: '+server.json_bytes(event)+b'\n'
        class Connection:
            def close(self):pass
        class Proxy:
            wfile=io.BytesIO()
            def gateway(self,*a,**k):return Connection(),Response()
            def send_response(self,*a):pass
            def send_header(self,*a):pass
            def end_headers(self):pass
        with self.assertRaises(OSError):native_openai.send(Proxy(),self.app,'alice',{'conversation_id':self.cid,'model':'gpt-native-instant','messages':[{'id':'33333333-3333-4333-8333-333333333333','author':{'role':'user'},'content':{'content_type':'text','parts':['next']}}]},lambda _:None)
        history=self.app.conversation('alice',self.cid)['messages']
        self.assertEqual([m['status'] for m in history],['complete','complete','interrupted','interrupted'])
        self.assertEqual(history[-1]['content'],'Partial answer retained')
        self.assertNotIn(self.cid,self.app.active)
    def test_native_import_is_atomic_and_forked_threads_do_not_collide(self):
        import os,importlib.util,sqlite3
        from unittest.mock import patch
        with patch.dict(os.environ,{'ROUTER_DATA':self.tmp.name+'/import-bridge','GATEWAY_ADMIN_SECRET':'synthetic-service-proof'}):
            spec=importlib.util.spec_from_file_location('import_bridge_test',Path(__file__).parent/'native_proxy.py')
            native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
        native.APP=self.app
        doc={'title':'Imported','messages':[{'id':'shared-upstream-message','author':{'role':'user'},'content':{'content_type':'text','parts':['native text']}}]}
        class Connection:
            def close(self):pass
        class Response:
            status=200
            def read(self,*a):return server.json_bytes(doc)
        proxy=native.Proxy.__new__(native.Proxy);proxy.gateway=lambda *a,**k:(Connection(),Response())
        first='11111111-1111-4111-8111-111111111111';second='22222222-2222-4222-8222-222222222222'
        proxy.import_native('alice',first);proxy.import_native('alice',second)
        a=self.app.conversation('alice',first)['messages'];b=self.app.conversation('alice',second)['messages']
        self.assertEqual(a[0]['content'],b[0]['content']);self.assertNotEqual(a[0]['id'],b[0]['id'])
        doc['messages'].append(doc['messages'][0])
        failed='33333333-3333-4333-8333-333333333333'
        with self.assertRaises(sqlite3.IntegrityError):proxy.import_native('alice',failed)
        with self.assertRaises(server.Fault):self.app.conversation('alice',failed)
        self.assertEqual(len(self.app.conversation('alice',first)['messages']),1)
    def test_archive_restore_and_delete_keep_history_and_usage_independent(self):
        admissions=[]
        list(self.app.complete('alice',self.cid,'archive check','deepseek',admission=lambda p,r:admissions.append(r)))
        before=self.app.conversation('alice',self.cid)['messages']
        self.app.patch_conversation('alice',self.cid,{'is_archived':True})
        self.assertEqual(self.app.conversation('alice',self.cid)['archived'],1)
        self.assertEqual(self.app.conversation('alice',self.cid)['messages'],before)
        with self.assertRaises(server.Fault):self.app.patch_conversation('bob',self.cid,{'is_archived':False})
        self.app.patch_conversation('alice',self.cid,{'is_archived':False})
        self.assertEqual(self.app.conversation('alice',self.cid)['archived'],0)
        self.assertEqual(self.app.conversation('alice',self.cid)['messages'],before)
        self.assertEqual(len(admissions),1);self.assertEqual(Provider.calls,1)
        self.app.patch_conversation('alice',self.cid,{'is_visible':False})
        with self.assertRaises(server.Fault):self.app.patch_conversation('alice',self.cid,{'is_archived':False})
    def test_old_database_adds_archive_state_without_changing_existing_rows(self):
        import sqlite3,shutil
        directory=Path(self.tmp.name)/'legacy';directory.mkdir()
        shutil.copy2(Path(self.tmp.name)/'storage.key',directory/'storage.key')
        with sqlite3.connect(directory/'router.sqlite3') as db:
            db.execute('CREATE TABLE conversations(id TEXT PRIMARY KEY,owner TEXT NOT NULL,title TEXT NOT NULL,created REAL,updated REAL,deleted INTEGER DEFAULT 0)')
            db.execute('INSERT INTO conversations VALUES(?,?,?,?,?,?)',(self.cid,'alice',self.app.pack('Legacy marker'),1,2,0))
            db.execute('INSERT INTO conversations VALUES(?,?,?,?,?,?)',('deleted-legacy','alice',self.app.pack('Deleted marker'),1,2,1))
        restored=server.App(directory,True)
        old=restored.conversation('alice',self.cid)
        self.assertEqual(old['archived'],0);self.assertEqual(restored.unpack(old['title']),'Legacy marker')
        self.assertEqual((old['created'],old['updated']),(1,2))
        with self.assertRaises(server.Fault):restored.conversation('alice','deleted-legacy')
    def test_real_patch_handler_archives_restores_and_rejects_foreign_owner(self):
        import os,importlib.util,http.client
        from unittest.mock import patch
        with patch.dict(os.environ,{'ROUTER_DATA':self.tmp.name+'/archive-bridge','GATEWAY_ADMIN_SECRET':'synthetic-service-proof'}):
            spec=importlib.util.spec_from_file_location('archive_bridge_test',Path(__file__).parent/'native_proxy.py')
            native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
        native.APP=self.app
        service=ThreadingHTTPServer(('127.0.0.1',0),native.Proxy)
        threading.Thread(target=service.serve_forever,daemon=True).start()
        def request(values):
            connection=http.client.HTTPConnection('127.0.0.1',service.server_port,timeout=3)
            host=f'127.0.0.1:{service.server_port}'
            connection.request('PATCH','/__codex-api/conversation/'+self.cid,server.json_bytes(values),{'Host':host,'Origin':'https://'+host,'Content-Type':'application/json','x-gateway-secret':'synthetic-service-proof'})
            response=connection.getresponse();response.read();status=response.status;connection.close();return status
        try:
            with patch.object(native.Proxy,'identity',return_value='alice'):
                self.assertEqual(request({'is_archived':True}),200)
                self.assertTrue(native.document('alice',self.cid)['is_archived'])
                self.assertEqual(native.local_items('alice'),[])
                self.assertEqual(len(native.local_items('alice',True)),1)
                self.assertIn(self.cid,native.deleted_items('alice',include_archived=True))
                self.assertNotIn(self.cid,native.deleted_items('alice'))
                self.assertEqual(request({'is_archived':False}),200)
                self.assertEqual(len(native.local_items('alice')),1)
            with patch.object(native.Proxy,'identity',return_value='bob'):
                self.assertEqual(request({'is_archived':True}),404)
            self.assertFalse(native.document('alice',self.cid)['is_archived'])
        finally:service.shutdown();service.server_close()
    def test_regeneration_keeps_old_answer_and_duplicate_operation_never_bills_twice(self):
        admissions=[];user='11111111-1111-4111-8111-111111111111';operation='22222222-2222-4222-8222-222222222222'
        list(self.app.complete('alice',self.cid,'first','deepseek',user,admission=lambda p,r:admissions.append(r)))
        original=self.app.conversation('alice',self.cid)['messages'][-1]['id']
        list(self.app.complete('alice',self.cid,'first','deepseek',operation,admission=lambda p,r:admissions.append(r),parent_message_id=user,regenerate=True))
        conversation=self.app.conversation('alice',self.cid)
        self.assertEqual(len(conversation['messages']),2);self.assertEqual(len(conversation['all_messages']),3)
        self.assertIn(original,[m['id'] for m in conversation['all_messages']]);self.assertNotIn(original,[m['id'] for m in conversation['messages']])
        self.assertEqual(Provider.requests[-1]['messages'],[{'role':'user','content':'first'}])
        with self.assertRaises(server.Fault):list(self.app.complete('alice',self.cid,'first','deepseek',operation,admission=lambda p,r:admissions.append(r),parent_message_id=user,regenerate=True))
        self.assertEqual(len(admissions),2);self.assertEqual(Provider.calls,2)
        self.app.patch_conversation('alice',self.cid,{'current_node':original})
        list(self.app.complete('alice',self.cid,'followup','deepseek',admission=lambda p,r:None,parent_message_id=original))
        branch=self.app.conversation('alice',self.cid)['messages']
        self.assertEqual(len(branch),4);self.assertEqual(branch[1]['id'],original)
        self.assertEqual([m['content'] for m in Provider.requests[-1]['messages']],['first','Budget-test reply','followup'])
    def test_rejected_regeneration_retains_successful_original_question_and_answer(self):
        user='11111111-1111-4111-8111-111111111111'
        list(self.app.complete('alice',self.cid,'first','deepseek',user,admission=lambda p,r:None))
        old=self.app.conversation('alice',self.cid)['messages']
        def deny(*args):raise server.Fault(429,'quota exceeded')
        with self.assertRaises(server.Fault):list(self.app.complete('alice',self.cid,'first','deepseek','22222222-2222-4222-8222-222222222222',admission=deny,parent_message_id=user,regenerate=True))
        self.assertEqual(self.app.conversation('alice',self.cid)['all_messages'][:2],old)
        self.assertEqual(Provider.calls,1)
    def test_official_thought_nodes_are_not_treated_as_files_or_forwarded(self):
        import os,importlib.util
        from unittest.mock import patch
        with patch.dict(os.environ,{'ROUTER_DATA':self.tmp.name+'/thought-bridge','GATEWAY_ADMIN_SECRET':'synthetic-service-proof'}):
            spec=importlib.util.spec_from_file_location('thought_bridge_test',Path(__file__).parent/'native_proxy.py');native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
        native.APP=self.app
        doc={'title':'Native','messages':[{'id':'u-native','author':{'role':'user'},'content':{'content_type':'text','parts':['visible question']}},{'id':'thought','author':{'role':'assistant'},'content':{'content_type':'thoughts','thoughts':[{'content':'HIDDEN-SENTINEL'}]}},{'id':'a-native','author':{'role':'assistant'},'content':{'content_type':'text','parts':['visible answer']}}]}
        class Connection:
            def close(self):pass
        class Response:
            status=200
            def read(self,*a):return server.json_bytes(doc)
        proxy=native.Proxy.__new__(native.Proxy);proxy.gateway=lambda *a,**k:(Connection(),Response())
        cid='44444444-4444-4444-8444-444444444444';proxy.import_native('alice',cid)
        conversation=self.app.conversation('alice',cid)
        self.assertEqual([m['content'] for m in conversation['messages']],['visible question','visible answer'])
        self.assertEqual(self.app.resolve_message(conversation,'u-native'),conversation['messages'][0]['id'])
    def test_native_regeneration_reuses_question_without_duplicating_it(self):
        import io,native_openai
        user='11111111-1111-4111-8111-111111111111';operation='22222222-2222-4222-8222-222222222222'
        list(self.app.complete('alice',self.cid,'first','deepseek',user,admission=lambda p,r:None))
        assistant={'id':'33333333-3333-4333-8333-333333333333','author':{'role':'assistant'},'channel':'final','status':'finished_successfully','content':{'content_type':'text','parts':['Native regenerated answer']},'metadata':{'model_slug':'gpt-native-instant','model_dil_v2':{'program':'widget'}}}
        class Connection:
            def close(self):pass
        class Stream:
            status=200
            def __init__(self):self.lines=iter([b'data: '+server.json_bytes({'conversation_id':'55555555-5555-4555-8555-555555555555','message':assistant})+b'\n',b'data: [DONE]\n',b''])
            def readline(self,*a):return next(self.lines,b'')
        class History:
            status=200
            def read(self,*a):return server.json_bytes({'messages':[assistant]})
        class Proxy:
            wfile=io.BytesIO();posts=[]
            def gateway(self,method,path,body=b'',**kw):
                if method=='POST':self.posts.append(json.loads(body));return Connection(),Stream()
                return Connection(),History()
            def send_response(self,*a):pass
            def send_header(self,*a):pass
            def end_headers(self):pass
        proxy=Proxy();payload={'conversation_id':self.cid,'model':'gpt-native-instant','messages':[{'id':user,'author':{'role':'user'},'content':{'content_type':'text','parts':['first']}}]}
        native_openai.send(proxy,self.app,'alice',payload,lambda _:None,regenerate=True,operation_id=operation,parent_message_id=user)
        self.assertEqual(len(proxy.posts[0]['messages']),1)
        conversation=self.app.conversation('alice',self.cid)
        self.assertEqual([m['role'] for m in conversation['messages']],['user','assistant']);self.assertEqual(len(conversation['all_messages']),3)
        self.assertEqual(conversation['messages'][-1]['meta']['native_render_metadata'],{'model_dil_v2':{'program':'widget'}})
        with self.assertRaises(server.Fault):native_openai.send(proxy,self.app,'alice',payload,lambda _:None,regenerate=True,operation_id=operation,parent_message_id=user)
        self.assertEqual(len(proxy.posts),1)
if __name__=='__main__':unittest.main(verbosity=2)
