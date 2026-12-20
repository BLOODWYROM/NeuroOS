"use strict";
const $ = id => document.getElementById(id);
const token = document.querySelector('meta[name="neuroos-token"]').content;
let current = null, runningAuto = false, busy = false, frame = 0, generation = 0;
let configured = false, lastRevision = null, requestSeq = 0, polling = false;
let previousGoal = "", lastDictatedText = "", voiceRunId = null, spokenRunId = null;
let utterance = null, wakeSession = false, wakeFollowUp = false, wakeRetryAt = 0;
const canSpeak = Boolean(window.speechSynthesis && window.SpeechSynthesisUtterance);
function stopSpeech() {
  if(canSpeak) window.speechSynthesis.cancel();
  utterance=null;
  $("readAloud").textContent="Read aloud";
}
function speakText(text) {
  if(!canSpeak || !text || voice.active) return;
  stopSpeech();
  $("speechNotice").hidden=true;
  const next=new SpeechSynthesisUtterance(text.slice(0,6000));
  next.lang="en-IN";
  const voices=window.speechSynthesis.getVoices();
  const localVoice=voices.find(v=>v.localService && v.lang==="en-IN")||voices.find(v=>v.localService && /^en[-_]/i.test(v.lang));
  if(localVoice) next.voice=localVoice;
  utterance=next;
  $("readAloud").textContent="Stop speaking";
  next.onend=()=>{if(utterance===next){utterance=null;$("readAloud").textContent="Read aloud";}};
  next.onerror=event=>{
    if(utterance!==next)return;
    utterance=null;$("readAloud").textContent="Read aloud";
    if(event.error==="canceled"||event.error==="interrupted")return;
    $("speechNotice").textContent="Audio unavailable. Try Read aloud; the response is still visible.";
    $("speechNotice").hidden=false;
  };
  try {window.speechSynthesis.speak(next);} catch(_){utterance=null;$("readAloud").textContent="Read aloud";}
}
function responseSpeech(result) {
  return result.intent==="answer" && result.text ? result.text : [result.summary,result.status==="failed"&&result.detail].filter(Boolean).join(". ");
}

const voice = new VoiceInput(window.SpeechRecognition || window.webkitSpeechRecognition, {
  status: message => {
    $("voiceState").textContent = message;
    if(wakeSession && /permission denied|unavailable|could not connect|No microphone|Could not start|recognition failed/i.test(message)) {
      $("wakeMode").checked=false; wakeSession=false;
    }
    wakeRetryAt=Date.now()+1200;
  },
  transcript: text => {
    if(wakeSession && !wakeFollowUp) text=VoiceInput.wakeCommand(text);
    $("goal").value=text.slice(0,1100);
  },
  change: listening => {
    $("voiceBar").classList.toggle("listening",listening);
    $("finishVoice").hidden=!(listening&&voice.session?.continuous);
    $("longVoice").disabled=listening;
    $("voiceMic").setAttribute("aria-pressed",String(listening));
    $("voiceMic").setAttribute("aria-label",listening?"Cancel voice input":"Start voice command");
    $("micLabel").textContent=listening?"Cancel listening":"Speak command";
    if(!listening) $("goal").value=previousGoal;
    controls();
  },
  complete: (text,execute) => {
    if(wakeSession) {
      const followUp=wakeFollowUp, tail=VoiceInput.wakeTail(text);
      wakeSession=false;
      wakeFollowUp=false;
      if(document.hidden || !$("wakeMode").checked) return;
      if(tail==="" && !followUp) {
        wakeSession=true;
        wakeFollowUp=true;
        voice.start({lang:"en-IN",execute});
        return;
      }
      text=tail ?? (followUp ? text : "");
      if(!text) { $("voiceState").textContent="Waiting for “Hey Floki”…"; return; }
      if(!VoiceInput.safeWakeAuto(text)) {
        $("wakeMode").checked=false;
        execute=false;
      }
    }
    $("goal").value=text;
    lastDictatedText=text;
    const active=current?.status==="running"||current?.status==="awaiting_approval"||current?.live?.busy;
    if(execute && current?.live?.automatic && !busy && !active) {
      command("start",{goal:text},true);
      lastDictatedText="";
      $("voiceState").textContent="Command sent to Floki.";
    } else {
      $("voiceState").textContent="Command heard. Press Start when ready.";
    }
  }
});
if(!voice.supported) $("voiceState").textContent="Speech recognition unavailable in this browser; use Chrome or type.";

