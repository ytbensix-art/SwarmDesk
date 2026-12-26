import { useState,useRef,useEffect,useCallback, type FormEvent } from 'react'
import { createRoot } from 'react-dom/client'
import { CircleAlert,KeyRound,LoaderCircle,X } from 'lucide-react'
import '@fontsource-variable/onest'
import './style.css'
import { systemMessage } from './messages'
import { Lang,request,HTTPError,useT,type State,type Language,type Run } from './api'
import { Brand,Icon,Preferences } from './ui'
import { Layout } from './layout'

const key = new URLSearchParams(location.hash.slice(1)).get('key')
if (key) history.replaceState(null,'',location.pathname+location.search)
const deviceName=() => /iPhone/.test(navigator.userAgent)?'iPhone':/iPad/.test(navigator.userAgent)?'iPad':/Android/.test(navigator.userAgent)?'Android':/Windows/.test(navigator.userAgent)?'Windows':'SwarmDesk'

function App(){
  const [language,setLanguage] = useState<Language>(localStorage.lang==='en'?'en':'ru')
  const [dark,setDark] = useState(localStorage.theme?localStorage.theme==='dark':matchMedia('(prefers-color-scheme: dark)').matches)
  const prefs={dark,toggleLang:()=>setLanguage(language==='ru'?'en':'ru'),toggleTheme:()=>setDark(!dark)}
  useEffect(()=>{
    document.documentElement.lang=localStorage.lang=language
    document.documentElement.dataset.theme=localStorage.theme=dark?'dark':'light'
  },[dark,language])
  const [state,setState]=useState<State>()
  const [loading,setLoading]=useState(true)
  const [offline,setOffline]=useState(false)
  const [info,setInfo]=useState<{text:string,error:boolean}>()
  const timer=useRef(0)
  const notify=useCallback((text:string,error=false)=>{
    setInfo({text:error?systemMessage(text):text,error})
    clearTimeout(timer.current)
    timer.current=window.setTimeout(()=>setInfo(undefined),error?10000:3200)
  },[])
  const seq=useRef(0)
  const refresh=useCallback(async()=>{
    const n=++seq.current
    try {
      const latest=await request<State>('state')
      if(seq.current===n){setState(latest);setOffline(false)}
    } catch(err) {
      if(seq.current!==n)return
      if(err instanceof HTTPError && err.status===401){setState(undefined);setOffline(false)}
      else {setOffline(true)}
    }finally{setLoading(false)}
  },[])
  const run=useCallback<Run>(async(fn,message)=>{
    try {
      await fn()
      if(message)notify(message)
      await refresh()
      return true
    } catch(err) {
      notify((err as Error).message,true)
      if(err instanceof HTTPError && err.status===401)await refresh()
      return false
    }
  },[refresh,notify])
  const login=useCallback(async(key:string,name:string)=> {
    setInfo(undefined)
    await run(()=>request('login',{key:key.trim(),name:name.trim()}))
  },[run])
  const logout=()=>{void run(async()=>{await request('logout',{});setState(undefined)})}
  useEffect(()=>{if(key)void login(key,deviceName()).finally(()=>setLoading(false));else void refresh()},[login,refresh])
  useEffect(()=>{
    if(!state?.me)return
    let scheduled=0
    const stream=new EventSource('/api/events')
    stream.addEventListener('change',()=>{
      if(!scheduled)scheduled=window.setTimeout(()=>{scheduled=0;void refresh()},175)
    })
    const poll=setInterval(refresh,3200)
    window.addEventListener('focus',refresh)
    return ()=>{stream.close();clearInterval(poll);clearTimeout(scheduled);window.removeEventListener('focus',refresh)}
  },[state?.me,refresh])
  return <Lang.Provider value={language}>
    {loading?<main className="center"><LoaderCircle className="spin"/></main>:state?
      <Layout {...prefs} state={state} logout={logout} run={run} refresh={refresh} notify={notify}/>:
      <Login login={login} {...prefs}/>}
    {offline&&<button className="offline" onClick={refresh}><CircleAlert/>{language==='ru'?'Нет связи с сервером. Повторить':'Server unavailable. Retry'}</button>}
    {info&&<div className={'toast '+(info.error?'error':'')} role="alert">{info.text}<Icon icon={X} label={language==='ru'?'Закрыть':'Close'} onClick={()=>setInfo(undefined)}/></div>}
  </Lang.Provider>
}

function Login({login,...prefs}:{login:(key:string,name:string)=>Promise<void>,dark:boolean,toggleLang:()=>void,toggleTheme:()=>void}){
  const [name,setName]=useState(deviceName())
  const [key,set]=useState('')
  const [pending,wait]=useState(false)
  const t=useT()
  async function submit(e:FormEvent){
    e.preventDefault()
    wait(true)
    await login(key,name)
    wait(false)
  }
  return <main className="login center"><div className="top-right"><Preferences {...prefs}/></div>
    <form className="stack" onSubmit={submit}>
      <Brand big/>
      <h1>{t('Подключить устройство','Connect device')}</h1>
      <p>{t('Введите ключ доступа, который вы получили при первом запуске или создали в разделе «Устройства».','Enter the access key shown at first launch or created under Devices.')}</p>
      <label>{t('Ключ доступа','Access key')}<input type="password" name="password" autoComplete="current-password" value={key} required onChange={e=>set(e.target.value)}/></label>
      <label>{t('Имя устройства','Device name')}<input type="text" autoComplete="username" value={name} required onChange={e=>setName(e.target.value)}/></label>
      <button className="primary" disabled={pending||!key.trim()||!name.trim()}>{pending?<LoaderCircle className="spin"/>:<KeyRound/>}{t('Подключиться','Connect')}</button>
    </form></main>
}

createRoot(document.getElementById('root')!).render(<App/>)
