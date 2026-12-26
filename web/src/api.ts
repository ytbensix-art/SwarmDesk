import { createContext, useContext } from 'react'

export type Language = 'ru'|'en'
export const Lang = createContext<Language>('ru')
export type Translate = (ru:string,en:string)=>string
export function useT(): Translate {
  const lang = useContext(Lang)
  return (ru,en)=>lang==='ru'?ru:en
}
export type Id = {id:string}
export type Pair = Id & {name:string}
export type Project = Pair & {path:string}
export type Config = {
  mode:string
  model:string
  reasoning:string
  access:string
  criteria:string
  goal:boolean
}
export const defaults:Config = {mode:'chat',model:'',reasoning:'default',access:'restricted',criteria:'',goal:false}
export type Chat = Config & Id & {
  title:string
  project_id:string
  status:string
  created:number
  updated:number
  plan:string
  progress:number
}
export type Worker = Pair & {
  chat_id:string
  parent_id:string
  role:string
  model:string
  task:string
  status:string
  started:number
  finished:number
  tools:string[]
  files:string[]
  tests:string[]
  result:string
  deps:string[]
}
export type Message = Id & {chat_id:string, agent_id:string,role:string, text:string, created:number, tool:string, status:string, input:unknown}
export type Note = Id & {project_id:string,kind:string,text:string,created:number}
export type Schedule = Config & Pair & {chat_id?:string,project_id:string,text:string,at:number,interval:number,condition:string,enabled:boolean,last:number,status:string}
export type Settings = {memory:boolean,backups:boolean,before:boolean,interval:number,max_bytes:number,max_count:number,depth:number,children:number,auto_model:boolean,parallel:number}
export type Machine = {cpu:string,threads:number,cpu_percent:number,ram_total_mib:number,ram_free_mib:number,gpus:{name:string,total_mib:number,free_mib:number,util_percent:number}[]}
export type Host = Id & {host:string,port:number,user:string,device:string,state:string,error:string,latency_ms:number,mbps:number,hardware?:Machine}
export type Profile = Pair & {
  backend?:string,ssd_prefetch?:number,remote_node?:string,path:string,ctx:number,parallel:number,gpu_layers:number,threads:number,kv:string,reasoning:string,
  temperature:number,top_p:number,top_k:number,min_p:number,repeat_penalty:number,max_tokens:number,ram_mib:number,vram_mib:number,idle_sec:number,
  load_mode:string,lazy_mode:string,moe_mode?:string,reasoning_budget:number,cpu_moe:boolean,n_cpu_moe:number,moe_cache_mib:number,moe_cache_cpu_share:number,rpc:string[],split:number[],include_local:boolean
}
export type Model = {name:string,path:string,size_mib:number,architecture:string,experts:number}
export type Inference = {
  profiles:Profile[]
  nodes:Host[]
  hardware:Machine
  models:Model[]
  loading?:Record<string,number>
  running:{
    id:string,profile_ids?:string[],pid:number,active:number,ctx:number,parallel:number,tokens_per_second:number,
    prompt_tokens:number,prompt_tokens_seconds?:number,context_peak_tokens?:number,output_tokens:number,rss_mib:number,
    profile_id:string,backend?:string,budget?:{allocated_cache_mib?:number,host_expert_mib?:number,moe_cache_mib?:number,cpu_moe?:boolean,n_cpu_moe?:number},moe_cache_hits?:number|null,moe_cache_misses?:number|null,ssd_read_mib?:number|null
  }[]
  directories:string[]
  probes:Record<string,{tools:boolean,reasoning:boolean,tokens_per_second:number}>
  downloads:{id:string,repo:string,file:string,received_mib:number,size_mib:number,state:string,error:string}[]
  errors?:Record<string,string>
  build:string
}
export type State = {
  me:string
  keys:(Pair & {created:number})[]
  devices:(Pair & {created:number,last:number,ip:string,key_id:string})[]
  projects:Project[]
  chats:Chat[]
  agents:Worker[]
  messages:Message[]
  communications:(Id & {chat_id:string,from_id:string,to_id:string,kind:string,text:string,created:number})[]
  approvals:(Id & {chat_id:string,agent_id:string,action:string,detail:string,created:number})[]
  memory:Note[]
  backups:(Id & {project_id:string,created:number,size:number,reason:string})[]
  schedules:Schedule[]
  settings:Settings
  desktop:(Id & {action:string,detail:string,created:number,output:string,image?:string,chat_id?:string})[]
  extensions:(Pair & {kind:string,path:string,enabled:boolean})[]
  metrics:Record<string,number|null>
  engine:{version:string,available:boolean}
  inference:Inference
  profiles:Profile[]
  nodes:Host[]
}

