import json, shutil, os
entry={
 "id":"qwen4-official","name":"Qwen4-35B-A3B-NVFP4","engine":"basalt",
 "cmd":[r"D:\ModelHub\basalt\basalt-v0.9.0-windows-x64\bin\basalt.exe","serve","--config",r"D:\ModelHub\basalt\basalt-v0.9.0-windows-x64\config-official-final.json","--python",r"D:\ModelHub\basalt\basalt-v0.7.3-windows-x64\.venv\Scripts\python.exe","--port","8080","--reasoning-effort","none"],
 "cwd":r"D:\ModelHub\basalt\basalt-v0.9.0-windows-x64",
 "file":r"D:\ModelHub\AI-Models\models\basalt-official\Qwen4-35B-A3B-NVFP4.basalt",
 "ctx":"252K实测命中","ctx_tokens":252064,"size":"32.02 GiB","size_gib":32.02,
 "speed":"code~200 prose~106 tok/s","tag":"官方","uncensored":False,
 "note":"Basalt 0.9.0 nvfp4 KV spec8 prefill8192 vram-reserve200","alias":"Qwen4-35B-A3B-NVFP4",
 "ram_gib":17,"vram_gib":7.2,"first_load":"约15秒"}
# copy final2 config to stable name
shutil.copyfile(r'D:\ModelHub\basalt\basalt-v0.9.0-windows-x64\config-official-final2-spec8-r200-p8192.json',r'D:\ModelHub\basalt\basalt-v0.9.0-windows-x64\config-official-final.json')
for path in [r'D:\ModelHub\webui\models.json',r'D:\ModelHub\modelhub-webui\models.json']:
    try:
        with open(path,encoding='utf-8-sig') as f: data=json.load(f)
    except Exception as e:
        print(path,'LOAD FAIL',e); continue
    shutil.copyfile(path,path+'.bak-official-20261219')
    models=data.get('models',data if isinstance(data,list) else [])
    models=[m for m in models if m.get('id')!='qwen4-official']
    models.insert(0,entry)
    if isinstance(data,dict): data['models']=models
    else: data=models
    with open(path,'w',encoding='utf-8') as f: json.dump(data,f,ensure_ascii=False,indent=2)
    print(path,'ok models=',len(models))
