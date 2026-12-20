import json, os, subprocess, sys, time, urllib.request

ROOT=r'D:\ModelHub\basalt\basalt-v0.9.0-windows-x64'
EXE=ROOT+r'\bin\basalt.exe'
PY=r'D:\ModelHub\basalt\basalt-v0.7.3-windows-x64\.venv\Scripts\python.exe'
MODEL='D:/ModelHub/AI-Models/models/basalt-official/Qwen4-35B-A3B-NVFP4.basalt'
WORK=r'D:\ModelHub\official-bench'
os.makedirs(WORK,exist_ok=True)

def ps(cmd):
    return subprocess.run(['powershell','-NoProfile','-Command',cmd],capture_output=True,text=True,timeout=120)

def stop():
    ps(r"""
Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'basalt.exe' -or ($_.Name -match '^python' -and $_.CommandLine -match 'serve\.server' -and $_.CommandLine -match 'basalt') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
""")
    for _ in range(30):
        r=ps("(Get-Process basalt -ErrorAction SilentlyContinue | Measure-Object).Count")
        if r.stdout.strip()=='0': break
        time.sleep(1)
    time.sleep(3)
    print('stopped, vram:',vram(),flush=True)

def vram():
    r=subprocess.run(['nvidia-smi','--query-gpu=memory.used,memory.total,utilization.gpu,temperature.gpu','--format=csv,noheader'],capture_output=True,text=True)
    return r.stdout.strip()

def write_config(label,kv,ctx,spec,prefill=4096,reserve=512,prompt_cache=2,checkpoint=256):
    cfg={"version":2,"models":[{"model":MODEL,"alias":"Qwen4-35B-A3B-NVFP4","gpu":0,"kv":kv,"max-context":ctx,"ple-io":"direct","expert-profile":"D:/ModelHub/basalt/basalt-v0.9.0-windows-x64/data/profiles/qwen4exp-40x256.prof","max-running":1,"fit-max-tokens":True,"reasoning-effort":"none","drafter":"mtp","spec":spec,"prefill":prefill,"pool-affinity":"auto","prompt-cache":prompt_cache}],"engine":{"vram-reserve-mib":reserve,"ram-reserve-mib":512,"checkpoint-pool-mib":checkpoint},"server":{"host":"127.0.0.1","port":8080}}
    path=os.path.join(ROOT,f'config-official-{label}.json')
    with open(path,'w') as f: json.dump(cfg,f,indent=2)
    return path

def start(label,kv,ctx,spec,prefill=4096,reserve=512):
    stop()
    cfg=write_config(label,kv,ctx,spec,prefill,reserve)
    log=open(os.path.join(WORK,f'{label}.log'),'ab')
    t0=time.time()
    p=subprocess.Popen([EXE,'serve','--config',cfg,'--python',PY,'--port','8080','--reasoning-effort','none'],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,creationflags=0x08000000|0x00000200)
    print(f'started {label} pid={p.pid} cfg={cfg}',flush=True)
    for i in range(300):
        try:
            with urllib.request.urlopen('http://127.0.0.1:8080/v1/models',timeout=3) as r:
                d=json.loads(r.read())
                print(f'ready in {time.time()-t0:.0f}s models={json.dumps(d)[:300]} vram={vram()}',flush=True)
                return True
        except Exception:
            if p.poll() is not None:
                print('process exited',p.returncode,flush=True); return False
            time.sleep(2)
    print('timeout waiting',flush=True); return False

def bench(label):
    r=subprocess.run([sys.executable,os.path.join(WORK,'bench.py'),'short',label],capture_output=True,text=True,timeout=600)
    print(r.stdout); print(r.stderr[-2000:] if r.stderr else '')
    print('vram after bench:',vram(),flush=True)
    return r.stdout

if __name__=='__main__':
    cmd=sys.argv[1]
    if cmd=='stop': stop()
    elif cmd=='run':
        label,kv,ctx,spec=sys.argv[2],sys.argv[3],int(sys.argv[4]),int(sys.argv[5])
        prefill=int(sys.argv[6]) if len(sys.argv)>6 else 4096
        reserve=int(sys.argv[7]) if len(sys.argv)>7 else 512
        if start(label,kv,ctx,spec,prefill,reserve):
            # warm ping
            subprocess.run([sys.executable,os.path.join(WORK,'bench.py'),'ping'],timeout=300)
            print('vram after ping:',vram(),flush=True)
            bench(label)
    elif cmd=='needle':
        r=subprocess.run([sys.executable,os.path.join(WORK,'bench.py'),'needle',sys.argv[2]],capture_output=True,text=True,timeout=1200)
        print(r.stdout); print(r.stderr[-2000:] if r.stderr else ''); print('vram:',vram())
