"""Server-side provider protocols, encrypted conversation storage and bounded streaming."""
import copy
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import requests
from cryptography.fernet import Fernet

PROTOCOLS = {"openai_chat", "openai_responses", "anthropic", "custom"}
MAX_BODY = 192 * 1024
MAX_OUTPUT = 256 * 1024
MAX_CONTEXT = 64 * 1024
APP_DIR = Path(__file__).parent


class Connection(sqlite3.Connection):
    def __exit__(self, *args):
        try:
            return super().__exit__(*args)
        finally:
            self.close()


class Fault(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code
        super().__init__(code)


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def field(value, path):
    for part in path.split(".") if path else []:
        if isinstance(value, dict):
            value = value.get(part)
        elif isinstance(value, list) and part.isdigit():
            value = value[int(part)] if int(part) < len(value) else None
        else:
            return None
    return value


def expand_template(value, values):
    if isinstance(value, str):
        if value in values:
            return copy.deepcopy(values[value])
        return value
    if isinstance(value, dict):
        return {k: expand_template(v, values) for k, v in value.items()}
    if isinstance(value, list):
        return [expand_template(v, values) for v in value]
    return value


def validate_endpoint(url, local_fixtures=False):
    if not isinstance(url, str) or len(url) > 2048:
        raise Fault(400, "endpoint_invalid")
    u = urlsplit(url)
    if u.username or u.password or u.fragment or not u.hostname or not u.path:
        raise Fault(400, "endpoint_requires_full_path_without_credentials_or_query")
    if any(re.search(r"token|secret|password|credential|api.?key",k,re.I) for k,_ in parse_qsl(u.query)):
        raise Fault(400,"endpoint_query_contains_credentials")
    if local_fixtures and u.scheme == "http" and u.hostname == "127.0.0.1":
        return
    if u.scheme != "https" or (u.port and u.port != 443):
        raise Fault(400, "endpoint_requires_https")
    try:
        addresses = {v[4][0] for v in socket.getaddrinfo(u.hostname, 443, type=socket.SOCK_STREAM)}
    except OSError:
        raise Fault(400, "endpoint_dns_unavailable")
    if not addresses or any(not ipaddress.ip_address(x).is_global for x in addresses):
        raise Fault(400, "endpoint_must_be_public")


def build_request(provider, messages):
    protocol, model = provider["protocol"], provider["model"]
    budget = provider.get("max_tokens", 1024)
    if protocol == "openai_chat":
        body = {"model": model, "messages": messages, "stream": True, "max_tokens": budget}
        body["stream_options"] = {"include_usage": True}
    elif protocol == "openai_responses":
        body = {"model": model, "input": messages, "stream": True, "max_output_tokens": budget, "store": False}
    elif protocol == "anthropic":
        body = {"model": model, "messages": [x for x in messages if x["role"] != "system"], "stream": True, "max_tokens": budget}
        system = "\n".join(x["content"] for x in messages if x["role"] == "system")
        if system:
            body["system"] = system
    else:
        body = expand_template(provider["body_template"], {"{{model}}": model, "{{messages}}": messages, "{{stream}}": True, "{{max_tokens}}": budget})
    extra = provider.get("parameters", {})
    if set(extra) & {"messages", "model", "stream", "input", "store", "max_tokens", "max_output_tokens"}:
        raise Fault(400, "reserved_parameter_override")
    body.update(copy.deepcopy(extra))
    headers = {"Accept": "text/event-stream", "Content-Type": "application/json"}
    key = provider.get("api_key", "")
    auth = provider.get("auth", "bearer")
    if auth == "bearer" and key:
        headers["Authorization"] = "Bearer " + key
    elif auth == "x-api-key" and key:
        headers["x-api-key"] = key
    elif auth == "custom" and key:
        name = provider.get("auth_header", "X-API-Key")
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]{0,63}", name) or name.lower() in {"host", "cookie", "connection", "content-length", "transfer-encoding", "proxy-authorization"}:
            raise Fault(400, "auth_header_invalid")
        headers[name] = provider.get("auth_prefix", "") + key
    if protocol == "anthropic":
        headers["anthropic-version"] = "2023-06-01"
    # No incoming mirror cookies, bearer credentials, or browser headers are copied.
    return body, headers


