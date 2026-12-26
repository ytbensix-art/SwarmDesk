import { useState } from 'react'
import { Activity,ArrowRight,Bot,BrainCircuit,CalendarClock,Check,CircuitBoard,HardDriveDownload,LogOut,Monitor,Network,Pencil,Plus,Puzzle,Smartphone,Trash2 } from 'lucide-react'
import { action,bytes,stamp,useDesk,useT,type Panel,type Note,type Schedule,defaults } from './api'
import { ConfigFields,CopyText,Field,Form,Icon,Num,Pick,Preferences,Status,Toggle } from './ui'
import { Projects } from './layout'
import { Models,Nodes,Runtime } from './models'
import { Files,Desktop,Terminal,Agents,Progress } from './tools'
import { Approvals } from './chat'

export function PanelView({panel}:{panel:Panel}){
  const {chat,project,run,openChat,setPanel,config}=useDesk()
  const t=useT()
  switch(panel){
    case 'models':return <Models/>
    case 'nodes':return <Nodes/>
    case 'projects':return <Projects/>
    case 'settings':return <Settings/>
    case 'memory':return <Memory/>
    case 'backups':return <Backups/>
    case 'schedules':return <Schedules/>
    case 'extensions':return <Extensions/>
    case 'notifications':return <Notifications/>
    case 'devices':return <Devices/>
    case 'metrics':return <Metrics/>
  }
  if(!project)return <Projects/>
  if(panel==='files'||panel==='diff')return <Files diff={panel==='diff'}/>
  if(!chat)return <div className="stack"><p>{t('Начните или откройте чат в проекте.','Start or open a chat in this project.')}</p>
    <button className="primary" onClick={()=>run(async()=>{
      const c=await action('chat.create',{project_id:project.id,title:t('Новый чат','New chat'),...config})
      openChat(c.id)
      setPanel(panel)
    })}>{t('Создать чат','Create chat')}</button></div>
  switch(panel){
    case 'terminal':return <Terminal/>
    case 'desktop':return <Desktop/>
    case 'progress':return <Progress/>
    case 'agents':return <Agents/>
  }
}

function Settings(){
  const {state,run,setPanel,logout,...prefs}=useDesk()
  const t=useT()
  const [values,set]=useState(state.settings)
  return <div className="stack">
    <div className="row"><strong className="flex">{t('Язык и тема','Language and theme')}</strong><Preferences {...prefs}/></div>
    <nav className="navlist">
      <button onClick={()=>setPanel('devices')}><Smartphone/>{t('Устройства и ключи','Devices and keys')}</button>
      <button onClick={()=>setPanel('models')}><CircuitBoard/>{t('Модели','Models')}</button>
      <button onClick={()=>setPanel('nodes')}><Network/>{t('Узлы RPC','RPC nodes')}</button>
      <button onClick={()=>setPanel('metrics')}><Activity/>{t('Ресурсы','Resources')}</button>
      <button onClick={()=>setPanel('memory')}><BrainCircuit/>{t('Память','Memory')}</button>
      <button onClick={()=>setPanel('backups')}><HardDriveDownload/>{t('Резервные копии','Backups')}</button>
      <button onClick={()=>setPanel('schedules')}><CalendarClock/>{t('Автоматизация','Automations')}</button>
      <button onClick={()=>setPanel('extensions')}><Puzzle/>{t('Расширения','Extensions')}</button>
      <button onClick={()=>setPanel('desktop')}><Monitor/>{t('Рабочий стол','Desktop')}</button>
    </nav>
    <hr/>
    <Form submit={()=>run(()=>action('settings',{depth:values.depth,children:values.children,parallel:values.parallel,auto_model:values.auto_model}),t('Сохранено','Saved'))}>
      <h3><Bot/> {t('Агенты','Agents')}</h3>
      <div className="grid">
        <Num label={t('Глубина вложения','Maximum depth')} value={values.depth} onChange={depth=>set({...values,depth})}/>
        <Num label={t('Подчинённых на агента','Children per agent')} value={values.children} onChange={children=>set({...values,children})}/>
      </div>
      <Num label={t('Одновременные задачи','Parallel tasks')} value={values.parallel} min={1} onChange={parallel=>set({...values,parallel})}/>
      <Toggle label={t('Автоматически выбирать модель','Choose model automatically')} value={values.auto_model} onChange={auto_model=>set({...values,auto_model})}/>
    </Form>
    <hr/><button className="left" onClick={logout}><LogOut/>{t('Выйти на этом устройстве','Sign out on this device')}</button>
  </div>
}

