import json, time, urllib.request, sys

BASE='http://127.0.0.1:8080/v1'
MODEL='Qwen4-35B-A3B-NVFP4'

def chat(messages, max_tokens=400, stream=True):
    body=json.dumps({'model':MODEL,'messages':messages,'max_tokens':max_tokens,'temperature':0,'stream':stream,'stream_options':{'include_usage':True}}).encode()
    req=urllib.request.Request(BASE+'/chat/completions',data=body,headers={'Content-Type':'application/json'})
    t0=time.time(); ttft=None; text=''; usage=None; chunks=0
    with urllib.request.urlopen(req,timeout=900) as r:
        if not stream:
            d=json.loads(r.read()); dt=time.time()-t0
            return {'dt':dt,'ttft':dt,'text':d['choices'][0]['message'].get('content',''),'usage':d.get('usage')}
        for raw in r:
            line=raw.decode('utf-8','ignore').strip()
            if not line.startswith('data:'): continue
            data=line[5:].strip()
            if data=='[DONE]': break
            try: d=json.loads(data)
            except: continue
            if d.get('usage'): usage=d['usage']
            ch=d.get('choices') or []
            if ch:
                delta=ch[0].get('delta') or {}
                c=delta.get('content') or delta.get('reasoning_content') or ''
                if c:
                    if ttft is None: ttft=time.time()-t0
                    text+=c; chunks+=1
    dt=time.time()-t0
    if ttft is None: ttft=dt
    ct=(usage or {}).get('completion_tokens') or chunks
    pt=(usage or {}).get('prompt_tokens')
    dec=ct/max(dt-ttft,0.001) if ct else 0
    return {'dt':round(dt,2),'ttft':round(ttft,2),'prompt_tokens':pt,'completion_tokens':ct,'decode_tps':round(dec,1),'prefill_tps':round(pt/ttft,0) if pt and ttft else None,'text_head':text[:200]}

def short_bench(label):
    prompts={
      'code': 'Write a Python LRU cache class with TTL, thread-safe, with get/put and expiry cleanup. Code only, no explanation.',
      'math': 'Solve step by step: A train travels 360 km. First half at 60 km/h, second half at 90 km/h. Then it returns at 72 km/h average. Compute total time and overall average speed, showing arithmetic.',
      'prose': 'Write a 600-word essay in Chinese about the history of bridges, from wooden bridges to modern cable-stayed bridges.',
    }
    out={'label':label}
    for k,p in prompts.items():
        chat([{'role':'user','content':p}],64)
        r=chat([{'role':'user','content':p}],400)
        out[k]={x:r[x] for x in ('dt','ttft','prompt_tokens','completion_tokens','decode_tps')}
        print(label,k,out[k],flush=True)
    # warm repeat code
    r=chat([{'role':'user','content':prompts['code']}],400)
    out['code_warm']={x:r[x] for x in ('dt','ttft','prompt_tokens','completion_tokens','decode_tps')}
    print(label,'code_warm',out['code_warm'],flush=True)
    return out

def needle(target_tokens):
    # approx 1 token ~ 3.5 chars for english filler; adjust by usage feedback in caller if needed
    sentence=f'Archive{target_tokens} records the river level, the grain price, and the ferry schedule for that season. '
    chars=int(target_tokens*3.6)
    filler=(sentence*((chars//len(sentence))+1))[:chars]
    half=len(filler)//2
    code=f'NEEDLE-{target_tokens}-QX73941'
    doc=filler[:half]+f'\nIMPORTANT SECRET CODE: {code}\n'+filler[half:]
    prompt=doc+'\n\nQuestion: What is the IMPORTANT SECRET CODE in the document? Answer with the code only.'
    r=chat([{'role':'user','content':prompt}],32)
    r['hit']=code in r['text_head']
    r['target']=target_tokens
    print('needle',target_tokens,{k:r[k] for k in ('dt','ttft','prompt_tokens','completion_tokens','decode_tps','prefill_tps','hit','text_head')},flush=True)
    return r

if __name__=='__main__':
    mode=sys.argv[1]
    if mode=='short':
        print(json.dumps(short_bench(sys.argv[2]),ensure_ascii=False))
    elif mode=='needle':
        print(json.dumps(needle(int(sys.argv[2])),ensure_ascii=False))
    elif mode=='ping':
        print(json.dumps(chat([{'role':'user','content':'Reply with OK only.'}],8),ensure_ascii=False))
