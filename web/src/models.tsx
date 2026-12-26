import { useState } from 'react'
import { CircleStop,Download,LoaderCircle,Network,Pencil,Play,Plus,Search,Trash2,Wrench } from 'lucide-react'
import { request,useDesk,useT,type Profile,type Inference } from './api'
import { Field,Form,Icon,Num,Pick,Status,Toggle } from './ui'

const bare:Profile={
  id:'',name:'',path:'',ctx:16384,parallel:2,threads:6,gpu_layers:-1,kv:'f16',reasoning:'off',reasoning_budget:-1,
  temperature:.3,top_p:.95,top_k:40,min_p:.05,repeat_penalty:1,max_tokens:4096,ram_mib:0,vram_mib:0,idle_sec:300,
  load_mode:'auto',lazy_mode:'auto',cpu_moe:false,n_cpu_moe:0,moe_cache_mib:0,moe_cache_cpu_share:0,rpc:[],split:[],include_local:true
}
const size=(mib:number)=>Number.isFinite(mib)?(mib<1024?mib.toFixed(1)+' MiB':(mib/1024).toFixed(2)+' GiB'):'—'
const options=(values:string[]):[string,string][]=>values.map(s=>[s,s])

function EditProfile({profile,close}:{profile:Profile,close:()=>void}){
  const {state:{inference:data},run}=useDesk()
  const t=useT()
  const [p,set]=useState(profile)
  const ssd=p.backend==='inferssd'
  const [split,s]=useState(profile.split.join(', '))
  const [moe,manual]=useState(p.moe_mode==='manual'||p.cpu_moe||!!p.n_cpu_moe||!!p.moe_cache_mib)
  const choice:[string,string][]=[['auto',t('Авто','Auto')],['on',t('Вкл.','On')],['off',t('Выкл.','Off')]]
  const num=(key:keyof Profile,label:string,min=0,max?:number,step?:string)=>
    <Num label={label} min={min} max={max} step={step} value={p[key] as number} onChange={value=>set({...p,[key]:value})}/>
  return <Form back={close} submit={()=>run(async()=>{
    const weights=split.trim()?split.trim().split(/[,\s]+/).map(Number):[]
    if(weights.some(x=>!Number.isFinite(x)||x<=0)||weights.length&&weights.length!==p.rpc.length+Number(p.include_local))throw new Error(t('Укажите один положительный вес на каждое устройство.','Specify one positive weight for each device.'))
    await request('profiles',{...p,id:p.id||undefined,split:weights,moe_mode:moe&&!ssd?'manual':'auto'})
    close()
  },t('Профиль сохранён','Profile saved'))}>
    <h3>{profile.id?t('Изменить профиль','Edit profile'):t('Создать профиль','Create profile')}</h3>
    <Field label={t('Название','Name')} required value={p.name} onChange={name=>set({...p,name})}/>
    <Pick label={t('Движок','Backend')} options={[['llama','llama.cpp '+(data.build||'')],['inferssd','llama.cpp + InferSSD 261211.614']]} value={p.backend||'llama'} onChange={backend=>{
      if(backend==='inferssd'){
        set({...p,backend,load_mode:'auto',lazy_mode:'auto',cpu_moe:false,n_cpu_moe:0,moe_cache_mib:0,moe_cache_cpu_share:0,rpc:[],split:[],remote_node:'',include_local:true,ssd_prefetch:4})
        s('');manual(false)
      }else set({...p,backend})
    }}/>
    {ssd?<><p>{t('Экспериментальный режим для Windows с CUDA и моделей MoE GGUF. Использует собственный кэш SSD. RPC и стандартный кэш MoE недоступны.','Experimental backend for MoE GGUF on Windows with CUDA. Uses its own SSD cache. RPC and standard MoE caching are unavailable.')}</p>
      <Num label={t('Предзагрузка с SSD','SSD prefetch')} value={p.ssd_prefetch??4} min={0} max={64} onChange={ssd_prefetch=>set({...p,ssd_prefetch})}/>
    </>:<Pick label={t('Где запускать модель','Run model on')} value={p.remote_node||''}
      options={[[ '',t('Этот компьютер','This computer')],...data.nodes.map(n=>[n.id,n.host+' / '+n.device] as [string,string])]}
      onChange={remote_node=>{set({...p,remote_node,rpc:[],split:[],include_local:true});s('')}}/>}
    <Field label={p.remote_node?t('Абсолютный путь к GGUF на узле','Absolute GGUF path on node'):t('Путь к файлу GGUF','GGUF path')} required value={p.path} onChange={path=>set({...p,path})}/>
    <div className="grid">
      {num('ctx',t('Контекст','Context'),512,1048576)}
      {num('max_tokens',t('Токенов в ответе','Output tokens'),1,1048576)}
      {num('parallel',t('Параллельных задач','Parallel tasks'),1,32)}
      {num('threads',t('Потоков CPU','CPU threads'),1,1024)}
      <Pick label={t('Рассуждения','Reasoning')} options={choice} value={p.reasoning} onChange={reasoning=>set({...p,reasoning})}/>
      {num('reasoning_budget',t('Бюджет (−1 авто)','Budget (−1 auto)'),-1,1048576)}
    </div>
    <details>
      <summary>{t('Сэмплирование','Sampling')}</summary>
      <div className="grid">
        {num('temperature',t('Температура','Temperature'),0,5,'any')}
        {num('repeat_penalty',t('Штраф за повтор','Repeat penalty'),.001,10,'any')}
        {num('top_p','Top P',.0001,1,'any')}{num('top_k','Top K',0,500000)}{num('min_p','Min P',0,1,'any')}
      </div>
    </details>
    <details>
      <summary>{t('Память и загрузка','Memory and loading')}</summary>
      <div className="grid">
        {num('gpu_layers',t('Слои GPU (−1 авто)','GPU layers (−1 auto)'),-1,999)}
        <Pick label={t('Кэш KV','KV cache')} options={options(['f16','q8_0','q4_0'])} value={p.kv} onChange={kv=>set({...p,kv})}/>
        {num('ram_mib','RAM, MiB')}{num('vram_mib','VRAM, MiB')}
        {!ssd&&<><Pick label={t('Загрузка','Load mode')} options={options(['auto','mmap','none','dio'])} value={p.load_mode} onChange={load_mode=>set({...p,load_mode})}/>
        <Pick label={t('Отложенное чтение','Lazy reads')} options={choice} value={p.lazy_mode} onChange={lazy_mode=>set({...p,lazy_mode})}/></>}
        {num('idle_sec',t('Простой, сек.','Idle time, s'),0,604800)}
      </div>
      <small>{t('Нулевой лимит RAM или VRAM включает автоматический расчёт.','Zero means automatic RAM or VRAM allocation.')}</small>
    </details>
    {!ssd&&<details>
      <summary>{t('Эксперты MoE','MoE experts')}</summary>
      <div className="stack">
        <Pick label={t('Распределение','Placement')} value={moe?'manual':'auto'} options={[[ 'auto',t('Автоматически','Automatic')],['manual',t('Вручную','Manual')]]} onChange={v=>{
          manual(v==='manual')
          if(v==='auto')set({...p,moe_mode:v,cpu_moe:false,n_cpu_moe:0,moe_cache_cpu_share:0,moe_cache_mib:0,gpu_layers:-1})
        }}/>
        {!moe&&<small>{t('Без RPC при нехватке видеопамяти и достаточном запасе RAM SwarmDesk может перенести экспертов на CPU и подобрать размер кэша.','Without RPC, SwarmDesk can move experts to the CPU and size the cache when VRAM is limited and enough RAM is available.')}</small>}
        {moe&&<>
          <Toggle label={t('Все эксперты на CPU','All experts on CPU')} value={p.cpu_moe} onChange={cpu_moe=>set({...p,cpu_moe,n_cpu_moe:0})}/>
          {!p.cpu_moe&&num('n_cpu_moe',t('Слоёв с экспертами на CPU','Layers with CPU experts'),0,999)}
          {num('moe_cache_mib',t('Кэш экспертов на GPU, МиБ','GPU expert cache, MiB'))}
          {num('moe_cache_cpu_share',t('Доля CPU в кэше','CPU cache share'),0,1,'any')}
        </>}
      </div>
    </details>}
    {!ssd&&!p.remote_node&&<details>
      <summary>{t('Распределение по узлам RPC','RPC placement')}</summary>
      <div className="stack">
        {data.nodes.map(n=><Toggle key={n.id} label={n.host+' / '+n.device} value={p.rpc.includes(n.id)} onChange={v=>{
          set({...p,rpc:v?[...p.rpc,n.id]:p.rpc.filter(id=>id!==n.id)})
          s('')
        }}/>)}
        <Toggle label={t('Использовать локальный GPU','Include local GPU')} value={p.include_local} onChange={include_local=>{set({...p,include_local});s('')}}/>
        <Field label={t('Веса устройств через запятую','Device weights, comma separated')} hint={t('Авто','Automatic')} value={split} onChange={s}/>
        <small>{[...p.rpc.map(id=>data.nodes.find(n=>n.id===id)?.host||id),...(p.include_local?['CUDA0']:[])].join(', ')}</small>
      </div>
    </details>}
  </Form>
}