function Devices(){
  const {state,run}=useDesk()
  const t=useT()
  const [key,set]=useState(''),[name,n]=useState('')
  return <div className="stack">
    <h3>{t('Активные сеансы','Active sessions')}</h3>
    {state.devices.map(d=><div className="row" key={d.id}>
      <div className="flex"><strong>{d.name}</strong>{d.id===state.me&&t(' (вы)',' (you)')}
        <small>{d.ip} / {stamp(d.last)}</small>
        <small>{state.keys.find(k=>k.id===d.key_id)?.name}</small>
      </div>
      <button onClick={()=>confirm(t('Завершить этот сеанс?','End this session?'))&&run(()=>action('device.revoke',{id:d.id}))}>{t('Завершить','Revoke')}</button>
    </div>)}
    <hr/><h3>{t('Ключи доступа','Access keys')}</h3>
    {state.keys.map(k=><div className="row" key={k.id}>
      <div className="flex"><strong>{k.name}</strong><small>{stamp(k.created)}</small></div>
      <button disabled={state.keys.length===1} className="danger" onClick={()=>confirm(t('Отозвать ключ и завершить его сеансы?','Revoke this key and end its sessions?'))&&run(()=>action('key.revoke',{id:k.id}))}>{t('Отозвать','Revoke')}</button>
    </div>)}
    {key?<div className="stack">
      <p>{t('Скопируйте ключ сейчас. Он показывается один раз.','Copy the key now. It is only shown once.')}</p>
      <div className="row"><pre className="flex">{key}</pre><CopyText text={key}/></div>
      <button onClick={()=>set('')}><Check/>{t('Готово','Done')}</button>
    </div>:<Form submit={()=>run(async()=>{set((await action<{key:string}>('key.create',{name})).key);n('')})} label={t('Создать ключ','Create key')}>
      <Field label={t('Название нового ключа','New key name')} required value={name} onChange={n}/>
    </Form>}
  </div>
}

function Memory(){
  const {state,project,run}=useDesk()
  const t=useT()
  const [note,set]=useState<Partial<Note>>()
  if(note)return <Form submit={()=>run(async()=>{await action('memory.save',note);set(undefined)})} back={()=>set(undefined)}>
    <Pick label={t('Проект','Project')} value={note.project_id||''} options={[[ '',t('Все проекты','All projects')],...state.projects.map(p=>[p.id,p.name] as [string,string])]} onChange={project_id=>set({...note,project_id})}/>
    <Field label={t('Категория','Category')} value={note.kind||''} onChange={kind=>set({...note,kind})} required/>
    <Field label={t('Запись','Memory')} value={note.text||''} onChange={text=>set({...note,text})} required area/>
  </Form>
  return <div className="stack">
    <Toggle label={t('Использовать память','Use memory')} value={state.settings.memory} onChange={memory=>run(()=>action('settings',{memory}))}/>
    <button className="bordered" onClick={()=>set({project_id:project?.id||'',kind:'note'})}><Plus/>{t('Новая запись','New memory')}</button>
    {[...state.memory].reverse().map(m=><div className="item" key={m.id}>
      <div className="row"><strong className="flex">{m.kind}</strong>
        <Icon icon={Pencil} label={t('Изменить','Edit')} onClick={()=>set(m)}/>
        <Icon icon={Trash2} label={t('Удалить','Delete')} onClick={()=>confirm(t('Удалить запись?','Delete memory?'))&&run(()=>action('memory.delete',{id:m.id}))}/>
      </div>
      <small>{state.projects.find(p=>p.id===m.project_id)?.name||t('Все проекты','All projects')} / {stamp(m.created)}</small>
      <p>{m.text}</p>
    </div>)}
    {!!state.memory.length&&<button className="danger" onClick={()=>confirm(t('Очистить память всех проектов?','Clear memory for all projects?'))&&run(()=>action('memory.clear'))}>{t('Очистить всю память','Clear all memory')}</button>}
  </div>
}

function Backups(){
  const {project,state,run}=useDesk()
  const [v,set]=useState(state.settings)
  const t=useT()
  return <div className="stack">
    <Form submit={()=>run(()=>action('settings',{backups:v.backups,before:v.before,interval:v.interval,max_count:v.max_count,max_bytes:v.max_bytes}),t('Сохранено','Saved'))}>
      <Toggle label={t('Автоматические копии','Automatic backups')} value={v.backups} onChange={backups=>set({...v,backups})}/>
      <Toggle label={t('Перед изменениями','Before changes')} value={v.before} onChange={before=>set({...v,before})}/>
      <div className="grid">
        <Num label={t('Интервал, сек.','Interval, seconds')} value={v.interval} onChange={interval=>set({...v,interval})}/>
        <Num label={t('Максимум копий','Max copies')} min={1} value={v.max_count} onChange={max_count=>set({...v,max_count})}/>
        <Num label={t('Лимит, МиБ','Limit, MiB')} value={v.max_bytes/1048576} min={1} step="any" onChange={x=>set({...v,max_bytes:Math.round(x*1048576)})}/>
      </div>
    </Form>
    <hr/>
    {project&&<button className="bordered" onClick={()=>run(()=>action('backup.create',{project_id:project.id}),t('Копия создана','Backup created'))}><Plus/>{t('Копия проекта ','Back up ')}{project.name}</button>}
    {[...state.backups].reverse().map(b=><div className="item" key={b.id}>
      <strong>{state.projects.find(p=>p.id===b.project_id)?.name}</strong>
      <small>{stamp(b.created)} / {bytes(b.size)} / {b.reason}</small>
      <div className="row end">
        <button onClick={()=>confirm(t('Заменить файлы проекта содержимым копии?','Replace project files with this backup?'))&&run(()=>action('backup.restore',{id:b.id}),t('Восстановлено','Restored'))}>{t('Восстановить','Restore')}</button>
        <Icon icon={Trash2} label={t('Удалить','Delete')} onClick={()=>confirm(t('Удалить копию?','Delete backup?'))&&run(()=>action('backup.delete',{id:b.id}))}/>
      </div>
    </div>)}
  </div>
}

