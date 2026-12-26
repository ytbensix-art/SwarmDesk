import { useEffect,useRef,useState } from 'react'
import { ArrowUp,ChevronRight,CircleStop,FileText,Folder,MessageSquare,Pause,Play,Plus,RefreshCw,Send,Trash2 } from 'lucide-react'
import { action,bytes,isBusy,show,stamp,statusName,useDesk,useT,type Worker } from './api'
import { CopyText,Field,Form,Icon,Num,Pick,Status,models } from './ui'
import { Approvals } from './chat'
import { systemMessage } from './messages'

type Listing={items?:{name:string,path:string,dir:boolean,size:number}[],text?:string}
export function Files({diff=false}:{diff?:boolean}){
  const {project,notify}=useDesk()
  const [path,p]=useState('')
  const [rev,r]=useState(0)
  const [listing,set]=useState<Listing>()
  const t=useT()
  const project_id=project!.id
  useEffect(()=>{
    let live=true
    set(undefined)
    void action<Listing>(diff?'diff':'files',{project_id,path}).then(result=>{if(live)set(result)}).catch(e=>{if(live){notify(e.message,true);set({})}})
    return ()=>{live=false}
  },[project_id,path,diff,rev,notify])
  return <div className="stack">
    <div className="row">
      {!diff&&<Icon label={t('На уровень выше','Up one level')} disabled={!path} icon={ArrowUp} onClick={()=>p(path.split('/').slice(0,-1).join('/'))}/>}
      <strong className="flex">{path||project!.name}</strong>
      {listing?.text&&<CopyText text={listing.text}/>}
      <Icon icon={RefreshCw} label={t('Обновить','Reload')} onClick={()=>r(rev+1)}/>
    </div>
    {!listing&&<p>{t('Загрузка…','Loading…')}</p>}
    {listing?.items&&<div className="navlist">
      {!listing.items.length&&<p>{t('Папка пуста','Empty folder')}</p>}
      {listing.items.map(f=><button className="left" key={f.path} onClick={()=>p(f.path)}>
        {f.dir?<Folder/>:<FileText/>}<span className="flex">{f.name}</span>
        {f.dir?<ChevronRight/>:<small>{bytes(f.size)}</small>}
      </button>)}
    </div>}
    {listing?.text===''&&<p>{diff?t('Изменений нет','No changes'):t('Файл пуст','File is empty')}</p>}
    {listing?.text&&<pre className="source">{diff?listing.text.split('\n').map((line,i)=><span className={line.startsWith('+')?'added':line.startsWith('-')?'removed':''} key={i}>{line+'\n'}</span>):listing.text}</pre>}
  </div>
}

