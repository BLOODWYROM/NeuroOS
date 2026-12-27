"use strict";
(()=>{
 const $=id=>document.getElementById(id),token=document.querySelector('meta[name="neuroos-token"]').content;
 let agentId=null,memoryId=null,skillId=null;
 async function api(path,data){const options={headers:{"X-NeuroOS-Token":token}};if(data!==undefined){options.method="POST";options.headers["Content-Type"]="application/json";options.body=JSON.stringify(data);}
 const r=await fetch("/api/work/"+path,options),value=await r.json();if(!r.ok)throw Error(value.error);return value;}
 const node=(tag,text)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n;};
 const button=(label,fn)=>{const b=node("button",label);b.type="button";b.onclick=()=>run(fn);return b;};
 function options(id,entries){const el=$(id),old=el.value;el.replaceChildren(...entries.map(([value,label])=>{let n=node("option",label);n.value=value;return n;}));if(entries.some(([v])=>v===old))el.value=old;}
 async function refresh(){
   const state=await api("personal"),agents=state.agents.filter(x=>x.enabled),choices=agents.map(x=>[x.id,x.name]);
   const projects=state.projects.map(p=>[p.id,p.name]);options("project-select",[["","None"],...projects]);options("project-filter",[["","All objectives"],...projects]);
   $("project-records").replaceChildren(...state.projects.map(p=>{const r=node("div");r.append(node("strong",p.name),button("Delete",async()=>{await api("projects/"+p.id+"/delete",{});await refresh();}));return r;}));
   options("agent-select",[["","Floki"],...choices]);options("memory-scope",[["global","Global"],...choices.map(([id,name])=>["agent:"+id,name]),...projects.map(([id,name])=>["project:"+id,"Project: "+name])]);options("schedule-agent",choices);
   $("agent-records").replaceChildren(...agents.map(a=>{const r=node("div");r.append(node("strong",a.name),button("Edit",()=>{agentId=a.id;$("agent-name").value=a.name;$("agent-instructions").value=a.instructions;}),button("Disable",async()=>{await api("agents/"+a.id+"/disable",{});await refresh();}));return r;}));
   $("memory-records").replaceChildren(...state.memory.map(m=>{const r=node("div");r.append(node("p",m.content),node("small",m.scope==="global"?"Global":state.agents.find(a=>"agent:"+a.id===m.scope)?.name||state.projects.find(p=>"project:"+p.id===m.scope)?.name||"Inactive scope"),button("Edit",()=>{memoryId=m.id;$("memory-scope").value=m.scope;$("memory-content").value=m.content;}),button("Delete",async()=>{await api("memory/"+m.id+"/delete",{});await refresh();}));return r;}));
   options("skill-select",[["","None"],...state.skills.map(x=>[x.id,x.name])]);
   $("skill-records").replaceChildren(...state.skills.map(x=>{const r=node("div");r.append(node("strong",x.name),button("Export",()=>{
     const json=JSON.stringify({format:"floki-skill-v1",name:x.name,instructions:x.instructions},null,2);
     const link=node("a");link.href=URL.createObjectURL(new Blob([json],{type:"application/json"}));
     link.download="floki-skill.json";link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
   }),button("Edit",()=>{$("skill-clear").click();skillId=x.id;$("skill-name").value=x.name;$("skill-instructions").value=x.instructions;}),button("Delete",async()=>{await api("skills/"+x.id+"/delete",{});await refresh();}));return r;}));
   $("trigger-panel").hidden=!state.hosted;options("trigger-agent",choices);
   $("trigger-records").replaceChildren(...state.triggers.map(t=>{const row=node("div");row.append(node("p",t.goal),node("small",t.enabled?"Active":"Disabled"),button("Revoke trigger",async()=>{await api("triggers/"+t.id+"/delete",{});await refresh();}));return row;}));
   $("schedule-records").replaceChildren(...state.schedules.map(s=>{const r=node("div");r.append(node("p",s.goal),node("small",s.enabled?"Next run · "+new Date(s.next_run*1000).toLocaleString(undefined,
     s.calendar_rule?{timeZone:JSON.parse(s.calendar_rule).timezone,timeZoneName:"short"}:{}):"Paused"),button(s.enabled?"Pause":"Resume",async()=>{await api("schedules/"+s.id+"/toggle",{enabled:!s.enabled});await refresh();}),button("Delete",async()=>{await api("schedules/"+s.id+"/delete",{});await refresh();}));return r;}));
 }
 async function run(fn){$("personal-error").textContent="";try{await fn();}catch(e){$("personal-error").textContent=e.message;}}
 const form=(id,fn)=>$(id).addEventListener("submit",e=>{e.preventDefault();run(fn);});
 $("skill-clear").onclick=()=>{skillId=null;$("skill-form").reset();$("skill-review").hidden=true;};
 $("skill-import").onchange=()=>run(async()=>{
   const file=$("skill-import").files[0];if(!file)return;
   if(file.size>25000)throw Error("Skill file too large");
   const skill=JSON.parse(await file.text());
   if(!skill||Object.keys(skill).sort().join(",")!=="format,instructions,name"||skill.format!=="floki-skill-v1"||
     typeof skill.name!=="string"||typeof skill.instructions!=="string"||!skill.name.trim()||!skill.instructions.trim()||
     skill.name.length>80||skill.instructions.length>3000)throw Error("Invalid Floki instruction skill");
   $("skill-clear").click();$("skill-review").hidden=false;
   $("skill-name").value=skill.name;$("skill-instructions").value=skill.instructions;
 });
 form("skill-form",async()=>{await api("skills",{name:$("skill-name").value,instructions:$("skill-instructions").value,skill_id:skillId});$("skill-clear").click();await refresh();});
 $("agent-clear").onclick=()=>{agentId=null;$("agent-form").reset();};
 $("memory-clear").onclick=()=>{memoryId=null;$("memory-form").reset();};
 form("project-form",async()=>{await api("projects",{name:$("project-name").value});$("project-form").reset();await refresh();});
 form("trigger-form",async()=>{const r=await api("triggers",{agent_id:$("trigger-agent").value,goal:$("trigger-goal").value,effort:"medium",network_allowed:$("trigger-web").checked,memory_enabled:false});$("trigger-secret").hidden=false;$("trigger-secret").textContent="URL: "+r.url+"\nAuthorization: Bearer "+r.token+"\nPOST JSON: {\"event_id\":\"unique-event-id\"}\nCopy now; secret will not be displayed again.";$("trigger-form").reset();await refresh();});
 form("agent-form",async()=>{await api("agents",{name:$("agent-name").value,instructions:$("agent-instructions").value,agent_id:agentId});$("agent-clear").click();await refresh();});
 form("memory-form",async()=>{await api("memory",{scope:$("memory-scope").value,content:$("memory-content").value,memory_id:memoryId});$("memory-clear").click();await refresh();});
 function showSchedule(){
   const mode=$("schedule-mode").value,interval=mode==="interval";
   $("schedule-clock").hidden=interval;$("schedule-day").hidden=mode!=="weekly";
   $("schedule-min").disabled=!interval;$("interval-field").hidden=!interval;
   $("schedule-time").required=!interval;$("schedule-zone").required=!interval;
 }
 $("schedule-mode").onchange=showSchedule;
 $("schedule-zone").defaultValue=Intl.DateTimeFormat().resolvedOptions().timeZone||"UTC";
 $("schedule-deep").onchange=()=>{if($("schedule-deep").checked)$("schedule-web").checked=true;};
 $("schedule-web").onchange=()=>{if(!$("schedule-web").checked)$("schedule-deep").checked=false;};
 form("schedule-form",async()=>{
   const mode=$("schedule-mode").value,deep=$("schedule-deep").checked;
   const calendar=mode==="interval"?null:{time:$("schedule-time").value,timezone:$("schedule-zone").value,
     days:mode==="weekly"?[$("schedule-day").selectedIndex]:mode==="weekdays"?[0,1,2,3,4]:[0,1,2,3,4,5,6]};
   await api("schedules",{agent_id:$("schedule-agent").value,goal:$("schedule-goal").value,
     effort:deep?"extra_high":"medium",interval_seconds:calendar?86400:Number($("schedule-min").value)*60,
     network_allowed:$("schedule-web").checked,memory_enabled:$("schedule-memory").checked,calendar,deep_research:deep});
   $("schedule-form").reset();showSchedule();await refresh();
 });
 $("personal-panel").addEventListener("toggle",()=>{if($("personal-panel").open)run(refresh);});
 function writeOption(){
   const selected=$("connected-select").selectedOptions[0];
   $("connected-write-option").hidden=selected?.dataset.write!=="yes";
   if($("connected-write-option").hidden)$("connected-write").checked=false;
 }
 $("connected-select").addEventListener("change",writeOption);
 async function connectors(){
   const state=await api("connectors");$("connector-panel").hidden=!state.providers.length;$("connected-option").hidden=!state.providers.some(p=>p.connected);
   options("connected-select",[["","None"],...state.providers.filter(p=>p.connected).map(p=>[p.provider,p.provider])]);
   for(const option of $("connected-select").options){const p=state.providers.find(x=>x.provider===option.value);option.dataset.connection=p?.connection_id||"";option.dataset.write=p?.write_operations?.length?"yes":"no";}
   writeOption();
   $("connector-records").replaceChildren(...state.providers.map(p=>{const row=node("div");row.append(node("strong",p.provider),node("p",p.connected?(p.write_operations?.length?"Connected · reads and approved creates":"Connected · read-only"):"Not connected"));
       const remove=async remote=>{
         const warning=["gmail","drive","calendar"].includes(p.provider)
           ?"Google may also revoke other services authorized through the same project. ":"";
         if(remote&&!confirm(warning+"Remove local access and ask "+p.provider+" to revoke this grant?"))return;
         const result=await api("connectors/"+(remote?"revoke":"disconnect"),
             {provider:p.provider,connection_id:p.connection_id});
         await connectors();
         $("connector-error").textContent=result.revocation==="unconfirmed"
           ?"Local access removed. Provider revocation unconfirmed. Review your provider settings."
           :remote?"Local access removed. Provider accepted revocation.":"Local access removed. Provider consent is unchanged.";
       };
       if(p.connected){
         row.append(button("Disconnect locally",()=>remove(false)));
         if(p.revocable)row.append(button("Revoke at provider",()=>remove(true)));
         else row.append(node("small","Manage consent separately in your provider account."));
       }else row.append(button("Connect",async()=>{
         const out=await api("connectors/begin",{provider:p.provider});location.assign(out.url);
       }));
       return row;}));
 }
 run(refresh);run(connectors);
})();