function Schedules(){
  const {project,state,run,openChat}=useDesk()
  const t=useT()
  const [item,set]=useState<Schedule>()
  if(!project)return <Projects/>
  if(item){
    const d=new Date(item.at*1000)
    const input=item.at?new Date(+d-d.getTimezoneOffset()*60000).toISOString().slice(0,16):''
    return <Form submit={()=>run(async()=>{await action('schedule.save',{...item,id:item.id||undefined});set(undefined)})} back={()=>set(undefined)}>
      <Field required label={t('Название','Name')} value={item.name} onChange={name=>set({...item,name})}/>
      <Pick label={t('Проект','Project')} value={item.project_id} options={state.projects.map(p=>[p.id,p.name])} onChange={project_id=>set({...item,project_id})}/>
      <Field area required label={t('Задача','Task')} value={item.text} onChange={text=>set({...item,text})}/>
      <Field type="datetime-local" required label={t('Ближайший запуск по местному времени','Next run in local time')} value={input} onChange={v=>set({...item,at:v?+new Date(v)/1000:0})}/>
      <Num label={t('Повтор через, сек. (0 для разовой задачи)','Repeat in seconds (0 for one run)')} value={item.interval} onChange={interval=>set({...item,interval})}/>
      <Field label={t('Условие запуска','Run condition')} hint="exists:README.md" value={item.condition} onChange={condition=>set({...item,condition})}/>
      <small>exists:{t('путь','path')}, changed:{t('путь','path')}, git:dirty</small>
      <ConfigFields value={item} set={v=>set({...item,...v})}/>
      <Toggle label={t('Включить','Enable')} value={item.enabled} onChange={enabled=>set({...item,enabled})}/>
    </Form>
  }
  return <div className="stack">
    <button className="bordered" onClick={()=>set({...defaults,id:'',name:'',text:'',project_id:project.id,at:Math.floor(Date.now()/1000)+600,interval:0,condition:'',enabled:true,last:0,status:''})}><Plus/>{t('Добавить задачу','Add automation')}</button>
    {state.schedules.map(s=><div className="item stack" key={s.id}>
      <div className="row"><strong className="flex">{s.name}</strong>
        <Icon icon={Pencil} label={t('Изменить','Edit')} onClick={()=>set(s)}/>
        <Icon icon={Trash2} label={t('Удалить','Delete')} onClick={()=>confirm(t('Удалить задачу?','Delete automation?'))&&run(()=>action('schedule.delete',{id:s.id}))}/>
      </div>
      <p>{s.text}</p>
      <small>{state.projects.find(p=>p.id===s.project_id)?.name} / {s.mode} / {s.interval?s.interval+' '+t('сек.','s'):t('Однократно','Once')} / {s.condition||t('Без условия','No condition')}</small>
      <Toggle label={s.enabled?stamp(s.at):t('Отключено','Disabled')} value={s.enabled} onChange={enabled=>run(()=>action('schedule.save',{...s,enabled}))}/>
      {!!s.last&&<div><small>{t('Последний запуск','Last run')} {stamp(s.last)}</small><Status status={s.status}/>{s.chat_id&&<button onClick={()=>openChat(s.chat_id!)}>{t('Открыть отчёт','Open report')}</button>}</div>}
    </div>)}
  </div>
}