export class HTTPError extends Error {
  constructor(public status:number,message:string) {super(message)}
}

export async function request<T>(path:string, data?:unknown, method?:string):Promise<T> {
  const res = await fetch('/api/'+path, {
    method:method||(data===undefined?'GET':'POST'),
    body:data===undefined?undefined:JSON.stringify(data),
    headers:{'Content-Type':'application/json'},cache:'no-store',credentials:'same-origin'
  })
  const text=await res.text()
  let out
  try {out = text?JSON.parse(text):{}} catch {throw new HTTPError(res.status,res.statusText || text.slice(0,200))}
  if(!res.ok) throw new HTTPError(res.status,typeof out.detail==='string'?out.detail:JSON.stringify(out.detail||out))
  return out
}
export function action<T=Id>(op:string, data:object={}) {
  return request<T>('action',{...data,op})
}
export type Run = (operation:()=>Promise<unknown>,message?:string)=>Promise<boolean>
export type Panel = 'settings'|'devices'|'memory'|'backups'|'schedules'|'extensions'|'models'|'nodes'|'metrics'|'desktop'|'agents'|'progress'|'files'|'diff'|'terminal'|'notifications'|'projects'
export type Workspace = {
  state:State
  project?:Project
  chat?:Chat
  worker?:Worker
  workers:Worker[]
  drafts:Map<string,string>
  config:Config
  change:(v:Config)=>void
  panel?:Panel
  setPanel:(id?:Panel)=>void
  openChat:(id:string,workerId?:string)=>void
  selectProject:(id:string)=>void
  run:Run
  notify:(s:string,error?:boolean)=>void
  refresh:()=>Promise<void>
  toggleLang:()=>void
  toggleTheme:()=>void
  dark:boolean
  logout:()=>void
}
export const Desk=createContext<Workspace>(null!)
export const useDesk=()=>useContext(Desk)
export const stamp=(s:number)=>s?new Date(s*1000).toLocaleString(document.documentElement.lang,{dateStyle:'short', timeStyle:'short'}):'—'
export const bytes=(x?:number|null)=>{
  if(x===null || !Number.isFinite(x))return '—'
  const i=Math.min(4,Math.floor(Math.log(Math.max(1,x!))/Math.log(1024)))
  return (x!/1024**i).toFixed(i===0?0:1)+' '+['B','KiB','MiB','GiB','TiB'][i]
}
export const show=(s:unknown)=>typeof s==='string'?s:JSON.stringify(s,null,2)
export const isBusy=(status?:string)=>['queued','running','waiting'].includes(status||'')
export const statusName=(s:string,t:Translate)=>({
  assign:t('Назначение','Assignment'),review:t('Проверка','Review'),help:t('Помощь','Help'),result:t('Результат','Result'),report:t('Отчёт','Report'),
  transfer:t('Передача','Transfer'),send:t('Сообщение','Message'),streaming:t('Генерация','Streaming'),completed:t('Готово','Completed'),
  denied:t('Отказано','Denied'),online:t('На связи','Online'),offline:t('Нет связи','Offline'),cancelled:t('Отменено','Cancelled'),complete:t('Завершено','Complete'),downloading:t('Загрузка','Downloading'),pending:t('Ожидание','Pending'),
  queued:t('В очереди','Queued'),running:t('В работе','Running'),waiting:t('Ожидание','Waiting'),
  paused:t('На паузе','Paused'),blocked:t('Заблокировано','Blocked'),done:t('Готово','Done'),error:t('Ошибка','Error'),idle:t('Ожидает','Idle'),
  stopped:t('Остановлено','Stopped'), connected:t('Подключено','Connected'),disconnected:t('Отключено','Disconnected'),ready:t('Готово','Ready')
} as Record<string,string>)[s] || s