function Catalog(){
  const t=useT()
  const {state:{inference:data},run}=useDesk()
  const [repo,r]=useState('')
  const [files,f]=useState<{name:string,size_mib:number}[]>()
  const [file,pick]=useState('')
  return <div className="stack">
    <details>
      <summary><Download/>{t('Загрузить из Hugging Face','Download from Hugging Face')}</summary>
      <div className="stack">
        <Form label={t('Найти файлы GGUF','Find GGUF files')} submit={()=>run(async()=>{
          const files=await request<{name:string,size_mib:number}[]>('models/hf?repo='+encodeURIComponent(repo.trim()))
          f(files);pick(files[0]?.name||'')
        })}>
          <Field label={t('Репозиторий','Repository')} required hint="org/model-GGUF" value={repo} onChange={v=>{r(v);f(undefined)}}/>
        </Form>
        {files&&(files.length?<Form label={t('Скачать','Download')} submit={()=>run(()=>request('models/download',{repo:repo.trim(),file}))}>
          <Pick label={t('Квантизация и файл','Quantization and file')} options={files.map(x=>[x.name,x.name+' / '+size(x.size_mib)])} value={file} onChange={pick}/>
          <small>{file}</small>
        </Form>:<p>{t('Подходящие файлы не найдены.','No compatible files found.')}</p>)}
      </div>
    </details>
    {data.downloads.map(d=><div key={d.id}>
      <strong>{d.file}</strong>
      <div className="row"><Status status={d.state}/><small className="flex">{size(d.received_mib)} / {size(d.size_mib)}</small>
        {['pending','downloading'].includes(d.state)&&<Icon label={t('Отменить','Cancel')} icon={CircleStop} onClick={()=>run(()=>request('models/download/'+d.id,undefined,'DELETE'))}/>}</div>
      {d.error?<small className="danger">{d.error}</small>:<progress value={d.received_mib} max={d.size_mib||1}/>}
    </div>)}
  </div>
}

