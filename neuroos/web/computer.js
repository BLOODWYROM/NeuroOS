"use strict";
window.flokiComputer = request => {
  const $ = id => document.getElementById("computer-"+id);
  const screen=$("screen"), panel=$("panel"), take=$("take"), expand=$("expand");
  const status = text => { $("status").textContent=text; };
  const bytes = encoded => Uint8Array.from(atob(encoded),c=>c.charCodeAt(0));
  let current=null;
  function reset(){
    if(current){
      clearTimeout(current.timer);
      clearTimeout(current.typing);
      if(current.url)URL.revokeObjectURL(current.url);
    }
    if(document.fullscreenElement===panel)document.exitFullscreen().catch(()=>{});
    current=null;
    panel.hidden=screen.hidden=$("input").hidden=take.hidden=expand.hidden=true;
    screen.removeAttribute("src");screen.classList.remove("interactive");
    $("file").value=$("name").value=$("text").value=$("info").textContent="";
    status("");
  }
  function schedule(s){
    clearTimeout(s.timer);
    s.timer=setTimeout(()=>{
      if(s!==current)return;
      if(s.draft||document.hidden||$("panel").getClientRects().length===0||s.pointer){schedule(s);return;}
      run(s,"view");
    },1250);
  }
  async function display(s,frame){
    if(s.revision!==frame.revision){
      const url=URL.createObjectURL(new Blob([bytes(frame.png)],{type:"image/png"}));
      const image=new Image();image.src=url;
      try{await image.decode();}catch(e){URL.revokeObjectURL(url);throw e;}
      if(s!==current){URL.revokeObjectURL(url);return;}
      if(s.url)URL.revokeObjectURL(s.url);
      screen.src=url;s.url=url;s.revision=frame.revision;
    }
    screen.hidden=false;expand.hidden=!document.fullscreenEnabled;
    $("info").textContent=Math.floor(frame.seconds/60)+"m "+frame.seconds%60+"s left · "+frame.actions+"/600 inputs";
    if(frame.control)s.control=frame.control;
    $("input").hidden=!s.control;take.hidden=!!s.control||s.state!=="paused";
    screen.classList.toggle("interactive",!!s.control);
    if(!s.notice)status(s.control?"You have control. Click or drag, scroll, or focus the desktop to send keys.":s.state==="paused"?"Paused. Take control to interact.":"Watching Floki. Pause to take control.");
  }
  async function run(s,action,command){
    if(!s||s!==current)return false;
    if(s.busy){
      if(s.polling&&action==="input"&&!s.pending){
        const seen=s.revision;
        await new Promise(resolve=>{s.pending=resolve;});
        if(current!==s||!s.control||s.revision!==seen){
          if(current===s)status("The screen changed. Input was not sent.");
          return false;
        }
        return run(s,action,command);
      }
      if(action!=="view")status("Wait for the current frame. Input was not sent.");
      return false;
    }
    s.busy=true;s.polling=action==="view";clearTimeout(s.timer);
    if(action!=="view"){s.notice=false;status(action==="take"?"Connecting to the isolated desktop…":"Sending input…");}
    try{
      const send=data=>request("jobs/"+s.id+"/computer",data);
      const frame=await send(command?{action,command,control:s.control,revision:s.revision}:{action});
      if(s!==current)return false;
      if(frame.file){
        const url=URL.createObjectURL(new Blob([bytes(frame.file)],{type:"application/octet-stream"}));
        const a=document.createElement("a");a.href=url;a.download=command.name;a.click();
        setTimeout(()=>URL.revokeObjectURL(url),5000);
        const next=await send({action:"view"});
        if(s!==current)return false;
        await display(s,next);
      }else await display(s,frame);
      if(s===current&&command?.action==="put"){s.notice=true;status("Upload verified in /workspace.");}
      return true;
    }catch(error){
      if(s!==current)return false;
      s.notice=true;status(error.message);
      if(action==="view"||/control again|no active desktop/i.test(error.message)){
        s.control=null;s.revision=null;screen.hidden=$("input").hidden=expand.hidden=true;
        take.hidden=s.state!=="paused";
      }
      return false;
    }finally{
      s.busy=false;s.polling=false;
      const pending=s.pending;s.pending=null;
      if(pending)pending();
      if(s===current&&(s.revision||s.state!=="paused"))schedule(s);
    }
  }
  function input(command){
    const s=current;
    if(!s?.control||!s.revision)return Promise.resolve(false);
    return run(s,"input",command);
  }
  function update(job,caps){
    if(!job.computer_mode||!caps.computer||!["paused","running","awaiting_approval","pause_requested","queued"].includes(job.status)){
      if(current)reset();
      return;
    }
    if(current?.id===job.id&&current.state===job.status)return;
    reset();
    current={id:job.id,state:job.status};
    panel.hidden=false;take.hidden=job.status!=="paused";
    if(!take.hidden&&!job.events.some(e=>e.kind==="desktop")){
      status("Take control to start your private desktop.");
    }else run(current,"view");
  }
  take.onclick=()=>run(current,"take");
  expand.onclick=async()=>{
    try{if(document.fullscreenElement)await document.exitFullscreen();else await panel.requestFullscreen();}
    catch{status("Full screen unavailable in this browser.");}
  };
  document.addEventListener("fullscreenchange",()=>{expand.textContent=document.fullscreenElement===panel?"Exit full screen":"Full screen";});
  panel.querySelectorAll("[data-launch]").forEach(button=>button.onclick=()=>input({action:"launch",app:button.dataset.launch}));
  panel.querySelectorAll("[data-key]").forEach(button=>button.onclick=()=>input({action:"key",key:button.dataset.key}));
  $("send").onclick=async()=>{
    const text=$("text").value,s=current;
    if(await input({action:"type",text})&&s===current&&$("text").value===text)$("text").value="";
  };
  $("upload").onclick=()=>{
    const file=$("file").files[0],s=current;
    if(!file||!file.size||file.size>500000)return status("Choose a file between 1 and 500000 bytes.");
    const reader=new FileReader();
    reader.onload=()=>{if(current===s)input({action:"put",name:file.name,file:reader.result.split(",")[1]});};
    reader.onerror=()=>status("Could not read the selected file.");
    reader.readAsDataURL(file);
  };
  $("download").onclick=()=>input({action:"read",name:$("name").value});
  function point(e){
    const r=screen.getBoundingClientRect();
    return {x:Math.min(1119,Math.max(0,Math.floor((e.clientX-r.left)*1120/r.width))),
            y:Math.min(699,Math.max(0,Math.floor((e.clientY-r.top)*700/r.height)))};
  }
  screen.oncontextmenu=e=>{if(current?.control)e.preventDefault();};
  screen.onpointerdown=e=>{
    if(!current?.control||!e.isPrimary)return;
    e.preventDefault();screen.focus({preventScroll:true});
    if(current.busy&&!current.polling)return status("Frame updating. Click again.");
    if(current.draft)return status("Finish typing before moving focus.");
    screen.setPointerCapture(e.pointerId);
    current.pointer={...point(e),button:e.button+1,revision:current.revision};
  };
  screen.onpointercancel=()=>{if(current)current.pointer=null;};
  screen.onpointerup=e=>{
    if(!current?.pointer||!e.isPrimary)return;
    const {x,y,button,revision}=current.pointer,end=point(e);current.pointer=null;
    if(current.revision!==revision)return status("Screen changed. Click again.");
    if(Math.hypot(x-end.x,y-end.y)>4)input({action:"drag",x,y,end_x:end.x,end_y:end.y});
    else input({action:"click",x,y,button,count:e.shiftKey?2:1});
  };
  screen.onwheel=e=>{
    if(!current?.control||!e.deltaY)return;
    e.preventDefault();input({action:"scroll",...point(e),steps:Math.sign(e.deltaY)*3});
  };
  const keys={Enter:"Return",Backspace:"BackSpace",ArrowLeft:"Left",ArrowRight:"Right",
    ArrowUp:"Up",ArrowDown:"Down",PageUp:"Prior",PageDown:"Next"," ":"space"};
  async function flush(s){
    clearTimeout(s.typing);
    if(current!==s||!s.draft)return true;
    const text=s.draft;s.draft="";
    if(s.revision!==s.typedOn||!await input({action:"type",text})){
      if(current===s){
        if(!$("text").value)$("text").value=text;
        status("Typing unconfirmed. Check the screen before continuing.");
      }
      return false;
    }
    return current===s;
  }
  screen.onkeydown=async e=>{
    if(!current?.control||e.metaKey||["Shift","Alt","Control","Tab","Escape"].includes(e.key))return;
    e.preventDefault();
    if(e.repeat)return;
    const s=current;
    if(!e.altKey&&!e.ctrlKey&&e.key.length===1){
      if(!s.draft)s.typedOn=s.revision;
      s.draft=(s.draft||"")+e.key;
      clearTimeout(s.typing);
      if(s.draft.length>=500)await flush(s);
      else s.typing=setTimeout(()=>flush(s),220);
    }else if(await flush(s)&&current===s)input({action:"key",key:(e.ctrlKey?"ctrl+":"")+(e.altKey?"alt+":"")+(e.shiftKey?"shift+":"")+(keys[e.key]||e.key)});
  };
  return {reset,update};
};