def sse_objects(response, deadline=None):
    data, name, frame_size, total_size = [], "", 0, 0
    for raw in response.iter_lines(chunk_size=64, decode_unicode=False):
        if deadline and time.monotonic() > deadline:
            raise Fault(504, "upstream_total_timeout")
        total_size += len(raw)
        frame_size += len(raw)
        if total_size > 4 * 1024 * 1024 or frame_size > 512 * 1024:
            raise Fault(502, "upstream_stream_too_large")
        line = raw.decode("utf-8", errors="strict")
        if not line:
            if data:
                payload = "\n".join(data)
                if payload == "[DONE]":
                    yield "done", None
                    return
                try:
                    value = json.loads(payload)
                except ValueError:
                    raise Fault(502, "upstream_stream_invalid_json")
                yield name, value
            data, name, frame_size = [], "", 0
        elif line.startswith("data:"):
            data.append(line[5:].lstrip(" "))
        elif line.startswith("event:"):
            name = line[6:].strip()
    if data:
        payload = "\n".join(data)
        if payload == "[DONE]":
            yield "done", None
        else:
            try:
                yield name, json.loads(payload)
            except ValueError:
                raise Fault(502, "upstream_stream_invalid_json")


def normalized_event(provider, name, obj):
    if name == "done":
        return {"done": True}
    if not isinstance(obj, dict) or obj.get("error") or name == "error":
        raise Fault(502, "upstream_reported_error")
    protocol = provider["protocol"]
    result = {}
    if protocol == "openai_chat":
        choices = obj.get("choices", [])
        if choices:
            choice = choices[0]
            delta = choice.get("delta", {})
            if delta.get("tool_calls") or delta.get("function_call"):
                raise Fault(422, "tools_require_native_route")
            result["text"] = delta.get("content") or ""
            if choice.get("finish_reason"):
                if choice["finish_reason"] in {"tool_calls", "function_call", "content_filter"}:
                    raise Fault(422, "upstream_non_text_result")
                result["finish_reason"] = choice["finish_reason"]
        if isinstance(obj.get("usage"), dict):
            result["usage"] = obj["usage"]
    elif protocol == "openai_responses":
        kind = obj.get("type", name)
        if kind == "response.output_text.delta":
            result["text"] = obj.get("delta", "")
        elif kind == "response.completed":
            result.update(done=True, finish_reason="stop", usage=obj.get("response", {}).get("usage", {}))
        elif kind in {"response.failed", "response.incomplete"}:
            raise Fault(502, "upstream_response_incomplete")
        elif kind == "response.output_item.added" and obj.get("item", {}).get("type") in {"function_call", "custom_tool_call"}:
            raise Fault(422, "tools_require_native_route")
    elif protocol == "anthropic":
        kind = obj.get("type", name)
        if kind == "content_block_start" and obj.get("content_block", {}).get("type") == "tool_use":
            raise Fault(422, "tools_require_native_route")
        if kind == "content_block_delta" and obj.get("delta", {}).get("type") == "text_delta":
            result["text"] = obj["delta"].get("text", "")
        elif kind == "message_start":
            result["usage"] = obj.get("message", {}).get("usage", {})
        elif kind == "message_delta":
            result["usage"] = obj.get("usage", {})
            result["finish_reason"] = obj.get("delta", {}).get("stop_reason")
        elif kind == "message_stop":
            result["done"] = True
    else:
        config = provider.get("response_mapping", {})
        if config.get("event_type") and name not in {config["event_type"], ""}:
            return {}
        result["text"] = field(obj, config.get("delta_path", "choices.0.delta.content")) or ""
        if config.get("done_path") and field(obj, config["done_path"]) is True:
            result["done"] = True
        usage = field(obj, config.get("usage_path", "usage"))
        if isinstance(usage, dict):
            result["usage"] = usage
    if "text" in result and not isinstance(result["text"], str):
        raise Fault(502, "upstream_text_format_invalid")
    actual_model = obj.get("model") or field(obj, "message.model") or field(obj, "response.model")
    if isinstance(actual_model, str):
        result["actual_model"] = actual_model[:200]
    return result