export function Runtime({session:x}:{session:Inference['running'][number]}){
  const t=useT()
  const fmt=(n?:number|null)=>n==null?'—':Number(n.toFixed(2)).toLocaleString(document.documentElement.lang)
  const unit=t(' токенов/с',' tokens/s')
  const peak=x.context_peak_tokens
  const budget=x.budget
  return <div className="runtime">
    <div className="row"><Status status="running"/><small>PID {x.pid} / {x.backend==='inferssd'?'InferSSD':'llama.cpp'} / {size(x.rss_mib)}</small></div>
    <div className="row"><span className="flex">{t('Обработка запроса','Prompt processing')}</span>{fmt(x.prompt_tokens_seconds)}{unit}</div>
    <div className="row"><span className="flex">{t('Генерация','Generation')}</span>{fmt(x.tokens_per_second)}{unit}</div>
    <div className="row"><span className="flex">{t('Активные задачи','Active tasks')}</span>{x.active} / {x.parallel}</div>
    <div className="row"><span className="flex">{t('Пик контекста','Peak context')}</span>{fmt(peak)} / {fmt(x.ctx)}</div>
    {peak!=null&&<progress max={x.ctx} value={peak}/>}
    <small>{t('Ввод','Input')} {fmt(x.prompt_tokens)} / {t('Вывод','Output')} {fmt(x.output_tokens)}</small>
    {budget&&(budget.cpu_moe||!!budget.n_cpu_moe)&&<>
      <small>{budget.cpu_moe?t('Все эксперты на CPU','All experts on CPU'):t('Слоёв с экспертами на CPU','Layers with CPU experts')+' '+budget.n_cpu_moe}
        {budget.host_expert_mib!=null&&' / '+size(budget.host_expert_mib)}</small>
      {budget.moe_cache_mib!=null&&<small>{budget.moe_cache_mib===0?t('Кэш экспертов на GPU отключён','GPU expert cache disabled'):t('Лимит кэша GPU','GPU cache limit')+' '+size(budget.moe_cache_mib)}</small>}
      {budget.allocated_cache_mib!=null&&<small>{t('Выделено под кэш GPU','Allocated GPU cache')} {size(budget.allocated_cache_mib)}</small>}
    </>}
    {x.moe_cache_hits==null&&x.moe_cache_misses==null?<small>{t('Счётчики кэша MoE недоступны','MoE cache counters unavailable')}</small>:
      <small>{t('Кэш MoE, попадания','MoE cache hits')} {fmt(x.moe_cache_hits)} / {t('промахи','misses')} {fmt(x.moe_cache_misses)}</small>}
    {x.ssd_read_mib!=null&&<small>{t('Чтение SSD','SSD reads')} {size(x.ssd_read_mib)}</small>}
  </div>
}