type Job={id:string,status:string,text:string,code:number|null}
export function Terminal(){
  const {chat,project,run,state,notify}=useDesk()
  const t=useT()
  const key='terminal-'+chat!.id
  const [command,set]=useState('')
  const [text,input]=useState('')
  const [job,j]=useState<Job|undefined>(()=>sessionStorage[key]?{id:sessionStorage[key],status:'queued',text:'',code:null}:undefined)
  const [history,setHistory]=useState<string[]>([])
  const out=useRef<HTMLPreElement>(null)
  const busy=isBusy(job?.status)
  useEffect(()=>{
    if(!job?.id||!busy)return
    let live=true
    let timer=0
    async function poll(id:string){
      try{
        const result=await action<Job>('terminal.read',{id})
        if(!live)return
        j(result)
        if(isBusy(result.status))timer=window.setTimeout(()=>poll(id),500)
      }catch(e){
        if(!live)return
        notify((e as Error).message,true)
        j(undefined)
        sessionStorage.removeItem(key)
      }
    }
    void poll(job.id)
    return ()=>{live=false;clearTimeout(timer)}
  },[job?.id,busy,notify,key])
  useEffect(()=>{if(out.current)out.current.scrollTop=out.current.scrollHeight},[job?.text])
  return <div className="stack">
    <small>{project?.path}</small>
    <Form disabled={busy} submit={()=>run(async()=>{
      const result=await action<Job>('terminal',{chat_id:chat!.id,command})
      sessionStorage[key]=result.id
      j(result)
      setHistory([command,...history.filter(x=>x!==command)].slice(0,20))
      set('')
    })} label={t('Выполнить','Run')}>
      <label>{t('Команда','Command')}<input className="mono" list="recent" required value={command} disabled={busy} onChange={e=>set(e.target.value)} spellCheck={false}/></label>
      <datalist id="recent">{history.map(c=><option key={c} value={c}/>)}</datalist>
      {busy&&<p>{t('Дождитесь завершения текущей команды или остановите её.','Wait for the command to finish or stop it first.')}</p>}
    </Form>
    <Approvals items={state.approvals.filter(a=>a.chat_id===chat!.id&&a.action==='terminal')}/>
    {job&&<>
      <div className="row"><Status status={job.status}/><small className="flex">{job.code!=null?t('Код выхода ','Exit code ')+job.code:''}</small>
        {busy&&<button onClick={()=>run(async()=>j(await action<Job>('terminal.stop',{id:job.id})))}><CircleStop/>{t('Остановить','Stop')}</button>}
        <CopyText text={job.text}/>
      </div>
      <pre className="terminal" ref={out}>{job.text}</pre>
      {job.status==='running'&&<Form label={t('Передать','Send')} submit={()=>run(async()=>{await action('terminal.input',{id:job.id,text:text+'\n'});input('')})}>
        <Field label={t('Стандартный ввод','Standard input')} value={text} onChange={input}/>
      </Form>}
    </>}
    <details><summary>{t('Журнал команд','Command history')}</summary>
      {state.desktop.filter(x=>x.chat_id===chat!.id&&x.action==='terminal').reverse().map(x=><details key={x.id}>
        <summary>{stamp(x.created)} {x.detail}</summary><pre>{x.output}</pre>
      </details>)}
    </details>
  </div>
}

export function Desktop(){
  const {state,run,chat}=useDesk()
  const t=useT()
  const [op,pick]=useState('windows')
  const [args,set]=useState<Record<string,string|number>>({})
  const field=(name:string,label:string,area=false,required=true)=><Field label={label} area={area} required={required} value={String(args[name]??'')} onChange={v=>set({...args,[name]:v})}/>
  const num=(key:string,label:string)=><Num label={label} min={-100000} value={Number(args[key]??0)} onChange={v=>set({...args,[key]:v})}/>
  return <div className="stack">
    <Form label={t('Выполнить','Run')} submit={()=>run(()=>action('desktop',{chat_id:chat!.id,action:op,args}))}>
      <Pick label={t('Действие на компьютере','Desktop action')} options={[
        ['windows',t('Список окон','List windows')],['tree',t('Дерево элементов','Accessibility tree')],['focus',t('Выбрать окно','Focus window')],['invoke',t('Активировать элемент','Invoke control')],
        ['launch',t('Запустить программу','Launch application')],['keys',t('Нажать клавиши','Send keys')],['type',t('Ввести текст','Type text')],
        ['click',t('Щелчок мыши','Click')],['move',t('Переместить указатель','Move pointer')],['scroll',t('Прокрутить','Scroll')],['screenshot',t('Снимок экрана','Screenshot')]
      ]} value={op} onChange={v=>{pick(v);set(['click','move'].includes(v)?{x:0,y:0}:v==='scroll'?{amount:1}:{})}}/>
      {['tree','focus','invoke'].includes(op)&&field('title',t('Точный заголовок окна','Exact window title'))}
      {op==='invoke'&&<>{field('name',t('Имя элемента','Control name'))}{field('id',t('Automation ID (необязательно)','Automation ID (optional)'),false,false)}</>}
      {op==='launch'&&field('path',t('Путь к программе','Executable path'))}
      {op==='keys'&&field('keys',t('Комбинация клавиш','Keystrokes'))}
      {op==='type'&&field('text',t('Текст','Text'),true)}
      {['click','move'].includes(op)&&<div className="grid">{num('x','X')}{num('y','Y')}</div>}
      {op==='scroll'&&num('amount',t('Число делений','Wheel steps'))}
    </Form>
    <Approvals items={state.approvals.filter(a=>a.chat_id===chat!.id&&a.action!=='terminal')}/>
    <hr/><h3>{t('Журнал действий','Activity log')}</h3>
    {[...state.desktop].reverse().map(x=><div className="item" key={x.id}>
      <div className="row"><strong className="flex">{x.action}</strong><small>{stamp(x.created)}</small></div>
      <small>{x.detail}</small>
      {x.image?<a href={x.image} target="_blank" rel="noreferrer"><img loading="lazy" alt={t('Снимок экрана','Screenshot')} src={x.image}/></a>:x.output&&<pre>{x.output}</pre>}
    </div>)}
  </div>
}

