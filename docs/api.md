# SwarmDesk HTTP API

Same-origin. All API JSON. Errors {"detail":"message"}. POST /api/login {key,name} sets HttpOnly cookie, returns {id}. POST /api/logout {}. No automatic bypass, launching with /#key=... allow auto-login and remove hash. POSTs application/json only. GET /api/state 401 if not authenticated. GET /api/events SSE named "change" data revision (debounce fetch /api/state ~200ms on change) plus fetch state every ~3s for live metrics.


`POST /api/action` {op:"...", ...fields} returns object. All IDs strings. Times Unix seconds (not ms). All collections are arrays. GET /api/state returns

```text
{
 me:"device id",keys:[{id,name,created}],devices:[{id,name,created,last,ip,key_id}],
 projects:[{id,name,path}], chats:[{id,project_id,title,mode,model,reasoning,access,status,created,updated,criteria,plan,progress,goal}],
 agents:[{id,chat_id,parent_id,name,role,model,task,status,started,finished,tools:string[],files:string[],tests:string[],result,deps:string[]}],
 messages:[{id,chat_id,agent_id,role:"user"|"assistant"|"tool"|"system",text,created,tool,status,input}],
 communications:[{id,chat_id,from_id,to_id,kind,text,created}],
 approvals:[{id,chat_id,agent_id,action,detail,created}],
 memory:[{id,project_id,kind,text,created}],backups:[{id,project_id,created,size,reason}],
 schedules:[{id,name,project_id,text,mode,model,reasoning,access,criteria,goal,at,interval,condition,enabled,last,status}],
 settings:{memory:true,backups:true,before:true,interval:3600,max_bytes:2147483648,max_count:10,depth:2,children:4,auto_model:false,parallel:2},
 desktop:[{id,action,detail,created,output,image}],extensions:[{id,name,kind,path,enabled}],metrics:{cpu,ram,ram_total,ram_free,gpu,vram,vram_total,temperature,disk_read,disk_write,net_in,net_out,queue,active},engine:{version,available},profiles:[],nodes:[],inference:{}
}
```

metrics cpu ram gpu vram in %, ram_total ram_free vram_total bytes, rates bytes/s. Agent parent_id="" for root; its agent_id for main chat, also include messages where !agent_id in main. Status queued/running/waiting/paused/blocked/done/error/idle. plan is string, progress percent. modes chat/plan/agent/ultra. model=profile id, ""=automatic/default. reasoning default/off/low/medium/high. access restricted/auto/full.

## Actions

Use POST /api/action with an op string and the fields below.

```text
key.create name -> {id,key} show once. key.revoke id, device.revoke id
project.add path name? create?:boolean -> {id,...}. project.remove id (forget). chat.create project_id title? mode model reasoning access criteria? goal?:boolean -> {id,...}. chat.update id + same fields except project_id, chat.delete id.
send chat_id text agent_id? -> {id}. pause/resume chat_id agent_id? . agent.add chat_id parent_id? name role model task. agent.assign id task model? role?. approve id allow:boolean.
settings + any settings fields. memory.save id? project_id? kind text. memory.delete id. memory.clear. backup.create project_id. backup.restore id. backup.delete id.
schedule.save id? + schedule fields as above at epoch seconds next run, interval seconds (0=once), condition empty or "exists:relpath"/"changed:relpath"/"git:dirty", schedule.delete id.
files project_id path? (relative, default "") -> {items:[{name,path,dir,size}]} or {text,path}. diff project_id -> {text}. terminal chat_id command -> {id}; poll terminal.read id -> {text,status,code}. terminal.stop id. terminal.input id text.
desktop chat_id action args:object -> {output,image?}, image URL GET /api/screens/{id}. actions windows,tree {title},focus {title},invoke {title, name},launch {path},keys {keys},type {text},click {x,y},move {x,y},scroll {amount},screenshot. External actions in restricted return {pending:true} until approved in GUI.
extension.add kind name path (kind skill/plugin/mcp/tool, skill directory or SKILL.md, plugin directory, mcp JSON file, tool .py), extension.toggle id enabled, extension.delete id.
```

For isolated tests set SWARMDESK_HOME to a new directory and run `.venv/Scripts/python -m swarm --port 8765 --no-open`. The initial key is printed once on an interactive terminal. For headless tests supply a random SWARMDESK_INITIAL_KEY of at least 32 characters for the first startup. Only /api/health and /api/login accept unauthenticated requests.

See [models and compute nodes](inference-api.md) for profile and RPC operations.