export function Models(){
  const {state:{inference:data},run,setPanel}=useDesk()
  const t=useT()
  const [path,p]=useState('')
  const [profile,edit]=useState<Profile>()
  const [wait,busy]=useState('')
  if(profile)return <EditProfile profile={profile} close={()=>edit(undefined)}/>
  async function task(id:string,op:string){
    busy(id)
    await run(()=>request('profiles/'+id+'/'+op,{}))
    busy('')
  }
  return <div className="stack">
    <div className="row">
      <h3 className="flex">{t('Профили','Profiles')}</h3>
      <button onClick={()=>edit({...bare})}><Plus/>{t('Создать','Create')}</button>
    </div>
    {!data.profiles.length&&<p>{t('Добавьте файл GGUF или загрузите модель и создайте профиль.','Import a GGUF file or download a model, then create a profile.')}</p>}
    {data.profiles.map(v=>{
      const live=data.running.find(l=>l.profile_id===v.id||l.profile_ids?.includes(v.id))
      const result=data.probes[v.id]
      return <div key={v.id} className="item">
        <div className="row"><strong className="flex">{v.name}</strong>
          <Icon icon={Pencil} label={t('Изменить','Edit')} onClick={()=>edit(v)}/>
          <Icon icon={Trash2} label={t('Удалить профиль','Delete profile')} onClick={()=>confirm(t('Удалить профиль?','Delete profile?'))&&run(()=>request('profiles/'+v.id,undefined,'DELETE'))}/>
        </div>
        <small>{v.path}</small>
        {v.remote_node&&<small>{data.nodes.find(n=>n.id===v.remote_node)?.host||v.remote_node}</small>}
        {v.backend==='inferssd'&&<small>InferSSD</small>}
        {data.errors?.[v.id]&&<p className="danger">{data.errors[v.id]}</p>}
        <small>{t('Контекст','Context')} {v.ctx} / KV {v.kv} / {t('Слотов','Slots')} {v.parallel}</small>
        {live&&<Runtime session={live}/>}
        {data.loading?.[v.id]&&<p>{t('Модель загружается…','Loading model…')}</p>}
        {result&&<p>{t('Инструменты','Tools')} {result.tools?'✓':'×'} / {t('Рассуждения','Reasoning')} {result.reasoning?'✓':'×'} / {result.tokens_per_second} {t('токенов/с','tokens/s')}</p>}
        <div className="row wrap">
          {wait===v.id&&<LoaderCircle className="spin"/>}
          <button disabled={!!wait||!!data.loading?.[v.id]} onClick={()=>task(v.id,live?'stop':'load')}>{live?<CircleStop/>:<Play/>}{live?t('Выгрузить','Stop'):t('Загрузить','Load')}</button>
          <button disabled={!!wait||!!data.loading?.[v.id]} onClick={()=>task(v.id,'probe')}><Wrench/>{t('Проверить','Probe')}</button>
        </div>
      </div>
    })}
    <hr/><h3>{t('Библиотека GGUF','GGUF library')}</h3>
    <Form label={path?t('Добавить','Import'):t('Пересканировать','Rescan')} submit={()=>run(async()=>{
      await request('models/scan',path?{path:path.trim()}:{})
      p('')
    },t('Библиотека обновлена','Library updated'))}>
      <Field label={t('Файл или каталог на компьютере','Host file or directory')} value={path} onChange={p}/>
    </Form>
    <Catalog/>
    {data.models.map(m=><button className="left" key={m.path} title={m.path} onClick={()=>edit({...bare,path:m.path,name:m.name.replace(/\.gguf$/i,'')})}>
      <span className="flex">{m.name}<small>{m.architecture} / {size(m.size_mib)} {m.experts?' / MoE '+m.experts:''}</small></span><Plus/>
    </button>)}
    <small>{data.directories.join(', ')}</small>
    <button className="left" onClick={()=>setPanel('nodes')}><Network/>{t('Узлы RPC','RPC nodes')}</button>
    <small>llama.cpp {data.build}</small>
  </div>
}

