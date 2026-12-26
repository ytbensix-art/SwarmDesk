import { useState,useEffect,useRef } from 'react'
import {
  Activity,Bell,Bot,BrainCircuit,CalendarClock,ChevronDown,ChevronRight,
  CircuitBoard,Files,Folder,FolderCog,FolderPlus,GitCompareArrows,HardDriveDownload,
  ListChecks,Menu,Monitor,Network,PanelLeft,PanelRight,Plus,Puzzle,Search,Settings2,
  Smartphone,SquarePen,SquareTerminal,X,type LucideIcon
} from 'lucide-react'
import { Desk,useDesk,useT,action,isBusy,defaults,type Panel,type Workspace } from './api'
import { Brand,Icon,Modal,ProjectForm } from './ui'
import { Conversation } from './chat'
import { PanelView } from './panels'

type Base = Pick<Workspace,'state'|'run'|'logout'|'refresh'|'notify'|'toggleLang'|'toggleTheme'|'dark'>
type Entry = [Panel,string,LucideIcon]
function useEntries():Entry[]{
  const t=useT()
  return [
    ['progress',t('Ход работы','Progress'),ListChecks],['agents',t('Агенты','Agents'),Bot],
    ['files',t('Файлы','Files'),Files],['diff',t('Изменения Git','Git changes'),GitCompareArrows],
    ['terminal',t('Терминал','Terminal'),SquareTerminal],['desktop',t('Рабочий стол','Desktop'),Monitor],
    ['projects',t('Проекты','Projects'),FolderCog],['models',t('Модели','Models'),CircuitBoard],
    ['nodes',t('Узлы','Nodes'),Network],['metrics',t('Ресурсы','Resources'),Activity],
    ['schedules',t('Автоматизация','Automations'),CalendarClock],['memory',t('Память','Memory'),BrainCircuit],
    ['backups',t('Резервные копии','Backups'),HardDriveDownload],['extensions',t('Расширения','Extensions'),Puzzle],
    ['notifications',t('Уведомления','Notifications'),Bell],['devices',t('Устройства','Devices'),Smartphone],
    ['settings',t('Настройки','Settings'),Settings2]
  ]
}
const small=()=>matchMedia('(max-width: 960px)').matches
export function Layout(props:Base){
  const {state}=props
  const t=useT()
  const [projectId,setProject]=useState(localStorage.currentProject||'')
  const [chatId,setChat]=useState(localStorage.currentChat||'')
  const [workerId,setWorker]=useState('')
  const [drafts]=useState(()=>new Map<string,string>())
  const [compact,resizeTo]=useState(small)
  const [config,change]=useState(defaults)
  const [panel,setDock]=useState<Panel>()
  const [side,setSide]=useState(!small()&&localStorage.side!=='hide')
  const [adding,setAdding]=useState(false)
  const chat=state.chats.find(c=>c.id===chatId)
  const project=state.projects.find(p=>p.id===(chat?.project_id||projectId))||state.projects[0]
  const workers=state.agents.filter(a=>a.chat_id===chat?.id)
  const worker=workers.find(a=>a.id===workerId && a.parent_id)
  const entries=useEntries()
  const [menu,setMenu]=useState(false)
  const pop=useRef<HTMLDivElement>(null)
  function setPanel(id?:Panel){
    setMenu(false)
    if(small())setSide(false)
    setDock(id)
  }
  function openChat(id:string,agent=''){
    setChat(localStorage.currentChat=id)
    change(defaults)
    setWorker(agent)
    const c=state.chats.find(c=>c.id===id)
    if(c)setProject(localStorage.currentProject=c.project_id)
    if(small())setPanel()
    setMenu(false)
  }
  function selectProject(id:string){
    setProject(localStorage.currentProject=id)
    openChat('')
    setPanel()
  }
  function sidebar(){
    if(!small())localStorage.side=side?'hide':'show'
    setSide(!side)
  }
  useEffect(()=>{
    const query=matchMedia('(max-width: 960px)')
    function resize(){resizeTo(query.matches);setSide(!query.matches&&localStorage.side!=='hide')}
    function click(e:PointerEvent){if(!pop.current?.contains(e.target as Node))setMenu(false)}
    const viewport=window.visualViewport
    function fit(){
      if(viewport&&viewport.scale===1&&query.matches)document.documentElement.style.setProperty('--fit-height',viewport.height+'px')
      else document.documentElement.style.removeProperty('--fit-height')
    }
    fit()
    viewport?.addEventListener('resize',fit)
    query.addEventListener('change',resize)
    document.addEventListener('pointerdown',click)
    return ()=>{viewport?.removeEventListener('resize',fit);query.removeEventListener('change',resize);document.removeEventListener('pointerdown',click)}
  },[])
  useEffect(()=>{
    function keys(e:KeyboardEvent){
      if(document.querySelector('dialog[open]'))return
      if(e.key==='Escape'){
        if(menu)setMenu(false)
        else if(small()&&side)setSide(false)
        else setPanel()
      }
      if(e.key.toLowerCase()==='k'&&(e.metaKey||e.ctrlKey)){
        e.preventDefault()
        setSide(true)
        setTimeout(()=>document.querySelector<HTMLInputElement>('#search')?.focus(),50)
      }
    }
    window.addEventListener('keydown',keys)
    return ()=>window.removeEventListener('keydown',keys)
  })
  const current=entries.find(([key])=>key===panel)
  return <Desk.Provider value={{...props,chat,drafts,config,change,project,workers,worker,panel,setPanel,openChat,selectProject}}>
    <div className={'shell'+(panel?' docked':'')}>
      {side&&<><button aria-label={t('Скрыть меню','Hide menu')} className="veil" onClick={sidebar}/>
        <Sidebar close={sidebar} add={()=>setAdding(true)}/></>}
      <main inert={compact&&(side||!!panel)} className="main">
        <header className="bar">
          {!side&&<Icon icon={compact?Menu:PanelLeft} label={t('Показать меню','Show menu')} onClick={sidebar}/>}
          <div className="crumb flex">
            {project&&<button title={project.path} className="trail" onClick={()=>setPanel('projects')}><Folder/><span className="cut">{project.name}</span></button>}
            {project&&<span className="slash">/</span>}
            <strong className="cut">{worker?.name||chat?.title||t('Новый чат','New chat')}</strong>
          </div>
          <nav className="row snug">
            {entries.filter(([id])=>['agents','files','terminal','notifications'].includes(id)).map(([id,label,icon])=>
              <Icon key={id} cls={id==='notifications'?'':'wide'} label={label} icon={icon} active={panel===id} badge={id==='notifications'?state.approvals.length:undefined} onClick={()=>setPanel(id===panel?undefined:id)}/>)}
            <div ref={pop} className="anchor">
              <Icon icon={PanelRight} label={t('Инструменты','Tools')} active={menu} onClick={()=>setMenu(!menu)}/>
              {menu&&<div className="popover">{entries.map(([id,label,Symbol],i)=>
                <button key={id} className={(i===6?'break ':'')+(panel===id?'selected':'')} onClick={()=>setPanel(id)}><Symbol/>{label}</button>
              )}</div>}
            </div>
          </nav>
        </header>
        <Conversation key={chat?.id||'new-'+project?.id}/>
      </main>
      {current&&panel&&<aside className="dock">
        <header className="bar">{(() => {const Symbol=current[2];return <Symbol/>})()}
          <select className="flex" aria-label={t('Инструменты','Tools')} value={panel} onChange={e=>setPanel(e.target.value as Panel)}>
            {entries.map(([id,label])=><option key={id} value={id}>{label}</option>)}
          </select>
          <Icon icon={X} label={t('Закрыть','Close')} onClick={()=>setPanel()}/>
        </header>
        <div className="dock-scroll" key={panel}><PanelView key={(project?.id||'')+(chat?.id||'')} panel={panel}/></div>
      </aside>}
      {adding&&<Modal title={t('Открыть папку','Open folder')} onClose={()=>setAdding(false)}><ProjectForm back={()=>setAdding(false)}/></Modal>}
    </div>
  </Desk.Provider>
}

