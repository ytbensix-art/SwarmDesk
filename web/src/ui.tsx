import { useEffect,useRef,useState, type ReactNode,type FormEvent } from 'react'
import { ArrowLeft,Check,Copy,LoaderCircle,Moon,Sun,X,type LucideIcon } from 'lucide-react'
import { systemMessage } from './messages'
import { useT,statusName,useDesk,action,type Config,type Translate,type Profile } from './api'

export function Icon({icon:Icon,label,onClick,active=false,disabled=false,cls='',badge,submit=false}:{
  icon:LucideIcon,label:string,onClick?:()=>void,active?:boolean,disabled?:boolean,cls?:string,badge?:number,submit?:boolean
}) {
  return <button type={submit?'submit':'button'} onClick={onClick} disabled={disabled} title={label} aria-label={label}
    className={['icon',active?'selected':'',cls].join(' ')}><Icon/>{!!badge&&<span className="badge">{badge}</span>}</button>
}
export function Status({status}:{status:string}) {
  const t=useT()
  return <span className="status"><i className={'dot '+status}/>{statusName(status,t)}</span>
}
export function Brand({big=false}:{big?:boolean}){
  return <div className={'brand'+(big?' large':'')}><img src="/swarm.svg" alt=""/>SwarmDesk</div>
}
export function Preferences({dark,toggleLang,toggleTheme}:{dark:boolean,toggleLang:()=>void,toggleTheme:()=>void}){
  const t=useT()
  return <div className="row snug"><button title={t('English','Русский')} type="button" onClick={toggleLang}>{t('EN','RU')}</button>
    <Icon icon={dark?Sun:Moon} label={dark?t('Светлая тема','Light theme'):t('Тёмная тема','Dark theme')} onClick={toggleTheme}/></div>
}
export function Modal({title,onClose,children}:{title:string,onClose:()=>void,children:ReactNode}){
  const ref=useRef<HTMLDialogElement>(null)
  const t=useT()
  useEffect(()=>{const el=ref.current!; el.showModal(); return ()=>el.close()},[])
  return <dialog ref={ref} onCancel={onClose} aria-label={title} onClick={e=>{if(e.target===ref.current)onClose()}}>
    <div className="stack"><div className="row"><h2 className="flex">{title}</h2><Icon icon={X} label={t('Закрыть','Close')} onClick={onClose}/></div>
    {children}</div>
  </dialog>
}
export function CopyText({text}:{text:string}){
  const t=useT()
  const [copied,set]=useState(false)
  return <Icon icon={copied?Check:Copy} cls="small" label={t('Копировать','Copy')} onClick={async()=>{
    try {await navigator.clipboard.writeText(text); set(true);setTimeout(()=>set(false),1400)}
    catch {window.prompt(t('Скопируйте вручную','Copy manually'),text)}
  }}/>
}
export function Form({children,submit,label,back,disabled=false,cls='stack'}:{children:ReactNode,submit:()=>Promise<unknown>,label?:string,back?:()=>void,disabled?:boolean,cls?:string}){
  const [pending,set]=useState(false)
  const t=useT()
  async function go(e:FormEvent){
    e.preventDefault()
    if(pending)return
    set(true)
    try {await submit()}finally{set(false)}
  }
  return <form className={cls} onSubmit={go}>
    {children}
    <div className="row end">
      {back&&<button type="button" onClick={back}><ArrowLeft/>{t('Назад','Back')}</button>}
      <button className="primary" disabled={pending||disabled} type="submit">{pending&&<LoaderCircle className="spin"/>}{label||t('Сохранить','Save')}</button>
    </div>
  </form>
}
export function Field({label,value,onChange,required=false,hint='',area=false,type='text',readonly=false}:{
  label:string,value:string,onChange:(s:string)=>void,required?:boolean,hint?:string,area?:boolean,type?:string,readonly?:boolean
}){
  const props={value,required,placeholder:hint,readOnly:readonly,spellCheck:false}
  return <label>{label}{area?<textarea rows={4} {...props} onChange={e=>onChange(e.target.value)}/>:<input {...props} type={type} onChange={e=>onChange(e.target.value)}/>}</label>
}
export function Num({label,value,onChange,min=0,max,step='1'}:{
  label:string,value:number,onChange:(v:number)=>void,min?:number,max?:number,step?:string
}){
  return <label>{label}<input type="number" min={min} max={max} step={step} required value={Number.isFinite(value)?value:''} onChange={e=>onChange(e.target.valueAsNumber)}/></label>
}
export function Toggle({label,value,onChange}:{label:string,value:boolean,onChange:(v:boolean)=>void}){
  return <label className="row toggle"><input type="checkbox" checked={!!value} onChange={e=>onChange(e.target.checked)}/>{label}</label>
}
type Options = [string,string][]
export function Pick({label,options,value,onChange,inline=false,disabled=false,required=false,icon:Symbol}:{
  label:string,options:Options,value:string,onChange:(s:string)=>void,inline?:boolean,disabled?:boolean,required?:boolean,icon?:LucideIcon
}){
  return <label className={inline?'inline':''} title={label}>{inline?(Symbol?<Symbol/>:null):label}
    <select disabled={disabled} aria-label={label} required={required} value={value} onChange={e=>onChange(e.target.value)} style={inline?{width:Math.max(7,(options.find(o=>o[0]===value)?.[1].length||1)*.94+3.4)+'ch'}:undefined}>
      {options.map(([id,name])=><option key={id} value={id}>{name}</option>)}
    </select></label>
}
export const modes=(t:Translate):Options=>[['chat',t('Чат','Chat')],['plan',t('План','Plan')],['agent',t('Агент','Agent')],['ultra','Ultra']]
export const reasoning=(t:Translate):Options=>[['default',t('По умолчанию','Default')],['off',t('Выкл.','Off')],['low',t('Низкий','Low')],['medium',t('Средний','Medium')],['high',t('Высокий','High')]]
export const access=(t:Translate):Options=>[['restricted',t('Ограниченный','Restricted')],['auto',t('Авто · чтение','Auto · read only')],['full',t('Полный доступ','Full access')]]
export const models=(t:Translate,profiles:Profile[]):Options=>[['',t('Авто','Auto')],...(profiles||[]).map(p=>[p.id,p.name] as [string,string])]
export function safeAccess(value:string,t:Translate){
  return value!=='full'||confirm(t('Разрешить действия без подтверждения, включая команды и изменение файлов?','Allow actions without approval, including commands and file changes?'))
}
export function ConfigFields({value,set}:{value:Config,set:(s:Partial<Config>)=>void}){
  const {state}=useDesk()
  const t=useT()
  return <>
    <div className="grid">
      <Pick label={t('Режим','Mode')} value={value.mode} options={modes(t)} onChange={mode=>set({mode})}/>
      <Pick label={t('Модель','Model')} value={value.model} options={models(t,state.profiles)} onChange={model=>set({model})}/>
      <Pick label={t('Уровень рассуждений','Reasoning effort')} value={value.reasoning} options={reasoning(t)} onChange={reasoning=>set({reasoning})}/>
      <Pick label={t('Доступ','Permissions')} value={value.access} options={access(t)} onChange={access=>safeAccess(access,t)&&set({access})}/>
    </div>
    <Toggle label={t('Работать до достижения цели','Work towards a goal')} value={value.goal} onChange={goal=>set({goal})}/>
    {value.goal&&<Field area required label={t('Критерии готовности','Completion criteria')} value={value.criteria} onChange={criteria=>set({criteria})}/>}
  </>
}
export function ProjectForm({back}:{back?:()=>void}){
  const t=useT()
  const {run,selectProject}=useDesk()
  const [error,showError]=useState('')
  const [name,n]=useState(''),[path,p]=useState(''),[create,c]=useState(false)
  return <Form submit={()=>run(async()=>{
    showError('')
    try {
      const result=await action('project.add',{name:name.trim(),path:path.trim(),create})
      selectProject(result.id)
      back?.()
    } catch(e) { showError(systemMessage((e as Error).message)) }
  })} label={t('Открыть проект','Open project')}>
    <Field label={t('Путь на компьютере с SwarmDesk','Folder on the SwarmDesk host')} hint="C:\Dev\MyProject" value={path} onChange={p} required/>
    <Field label={t('Название','Name')} hint={t('Имя папки','Folder name')} value={name} onChange={n}/>
    {error&&<p role="alert" className="danger">{error}</p>}
    <Toggle label={t('Создать папку, если её нет','Create folder if missing')} value={create} onChange={c}/>
  </Form>
}