export function Nodes(){
  const {state:{nodes},run}=useDesk()
  const t=useT()
  const [host,h]=useState('127.0.0.1'),[user,u]=useState(''),[port,p]=useState(22),[device,d]=useState('CPU')
  const [python,py]=useState('python')
  const [found,set]=useState<{name:string,host:string,port:number}[]>()
  const [pending,wait]=useState('')
  return <div className="stack">
    {nodes.map(n=><div key={n.id} className="item">
      <div className="row">
        <strong className="flex">{n.host} / {n.device}</strong><Status status={n.state}/>
        <Icon icon={Trash2} label={t('Удалить','Remove')} onClick={()=>confirm(t('Отключить и удалить узел?','Disconnect and remove this node?'))&&run(()=>request('nodes/'+n.id,undefined,'DELETE'))}/>
      </div>
      <small>{n.user} / {n.port}</small>
      {n.hardware?.cpu&&<small>{n.hardware.cpu} / RAM {size(n.hardware.ram_free_mib)} / {size(n.hardware.ram_total_mib)}</small>}
      {n.hardware?.gpus?.map(g=><small key={g.name}>{g.name} / {size(g.free_mib)} / {size(g.total_mib)}</small>)}
      {n.latency_ms!=null&&<small>{n.latency_ms} ms / {n.mbps??'—'} Mbps</small>}
      {n.error&&<p className="danger">{n.error}</p>}
      <button disabled={!!pending} onClick={async()=>{
        wait(n.id)
        await run(()=>request('nodes/'+n.id+'/'+(n.state==='online'?'disconnect':'connect'),{}))
        wait('')
      }}>{pending===n.id&&<LoaderCircle className="spin"/>}{n.state==='online'?t('Отключить','Disconnect'):t('Подключить','Connect')}</button>
    </div>)}
    <button className="bordered" disabled={!!pending} onClick={async()=>{
      wait('find')
      await run(async()=>set(await request('nodes/discover')))
      wait('')
    }}>{pending==='find'?<LoaderCircle className="spin"/>:<Search/>}{t('Найти узлы','Discover nodes')}</button>
    {found?.map(n=><button key={n.host} className="left" onClick={()=>{h(n.host);p(n.port)}}>{n.name} / {n.host}</button>)}
    {found&&!found.length&&<p>{t('Узлы не обнаружены.','No nodes found.')}</p>}
    <Form label={t('Добавить узел','Add node')} submit={()=>run(()=>request('nodes',{host,user,port,device,python}),t('Узел добавлен','Node added'))}>
      <h3>{t('Новый узел RPC','New RPC node')}</h3>
      <p>{t('Для локального узла оставьте 127.0.0.1. Для другого компьютера укажите адрес в локальной сети и пользователя SSH.','Use 127.0.0.1 locally. For another computer, enter its LAN address and SSH user.')}</p>
      <Field label={t('Адрес','Address')} value={host} onChange={h} required/>
      <div className="grid">
        <Num label={t('Порт SSH','SSH port')} min={1} max={65535} value={port} onChange={p}/>
        <Field label={t('Пользователь','User')} value={user} onChange={u} required={host!=='127.0.0.1'}/>
      </div>
      {host!=='127.0.0.1'&&<Pick label="Python" value={python} options={options(['python','python3'])} onChange={py}/>}
      <Field label={t('Устройство (CPU, CUDA0)','Device (CPU, CUDA0)')} value={device} onChange={d} required/>
    </Form>
  </div>
}
