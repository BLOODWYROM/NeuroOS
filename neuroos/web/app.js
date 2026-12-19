"use strict";
const $ = id => document.getElementById(id);
const token = document.querySelector('meta[name="neuroos-token"]').content;
let current = null, runningAuto = false, busy = false, frame = 0, generation = 0;
const statusLabels = {idle:"Idle",running:"Running",completed:"Verified complete",reported_done:"Reported done",failed:"Failed",stopped:"Stopped",awaiting_approval:"Approval needed"};
function item(tag, className, value) {
  const node=document.createElement(tag);
  if(className)node.className=className;
  if(value!==undefined)node.textContent=String(value);
  return node;
}
function showError(message) { $("error").hidden=!message; $("error").textContent=message||""; }
function controls() {
  const active=current?.status==="running";
  $("start").disabled=busy||active;
  $("goal").disabled=active||busy;
  $("step").disabled=busy||!active||runningAuto;
  $("auto").disabled=busy||!active;
  $("auto").textContent=runningAuto?"Pause":"Auto-run";
  $("stop").disabled=!active;
  $("reset").disabled=busy;
  document.querySelectorAll(".sample").forEach(b=>b.disabled=active||busy);
}
function drawBoxes() {
  $("boxes").replaceChildren();
  if(!$("overlay").checked||!current?.image_size)return;
  const [w,h]=current.image_size;
  current.elements.forEach((element,index)=>{
    const [x,y,ew,eh]=element.bbox;
    const box=item("div","targetbox");
    Object.assign(box.style,{left:x/w*100+"%",top:y/h*100+"%",width:ew/w*100+"%",height:eh/h*100+"%"});
    box.append(item("span","",index+1)); $("boxes").append(box);
  });
}
function render(state) {
  current=state;
  $("status").textContent=statusLabels[state.status]||state.status;
  $("status").className="status "+state.status;
  $("steps").replaceChildren(document.createTextNode(state.steps+" "),item("small","", "/ "+state.max_steps));
  $("targets").textContent=state.elements.length;
  $("latency").textContent=state.perception_ms+" ms";
  $("completed").textContent=state.memory.statuses.completed||0;
  $("planner").textContent=state.planner;
  $("elementCount").textContent=state.elements.length+" detected";
  $("resolution").textContent=state.image_size?.join(" × ")||"—";
  $("screen").src="/api/screen?frame="+(++frame);
  drawBoxes();
  $("elements").replaceChildren(...state.elements.map((e,i)=>{
    const node=item("div","element");node.append(item("code","",String(i+1).padStart(2,"0")),item("span","",e.label),item("small","",e.kind));return node;
  }));
  $("timeline").replaceChildren(...[...state.timeline].reverse().map(event=>{
    const node=item("div","event");
    node.append(item("span","seq",String(event.sequence).padStart(2,"0")),item("span","type",event.kind),item("span","message",event.message),item("span","outcome "+event.outcome,event.outcome),item("span","time",event.ms?event.ms+" ms":""));
    return node;
  }));
  if(!state.timeline.length)$("timeline").append(item("p","muted empty","Start a mission to see the execution trace."));
  $("history").replaceChildren(...state.memory.recent.map(run=>{
    const node=item("div","run"),desc=item("div");
    desc.append(item("strong","",run.mode+" · "+run.id),item("small","",new Date(run.started).toLocaleString()));
    node.append(desc,item("span","outcome "+run.status,run.status));return node;
  }));
  if(!state.memory.recent.length)$("history").append(item("p","muted empty","No sessions yet."));
  const active=state.status!=="idle";
  ["observe","plan","act","verify"].forEach((phase,i)=>$("phase-"+phase).classList.toggle("active", active&&[true,state.steps>0,state.timeline.some(e=>e.outcome==="success"),state.status==="completed"][i]));
  if(state.status!=="running")runningAuto=false;
  controls();
}
async function command(path,data={}) {
  if(busy)return;
  busy=true; showError(""); controls();
  try{
    const r=await fetch("/api/"+path,{method:"POST",headers:{"Content-Type":"application/json","X-NeuroOS-Token":token},body:JSON.stringify(data)});
    const answer=await r.json();
    if(!r.ok)throw Error(answer.error||"Request failed");
    render(answer);
  }catch(err){showError(err.message);runningAuto=false;}
  finally{busy=false;controls();}
}
async function autoLoop(epoch){
  if(epoch!==generation||!runningAuto||current?.status!=="running")return;
  await command("step");
  if(epoch===generation&&runningAuto&&current?.status==="running")setTimeout(()=>autoLoop(epoch),550);
}
$("start").addEventListener("click",()=>command("start",{goal:$("goal").value}));
$("step").addEventListener("click",()=>command("step"));
$("auto").addEventListener("click",()=>{runningAuto=!runningAuto;generation++;controls();if(runningAuto)autoLoop(generation);});
$("stop").addEventListener("click",async()=>{runningAuto=false;generation++;controls();while(busy)await new Promise(r=>setTimeout(r,30));await command("stop");});
$("reset").addEventListener("click",()=>{runningAuto=false;generation++;command("reset");});
$("overlay").addEventListener("change",drawBoxes);
document.querySelectorAll(".sample").forEach(b=>b.addEventListener("click",()=>{$("goal").value=b.dataset.goal;}));
fetch("/api/state").then(r=>r.json()).then(render).catch(err=>showError(err.message));