def provider_stream(provider, messages, local_fixtures=False):
    validate_endpoint(provider["endpoint"], local_fixtures)
    body, headers = build_request(provider, messages)
    started = time.monotonic()
    try:
        with requests.Session() as session:
            session.trust_env = False
            with session.post(provider["endpoint"], json=body, headers=headers, stream=True, timeout=(8, 30), allow_redirects=False) as reply:
                if reply.status_code != 200:
                    raise Fault(502, "upstream_http_" + str(reply.status_code))
                mime = reply.headers.get("Content-Type", "").split(";")[0].strip().lower()
                if mime == "application/json":
                    data = bytearray()
                    for chunk in reply.iter_content(4096):
                        if time.monotonic() - started > 90:
                            raise Fault(504, "upstream_total_timeout")
                        data.extend(chunk)
                        if len(data) > MAX_OUTPUT:
                            raise Fault(502, "upstream_json_too_large")
                    obj = json.loads(data)
                    if not isinstance(obj, dict) or obj.get("error"):
                        raise Fault(502, "upstream_reported_error")
                    if provider["protocol"] == "anthropic":
                        text = "".join(x.get("text", "") for x in obj.get("content", []) if x.get("type") == "text")
                    elif provider["protocol"] == "openai_responses":
                        text = obj.get("output_text") or "".join(x.get("text", "") for o in obj.get("output", []) for x in o.get("content", []) if x.get("type") == "output_text")
                    else:
                        text = field(obj, provider.get("response_mapping", {}).get("text_path", "choices.0.message.content"))
                    if not isinstance(text, str) or not text:
                        raise Fault(502, "upstream_empty_text")
                    yield {"text": text, "usage": obj.get("usage", {}), "done": True, "finish_reason": "stop"}
                    return
                if mime != "text/event-stream":
                    raise Fault(502, "upstream_content_type_invalid")
                for name, obj in sse_objects(reply, started + 90):
                    if time.monotonic() - started > 90:
                        raise Fault(504, "upstream_total_timeout")
                    event = normalized_event(provider, name, obj)
                    if event:
                        yield event
    except Fault:
        raise
    except (requests.RequestException, ValueError, UnicodeError, TypeError):
        raise Fault(502, "upstream_transport_or_format_error")


