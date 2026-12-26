import { memo,useEffect,useLayoutEffect,useState,useRef, type FormEvent } from 'react'
import { ArrowUp,ArrowUpLeft,Bot,BrainCircuit,Check,ChevronRight,CircuitBoard,FolderPlus,FolderSearch,GitCompareArrows,ListChecks,LoaderCircle,Pause,Play,Shield,ShieldAlert,Target,Wrench,X } from 'lucide-react'
import Markdown from 'react-markdown'
import { systemMessage } from './messages'
import gfm from 'remark-gfm'
import { action,isBusy,show,stamp,useDesk,useT,type Config,type Message,type State } from './api'
import { Icon,CopyText,Status,Pick,access,models,modes,reasoning,safeAccess } from './ui'

const RichText=memo(function RichText({text}:{text:string}){
  return <div className="markdown"><Markdown remarkPlugins={[gfm]} components={{
    img:({alt})=><em>{alt}</em>,
    a:({href,children})=>/^https?:\/\//i.test(href||'')?<a target="_blank" rel="noopener noreferrer" href={href}>{children}</a>:<span>{children}</span>
  }}>{text}</Markdown></div>
})

export function Approvals({items}:{items:State['approvals']}){
  const {run,state}=useDesk()
  const t=useT()
  return <>{items.map(a=><div className="approval stack" key={a.id}>
    <div className="row"><ShieldAlert/><strong>{a.action}</strong></div>
    <small>{state.chats.find(c=>c.id===a.chat_id)?.title}{a.agent_id&&' / '+(state.agents.find(w=>w.id===a.agent_id)?.name||a.agent_id)}</small>
    <pre>{show(a.detail)}</pre>
    <div className="row end"><button onClick={()=>run(()=>action('approve',{id:a.id,allow:false}))}><X/>{t('Отклонить','Deny')}</button>
    <button className="primary" onClick={()=>run(()=>action('approve',{id:a.id,allow:true}))}><Check/>{t('Разрешить','Allow')}</button></div>
  </div>)}</>
}

function Bubble({item:m}:{item:Message}){
  const t=useT()
  if(m.role==='tool')return <details className="tool">
    <summary><Wrench/>{m.tool||t('Инструмент','Tool')} <Status status={m.status}/></summary>
    {!!m.input&&<pre>{show(m.input)}</pre>}
    <pre>{m.text}</pre>
  </details>
  if(m.role==='system')return <p className={'system '+m.status}>{systemMessage(m.text)}</p>
  const user=m.role==='user'
  return <div className={user?'user':'reply'}>
    {user?<div className="bubble">{m.text}</div>:<RichText text={m.text}/>}
    <div className="message-meta"><time>{stamp(m.created)}</time>{m.text&&<CopyText text={m.text}/>}</div>
  </div>
}