function AgentDetails({agent:a,level}:{agent:Worker,level:number}){
  const {chat,workers,openChat,state,run,worker}=useDesk()
  const t=useT()
  const [task,set]=useState(a.task)
  const [role,r]=useState(a.role)
  const [model,m]=useState(a.model)
  const [text,input]=useState('')
  const name=(id:string)=>workers.find(w=>w.id===id)?.name||id
  const sections:[string,string[]][]=[
    [t('Инструменты','Tools'),a.tools],[t('Файлы','Files'),a.files],[t('Тесты','Tests'),a.tests],[t('Зависимости','Dependencies'),a.deps.map(name)]
  ]
  const children=workers.filter(w=>w.parent_id===a.id)
  const busy=isBusy(a.status)
  const resume=['paused','error','blocked'].includes(a.status)
  return <div className={level<6&&level?'branch':''}>
    <div className="row snug">
      <button className={'left flex '+(worker?.id===a.id?'selected':'')} onClick={()=>openChat(chat!.id,a.id)}><MessageSquare/><span>{a.name}<small>{a.role==='Lead'?t('Руководитель','Lead'):a.role}</small></span></button>
      <Status status={a.status}/>
      {(busy||resume)&&<Icon label={busy?t('Остановить','Stop'):t('Продолжить','Resume')} icon={busy?Pause:Play} onClick={()=>run(()=>action(busy?'pause':'resume',{chat_id:chat!.id,agent_id:a.id}))}/>}
    </div>
    <details className="agent-info">
      <summary>{state.profiles.find(p=>p.id===a.model)?.name||t('Авто','Auto')}</summary>
      <div className="stack">
        <small>{stamp(a.started)} / {a.finished?stamp(a.finished):t('В процессе','In progress')}</small>
        <p>{a.task}</p>
        {a.result&&<pre>{a.status==='blocked'?systemMessage(a.result):a.result}</pre>}
        {sections.map(([title,list])=><details key={title}>
          <summary>{title} ({list.length})</summary>
          {!!list.length&&<pre>{list.map(show).join('\n')}</pre>}
        </details>)}
        <form className="row" onSubmit={e=>{e.preventDefault();void run(async()=>{await action('send',{chat_id:chat!.id,agent_id:a.id,text});input('')})}}>
          <input value={text} required onChange={e=>input(e.target.value)} placeholder={t('Уточнить задачу','Clarify task')}/>
          <Icon icon={Send} submit label={t('Отправить','Send')}/>
        </form>
        <details onToggle={e=>{if(e.currentTarget.open){set(a.task);r(a.role);m(a.model)}}}><summary>{t('Изменить задание','Reassign task')}</summary>
          <Form label={t('Перезапустить','Restart')} submit={()=>run(()=>action('agent.assign',{id:a.id,task,role,model}))}>
            <Field required label={t('Роль','Role')} value={role} onChange={r}/>
            <Pick label={t('Модель','Model')} value={model} options={models(t,state.profiles)} onChange={m}/>
            <Field area required label={t('Задача','Task')} value={task} onChange={set}/>
          </Form>
        </details>
      </div>
    </details>
    {children.map(a=><AgentDetails level={level+1} agent={a} key={a.id}/>)}
  </div>
}