class App:
    def __init__(self, data_dir, local_fixtures=False):
        self.data = Path(data_dir)
        self.data.mkdir(parents=True, exist_ok=True)
        self.data.chmod(0o700)
        self.db_path = self.data / "router.sqlite3"
        key_path = self.data / "storage.key"
        if not key_path.exists():
            key_path.write_bytes(Fernet.generate_key())
            key_path.chmod(0o600)
        self.cipher = Fernet(key_path.read_bytes())
        self.local_fixtures = local_fixtures
        self.sessions = {}
        self.session_lock = threading.Lock()
        self.active = set()
        self.active_lock = threading.Lock()
        self.limit = threading.BoundedSemaphore(4)
        with self.db() as c:
            c.executescript("""CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY CHECK(id=1),value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,name TEXT UNIQUE,password TEXT,role TEXT);
            CREATE TABLE IF NOT EXISTS conversations(id TEXT PRIMARY KEY,owner TEXT NOT NULL,title TEXT NOT NULL,created REAL,updated REAL,deleted INTEGER DEFAULT 0,archived INTEGER NOT NULL DEFAULT 0,current_node TEXT);
            CREATE TABLE IF NOT EXISTS turns(id TEXT PRIMARY KEY,conversation TEXT NOT NULL,owner TEXT NOT NULL,role TEXT,content TEXT,status TEXT,provider TEXT,model TEXT,meta TEXT,created REAL);
            CREATE INDEX IF NOT EXISTS turns_owner ON turns(owner,conversation,created);
            CREATE TABLE IF NOT EXISTS native_conversation_aliases(remote_id TEXT PRIMARY KEY,local_id TEXT NOT NULL,owner TEXT NOT NULL,created REAL);
            CREATE INDEX IF NOT EXISTS native_alias_owner ON native_conversation_aliases(owner,local_id);
            CREATE TABLE IF NOT EXISTS generation_operations(id TEXT PRIMARY KEY,owner TEXT NOT NULL,conversation TEXT NOT NULL,created REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS generation_operations_created ON generation_operations(created);
            """)
            if 'archived' not in {row[1] for row in c.execute('PRAGMA table_info(conversations)')}:
                c.execute('ALTER TABLE conversations ADD COLUMN archived INTEGER NOT NULL DEFAULT 0')
            if 'current_node' not in {row[1] for row in c.execute('PRAGMA table_info(conversations)')}:
                c.execute('ALTER TABLE conversations ADD COLUMN current_node TEXT')
            c.execute("UPDATE turns SET status='interrupted' WHERE status='generating'")
            c.execute("UPDATE turns SET status='interrupted' WHERE status='pending'")
            if not c.execute("SELECT 1 FROM settings").fetchone():
                conf = {"providers": [{"id": "deepseek", "name": "DeepSeek", "endpoint": "https://api.deepseek.com/chat/completions", "protocol": "openai_chat", "model": "deepseek-flash", "api_key": "", "auth": "bearer", "enabled": True, "max_tokens": 768, "parameters": {"thinking": {"type": "disabled"}}}]}
                c.execute("INSERT INTO settings VALUES(1,?)", (self.pack(conf),))
        self.db_path.chmod(0o600)

    def password(self, value, salt=None):
        salt = salt or secrets.token_hex(16)
        return salt + ":" + hashlib.pbkdf2_hmac("sha256", value.encode(), bytes.fromhex(salt), 180000).hex()

    def pack(self, value):
        return self.cipher.encrypt(json_bytes(value)).decode()

    def unpack(self, value):
        return json.loads(self.cipher.decrypt(value.encode()))

    def db(self):
        c = sqlite3.connect(self.db_path, timeout=5, factory=Connection)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        return c

    def config(self, private=False):
        with closing(self.db()) as c:
            conf = self.unpack(c.execute("SELECT value FROM settings WHERE id=1").fetchone()[0])
        if not private:
            for p in conf["providers"]:
                p["key_configured"] = bool(p.pop("api_key", ""))
        return conf

    def save_config(self, conf):
        previous = {p["id"]: p for p in self.config(True)["providers"]}
        if not isinstance(conf, dict) or set(conf) - {"providers"}:
            raise Fault(400, "config_invalid")
        providers = conf.get("providers")
        if not isinstance(providers, list) or not 1 <= len(providers) <= 8:
            raise Fault(400, "provider_count_invalid")
        ids = set()
        for p in providers:
            if not isinstance(p, dict) or not re.fullmatch(r"[a-z0-9_-]{1,40}", p.get("id", "")) or p["id"] in ids:
                raise Fault(400, "provider_id_invalid")
            ids.add(p["id"])
            if p.get("protocol") not in PROTOCOLS or not isinstance(p.get("model"), str) or not 1 <= len(p["model"]) <= 200:
                raise Fault(400, "provider_protocol_or_model_invalid")
            if not isinstance(p.get("name"), str) or not 1 <= len(p["name"]) <= 60:
                raise Fault(400, "provider_name_invalid")
            if not isinstance(p.get("enabled", True), bool) or not isinstance(p.get("parameters", {}), dict):
                raise Fault(400, "provider_parameters_invalid")
            if p.get("auth", "bearer") not in {"bearer", "x-api-key", "custom", "none"}:
                raise Fault(400, "provider_auth_invalid")
            if not isinstance(p.get("max_tokens", 1024), int) or not 64 <= p.get("max_tokens", 1024) <= 8192:
                raise Fault(400, "token_budget_invalid")
            validate_endpoint(p.get("endpoint"), self.local_fixtures)
            old = previous.get(p["id"], {})
            key = p.get("api_key") or (old.get("api_key", "") if old.get("endpoint") == p["endpoint"] and old.get("auth", "bearer") == p.get("auth", "bearer") else "")
            if not isinstance(key, str) or len(key) > 4096 or "\n" in key or "\r" in key:
                raise Fault(400, "api_key_invalid")
            p["api_key"] = key
            if any(not isinstance(p.get(k, ""), str) or len(p.get(k, "")) > 100 or "\r" in p.get(k, "") or "\n" in p.get(k, "") for k in ("auth_header", "auth_prefix")):
                raise Fault(400, "auth_header_invalid")
            p.pop("key_configured", None)
            if p["protocol"] == "custom" and (not isinstance(p.get("body_template"), dict) or not isinstance(p.get("response_mapping"), dict)):
                raise Fault(400, "custom_template_required")
            build_request(p, [{"role": "user", "content": "validation"}])
        with self.db() as c:
            c.execute("UPDATE settings SET value=? WHERE id=1", (self.pack(conf),))

    def owner_conversation(self, owner, cid):
        with closing(self.db()) as c:
            row = c.execute("SELECT * FROM conversations WHERE id=? AND owner=? AND deleted=0", (cid, owner)).fetchone()
        if not row:
            raise Fault(404, "conversation_not_found")
        return dict(row)

    def conversation(self, owner, cid):
        item = self.owner_conversation(owner, cid)
        with closing(self.db()) as c:
            turns = c.execute("SELECT * FROM turns WHERE conversation=? AND owner=? ORDER BY created,rowid", (cid, owner)).fetchall()
        messages = [{**{k: r[k] for k in ("id", "role", "status", "provider", "model", "created")}, "content": self.unpack(r["content"]), "meta": self.unpack(r["meta"])} for r in turns]
        previous=None;seen=set()
        for message in messages:
            parent=message['meta'].get('parent_id',previous)
            if parent is not None and parent not in seen:raise Fault(503,'conversation_branch_invalid')
            message['_parent']=parent;previous=message['id'];seen.add(previous)
        item['all_messages']=messages
        item['current_node']=item.get('current_node') or previous
        item['messages']=self.branch(item,item['current_node'])
        return item

    def branch(self, conversation, node):
        by_id={message['id']:message for message in conversation['all_messages']};result=[];seen=set()
        while node:
            if node in seen or node not in by_id:raise Fault(404,'conversation_parent_not_found')
            seen.add(node);message=by_id[node];result.append(message);node=message['_parent']
        return list(reversed(result))

    def resolve_message(self, conversation, node):
        if not isinstance(node,str):raise Fault(409,'原消息尚未保存，请刷新页面后重新发送原问题。')
        for message in conversation['all_messages']:
            if node in (message['id'],message['meta'].get('original_id')):return message['id']
        raise Fault(409,'原消息尚未保存，请刷新页面后重新发送原问题。')

    def reserve_generation(self, connection, owner, cid, operation):
        if not isinstance(operation,str) or not re.fullmatch(r'[a-f0-9-]{36}',operation):raise Fault(400,'request_id_invalid')
        try:connection.execute('INSERT INTO generation_operations VALUES(?,?,?,?)',(operation,owner,cid,time.time()))
        except sqlite3.IntegrityError:raise Fault(409,'request_already_submitted')
        connection.execute('DELETE FROM generation_operations WHERE created<?',(time.time()-31*86400,))

    def new_conversation(self, owner, cid=None):
        cid, now = cid or str(uuid.uuid4()), time.time()
        with self.db() as c:
            c.execute("INSERT INTO conversations(id,owner,title,created,updated) VALUES(?,?,?,?,?)", (cid, owner, self.pack("新对话"), now, now))
        return cid

    def delete_conversation(self, owner, cid):
        # Retain the row as an ownership tombstone. Repeated DELETE is safe,
        # and the ID can never fall through to a shared upstream as an unknown ID.
        with self.active_lock:
            if cid in self.active:
                raise Fault(409, "conversation_busy")
            with self.db() as c:
                c.execute("BEGIN IMMEDIATE")
                row = c.execute("SELECT owner FROM conversations WHERE id=?", (cid,)).fetchone()
                if row is None or row["owner"] != owner:
                    raise Fault(404, "conversation_not_found")
                c.execute("UPDATE conversations SET deleted=1,updated=? WHERE id=? AND owner=?", (time.time(), cid, owner))

    def patch_conversation(self, owner, cid, values):
        if 'title' in values and (not isinstance(values['title'], str) or not values['title'].strip()):
            raise Fault(400, 'conversation_title_invalid')
        if any(key in values and not isinstance(values[key], bool) for key in ('is_archived', 'is_visible')):
            raise Fault(400, 'conversation_state_invalid')
        selected=None
        if 'current_node' in values:
            if not isinstance(values['current_node'],str):raise Fault(400,'conversation_node_invalid')
            selected=self.resolve_message(self.conversation(owner,cid),values['current_node'])
        with self.active_lock:
            if cid in self.active:
                raise Fault(409, 'conversation_busy')
            with self.db() as c:
                c.execute('BEGIN IMMEDIATE')
                row = c.execute('SELECT owner,deleted FROM conversations WHERE id=?', (cid,)).fetchone()
                if row is None or row['owner'] != owner or row['deleted']:
                    raise Fault(404, 'conversation_not_found')
                if 'title' in values:
                    c.execute('UPDATE conversations SET title=? WHERE id=?', (self.pack(values['title'].strip()[:120]), cid))
                if 'is_archived' in values:
                    c.execute('UPDATE conversations SET archived=? WHERE id=?', (int(values['is_archived']), cid))
                if values.get('is_visible') is False:
                    c.execute('UPDATE conversations SET deleted=1 WHERE id=?', (cid,))
                if selected:c.execute('UPDATE conversations SET current_node=? WHERE id=?',(selected,cid))
                c.execute('UPDATE conversations SET updated=? WHERE id=?', (time.time(), cid))

    def bind_native_copy(self, owner, cid, remote):
        self.owner_conversation(owner,cid)
        with self.db() as c:
            c.execute('INSERT OR IGNORE INTO native_conversation_aliases VALUES(?,?,?,?)',(remote,cid,owner,time.time()))
            row=c.execute('SELECT local_id,owner FROM native_conversation_aliases WHERE remote_id=?',(remote,)).fetchone()
            if tuple(row)!=(cid,owner):raise Fault(409,'native_copy_owner_conflict')

    def resolve_native_id(self, owner, cid):
        with closing(self.db()) as c:row=c.execute('SELECT local_id,owner FROM native_conversation_aliases WHERE remote_id=?',(cid,)).fetchone()
        if row:
            if row['owner']!=owner:raise Fault(404,'conversation_not_found')
            return row['local_id']
        return cid

    def select_provider(self, mode, messages, conf):
        providers = {p["id"]: p for p in conf["providers"] if p.get("enabled", True)}
        if not mode or mode == "auto":
            raise Fault(400, "请选择具体模型；自动路由已移除")
        pid, reason = mode, "手动指定"
        p = providers.get(pid)
        if not p or (p.get("auth", "bearer") != "none" and not p.get("api_key")):
            raise Fault(412, "selected_route_not_configured")
        return p, reason

    def complete(self, owner, cid, text, mode=None, request_id=None, admission=None, configuration=None, parent_message_id=None, regenerate=False):
        self.owner_conversation(owner, cid)
        if not isinstance(text, str) or not text.strip() or len(text.encode()) > 16000:
            raise Fault(400, "message_invalid")
        request_id = request_id or str(uuid.uuid4())
        if not re.fullmatch(r"[0-9a-f-]{36}", request_id):
            raise Fault(400, "request_id_invalid")
        with self.active_lock:
            if cid in self.active:
                raise Fault(409, "conversation_busy")
            if not self.limit.acquire(blocking=False):
                raise Fault(429, "router_busy")
            self.active.add(cid)
        assistant_id, saved, content = str(uuid.uuid4()), False, ""
        try:
            convo = self.conversation(owner, cid)
            branch=self.branch(convo,parent_message_id) if parent_message_id else convo['messages']
            if regenerate and (not branch or branch[-1]['role']!='user'):raise Fault(409,'conversation_user_message_required')
            user_id=branch[-1]['id'] if regenerate else request_id
            history = [{"role": m["role"], "content": m["content"]} for m in branch if m["status"] == "complete" and (not regenerate or m['id']!=user_id)]
            # A failed user/assistant pair is never silently submitted as successful history.
            messages = history + [{"role": "user", "content": text.strip()}]
            if len(json_bytes(messages)) > MAX_CONTEXT:
                raise Fault(413, "context_too_large_no_silent_truncation")
            conf = self.config(True) if configuration is None else configuration
            provider, reason = self.select_provider(mode, messages, conf)
            started = time.monotonic()
            with self.db() as c:
                if regenerate:self.reserve_generation(c,owner,cid,request_id)
                elif c.execute("SELECT 1 FROM turns WHERE id=?", (request_id,)).fetchone():
                    raise Fault(409, "request_already_submitted")
                now = time.time()
                if not regenerate:c.execute("INSERT INTO turns VALUES(?,?,?,?,?,?,?,?,?,?)", (request_id, cid, owner, "user", self.pack(text.strip()), "pending", "", "", self.pack({'parent_id':branch[-1]['id'] if branch else None}), now))
                c.execute("INSERT INTO turns VALUES(?,?,?,?,?,?,?,?,?,?)", (assistant_id, cid, owner, "assistant", self.pack(""), "generating", provider["id"], provider["model"], self.pack({"reason": reason,'parent_id':user_id}), now + .00001))
                c.execute("UPDATE conversations SET title=?,updated=?,current_node=? WHERE id=? AND owner=?", (self.pack(text.strip()[:48]) if not convo["messages"] else convo["title"], now, assistant_id,cid, owner))
            saved = True
            usage, first_ms, ended, finish, actual_model = {}, None, False, None, None
            if admission is None:
                raise Fault(503, "模型用量检查暂不可用")
            admission(provider, request_id)
            yield {"type": "route", "provider": provider["id"], "provider_name": provider["name"], "model": provider["model"], "reason": reason}
            for event in provider_stream(provider, messages, self.local_fixtures):
                actual_model = event.get("actual_model") or actual_model
                chunk = event.get("text", "")
                if chunk:
                    if first_ms is None:
                        first_ms = round((time.monotonic() - started) * 1000)
                    content += chunk
                    if len(content.encode()) > MAX_OUTPUT:
                        raise Fault(502, "answer_too_large")
                    with self.db() as c:
                        c.execute("UPDATE turns SET content=? WHERE id=? AND owner=?", (self.pack(content), assistant_id, owner))
                    yield {"type": "delta", "text": chunk}
                for k, v in event.get("usage", {}).items():
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        usage[k] = v
                if event.get("finish_reason"):
                    finish = event["finish_reason"]
                if event.get("done"):
                    ended = True
                    break
            if not ended or not content:
                raise Fault(502, "upstream_stream_interrupted")
            meta = {"reason": reason, "route_mode": mode, "usage": usage, "first_token_ms": first_ms, "total_ms": round((time.monotonic() - started) * 1000), "finish_reason": finish, "requested_model": provider["model"], "actual_model": actual_model or provider["model"],'parent_id':user_id}
            with self.db() as c:
                c.execute("UPDATE turns SET status='complete',content=?,provider=?,model=?,meta=? WHERE id=? AND owner=?", (self.pack(content), provider["id"], actual_model or provider["model"], self.pack(meta), assistant_id, owner))
                c.execute("UPDATE turns SET status='complete' WHERE id=? AND owner=?", (user_id, owner))
            yield {"type": "done", "id": assistant_id, "meta": meta}
        except BaseException as exc:
            if saved:
                code = exc.code if isinstance(exc, Fault) else "request_interrupted"
                with self.db() as c:
                    c.execute("UPDATE turns SET status='interrupted',content=?,meta=? WHERE id=? AND owner=?", (self.pack(content), self.pack({"error": code,'parent_id':user_id}), assistant_id, owner))
                    if not regenerate:c.execute("UPDATE turns SET status='interrupted' WHERE id=? AND owner=?", (request_id, owner))
            raise
        finally:
            with self.active_lock:
                self.active.discard(cid)
                self.limit.release()