function Sidebar({close,add}:{close:()=>void,add:()=>void}){
  const {state,project,chat,selectProject,openChat,panel,setPanel}=useDesk()
  const t=useT()
  const entries=useEntries()
  const [filter,set]=useState('')
  const [folded,fold]=useState<string[]>([])
  const term=filter.toLocaleLowerCase().trim()
  return <aside className="side">
    <header className="bar"><Brand/><div className="flex"/><Icon icon={PanelLeft} label={t('Скрыть меню','Hide menu')} onClick={close}/></header>
    <div className="side-tools">
      <button onClick={()=>project?selectProject(project.id):add()}><SquarePen/>{t('Новый чат','New chat')}</button>
      <label className="search"><Search/><input id="search" placeholder={t('Поиск по чатам','Search chats')} value={filter} onChange={e=>set(e.target.value)}/>{filter&&<Icon icon={X} label={t('Очистить','Clear')} cls="small" onClick={()=>set('')}/>}</label>
      {entries.filter(([id])=>['models','schedules'].includes(id)).map(([id,label,Symbol])=>
        <button key={id} className={panel===id?'selected':''} onClick={()=>setPanel(id)}><Symbol/>{label}</button>)}
    </div>
    <div className="row folder-head"><button className="flex" onClick={()=>setPanel('projects')}>{t('Проекты','Projects')}</button><Icon icon={FolderPlus} cls="small" label={t('Открыть папку','Open folder')} onClick={add}/></div>
    <div className="history flex">
      {state.projects.map(p=>{
        const list=state.chats.filter(c=>c.project_id===p.id&&(!term||c.title.toLocaleLowerCase().includes(term)||state.messages.some(m=>m.chat_id===c.id&&m.text?.toLocaleLowerCase().includes(term)))).sort((a,b)=>b.updated-a.updated)
        const hidden=!term&&folded.includes(p.id)
        if(term&&!list.length)return null
        return <div key={p.id}>
          <div className={'row snug folder '+(project?.id===p.id&&!chat?'selected':'')}>
            <Icon icon={hidden?ChevronRight:ChevronDown} cls="small" label={hidden?t('Развернуть','Expand'):t('Свернуть','Collapse')} onClick={()=>fold(hidden?folded.filter(id=>id!==p.id):[...folded,p.id])}/>
            <button className="flex" title={p.path} onClick={()=>selectProject(p.id)}>
              <Folder/><span className="cut">{p.name}</span>
            </button>
            <Icon icon={Plus} label={t('Новый чат в ','New chat in ')+p.name} cls="small" onClick={()=>selectProject(p.id)}/>
          </div>
          {!hidden&&list.map(c=><button key={c.id} title={c.title} className={'history-item '+(chat?.id===c.id?'selected':'')} onClick={()=>openChat(c.id)}>
            <span className="cut flex">{c.title}</span>
            {(isBusy(c.status)||c.status==='error'||c.status==='blocked'||c.status==='paused')&&<i className={'dot '+c.status}/>}
          </button>)}
        </div>
      })}
      {term&&<p className="no-results">{t('Чатов не найдено','No chats found')}</p>}
      {!state.projects.length&&<button onClick={add}><Plus/>{t('Открыть папку','Open folder')}</button>}
    </div>
    <div className="side-footer">
      {entries.filter(([id])=>['settings','metrics'].includes(id)).map(([id,label,Symbol])=>
        <button key={id} className={panel===id?'selected':''} onClick={()=>setPanel(id)}><Symbol/>{id==='metrics'&&state.metrics.cpu!=null?'CPU '+Math.round(state.metrics.cpu)+'%   RAM '+Math.round(state.metrics.ram||0)+'%':label}</button>)}
    </div>
  </aside>
}

export function Projects(){
  const {state,selectProject,run,openChat}=useDesk()
  const t=useT()
  return <div className="stack">
    {state.projects.map(p=><div className="row" key={p.id}>
      <button className="flex left" onClick={()=>selectProject(p.id)}><Folder/><span>{p.name}<small>{p.path}</small></span></button>
      <Icon icon={X} label={t('Убрать проект','Remove project')} onClick={()=>{
        if(confirm(p.name+'\n\n'+t('Удалить историю чатов и расписания проекта? Файлы останутся на диске. Чтобы снова увидеть память и сохранившиеся резервные копии, откройте ту же папку. Сроки хранения копий продолжат действовать.','Remove chat history and schedules? Files remain on disk. Open the same folder to recover memory and retained backups. Backup retention limits still apply.')))void run(async()=>{await action('project.remove',{id:p.id});openChat('')})
      }}/>
    </div>)}
    <h3>{t('Открыть папку','Open folder')}</h3>
    <ProjectForm/>
  </div>
}
