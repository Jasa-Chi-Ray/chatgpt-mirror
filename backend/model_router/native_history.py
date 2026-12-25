"""Append owned local records to the native SSR sidebar reference table."""
import json
import re

ENQUEUE='window.__reactRouterContext.streamController.enqueue'

def rewrite(html,items,hidden_ids=()):
    hidden_ids=set(hidden_ids)
    items=[item for item in items if item['id'] not in hidden_ids]
    if not items and not hidden_ids:return html,0
    text=html.decode();dec=json.JSONDecoder();parts=[];nodes=[];cursor=0;chunks=[]
    while True:
        at=text.find(ENQUEUE,cursor)
        if at<0:break
        start=text.find('(',at+len(ENQUEUE))+1
        while text[start].isspace():start+=1
        data,length=dec.raw_decode(text[start:]);end=start+length
        if not isinstance(data,str):raise ValueError('invalid stream')
        group=[]
        for line in data.splitlines():
            if not line:continue
            promise=None
            if line.startswith('['):encoded=line
            else:
                tag,encoded=line.split(':',1)
                if not re.fullmatch(r'P\d+',tag):raise ValueError('unknown chunk')
                promise=int(tag[1:])
            value=json.loads(encoded);base=len(nodes)
            if isinstance(value,list):nodes.extend(value);reference=None
            elif isinstance(value,int) and promise is not None:reference=value
            else:raise ValueError('unknown value')
            record={'start':base,'end':len(nodes),'promise':promise,'reference':reference};chunks.append(record);group.append(record)
        parts.append((start,end,group));cursor=end
    if not chunks:return html,0
    first_end=chunks[0]['end']
    def get(node,name):
        if not isinstance(node,dict):return None
        for key,value in node.items():
            if key.startswith('_') and key[1:].isdigit() and int(key[1:])<len(nodes) and nodes[int(key[1:])]==name:
                return nodes[value] if isinstance(value,int) and 0<=value<len(nodes) else None
    def is_conversation(n):
        ident=get(n,'id') or get(n,'conversation_id')
        return isinstance(ident,str) and re.fullmatch(r'[a-f0-9-]{36}',ident) and isinstance(get(n,'title'),str) and not any(get(n,k) is not None for k in ['mapping','messages']) and (get(n,'create_time') is not None or get(n,'is_archived') is not None)
    candidates=[]
    for i,n in enumerate(nodes):
        if isinstance(n,list) and n and all(isinstance(v,int) and 0<=v<len(nodes) for v in n):
            records=[nodes[v] for v in n]
            if any(is_conversation(r) and get(r,'gizmo_id') is None for r in records) and all(is_conversation(r) for r in records):candidates.append(i)
    if not candidates:return html,0
    insertion=next(ch for ch in chunks if ch['start']<=candidates[0]<ch['end'])
    first_end=insertion['end']
    candidates=[i for i in candidates if insertion['start']<=i<insertion['end']]
    fresh=[];memo={}
    def encode(v):
        scalar=not isinstance(v,(dict,list))
        key=(type(v).__name__,str(v)) if scalar else None
        if key in memo:return memo[key]
        index=first_end+len(fresh);fresh.append(None)
        if scalar:fresh[index-first_end]=v;memo[key]=index
        elif isinstance(v,dict):fresh[index-first_end]={'_'+str(encode(k)):encode(x) for k,x in v.items()}
        else:fresh[index-first_end]=[encode(x) for x in v]
        return index
    new_records=[(item['id'],encode(item)) for item in items]
    shift=len(fresh)
    def ref(v):return v+shift if isinstance(v,int) and v>=first_end else v
    def remap(n):
        if isinstance(n,dict):return {'_'+str(ref(int(k[1:]))):ref(v) for k,v in n.items()}
        if isinstance(n,list):
            if n and isinstance(n[0],str):return n if n[0] not in {'P','S','M'} else [n[0]]+[ref(v) for v in n[1:]]
            return [ref(v) for v in n]
        return n
    old_nodes=nodes
    existing={index:[(v,get(old_nodes[v],'id') or get(old_nodes[v],'conversation_id')) for v in old_nodes[index]] for index in candidates}
    nodes=[remap(n) for n in nodes]
    for index in candidates:
        kept=[(v,ident) for v,ident in existing[index] if ident not in hidden_ids]
        old_ids={ident for _,ident in kept}
        nodes[index]=[i for ident,i in new_records if ident not in old_ids]+[ref(v) for v,_ in kept]
    def encode_chunk(ch):
        if ch['reference'] is not None:value=ref(ch['reference'])
        else:
            value=nodes[ch['start']:ch['end']]
            if ch is insertion:value=value+fresh
        data=json.dumps(value,ensure_ascii=False,separators=(',',':'))
        return ('P'+str(ref(ch['promise']))+':' if ch['promise'] is not None else '')+data+'\n'
    for start,end,group in reversed(parts):
        text=text[:start]+json.dumps(''.join(encode_chunk(ch) for ch in group),ensure_ascii=False).replace('<','\\u003c')+text[end:]
    return text.encode(),len(candidates)