const statusLabels = {idle:"Idle",running:"Running",completed:"Verified complete",reported_done:"Reported done",failed:"Failed",stopped:"Stopped",awaiting_approval:"Approval needed"};
function item(tag, className, value) {
  const node=document.createElement(tag);
  if(className)node.className=className;
  if(value!==undefined)node.textContent=String(value);
  return node;
}
function showError(message) { $("error").hidden=!message; $("error").textContent=message||""; }
function configure(state) {
  if(configured)return;
  configured=true;
  if(!state.live)return;
  if(state.live.automatic){
    const platform=state.live.platform||"macOS";
    $("modePill").textContent="● "+platform+" companion";
    $("modePill").classList.add("mode-live");
    $("introDescription").textContent="Ask Floki a question or tell it what to do. It replies using your local model or runs supported tasks on your device.";
    $("missionHeading").textContent="Ask or command";
    $("missionSubtitle").textContent="Floki distinguishes questions from desktop actions.";
    $("goalLabel").textContent="What can I help you with?";
    $("start").replaceChildren(document.createTextNode("Send to Floki "),item("span","","→"));
    $("speakLabel").hidden=!canSpeak;
    $("voiceAutoLabel").hidden=false;
    $("longLabel").hidden=!voice.supported;
    $("wakeLabel").hidden=!voice.supported;
    $("previewDescription").textContent=state.live.preview_enabled===false
      ?"Screen preview is disabled in your setup."
      :state.live.permissions && state.live.permissions.screen_recording!==true
      ?"Screen Recording not confirmed. Questions, app launches and drafts still work; screen preview is disabled."
      :"Captured desktop after supported draft/calculator missions; no continuous recording";
    $("emptyPreview").replaceChildren(item("strong","","No captured preview"),item("span","","Open-app missions do not capture private app contents."));
    $("displayMode").textContent="Real "+platform+" · local companion";
    $("completedLabel").textContent="Completed requests";
    $("goal").value="";
    $("goal").placeholder="Open Notes and create a note, then open Calendar and show this week";
    const examples=document.querySelectorAll(".sample");
    [["Write note","Write a note: Hello, I am NeuroOS"],["Calculate","Calculate 12 * 8 + 5"],["Open Finder","Open Finder"]].forEach(([label,goal],i)=>{
      examples[i].textContent=label;examples[i].dataset.goal=goal;
    });
    Array.from(examples).slice(3).forEach(b=>b.hidden=b.classList.contains("native-control")&&!state.live.native_agent);
    $("liveInstructions").hidden=false;
    $("liveInstructions").replaceChildren(item("strong","","One mission, one authorization"),item("p","","Start authorizes supported tasks, including several queued destinations and app actions. Routine AI plans "+(state.live?.auto_plan?"run automatically":"require one review")+". "+(state.live.native_agent?"Longer in-app workflows can switch and return to named apps using Accessibility. ":"")+(state.live.personal_whatsapp?"Dictated WhatsApp sends act through the linked personal account. ":"Run python -m neuroos link-chat whatsapp for WhatsApp sends. ")+"AI-composed messages require one review."));
    $("step").hidden=true;$("auto").hidden=true;
    $("stop").parentElement.classList.add("live-controls");
    $("safetyCopy").textContent="Separate tasks with “then open” and quote messages containing commands. Instagram and Snapchat require linked chats. Other apps can use linked Shortcuts. Stop prevents further actions. Check unconfirmed sends before repeating.";
    $("reset").textContent="Clear session & chat";
    return;
  }
  $("modePill").textContent="● Real macOS";
  $("modePill").classList.add("mode-live");
  $("introDescription").textContent="Supervised real desktop control. Review each proposed physical input before it is sent.";
  $("previewDescription").textContent="Most recent captured screen (not a continuously streaming feed)";
  $("displayMode").textContent="Real input · explicit approval";
  $("completedLabel").textContent="Reported desktop completions";
  $("goal").value="move to Settings";
  $("goal").placeholder="Enter a visual command or AI goal";
  $("examples").hidden=true;
  $("liveInstructions").hidden=false;
  $("step").hidden=true;
  $("auto").hidden=true;
  $("stop").parentElement.classList.add("live-controls");
  $("safetyCopy").textContent="Per-action approval, foreground-app checks and fresh screen validation. Close confidential windows. Stop prevents new input; already-dispatched input cannot be undone.";
  $("reset").textContent="Clear preview / reset";
}
function controls() {
  const live=current?.live;
  const active=current?.status==="running"||current?.status==="awaiting_approval"||Boolean(live?.busy);
  $("start").disabled=busy||active||voice.active;
  $("goal").disabled=active||busy||voice.active;
  $("voiceMic").disabled=!voice.supported||!current||(!voice.active&&(active||busy));
  $("voiceAuto").disabled=active||busy||voice.active;
  $("step").disabled=busy||!active||runningAuto;
  $("auto").disabled=busy||!active;
  $("auto").textContent=runningAuto?"Pause":"Auto-run";
  $("stop").disabled=!active||Boolean(live?.cancel_requested);
  $("reset").disabled=busy||Boolean(live?.busy)||voice.active;
  $("approve").disabled=busy||Boolean(live?.busy)||!live?.approval_id;
  $("deny").disabled=$("approve").disabled;
  $("planRun").disabled=busy||Boolean(live?.busy)||!current?.pending_plan;
  $("planDecline").disabled=$("planRun").disabled;
  document.querySelectorAll(".sample").forEach(b=>b.disabled=active||busy||voice.active);
}
function drawBoxes() {
  $("boxes").replaceChildren();
  if(!$("overlay").checked||!current?.image_size||current.live&&!current.live.preview_available)return;
  const [w,h]=current.image_size;
  current.elements.forEach((element,index)=>{
    const box=item("div","targetbox"+(element.id===current.pending?.target?" proposed":""));
    const [x,y,ew,eh]=element.bbox;
    Object.assign(box.style,{left:x/w*100+"%",top:y/h*100+"%",width:ew/w*100+"%",height:eh/h*100+"%"});
    box.append(item("span","",index+1)); $("boxes").append(box);
  });
}
function renderLive(state) {
  const live=state.live;
  if(!live)return;
  $("countdown").hidden=!live.busy;
  if(live.automatic){
    $("countdownNumber").textContent="…";
    $("countdownText").textContent=live.cancel_requested?"Stopping before the next action or discarding the reply.":state.intent==="answer"?"Thinking locally with your selected AI model…":"Executing the authorized desktop task.";
    $("intentBadge").hidden=!state.intent;
    $("intentBadge").textContent=state.intent==="answer"?"Conversation":"Desktop task";
    $("intentBadge").classList.toggle("answer",state.intent==="answer");
    $("approval").hidden=true;
    const pending=state.pending_plan;
    $("planCard").hidden=!pending;
    if(pending){
      $("planSummary").textContent=pending.plan.summary;
      if($("planSteps").dataset.planId!==pending.id){
        $("planSteps").dataset.planId=pending.id;
        $("planSteps").replaceChildren(...pending.plan.steps.map((step,i)=>{
          const block=item("div","plan-step");
          block.append(item("strong","",(i+1)+". "+step.tool.replaceAll("_"," ")),
                       item("p","",step.target));
          if(step.content)block.append(item("pre","",step.content));
          return block;
        }));
      }
      $("planRemaining").hidden=!pending.plan.remaining.length;
      $("planRemaining").textContent=pending.plan.remaining.length?"Not included: "+pending.plan.remaining.join(" · "):"";
    }
    const result=state.mission_result;
    $("missionResult").hidden=!result;
    if(result){
      $("resultHeading").textContent=result.intent==="answer"?"Floki response":"Mission result";
      $("resultSummary").textContent=result.summary;
      $("resultText").classList.toggle("answer-text",result.intent==="answer");
      $("readAloud").hidden=!canSpeak||!responseSpeech(result);
      const files=$("artifactList");
      files.hidden=!result.artifacts?.length;
      files.replaceChildren(...(result.artifacts||[]).map((artifact,i)=>{
        const line=item("div","launch-outcome");
        const label=item("span","",artifact.name);
        const link=item("a","artifact-download","Download");
        link.href="/api/artifact?id="+encodeURIComponent(state.id)+"&index="+i;
        link.download=artifact.name;
        line.append(label,link);
        return line;
      }));
      const list=$("launchOutcomes");
      list.hidden=!result.outcomes?.length;
      list.replaceChildren(...(result.outcomes||[]).map(outcome=>{
        const row=item("div","launch-outcome");
        row.append(item("span","",outcome.target),item("span","outcome "+(["unconfirmed","not run"].includes(outcome.status)?"failed":"success"),outcome.status));
        return row;
      }));
      $("resultText").hidden=!result.text;$("resultText").textContent=result.text||"";
      $("resultPath").hidden=!result.path;$("resultPath").textContent=result.path||"";
      $("resultDetail").hidden=!result.detail;$("resultDetail").textContent=result.detail||"";
    }
    const prior=(state.conversation||[]).filter(turn=>turn.id!==state.id).slice().reverse();
    $("conversationCard").hidden=prior.length===0;
    const signature=JSON.stringify(prior.map(t=>t.id));
    if($("conversation").dataset.signature!==signature){
      $("conversation").dataset.signature=signature;
      $("conversation").replaceChildren(...prior.map(turn=>{
        const block=item("div","chat-turn");
        block.append(item("p","chat-label","You"),item("p","chat-question",turn.question),
                     item("p","chat-label","Floki"),item("p","chat-reply",turn.reply));return block;
      }));
    }
    if(result&&!live.busy&&state.id===voiceRunId&&state.id!==spokenRunId){
      spokenRunId=state.id;
      if($("speakReplies").checked&&state.status!=="stopped")speakText(responseSpeech(result));
    }
    $("notice").hidden=!live.notice;$("notice").textContent=live.notice||"";
    return;
  }
  if(live.busy){
    $("countdownNumber").textContent=live.countdown>0?live.countdown+"s":"…";
    $("countdownText").textContent=live.cancel_requested?"Stopping after any in-progress input.":live.countdown>0?
      (live.phase==="capture"?"Switch to your target app now.":"Return to the exact approved app and screen now."):"Observing and processing. Wait for a new proposal.";
  }
  $("approval").hidden=state.status!=="awaiting_approval"||!state.pending;
  if(state.pending){
    $("approvalKind").textContent=state.pending.kind;
    $("approvalApp").textContent=state.foreground_app||"Unknown";
    $("approvalDetails").textContent=state.pending.visible_label||state.pending.text||state.pending.key||state.pending.target||"No input text";
    $("approvalReason").textContent=state.pending.reason||"Inspect the proposed action";
  }
  $("notice").hidden=!live.notice;
  $("notice").textContent=live.notice||"";
}
function render(state) {
  const unchanged=state.live && current?.live && state.live.preview_revision===lastRevision;
  current=state; configure(state);
  $("status").textContent=state.live?.busy?(state.live.automatic?(state.intent==="answer"?"Thinking":"Executing automatically"):"Processing"):(state.intent==="answer"&&state.status==="completed"?"Answered":statusLabels[state.status]||state.status);
  $("status").className="status "+(state.live?.busy?"running":state.status);
  if(unchanged){renderLive(state);controls();return;}
  $("steps").replaceChildren(document.createTextNode(state.steps+" "),item("small","", "/ "+state.max_steps));
  $("targets").textContent=state.elements.length;
  $("latency").textContent=state.perception_ms+" ms";
  $("completed").textContent=state.live?.automatic?(state.memory.desktop_statuses?.completed||0)+(state.memory.desktop_statuses?.reported_done||0):state.memory.statuses[state.live?"reported_done":"completed"]||0;
  $("planner").textContent=state.planner;
  $("elementCount").textContent=state.elements.length+" detected";
  $("resolution").textContent=state.image_size?.join(" × ")||"—";
  const available=state.live?state.live.preview_available:Boolean(state.image_size);
  $("emptyPreview").hidden=available;
  $("screen").hidden=!available;
  if(available && (!state.live||state.live.preview_revision!==lastRevision)){
    $("screen").src="/api/screen?frame="+(++frame);
    if(state.image_size)$("screenFrame").style.aspectRatio=state.image_size[0]+" / "+state.image_size[1];
  }else if(!available){
    $("screen").removeAttribute("src");
  }
  lastRevision=state.live?.preview_revision;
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
  renderLive(state);controls();
}
async function command(path,data={},fromVoice=false) {
  if(busy||voice.active)return;
  if(path==="start"||path==="reset") {
    stopSpeech();
    $("speechNotice").hidden=true;
    voiceRunId=null;
  }
  busy=true; requestSeq++; showError(""); controls();
  try{
    const r=await fetch("/api/"+path,{method:"POST",headers:{"Content-Type":"application/json","X-NeuroOS-Token":token},body:JSON.stringify(data)});
    const answer=await r.json();
    if(!r.ok)throw Error(answer.error||"Request failed");
    if(path==="start"&&fromVoice)voiceRunId=answer.id;
    render(answer);
  }catch(err){showError(err.message);runningAuto=false;if(fromVoice&&$("speakReplies").checked)speakText(err.message);}
  finally{busy=false;controls();}
}
async function autoLoop(epoch){
  if(epoch!==generation||!runningAuto||current?.status!=="running")return;
  await command("step");
  if(epoch===generation&&runningAuto&&current?.status==="running")setTimeout(()=>autoLoop(epoch),550);
}
async function poll(){
  if(polling||busy)return;
  polling=true;const seq=requestSeq;
  try{
    const r=await fetch("/api/state",{cache:"no-store"});
    if(!r.ok)throw Error("State request failed");
    const state=await r.json();
    if(seq===requestSeq&&!busy)render(state);
  }catch(err){showError(err.message);}
  finally{polling=false;}
}
function disableWake(message) {
  $("wakeMode").checked=false;
  wakeSession=false;
  wakeFollowUp=false;
  if(voice.active)voice.cancel(message||"Voice input stopped.");
}
function rearmWake() {
  if(!$("wakeMode").checked || document.hidden || !current?.live?.automatic || voice.active || busy || utterance || Date.now()<wakeRetryAt || current?.live?.busy || current?.status==="running" || current?.status==="awaiting_approval")return;
  previousGoal=$("goal").value;
  wakeSession=true;
  wakeFollowUp=false;
  voice.start({lang:"en-IN",execute:Boolean($("voiceAuto").checked)});
}
$("wakeMode").addEventListener("change",()=>{
  if($("wakeMode").checked) { wakeRetryAt=0; stopSpeech(); rearmWake(); }
  else disableWake();
});
setInterval(rearmWake,750);
$("finishVoice").addEventListener("click",()=>voice.endCommand());
$("voiceMic").addEventListener("click",()=>{
  if(voice.active) { disableWake(); return; }
  $("wakeMode").checked=false;wakeSession=false;
  if($("voiceMic").disabled) return;
  stopSpeech();
  previousGoal=$("goal").value;
  showError("");
  voice.start({lang:"en-IN",continuous:$("longVoice").checked,execute:Boolean(current?.live?.automatic && $("voiceAuto").checked)});
});
window.addEventListener("pagehide",()=>{disableWake();stopSpeech();});
document.addEventListener("visibilitychange",()=>{if(document.hidden)disableWake("Listening stopped because the dashboard was hidden.");});
$("start").addEventListener("click",()=>{
  const goal=$("goal").value;
  command("start",{goal},Boolean(lastDictatedText&&lastDictatedText===goal));
  lastDictatedText="";
});
$("goal").addEventListener("keydown",event=>{
  if(event.key==="Enter"&&!event.shiftKey&&current?.live?.automatic&&!$("start").disabled){event.preventDefault();$("start").click();}
});
$("readAloud").addEventListener("click",()=>{
  if(utterance){stopSpeech();return;}
  if(current?.mission_result)speakText(responseSpeech(current.mission_result));
});
$("speakReplies").addEventListener("change",()=>{if(!$("speakReplies").checked)stopSpeech();});
$("step").addEventListener("click",()=>command("step"));
$("auto").addEventListener("click",()=>{runningAuto=!runningAuto;generation++;controls();if(runningAuto)autoLoop(generation);});
$("stop").addEventListener("click",async()=>{disableWake();runningAuto=false;generation++;controls();while(busy)await new Promise(r=>setTimeout(r,30));await command("stop");});
$("reset").addEventListener("click",()=>{disableWake();runningAuto=false;generation++;lastDictatedText="";command("reset");});
$("planRun").addEventListener("click",()=>{if(current?.pending_plan)command("approve_plan",{id:current.pending_plan.id,allowed:true});});
$("planDecline").addEventListener("click",()=>{if(current?.pending_plan)command("approve_plan",{id:current.pending_plan.id,allowed:false});});
$("approve").addEventListener("click",()=>command("approve",{approval_id:current.live.approval_id,allowed:true}));
$("deny").addEventListener("click",()=>command("approve",{approval_id:current.live.approval_id,allowed:false}));
$("overlay").addEventListener("change",drawBoxes);
document.querySelectorAll(".sample").forEach(b=>b.addEventListener("click",()=>{lastDictatedText="";$("goal").value=b.dataset.goal;}));
poll().then(()=>{if(current?.live)setInterval(poll,500);});