export function Conversation(){
  const {state,project,chat,config,change,drafts,worker,workers,openChat,setPanel,run}=useDesk()
  const t=useT()
  const [draft,setDraft]=useState('')
  const locked=isBusy(chat?.status)||workers.some(w=>isBusy(w.status))
  const [sending,wait]=useState(false)
  const feed=useRef<HTMLDivElement>(null)
  const stick=useRef(true)
  const input=useRef<HTMLTextAreaElement>(null)
  const root=workers.find(w=>!w.parent_id)
  const target=worker||root
  const status=worker?.status||chat?.status
  const busy=isBusy(status)
  const items=chat?state.messages.filter(m=>m.chat_id===chat.id&&(worker?m.agent_id===worker.id:!m.agent_id||m.agent_id===root?.id)):[]
  const approvals=state.approvals.filter(a=>a.chat_id===chat?.id)
  const cfg=chat||config
  const [goalEdit,edit]=useState(false)
  const [criteria,setCriteria]=useState(cfg.criteria||'')
  const fresh=!chat
  const starter=!worker&&!busy&&!items.length&&!approvals.length
  function prompt(text:string,mode:string){
    if(draft.trim())return
    update({mode})
    drafts.set(draftId,text)
    setDraft(text)
    input.current?.focus()
  }
  const ideas=<div className="quick-start">
    <button type="button" onClick={()=>prompt(t('Изучи структуру проекта. Где находится точка входа и как запустить проект локально?','Explore the project structure. Where is the entry point and how do I run it locally?'),'plan')}><FolderSearch/>{t('Изучить проект','Explore project')}</button>
    <button type="button" onClick={()=>prompt(t('Проверь текущие изменения Git. Какие ошибки могут возникнуть и как их воспроизвести?','Review the current Git changes. What could break and how can I reproduce it?'),'plan')}><GitCompareArrows/>{t('Проверить изменения','Review changes')}</button>
    <button type="button" onClick={()=>prompt(t('Составь пошаговый план и предложи критерии готовности для задачи ','Build a step-by-step plan and suggest completion criteria for '),'plan')}><ListChecks/>{t('Составить план','Make a plan')}</button>
  </div>
  const draftId=chat?.id?chat.id+'-'+(worker?.id||''):('new-'+project?.id)
  function update(data:Partial<Config>){
    if(chat)void run(()=>action('chat.update',{id:chat.id,...data}))
    else change({...config,...data})
  }
  useEffect(()=>{
    setDraft(drafts.get(draftId)||'')
    stick.current=true
    if(matchMedia('(pointer:fine)').matches)input.current?.focus()
  },[draftId,drafts])
  useLayoutEffect(()=>{
    if(stick.current&&feed.current)feed.current.scrollTop=feed.current.scrollHeight
  },[items.length,items.at(-1)?.text,approvals.length,worker?.id,status])
  useLayoutEffect(()=>{
    if(input.current){
      input.current.style.height='auto'
      if(draft)input.current.style.height=input.current.scrollHeight+'px'
    }
  },[draft])
  async function send(e:FormEvent){
    e.preventDefault()
    if(sending||!draft.trim()||!project)return
    wait(true)
    stick.current=true
    const ok=await run(async()=>{
      const id=chat?.id||(await action('chat.create',{project_id:project.id,title:draft.trim().slice(0,58),...config})).id
      await action('send',{chat_id:id,agent_id:worker?.id,text:draft.trim()})
      if(!chat)openChat(id)
    })
    if(ok){setDraft('');drafts.delete(draftId)}
    wait(false)
  }
  return <div className={'thread '+(fresh?'fresh':'')}>
    {chat&&<div className="runline">
      {worker&&<button className="cut back-main" onClick={()=>openChat(chat.id)}><ArrowUpLeft/>{t('К чату','Main chat')}</button>}
      <button className="flex progress-link" onClick={()=>setPanel(worker?'agents':'progress')}>
        <Status status={status||'idle'}/>{!worker&&<><progress value={chat.progress||0} max={100}/>{Math.round(chat.progress||0)}%</>}
      </button>
      <button onClick={()=>setPanel('agents')}><Bot/>{workers.length}</button>
      {(busy||status==='paused'||status==='blocked')&&
        <Icon icon={busy?Pause:Play} label={busy?t('Пауза','Pause'):t('Продолжить','Resume')} onClick={()=>run(()=>action(busy?'pause':'resume',{chat_id:chat.id,agent_id:worker?.id}))}/>}
    </div>}
    {!fresh&&starter&&<div className="empty-thread">
      <img src="/swarm.svg" alt=""/>
      <h2>{cfg.goal?cfg.criteria:t('Над чем поработаем?','What are we working on?')}</h2>
      {!draft&&ideas}
    </div>}
    {!fresh&&!starter&&<div className="feed" ref={feed} onScroll={e=>{const el=e.currentTarget;stick.current=el.scrollHeight-el.scrollTop-el.clientHeight<96}}>
      <div className="readable stack">
        {worker&&<div><h3>{worker.role}</h3><p>{worker.task}</p></div>}
        {items.map(m=><Bubble key={m.id} item={m}/>)}
        {busy&&!approvals.length&&<div className="row thinking"><LoaderCircle className="spin"/>{target?.name||t('В работе','Working')}</div>}
        <Approvals items={approvals}/>
      </div>
    </div>}
    <div className="write readable">
      {fresh&&<div className="welcome">
        <img src="/swarm.svg" alt=""/>
        <h1>{project?t('Над чем поработаем?','What are we working on?'):t('С чего начнём?','Where shall we start?')}</h1>
        {!project&&<p>{state.profiles.length?t('Откройте папку, чтобы начать чат с контекстом проекта.','Open a folder to start a chat with your project files.'):t('Откройте папку проекта и выберите локальную модель для ответов.','Open a project folder and choose a local model for replies.')}</p>}
      </div>}
      {project?<form onSubmit={send}>
        {goalEdit&&!locked&&<div className="stack goal">
          <label>{t('Критерии готовности','Completion criteria')}<textarea rows={3} value={criteria} onChange={e=>setCriteria(e.target.value)}/></label>
          <div className="row end">
            {cfg.goal&&<button type="button" onClick={()=>{update({goal:false,criteria:''});edit(false)}}>{t('Убрать цель','Remove goal')}</button>}
            <button type="button" className="primary" disabled={!criteria.trim()} onClick={()=>{update({goal:true,criteria});edit(false)}}>{t('Сохранить цель','Set goal')}</button>
          </div>
        </div>}
        <div className="compose">
          <textarea readOnly={sending} ref={input} aria-label={t('Сообщение','Message')} placeholder={worker?t('Уточните задачу агента…','Clarify the agent’s task…'):t('Опишите задачу или задайте вопрос…','Describe a task or ask a question…')} rows={2} value={draft} onChange={e=>{setDraft(e.target.value);drafts.set(draftId,e.target.value)}} onKeyDown={e=>{
            if(e.key==='Enter'&&!e.shiftKey&&!e.nativeEvent.isComposing&&(matchMedia('(pointer:fine)').matches||e.ctrlKey||e.metaKey)){e.preventDefault();void send(e)}
          }}/>
          <div className="row compose-row">
            <div className="modes">
              {modes(t).map(([id,name])=><button type="button" disabled={locked} className={cfg.mode===id?'selected':''} aria-pressed={cfg.mode===id} key={id} onClick={()=>update({mode:id})}>{name}</button>)}
            </div>
            <div className="flex"/>
            <Icon disabled={locked} icon={Target} label={cfg.goal?cfg.criteria:t('Указать цель','Set goal')} active={goalEdit||cfg.goal} onClick={()=>{setCriteria(cfg.criteria||'');edit(!goalEdit)}}/>
            <Icon icon={sending?LoaderCircle:ArrowUp} cls="send" label={t('Отправить','Send')} disabled={sending||!draft.trim()} submit/>
          </div>
        </div>
        <div className="selectors" title={locked?t('Приостановите задачу, чтобы изменить параметры','Pause the task to change settings'):undefined}>
          {worker?<button type="button" onClick={()=>setPanel('agents')}><CircuitBoard/>{state.profiles.find(p=>p.id===worker.model)?.name||t('Авто','Auto')}</button>:
          <Pick disabled={locked} icon={CircuitBoard} inline label={t('Модель','Model')} options={models(t,state.profiles)} value={cfg.model} onChange={model=>update({model})}/>}
          <Pick disabled={locked} icon={BrainCircuit} inline label={t('Рассуждения','Reasoning')} options={reasoning(t)} value={cfg.reasoning} onChange={reasoning=>update({reasoning})}/>
          <Pick disabled={locked} icon={cfg.access==='full'?ShieldAlert:Shield} inline label={t('Доступ','Permissions')} options={access(t)} value={cfg.access} onChange={access=>safeAccess(access,t)&&update({access})}/>
        </div>
        {!state.profiles.length&&<button type="button" className="link auto" onClick={()=>setPanel('models')}>{t('Добавьте модель для ответов','Add a model to get answers')}<ChevronRight/></button>}
        {fresh&&!draft&&!goalEdit&&!!state.profiles.length&&ideas}
      </form>:<div className="row center-children wrap">
        <button className="primary" onClick={()=>setPanel('projects')}><FolderPlus/>{t('Открыть папку','Open folder')}</button>
        <button className="bordered" onClick={()=>setPanel('models')}><CircuitBoard/>{t('Настроить модель','Set up a model')}</button>
      </div>}
    </div>
  </div>
}