function Extensions(){
  const {state,run}=useDesk()
  const t=useT()
  const [kind,k]=useState('skill'),[name,n]=useState(''),[path,p]=useState('')
  return <div className="stack">
    <Form submit={()=>run(async()=>{await action('extension.add',{kind,name,path});p('');n('')})} label={t('Добавить','Add')}>
      <p>{t('Подключайте только проверенные локальные файлы. Расширения могут выполнять код на компьютере.','Only add trusted local files. Extensions may execute code on the host.')}</p>
      <Pick label={t('Тип','Type')} options={[['skill','Skill'],['plugin','Plugin'],['mcp','MCP'],['tool','Tool']]} value={kind} onChange={k}/>
      <Field required label={t('Название','Name')} value={name} onChange={n}/>
      <Field required label={kind==='plugin'?t('Папка плагина с index.ts','Plugin folder with index.ts'):kind==='mcp'?t('Путь к конфигурации JSON','Path to JSON config'):kind==='tool'?t('Путь к файлу Python','Python file path'):t('Путь к файлу или папке','File or directory path')} value={path} onChange={p}/>
    </Form>
    {state.extensions.map(e=><div className="item" key={e.id}>
      <div className="row">
        <div className="flex"><Toggle value={e.enabled} label={e.name} onChange={enabled=>run(()=>action('extension.toggle',{id:e.id,enabled}))}/></div>
        <Icon icon={Trash2} label={t('Убрать','Remove')} onClick={()=>confirm(t('Отключить и убрать расширение?','Disable and remove extension?'))&&run(()=>action('extension.delete',{id:e.id}))}/>
      </div>
      <small>{e.kind} / {e.path}</small>
    </div>)}
  </div>
}

function Notifications(){
  const {state,openChat}=useDesk()
  const t=useT()
  return <div className="stack">
    <Approvals items={state.approvals}/>
    <h3>{t('Последние задачи','Recent tasks')}</h3>
    {!state.chats.length&&<p>{t('Здесь появятся статусы задач и запросы доступа.','Task updates and requests for approval appear here.')}</p>}
    {[...state.chats].sort((a,b)=>b.updated-a.updated).map(c=><button key={c.id} className="left" onClick={()=>openChat(c.id)}>
      <span className="flex">{c.title}<small>{stamp(c.updated)}</small></span><Status status={c.status}/><ArrowRight/>
    </button>)}
  </div>
}

function Metrics(){
  const {state:{metrics:m,inference,agents,chats,engine},openChat}=useDesk()
  const t=useT()
  const hw=inference?.hardware
  const values: [string,string][]=[
    [t('Свободно RAM','Free RAM'),bytes(m.ram_free)+' / '+bytes(m.ram_total)],['VRAM',bytes(m.vram_total)],
    [t('Температура','Temperature'),m.temperature==null?'—':m.temperature+' °C'],
    [t('Чтение с диска','Disk read'),bytes(m.disk_read)+'/s'],[t('Запись на диск','Disk write'),bytes(m.disk_write)+'/s'],
    [t('Приём','Download'),bytes(m.net_in)+'/s'],[t('Отправка','Upload'),bytes(m.net_out)+'/s'],
    [t('В работе','Active'),String(m.active??'—')],[t('В очереди','Queued'),String(m.queue??'—')]
  ]
  return <div className="stack">
    {hw&&<div><strong>{hw.cpu}</strong>{hw.gpus?.map(g=><p key={g.name}>{g.name}</p>)}</div>}
    {['cpu','ram','gpu','vram'].map(k=><div key={k}>
      <div className="row"><strong className="flex">{k.toUpperCase()}</strong>{m[k]==null?'—':Math.round(m[k])+'%'}</div>
      {m[k]!=null&&<progress value={m[k]} max={100}/>}
    </div>)}
    {values.map(([key,value])=><div key={key} className="row"><span className="flex">{key}</span>{value}</div>)}
    <hr/><h3>{t('Сеансы моделей','Model sessions')}</h3>
    {!inference.running.length&&<p>{t('Нет запущенных моделей.','No active models.')}</p>}
    {inference.running.map(live=><div key={live.id}>
      <strong>{inference.profiles.filter(p=>p.id===live.profile_id||live.profile_ids?.includes(p.id)).map(p=>p.name).join(', ')}</strong>
      <Runtime session={live}/>
    </div>)}
    {inference.errors?.monitor&&<p className="danger">{inference.errors.monitor}</p>}
    <small>{engine.available?'OpenCode '+engine.version:t('OpenCode не найден','OpenCode unavailable')}</small>
    {!!agents.length&&<><hr/><h3>{t('Активность агентов','Agent activity')}</h3>
      {[...agents].sort((a,b)=>b.started-a.started).map(a=><button key={a.id} className="left" onClick={()=>openChat(a.chat_id,a.id)}>
        <div className="flex">
          <strong>{a.name}</strong><small>{chats.find(c=>c.id===a.chat_id)?.title}</small>
          <small>{t('Инструменты','Tools')} {a.tools.length} / {t('Тесты','Tests')} {a.tests.length} / {t('Файлы','Files')} {a.files.length}</small>
        </div>
        <Status status={a.status}/>
      </button>)}
    </>}
  </div>
}