export function Agents(){
  const {state,chat,workers,worker,run}=useDesk()
  const t=useT()
  const [data,set]=useState({parent_id:worker?.id||'',name:'',role:'',model:'',task:''})
  const [adding,add]=useState(false)
  const name=(id:string)=>workers.find(a=>a.id===id)?.name||id
  if(adding)return <Form back={()=>add(false)} label={t('Запустить','Start')} submit={()=>run(async()=>{
    await action('agent.add',{chat_id:chat!.id,...data})
    set({...data,name:'',task:''})
    add(false)
  })}>
    <Pick label={t('Руководитель','Parent')} value={data.parent_id} options={[['',t('Главный агент','Lead agent')],...workers.filter(x=>x.parent_id).map(a=>[a.id,a.name] as [string,string])]} onChange={parent_id=>set({...data,parent_id})}/>
    <Field label={t('Имя','Name')} value={data.name} onChange={name=>set({...data,name})} required/>
    <Field label={t('Роль','Role')} value={data.role} onChange={role=>set({...data,role})} required/>
    <Pick label={t('Модель','Model')} value={data.model} options={models(t,state.profiles)} onChange={model=>set({...data,model})}/>
    <Field label={t('Задача','Task')} value={data.task} onChange={task=>set({...data,task})} area required/>
  </Form>
  return <div className="stack">
    <button className="bordered" onClick={()=>{set({...data,parent_id:worker?.id||''});add(true)}}><Plus/>{t('Добавить агента','Add agent')}</button>
    {workers.filter(a=>!a.parent_id).map(a=><AgentDetails level={0} key={a.id} agent={a}/>)}
    <hr/><h3>{t('Обмен сообщениями','Communication log')}</h3>
    {state.communications.filter(c=>c.chat_id===chat!.id).reverse().map(c=><div className="item" key={c.id}>
      <strong>{name(c.from_id)} <ChevronRight/> {name(c.to_id)}</strong>
      <small>{stamp(c.created)} / {statusName(c.kind,t)}</small>
      <p>{c.kind==='blocked'?systemMessage(c.text):c.text}</p>
    </div>)}
  </div>
}

export function Progress(){
  const {chat:c,workers,openChat,run}=useDesk()
  const t=useT()
  const [title,set]=useState(c!.title)
  const busy=isBusy(c!.status)
  return <div className="stack">
    <div className="row"><Status status={c!.status}/><progress className="flex" value={c!.progress} max={100}/>{Math.round(c!.progress)}%</div>
    {(busy||['blocked','error','paused'].includes(c!.status))&&<button className="bordered" onClick={()=>run(()=>action(busy?'pause':'resume',{chat_id:c!.id}))}>
      {busy?<Pause/>:<Play/>}{busy?t('Приостановить','Pause'):t('Продолжить','Resume')}
    </button>}
    {c!.goal&&<><h3>{t('Критерии готовности','Completion criteria')}</h3><p>{c!.criteria}</p></>}
    {c!.plan&&<><h3>{t('План','Plan')}</h3><p>{c!.plan}</p></>}
    {workers.map(a=><button className="left" key={a.id} onClick={()=>openChat(c!.id,a.id)}>
      <span className="flex">{a.name}<small>{a.task}</small></span><Status status={a.status}/>
    </button>)}
    <hr/>
    <Form submit={()=>run(()=>action('chat.update',{id:c!.id,title}),t('Сохранено','Saved'))}>
      <Field required label={t('Название чата','Chat title')} value={title} onChange={set}/>
    </Form>
    <button className="danger" onClick={()=>confirm(t('Удалить чат со всей историей?','Delete the chat and its history?'))&&run(async()=>{await action('chat.delete',{id:c!.id});openChat('')})}><Trash2/>{t('Удалить чат','Delete chat')}</button>
  </div>
}
