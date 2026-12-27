"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const token = document.querySelector('meta[name="neuroos-token"]').content;
  const active = new Set(["queued", "running", "cancel_requested", "awaiting_approval","pause_requested","paused"]);
  const labels = {paused:"Paused · user control",pause_requested:"Pausing at safe boundary",queued:"Queued",running:"Working",cancel_requested:"Cancelling",awaiting_approval:"Approval needed",answered:"Answered",delivered:"Tool outputs verified",reported_done:"Reported, not verified",failed:"Failed",blocked:"Blocked",cancelled:"Cancelled",interrupted:"Interrupted"};
  let jobs = [], selected = null, revision = 0, refreshing = false, sending = false, rendered = "", previewUrl = null, browserUrl = null, browserKey = "", browserDisplayedKey = "", parentId=null, stream=null, capabilities={}, componentKey="";
  function node(tag, value, className) {
    const result = document.createElement(tag);
    if (value !== undefined) result.textContent = value;
    if (className) result.className = className;
    return result;
  }
  function error(message) { $("work-error").hidden = !message; $("work-error").textContent = message || ""; }
  async function request(path, data) {
    const options = {headers:{"X-NeuroOS-Token":token}};
    if (data !== undefined) {
      options.method = "POST"; options.headers["Content-Type"] = "application/json"; options.body = JSON.stringify(data);
    }
    const response = await fetch("/api/work/" + path, options);
    const result = await response.json();
    if (!response.ok) throw Error(result.error || "Request failed");
    return result;
  }
  let matches=null, searchTimer, searchVersion=0;
  async function findHistory(){
    const version=++searchVersion;
    const query=$("job-search").value.trim(),project_id=$("project-filter").value||null;
    if(!query&&!project_id&&!$("history-filter").value){matches=null;renderList();return;}
    try{
      const result=await request("history",{query,project_id});
      if(version===searchVersion){matches=result.jobs;renderList();}
    }catch(err){if(version===searchVersion)error(err.message);}
  }
  function summarizeOptions(){
    const list=[];
    for(const [id,label] of [["allow-memory","Memory"],["allow-mcp","MCP"],["allow-connector","GitHub"],
      ["approve-writes","Review writes"],["direct-chat","Chat only"],["include-repo","Source snapshot"],
      ["connected-write","Provider writes"],["external-allowed","Cloud model"]]){
      if($(id).checked)list.push(label);
    }
    for(const id of ["connected-select","skill-select","agent-select","project-select"]){
      if($(id).value)list.push($(id).selectedOptions[0].textContent);
    }
    if($("attachments").files.length)list.push($("attachments").files.length+" attached");
    if(!["auto","none"].includes($("output-check").value))list.push($("output-check").selectedOptions[0].textContent);
    $("option-summary").textContent=list.join(" · ")||"Ctrl / ⌘ + Enter to run";
  }
  $("work-form").addEventListener("change",summarizeOptions);
  $("objective").onkeydown=e=>{
    if(e.key==="Enter"&&(e.ctrlKey||e.metaKey)&&!e.isComposing){
      e.preventDefault();$("work-form").requestSubmit();
    }
  };
  summarizeOptions();
  const computer=window.flokiComputer(request);
  let privateEpoch=0, privateBusy=false;
  function discardPrivate(){
    privateEpoch++;
    $("private-include").checked=false;
    $("private-text").value="";
    $("private-preview").hidden=$("private-attached").hidden=true;
  }
  async function privateCommand(action){
    if(privateBusy)return;
    const origin=$("private-origin").value;
    if(!origin)return;
    if(action==="forget"&&!confirm("Delete this dedicated local Chromium profile for "+origin+"? This removes its saved sign-in and history. Existing job attachments will remain."))return;
    if(["review","forget"].includes(action))discardPrivate();
    const epoch=privateEpoch;
    privateBusy=true;
    $("private-origin").disabled=true;
    $("private-status").textContent="Checking profile…";
    try{
      const result=await request("private-browser",{origin,action,...(action==="forget"?{confirm:true}:{})});
      $("private-status").textContent=result.open?"Browser open · sign in or select page text there.":result.saved?"Profile saved · site sign-in may expire.":"No saved profile";
      if(epoch===privateEpoch && result.text){
        $("private-text").value=result.text;
        $("private-preview").hidden=false;
      }
    }catch(e){$("private-status").textContent=e.message;}
    finally{privateBusy=false;$("private-origin").disabled=false;}
  }
  for(const action of ["open","review","close","forget"])$("private-"+action).onclick=()=>privateCommand(action);
  $("private-clear").onclick=discardPrivate;
  $("private-text").oninput=()=>{$("private-include").checked=false;$("private-attached").hidden=true;};
  $("private-include").onchange=()=>{$("private-attached").hidden=!$("private-include").checked;};
  $("private-origin").onchange=()=>{discardPrivate();privateCommand("status");};
  function resetAccess(){
    discardPrivate();
    $("computer-mode").value="";
    for(const id of ["allow-network","deep-research","include-repo","new-project","continue-source",
      "allow-connector","allow-mcp","allow-memory","external-allowed","connected-write"])$(id).checked=false;
    $("connected-select").value="";$("connected-write-option").hidden=true;
    $("reuse-options").hidden=true;$("reuse-files").replaceChildren();
    $("output-check").disabled=false;$("output-check").value="auto";$("direct-chat").checked=false;
    summarizeOptions();
  }
  function followUp(j){
    resetAccess();
    parentId=j.id;
    $("agent-select").value=j.agent_id||"";$("agent-select").disabled=true;
    $("project-select").value=j.project_id||"";$("project-select").disabled=true;
    $("continuation").textContent="Continuing: "+j.goal.slice(0,100);$("continuation").hidden=false;
    const files=j.artifacts.filter(f=>f.bytes<=750000&&/\.(pdf|docx|xlsx|pptx|png|txt|md|csv|json|py|js|ts|html|css|yaml|sql|xml)$/i.test(f.name));
    $("reuse-options").hidden=j.status==="interrupted"||(!j.repository&&!files.length);
    $("continue-source-label").hidden=!j.repository;
    for(const file of files){
      const label=node("label"),box=node("input");box.type="checkbox";box.value=file.name;box.dataset.sha=file.sha256;
      label.append(box,document.createTextNode(" "+file.name));
      $("reuse-files").append(label);
    }
    summarizeOptions();$("objective").focus();
  }
  let draft = null, refreshPending = false;
  function select(id) {
    draft = null;
    computer.reset();
    resetAccess();
    $("writing-editor").hidden=true;$("writing-editor").reset();
    if(stream){stream.abort();stream=null;}
    parentId=null;$("continuation").hidden=true;$("agent-select").disabled=false;$("project-select").disabled=false;
    selected = id; revision++; rendered="";componentKey=""; $("file-preview").hidden = true;
    if(previewUrl){URL.revokeObjectURL(previewUrl);previewUrl=null;}
    if(browserUrl){URL.revokeObjectURL(browserUrl);browserUrl=null;}
    browserKey="";browserDisplayedKey="";$("browser-image").onclick=null;$("browser-preview").hidden=true;$("browser-control").hidden=true;$("source-panel").hidden=true;
    $("job-actions").replaceChildren();$("structured-response").replaceChildren();
    if (!id) {
      $("job-detail").replaceChildren(node("h2","What would you like to accomplish?"),node("p","Ask a question, calculate a result, or create a document, spreadsheet, presentation or code file."));
      $("work-artifacts").replaceChildren(node("p","Created files appear here.","muted"));
      $("work-events").replaceChildren(node("p","No active objective.","muted"));
      $("objective").focus();
    } else {
      $("job-detail").replaceChildren(node("p","Loading objective…"));
    }
    renderList();
    requestRefresh();if(id)watch(id);
  }
  function renderList() {
    const mode=$("history-filter").value;
    const visible=(matches||jobs).filter(j=>{
      if(mode==="active")return active.has(j.status);
      if(mode==="awaiting_approval")return j.status===mode;
      if(mode==="paused")return ["paused","interrupted"].includes(j.status);
      if(mode==="problems")return ["blocked","failed"].includes(j.status);
      return true;
    });
    const buttons = visible.map(j=>{
      const button = node("button", j.goal.length > 90 ? j.goal.slice(0,87)+"…" : j.goal, "job-item");
      button.setAttribute("aria-current", String(j.id===selected));
      button.append(node("small",labels[j.status] || j.status));
      button.addEventListener("click",()=>select(j.id)); return button;
    });
    $("job-list").replaceChildren(...buttons);
    if (!buttons.length) $("job-list").append(node("p","No matching objectives.","muted"));
  }
  function action(label, path, data={}) {
    const button=node("button",label);
    button.addEventListener("click",async()=>{
      if (sending) return;
      sending=true;button.disabled=true;error("");
      try { await request(path,data); }
      catch(e){error(e.message);}
      finally{sending=false;button.disabled=false;refresh();}
    });
    return button;
  }
  async function getFile(id, file, preview) {
    if(preview&&/\.html$/i.test(file.name)){
      // The artifact can become visible before the worker commits its receipt.
      // Always ask for a validated schema. Never execute file HTML in the UI.
      const result=await request("jobs/"+id+"/files/"+encodeURIComponent(file.name)+"/preview");
      if(selected!==id)return;
      if(result.kind!=="source"){
        $("file-image").hidden=true;$("file-text").hidden=true;
        $("artifact-editor").replaceChildren(node("h3",result.title));
        const target=node("div");$("artifact-editor").append(target);
        window.renderFlokiComponents(target,result.components);
        $("file-preview").hidden=false;
        return;
      }
    }
    if(preview)$("artifact-editor").replaceChildren();
    if(preview&&/\.(pdf|docx|xlsx|pptx)$/i.test(file.name)){
      const result=await request("jobs/"+id+"/files/"+encodeURIComponent(file.name)+"/preview");
      if(selected!==id)return;
      $("file-image").hidden=true;$("file-text").hidden=false;$("file-text").textContent=result.text;$("file-preview").hidden=false;
      if(!/\.pdf$/i.test(file.name)&&!active.has(jobs.find(j=>j.id===id)?.status)){
        const edit=node("button","Edit Office revision");
        edit.onclick=()=>officeEditor(id,file).catch(e=>error(e.message));
        $("artifact-editor").append(edit);
      }
      return;
    }
    const response = await fetch("/api/work/jobs/"+id+"/files/"+encodeURIComponent(file.name), {headers:{"X-NeuroOS-Token":token}});
    if (!response.ok) throw Error("Artifact is unavailable");
    const blob = await response.blob();
    if (preview) {
      if (selected !== id) return;
      const isImage = /\.png$/i.test(file.name);
      if(previewUrl){URL.revokeObjectURL(previewUrl);previewUrl=null;}
      $("file-image").hidden=!isImage;$("file-text").hidden=isImage;
      if(isImage){previewUrl=URL.createObjectURL(new Blob([blob],{type:"image/png"}));$("file-image").src=previewUrl;}
      else {
        const value=await blob.text();$("file-text").textContent=value.slice(0,24000);
        if(value.length<=150000&&!active.has(jobs.find(j=>j.id===id)?.status)){
          const edit=node("button","Edit new revision");edit.addEventListener("click",()=>{
            const area=node("textarea");area.value=value;area.rows=8;area.maxLength=150000;
            const save=node("button","Save revision");save.onclick=async()=>{if(sending)return;sending=true;try{const result=await request("jobs/"+id+"/revise",{name:file.name,expected_sha:file.sha256,content:area.value});error("");$("artifact-editor").replaceChildren(node("p","Saved "+result.name));refresh();}catch(e){error(e.message);}finally{sending=false;}};
            $("artifact-editor").replaceChildren(area,save);
          });$("artifact-editor").append(edit);
        }
      }
      $("file-preview").hidden=false;
    } else {
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");a.href=url;a.download=file.name;a.click();
      setTimeout(()=>URL.revokeObjectURL(url),1000);
    }
  }
  async function officeEditor(id,file){
    const data=await request("jobs/"+id+"/files/"+encodeURIComponent(file.name)+"/editor");
    if(selected!==id)return;
    const container=$("artifact-editor"),changes=new Map(),invalid=new Set(),limit=data.format===".xlsx"?24:8;
    const heading=node("h3","Edit "+file.name),message=node("p","Edits save a verified new revision. Original remains unchanged.","muted");
    const groups=[...new Set(data.fields.map(f=>f.group))],group=node("select");
    for(const label of groups){const option=node("option",label);option.value=label;group.append(option);}
    const items=node("div",undefined,"office-fields"),footer=node("div",undefined,"office-pagination");
    let page=0;
    const save=node("button","Save Office revision");save.disabled=true;
    function record(field,value){
      if(Object.is(value,field.value))changes.delete(field.id);else changes.set(field.id,value);
      invalid.delete(field.id);save.disabled=changes.size===0||changes.size>100||invalid.size>0;
      save.textContent=changes.size?"Save "+changes.size+" changed field(s)":"Save Office revision";
    }
    function render(){
      const fields=data.fields.filter(f=>f.group===group.value),total=Math.max(1,Math.ceil(fields.length/limit));
      page=Math.max(0,Math.min(page,total-1));items.replaceChildren();invalid.clear();save.disabled=changes.size===0||changes.size>100;
      for(const field of fields.slice(page*limit,(page+1)*limit)){
        const row=node("label",field.label,"office-field"),value=changes.has(field.id)?changes.get(field.id):field.value;
        if(data.format!==".xlsx"){
          const area=node("textarea");area.rows=3;area.maxLength=6000;area.value=value||"";
          area.addEventListener("input",()=>record(field,area.value));row.append(area);
        }else{
          const type=node("select"),input=node("input");
          for(const name of ["Text","Number","Boolean","Blank"]){const o=node("option",name);o.value=name;type.append(o);}
          type.value=value===null?"Blank":typeof value==="number"?"Number":typeof value==="boolean"?"Boolean":"Text";
          input.value=value===null?"":String(value);input.maxLength=2000;input.disabled=type.value==="Blank";
          const apply=()=>{
            input.disabled=type.value==="Blank";
            if(type.value==="Blank")record(field,null);
            else if(type.value==="Number"){
              const n=Number(input.value);
              if(!input.value.trim()||!Number.isFinite(n)||Math.abs(n)>1e15){input.setCustomValidity("Enter a finite number (±10^15)");invalid.add(field.id);save.disabled=true;input.reportValidity();return;}
              record(field,n);
            }else if(type.value==="Boolean"){
              if(!["true","false"].includes(input.value.toLowerCase())){input.setCustomValidity("Enter true or false");invalid.add(field.id);save.disabled=true;input.reportValidity();return;}
              record(field,input.value.toLowerCase()==="true");
            }else record(field,input.value===""?null:input.value);
            input.setCustomValidity("");
          };
          type.addEventListener("change",apply);input.addEventListener("change",apply);row.append(type,input);
        }
        items.append(row);
      }
      const previous=node("button","Previous"),next=node("button","Next");
      previous.disabled=page===0;next.disabled=page+1===total;
      previous.onclick=()=>{page--;render();};next.onclick=()=>{page++;render();};
      footer.replaceChildren(previous,node("span",(page+1)+" / "+total),next);
    }
    group.onchange=()=>{page=0;render();};
    save.onclick=async()=>{
      if(sending||!changes.size||changes.size>100||invalid.size)return;
      sending=true;save.disabled=true;
      try{
        const result=await request("jobs/"+id+"/revise-office",{name:file.name,expected_sha:data.sha256,changes:[...changes].map(([id,value])=>({id,value}))});
        if(selected===id){container.replaceChildren(node("p","Saved "+result.name));refresh();}
      }catch(e){error(e.message);}finally{sending=false;save.disabled=false;}
    };
    container.replaceChildren(heading,message);
    if(data.format!==".xlsx")container.append(node("p","Changed text uses the existing paragraph or shape style; mixed inline formatting may be simplified.","muted"));
    if(data.truncated)container.append(node("p","Only the bounded editable fields shown are supported.","muted"));
    container.append(group,items,footer,save);render();
  }
  function requestRefresh(){
    if(refreshing)refreshPending=true;
    else refresh();
  }

  // Events and snapshots can arrive in either order. Only one generation owns the draft.
  function acceptText(event){
    if(draft && event.seq<=draft.seq)return false;
    if(event.kind==="stream_start"){
      draft={generation:event.generation,seq:event.seq,text:""};
    }else if(event.kind==="answer_delta" && draft && event.generation===draft.generation){
      draft.seq=event.seq;draft.text+=event.delta;
    }else return false;
    return true;
  }
  function paintDraft(){
    if(!draft?.text)return;
    const detail=$("job-detail");
    if(detail.querySelector(".response:not(.live-answer)"))return;
    let answer=detail.querySelector(".live-answer");
    if(!answer){
      answer=node("div","","response live-answer");
      detail.append(node("p","Streaming draft · not tool-verified","muted"),answer);
    }
    answer.textContent=draft.text;
  }
  async function watch(id){
    const controller=new AbortController();stream=controller;
    let cursor=0;
    while(!controller.signal.aborted&&selected===id){
      try{
        const r=await fetch("/api/work/jobs/"+id+"/events?since="+cursor,{headers:{"X-NeuroOS-Token":token},signal:controller.signal});
        if(!r.ok||!r.body)return;
        const reader=r.body.getReader(),decoder=new TextDecoder();let buffer="";
        while(true){
          const {value,done}=await reader.read();if(done)break;buffer+=decoder.decode(value,{stream:true});
          if(controller.signal.aborted || selected!==id)return;
          let split, paint=false, changed=false;
          while((split=buffer.indexOf("\n\n"))>=0){
            const packet=buffer.slice(0,split);buffer=buffer.slice(split+2);
            const line=packet.split("\n").find(s=>s.startsWith("data: "));
            if(!line)continue;
            const event=JSON.parse(line.slice(6));
            if(!Number.isSafeInteger(event.seq)||event.seq<=cursor)continue;
            cursor=event.seq;
            if(event.kind==="stream_start" || event.kind==="answer_delta"){
              if(acceptText(event))paint=true;
            }else if(event.kind!=="usage")changed=true;
          }
          if(paint)paintDraft();
          if(changed)requestRefresh();
        }
        if(!jobs.some(j=>j.id===id&&active.has(j.status)))return;
        await new Promise(resolve=>setTimeout(resolve,500));
      }catch(e){return;}
    }
  }
  function renderComponents(j){
    const entry=[...j.events].reverse().find(e=>e.kind==="components");
    const key=entry?j.id+":"+entry.seq:"";
    if(key===componentKey)return;componentKey=key;
    window.renderFlokiComponents($("structured-response"),entry?.components||[]);
  }
  function renderJob(j) {
    if(!active.has(j.status)){
      if(stream){stream.abort();stream=null;}
      draft=null;
    }
    computer.update(j,capabilities);
    const detail = $("job-detail");
    detail.replaceChildren(node("h2",j.goal),node("p",labels[j.status] || j.status,"job-status"),
      node("p",j.effort.replace("_"," ")+" · "+j.rounds+" model round(s)"+(j.model?" · "+j.model:""),"muted"));
    if(j.inputs?.length)detail.append(node("p","Attachments: "+j.inputs.map(x=>x.name).join(", "),"muted"));
    if(j.conversation?.length){
      const history=node("details");history.append(node("summary","Previous turns"));
      for(const turn of j.conversation){
        const link=node("button",turn.goal,"turn-link");link.onclick=()=>select(turn.id);
        history.append(link,node("p",turn.output,"response"));
      }
      detail.prepend(history);
    }
    const requirements=j.events.find(e=>e.kind==="requirements");
    if(requirements)detail.append(node("p","Required files · "+requirements.formats.join(", "),"muted"));
    const plan=[...j.events].reverse().find(e=>e.kind==="plan");
    if(plan){
      const list=node("ol",undefined,"task-plan");
      for(const step of plan.steps){
        const item=node("li",step.task);
        const refs=step.evidence.length?"Receipts "+step.evidence.join(", "):"Pending";
        item.append(node("small",refs+(step.after.length?" · after step "+step.after.join(", "):"")));
        list.append(item);
      }
      detail.append(node("h3","Task plan"),list);
    }
    renderComponents(j);
    if(j.repository)detail.append(node("p",(j.repository.commit==="new"?"New source project":"Repository snapshot · "+j.repository.commit.slice(0,12))+" · "+j.repository.files+" files · "+j.repository.excluded_count+" excluded","muted"));
    const usage=j.events.filter(e=>e.kind==="usage");$("usage-summary").textContent=usage.length?usage.reduce((n,e)=>n+(e.input_tokens||e.prompt_eval_count||0)+(e.output_tokens||e.eval_count||0),0)+" reported model tokens":"";
    if(j.output){
      detail.append(node("div",j.output,"response"));
      const speak=node("button","Read answer");speak.hidden=!(window.flokiSpeakAvailable?.());speak.addEventListener("click",()=>window.flokiSpeak?.(j.output));detail.append(speak);
    }else if(j.direct_chat && active.has(j.status)){
      j.events.forEach(acceptText);
      paintDraft();
    }
    const citations=[...j.events].reverse().find(e=>e.kind==="citations");
    $("source-panel").hidden=!citations;
    $("source-list").replaceChildren(...(citations?.sources||[]).map((source,i)=>{
      const item=node("div",undefined,"citation-item");
      const link=node("a",(i+1)+". "+source.title);
      const safe=new URL(source.url);if(safe.protocol==="https:"){link.href=safe.href;link.target="_blank";link.rel="noopener noreferrer";}
      item.append(link,node("p",source.claim),node("blockquote",source.quote),node("small","Retrieved "+new Date(source.retrieved_at).toLocaleString()+" · "+source.method));
      const assessment=citations.review?.sources.find(s=>s.source_id===source.id);
      if(assessment)item.append(node("p",assessment.assessment,"muted"));
      return item;
    }));
    if(citations?.review) {
      const {comparison,limitations}=citations.review;
      $("source-list").prepend(node("h3","Source comparison"),node("p",comparison),node("h3","Limitations"),node("p",limitations));
    }
    if(citations&&j.status==="delivered"){
      const download=node("button","Download cited report");
      download.onclick=async()=>{
        try{
          const r=await fetch("/api/work/jobs/"+j.id+"/report",{headers:{"X-NeuroOS-Token":token}});
          if(!r.ok)throw Error("Research report unavailable");
          const a=node("a");a.href=URL.createObjectURL(await r.blob());a.download="floki-research.txt";
          a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
        }catch(err){error(err.message);}
      };
      $("source-list").append(download);
    }
    const latest=[...j.events].reverse().find(e=>e.kind==="receipt"&&e.ok&&e.tool.startsWith("browser_")&&e.result?.artifact&&e.result?.url);
    if(latest&&browserKey!==latest.result.artifact.sha256){
      const key=latest.result.artifact.sha256;browserKey=key;browserDisplayedKey="";
      $("browser-url").textContent=latest.result.url;$("browser-preview").hidden=false;
      fetch("/api/work/jobs/"+j.id+"/files/"+encodeURIComponent(latest.result.artifact.name),{headers:{"X-NeuroOS-Token":token}})
        .then(r=>{if(!r.ok)throw Error("Browser image unavailable");return r.blob()})
        .then(blob=>{if(selected!==j.id||browserKey!==key)return;if(browserUrl)URL.revokeObjectURL(browserUrl);
          browserUrl=URL.createObjectURL(new Blob([blob],{type:"image/png"}));const img=$("browser-image");img.src=browserUrl;return img.decode().then(()=>{if(selected===j.id&&browserKey===key)browserDisplayedKey=key;});})
        .catch(e=>{if(selected===j.id)error(e.message);});
    }
    if(j.status==="delivered") detail.append(node("p","Referenced tool outputs were checked; the overall answer may still require review.","muted"));
    if(j.status==="queued") detail.append(node("p","Waiting for the independent local worker."));
    $("job-actions").replaceChildren();
    if(j.status==="awaiting_approval" && j.pending) {
      detail.append(node("h3","Review exact proposed operation"),node("pre",JSON.stringify(j.pending.call,null,2),"pending-call"));
      $("job-actions").append(action("Approve operation","jobs/"+j.id+"/approve",{allowed:true,approval_id:j.pending.id}),action("Decline","jobs/"+j.id+"/approve",{allowed:false,approval_id:j.pending.id}));
    }
    if(active.has(j.status) && j.status!=="cancel_requested") $("job-actions").append(action("Cancel","jobs/"+j.id+"/cancel"));
    if(!active.has(j.status)){
      const exportButton=node("button","Export objective");exportButton.onclick=async()=>{try{const r=await fetch("/api/work/jobs/"+j.id+"/export",{headers:{"X-NeuroOS-Token":token}});if(!r.ok)throw Error("Export unavailable");const url=URL.createObjectURL(await r.blob());const a=node("a");a.href=url;a.download="floki-"+j.id+".zip";a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}catch(e){error(e.message);}};
      const remove=node("button","Delete objective");remove.onclick=async()=>{if(!confirm("Permanently delete this finished objective and its artifacts?"))return;try{await request("jobs/"+j.id+"/delete",{confirm:true});select(null);}catch(e){error(e.message);}};
      $("job-actions").append(exportButton,remove);
      if(j.output&&["answered","delivered","reported_done"].includes(j.status)){
        const edit=node("button","Edit answer");
        edit.onclick=()=>{
          if($("writing-editor").hidden){
            $("writing-title").value=j.goal.replace(/\s+/g," ").slice(0,120);
            $("writing-content").value=j.output;
            $("writing-editor").hidden=false;
          }
          $("writing-content").focus();
        };
        $("job-actions").append(edit);
      }
      const follow=node("button","Continue conversation");follow.onclick=()=>followUp(j);$("job-actions").prepend(follow);
    }
    if(["running","queued","awaiting_approval"].includes(j.status)) $("job-actions").append(action("Pause","jobs/"+j.id+"/pause"));
    if(["paused","interrupted"].includes(j.status)&&(!j.computer_mode||(capabilities.vision&&capabilities.computer))) $("job-actions").append(action("Resume Floki","jobs/"+j.id+"/resume"));
    const control=$("browser-control");control.hidden=!(j.status==="paused"&&j.network_allowed&&capabilities.browser);
    const screenshot=$("browser-image");screenshot.onclick=null;screenshot.classList.toggle("manual-target",!control.hidden&&!!latest?.result.observation_id);
    if(!control.hidden){
      const url=node("input");url.type="url";url.placeholder="Public HTTPS URL";
      const element=node("select"), text=node("input");text.placeholder="Nonsensitive text";
      const elements=latest?.result.elements||[];for(const item of elements){const opt=node("option",item.id+" · "+(item.label||item.tag));opt.value=item.id;element.append(opt);}
      const manual=(label,tool,argsFn)=>{const b=node("button",label);b.addEventListener("click",async()=>{if(sending)return;sending=true;b.disabled=true;try{await request("jobs/"+j.id+"/browser-action",{tool,arguments:argsFn()});}catch(e){error(e.message);}finally{sending=false;refresh();}});return b;};
      control.replaceChildren(node("h3","Manual browser control"),node("p","Public pages only. Floki remains paused.","muted"),url,manual("Navigate","browser_navigate",()=>({url:url.value})),manual("Observe","browser_observe",()=>({})));
      if(latest?.result.observation_id){
        const obs=latest.result.observation_id;
        control.append(node("p","Click a visible control on the browser screenshot, or choose it below.","muted"));
        screenshot.onclick=async event=>{
          if(sending||selected!==j.id||browserDisplayedKey!==latest.result.artifact.sha256)return;
          const rect=screenshot.getBoundingClientRect(),x=Math.max(0,Math.min(1279,Math.floor((event.clientX-rect.left-screenshot.clientLeft)*1280/screenshot.clientWidth))),y=Math.max(0,Math.min(799,Math.floor((event.clientY-rect.top-screenshot.clientTop)*800/screenshot.clientHeight)));
          sending=true;
          try{await request("jobs/"+j.id+"/browser-action",{tool:"browser_click_at",arguments:{observation_id:obs,x,y}});}
          catch(e){error(e.message);}finally{sending=false;refresh();}
        };
        control.append(manual("Scroll up","browser_scroll",()=>({observation_id:obs,pixels:-600})),manual("Scroll down","browser_scroll",()=>({observation_id:obs,pixels:600})));
        if(elements.length)control.append(element,manual("Click selected","browser_click",()=>({observation_id:obs,element_id:element.value})),text,manual("Type selected","browser_type",()=>({observation_id:obs,element_id:element.value,text:text.value})));
      }
    }
    $("work-artifacts").replaceChildren(...j.artifacts.map(file=>{
      const row=node("div",undefined,"file-row"), controls=node("div",undefined,"file-actions");
      row.append(node("strong",file.name),node("small",file.bytes+" bytes · SHA-256 "+file.sha256.slice(0,12)+"…"));
      for(const preview of [false,true]){
        if(preview && /\.(zip|bundle)$/i.test(file.name))continue;
        const b=node("button",preview?"Preview":"Download");
        b.addEventListener("click",()=>getFile(j.id,file,preview).catch(e=>error(e.message)));controls.append(b);
      }
      row.append(controls);return row;
    }));
    if(!j.artifacts.length)$("work-artifacts").append(node("p","No artifacts yet.","muted"));
    $("work-events").replaceChildren(...j.events.filter(e=>e.kind!=="answer_delta").reverse().map(e=>{
      const row=node("div",undefined,"activity-row");
      row.append(node("strong",e.kind==="receipt"?e.tool+(e.ok?" · verified output":" · failed"):e.message || e.kind),node("small",new Date(e.at).toLocaleTimeString()));
      if(e.kind==="receipt"&&!e.ok)row.append(node("small",e.error));
      if(e.kind==="receipt"&&e.ok&&e.result.value!==undefined)row.append(node("small","Result: "+e.result.value));
      if(e.kind==="receipt"&&e.result?.exit_code!==undefined){
        const d=node("details");d.append(node("summary","Exit "+e.result.exit_code+" · "+e.result.duration_ms+" ms"),node("pre",e.result.output,"pending-call"));row.append(d);
      }
      if(e.kind==="receipt"&&e.result?.source)row.append(node("small",e.result.source));
      return row;
    }));
  }
  function renderNotifications(notifications){
    const items=notifications?.items||[], unread=notifications?.unread||0;
    $("notifications-title").textContent=unread?"Notifications ("+unread+")":"Notifications";
    const rows=items.map(item=>{
      const button=node("button",(item.read?"":"● ")+(labels[item.kind]||item.kind),"job-item notification-item");
      button.append(node("small",item.goal),node("small",new Date(item.at).toLocaleString()));
      button.onclick=async()=>{try{await request("notifications/read",{seq:item.seq,through:false});select(item.job_id);}catch(e){error(e.message);}};
      return button;
    });
    if(unread&&items.length){
      const readAll=node("button","Mark all read");
      readAll.onclick=async()=>{try{renderNotifications(await request("notifications/read",{seq:items[0].seq,through:true}));}catch(e){error(e.message);}};
      rows.unshift(readAll);
    }
    $("notification-records").replaceChildren(...rows);
    if(!rows.length)$("notification-records").append(node("p","No notifications yet.","muted"));
  }
  async function refresh(){
    if(refreshing || $("work-view").hidden)return;
    refreshing=true;const epoch=revision, id=selected;
    try{
      const state=await request("jobs?summary=1");
      const sites=state.private_sites||[];
      if(JSON.stringify(sites)!==JSON.stringify([...$("private-origin").options].map(o=>o.value))){
        discardPrivate();
        $("private-origin").replaceChildren(...sites.map(site=>new Option(site,site)));
        $("private-panel").hidden=!sites.length;
        if(sites.length)privateCommand("status");
      }
      if(matches&&JSON.stringify(jobs.map(j=>[j.id,j.status]))!==JSON.stringify(state.jobs.map(j=>[j.id,j.status])))findHistory();
      jobs=state.jobs;capabilities=state.capabilities||{};renderList();renderNotifications(state.notifications);
      const modelSelect=$("model-select"),prior=modelSelect.value,models=["",...(capabilities.models||[])];
      if(JSON.stringify([...modelSelect.options].map(x=>x.value))!==JSON.stringify(models)){modelSelect.replaceChildren(...models.map(x=>{const opt=node("option",x||"Automatic (configured)");opt.value=x;return opt;}));if(models.includes(prior))modelSelect.value=prior;}
      $("mcp-option").hidden=!capabilities.mcp;if(!capabilities.mcp)$("allow-mcp").checked=false;
      $("external-option").hidden=!modelSelect.value.startsWith("openai:");if($("external-option").hidden)$("external-allowed").checked=false;
      $("repo-option").hidden=!state.repository_available;
      $("repo-name").textContent=state.repository_name?"("+state.repository_name+")":"";
      if(!state.repository_available)$("include-repo").checked=false;
      $("computer-option").hidden=!capabilities.computer;
      $("computer-agent").disabled=!capabilities.vision;
      const tools=[capabilities.computer&&"Computer",capabilities.browser&&"Browser",capabilities.sandbox&&"Terminal",capabilities.research&&"Research"].filter(Boolean);
      $("runtime-badge").hidden=!state.worker_online||!tools.length;
      $("runtime-badge").textContent=tools.join(" · ");
      $("worker-status").textContent=state.worker_online?"Worker online":state.worker_state==="unresponsive"?"Worker heartbeat is stale. Check its process.":state.worker_state==="starting"?"Worker starting or waiting for heartbeat.":"Worker offline. Start neuroos worker --model YOUR_LOCAL_MODEL.";
      $("worker-status").classList.toggle("offline",!state.worker_online);
      if(id) {
        const job=await request("jobs/"+id);
        const signature=JSON.stringify([job.id,job.status,job.rounds,job.events.length,job.artifacts,capabilities.browser,capabilities.computer,capabilities.vision]);
        if(epoch===revision && id===selected && signature!==rendered){renderJob(job);rendered=signature;}
      }
    }catch(e){computer.reset();rendered="";$("worker-status").textContent=e.message;$("worker-status").classList.add("offline");}
    finally{
      refreshing=false;
      if(refreshPending){refreshPending=false;refresh();}
    }
  }
  $("writing-close").onclick=()=>{$("writing-editor").hidden=true;$("writing-editor").reset();};
  $("writing-editor").onsubmit=async e=>{
    e.preventDefault();if(sending||!selected)return;
    const id=selected;sending=true;
    try{
      await request("jobs/"+id+"/writing",{title:$("writing-title").value,
        content:$("writing-content").value,format:$("writing-format").value});
      if(selected===id){$("writing-close").click();error("");refresh();}
    }catch(err){error(err.message);}finally{sending=false;}
  };
  $("work-form").addEventListener("submit",async e=>{
    e.preventDefault();if(sending)return;sending=true;$("submit-job").disabled=true;error("");
    try{
      const files=[...$("attachments").files];
      if($("private-include").checked){
        const text=$("private-text").value.trim();
        if(!text||$("private-preview").hidden)throw Error("Review the selected text first.");
        if(["allow-network","allow-connector","external-allowed","allow-mcp"].some(id=>$(id).checked)||$("connected-select").value)
          throw Error("Use a local objective without public web or connector access for this excerpt.");
        files.push(new File([text],"reviewed-excerpt.txt",{type:"text/plain"}));
      }
      if(files.length>3||files.reduce((n,f)=>n+f.size,0)>750000)throw Error("Attach up to three files totaling 750 KB");
      const attachments=await Promise.all(files.map(file=>new Promise((resolve,reject)=>{const reader=new FileReader();reader.onerror=()=>reject(Error("Attachment read failed"));reader.onload=()=>resolve({name:file.name,base64:reader.result.split(",")[1]});reader.readAsDataURL(file);})));
      const reuse=[...$("reuse-files").querySelectorAll("input:checked")].map(b=>({name:b.value,sha256:b.dataset.sha}));
      const j=await request("jobs",{computer_mode:$("computer-mode").value||null,output_check:$("direct-chat").checked?"none":$("output-check").value,continue_source:$("continue-source").checked,reuse_files:reuse.length?reuse:null,goal:$("objective").value,effort:$("effort").value,approve_writes:$("approve-writes").checked,include_repository:$("include-repo").checked,new_project:$("new-project").checked,deep_research:$("deep-research").checked,network_allowed:$("allow-network").checked,agent_id:$("agent-select").value||null,parent_id:parentId,memory_enabled:$("allow-memory").checked,connector_allowed:$("allow-connector").checked,requested_model:$("model-select").value.trim()||null,skill_id:$("skill-select").value||null,connected_provider:$("connected-select").value||null,connection_id:$("connected-select").selectedOptions[0]?.dataset.connection||null,connected_write_allowed:!!$("connected-select").value&&$("connected-write").checked,direct_chat:$("direct-chat").checked,project_id:$("project-select").value||null,external_model_allowed:$("external-allowed").checked,mcp_allowed:$("allow-mcp").checked,attachments});
      $("objective").value="";$("attachments").value="";select(j.id);
    }catch(err){error(err.message);}finally{sending=false;$("submit-job").disabled=false;}
  });
  $("deep-research").onchange=()=>{
    if($("deep-research").checked){
      $("allow-network").checked=true;
      $("allow-network").dispatchEvent(new Event("change"));
    }
  };
  $("work-form").addEventListener("change",event=>{
    const exclusive=["allow-network","deep-research","allow-connector","allow-mcp","external-allowed","direct-chat","connected-write"];
    if(event.target.id==="computer-mode" && event.target.value){
      for(const id of exclusive)$(id).checked=false;
      $("connected-select").value="";$("model-select").value="";
      $("external-option").hidden=true;$("connected-write-option").hidden=true;
    }else if(exclusive.includes(event.target.id)||["connected-select","model-select"].includes(event.target.id)){
      $("computer-mode").value="";
    }
    if(!$("allow-network").checked)$("deep-research").checked=false;
    $("output-check").disabled=$("direct-chat").checked;
    summarizeOptions();
  });
  $("model-select").addEventListener("change",()=>{$("external-option").hidden=!$("model-select").value.startsWith("openai:");$("external-allowed").checked=false;});
  $("allow-mcp").addEventListener("change",()=>{if($("allow-mcp").checked){for(const id of ["direct-chat","allow-network","allow-connector","allow-memory","external-allowed","include-repo"])$(id).checked=false;$("connected-select").value="";$("connected-write").checked=false;$("connected-write-option").hidden=true;}});
  $("direct-chat").addEventListener("change",()=>{if($("direct-chat").checked){for(const id of ["allow-network","allow-connector","include-repo","new-project","allow-mcp"])$(id).checked=false;$("connected-select").value="";$("connected-write").checked=false;$("connected-write-option").hidden=true;}});
  $("allow-network").addEventListener("change",()=>{if($("allow-network").checked){$("allow-mcp").checked=false;$("direct-chat").checked=false;$("allow-connector").checked=false;$("connected-select").value="";$("connected-write").checked=false;$("connected-write-option").hidden=true;}});
  $("allow-connector").addEventListener("change",()=>{if($("allow-connector").checked){$("direct-chat").checked=false;$("allow-network").checked=false;$("connected-select").value="";$("connected-write").checked=false;$("connected-write-option").hidden=true;}});
  $("connected-select").addEventListener("change",()=>{$("connected-write").checked=false;if($("connected-select").value){$("direct-chat").checked=false;$("allow-network").checked=false;$("allow-connector").checked=false;}});
  $("include-repo").addEventListener("change",()=>{if($("include-repo").checked){$("new-project").checked=false;$("direct-chat").checked=false;}});
  $("new-project").addEventListener("change",()=>{if($("new-project").checked){$("include-repo").checked=false;$("direct-chat").checked=false;}});
  $("new-job").addEventListener("click",()=>select(null));
  $("job-search").oninput=()=>{searchVersion++;clearTimeout(searchTimer);searchTimer=setTimeout(findHistory,200);};
  $("project-filter").onchange=findHistory;$("history-filter").onchange=findHistory;
  $("continue-source").onchange=()=>{
    if($("continue-source").checked)for(const id of ["new-project","include-repo","direct-chat"])$(id).checked=false;
  };
  for(const id of ["new-project","include-repo","direct-chat"])$(id).addEventListener("change",()=>{
    if($(id).checked)$("continue-source").checked=false;
  });
  for(const [tab,showWork] of [["work-tab",true],["lab-tab",false]]){
    $(tab).addEventListener("click",()=>{
      $("work-view").hidden=!showWork;$("lab-view").hidden=showWork;
      $("work-tab").setAttribute("aria-pressed",String(showWork));$("lab-tab").setAttribute("aria-pressed",String(!showWork));
      if(showWork)refresh();
    });
  }
  refresh();setInterval(refresh,1500);
})();
