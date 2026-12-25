"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const token = document.querySelector('meta[name="neuroos-token"]').content;
  const active = new Set(["queued", "running", "cancel_requested", "awaiting_approval"]);
  const labels = {queued:"Queued",running:"Working",cancel_requested:"Cancelling",awaiting_approval:"Approval needed",answered:"Answered",delivered:"Tool outputs verified",reported_done:"Reported, not verified",failed:"Failed",blocked:"Blocked",cancelled:"Cancelled",interrupted:"Interrupted"};
  let jobs = [], selected = null, revision = 0, refreshing = false, sending = false, rendered = "", previewUrl = null, browserUrl = null, browserKey = "";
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
  function select(id) {
    selected = id; revision++; rendered=""; $("file-preview").hidden = true;
    if(previewUrl){URL.revokeObjectURL(previewUrl);previewUrl=null;}
    if(browserUrl){URL.revokeObjectURL(browserUrl);browserUrl=null;}
    browserKey="";$("browser-preview").hidden=true;$("source-panel").hidden=true;
    $("job-actions").replaceChildren();
    if (!id) {
      $("job-detail").replaceChildren(node("h2","What would you like to accomplish?"),node("p","Ask a question, calculate a result, or create a document, spreadsheet, presentation or code file."));
      $("work-artifacts").replaceChildren(node("p","Created files appear here.","muted"));
      $("work-events").replaceChildren(node("p","No active objective.","muted"));
      $("objective").focus();
    } else {
      $("job-detail").replaceChildren(node("p","Loading objective…"));
    }
    renderList();
    refresh();
  }
  function renderList() {
    const q = $("job-search").value.toLocaleLowerCase();
    const buttons = jobs.filter(j=>j.goal.toLocaleLowerCase().includes(q)).map(j=>{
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
    const response = await fetch("/api/work/jobs/"+id+"/files/"+encodeURIComponent(file.name), {headers:{"X-NeuroOS-Token":token}});
    if (!response.ok) throw Error("Artifact is unavailable");
    const blob = await response.blob();
    if (preview) {
      if (selected !== id) return;
      const isImage = /\.png$/i.test(file.name);
      if(previewUrl){URL.revokeObjectURL(previewUrl);previewUrl=null;}
      $("file-image").hidden=!isImage;$("file-text").hidden=isImage;
      if(isImage){previewUrl=URL.createObjectURL(new Blob([blob],{type:"image/png"}));$("file-image").src=previewUrl;}
      else $("file-text").textContent = (await blob.text()).slice(0,24000);
      $("file-preview").hidden=false;
    } else {
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");a.href=url;a.download=file.name;a.click();
      setTimeout(()=>URL.revokeObjectURL(url),1000);
    }
  }
  function renderJob(j) {
    const detail = $("job-detail");
    detail.replaceChildren(node("h2",j.goal),node("p",labels[j.status] || j.status,"job-status"),
      node("p",j.effort.replace("_"," ")+" · "+j.rounds+" model round(s)"+(j.model?" · "+j.model:""),"muted"));
    if(j.repository)detail.append(node("p",(j.repository.commit==="new"?"New source project":"Repository snapshot · "+j.repository.commit.slice(0,12))+" · "+j.repository.files+" files · "+j.repository.excluded_count+" excluded","muted"));
    if(j.output) detail.append(node("div",j.output,"response"));
    const citations=[...j.events].reverse().find(e=>e.kind==="citations");
    $("source-panel").hidden=!citations;
    $("source-list").replaceChildren(...(citations?.sources||[]).map((source,i)=>{
      const item=node("div",undefined,"citation-item");
      const link=node("a",(i+1)+". "+source.title);
      const safe=new URL(source.url);if(safe.protocol==="https:"){link.href=safe.href;link.target="_blank";link.rel="noopener noreferrer";}
      item.append(link,node("p",source.claim),node("blockquote",source.quote),node("small","Retrieved "+new Date(source.retrieved_at).toLocaleString()+" · "+source.method));
      return item;
    }));
    const latest=[...j.events].reverse().find(e=>e.kind==="receipt"&&e.ok&&e.tool.startsWith("browser_")&&e.result?.artifact&&e.result?.url);
    if(latest&&browserKey!==latest.result.artifact.sha256){
      const key=latest.result.artifact.sha256;browserKey=key;
      $("browser-url").textContent=latest.result.url;$("browser-preview").hidden=false;
      fetch("/api/work/jobs/"+j.id+"/files/"+encodeURIComponent(latest.result.artifact.name),{headers:{"X-NeuroOS-Token":token}})
        .then(r=>{if(!r.ok)throw Error("Browser image unavailable");return r.blob()})
        .then(blob=>{if(selected!==j.id||browserKey!==key)return;if(browserUrl)URL.revokeObjectURL(browserUrl);
          browserUrl=URL.createObjectURL(new Blob([blob],{type:"image/png"}));$("browser-image").src=browserUrl;})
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
    if(j.status==="interrupted") $("job-actions").append(action("Resume","jobs/"+j.id+"/resume"));
    $("work-artifacts").replaceChildren(...j.artifacts.map(file=>{
      const row=node("div",undefined,"file-row"), controls=node("div",undefined,"file-actions");
      row.append(node("strong",file.name),node("small",file.bytes+" bytes · SHA-256 "+file.sha256.slice(0,12)+"…"));
      for(const preview of [false,true]){
        if(preview && /\.(pdf|docx|xlsx|pptx|zip)$/i.test(file.name))continue;
        const b=node("button",preview?"Preview":"Download");
        b.addEventListener("click",()=>getFile(j.id,file,preview).catch(e=>error(e.message)));controls.append(b);
      }
      row.append(controls);return row;
    }));
    if(!j.artifacts.length)$("work-artifacts").append(node("p","No artifacts yet.","muted"));
    $("work-events").replaceChildren(...[...j.events].reverse().map(e=>{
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
  async function refresh(){
    if(refreshing || $("work-view").hidden)return;
    refreshing=true;const epoch=revision, id=selected;
    try{
      const state=await request("jobs");
      jobs=state.jobs;renderList();
      $("repo-option").hidden=!state.repository_available;
      $("repo-name").textContent=state.repository_name?"("+state.repository_name+")":"";
      if(!state.repository_available)$("include-repo").checked=false;
      $("worker-status").textContent=state.worker_online?"Local work worker online":"Worker offline. Start neuroos worker --model YOUR_LOCAL_MODEL.";
      $("worker-status").classList.toggle("offline",!state.worker_online);
      if(id) {
        const job=await request("jobs/"+id);
        const signature=JSON.stringify([job.id,job.status,job.rounds,job.events.length,job.artifacts]);
        if(epoch===revision && id===selected && signature!==rendered){renderJob(job);rendered=signature;}
      }
    }catch(e){$("worker-status").textContent=e.message;$("worker-status").classList.add("offline");}
    finally{refreshing=false;}
  }
  $("work-form").addEventListener("submit",async e=>{
    e.preventDefault();if(sending)return;sending=true;$("submit-job").disabled=true;error("");
    try{
      const j=await request("jobs",{goal:$("objective").value,effort:$("effort").value,approve_writes:$("approve-writes").checked,include_repository:$("include-repo").checked,new_project:$("new-project").checked,network_allowed:$("allow-network").checked});
      $("objective").value="";select(j.id);
    }catch(err){error(err.message);}finally{sending=false;$("submit-job").disabled=false;}
  });
  $("include-repo").addEventListener("change",()=>{if($("include-repo").checked)$("new-project").checked=false;});
  $("new-project").addEventListener("change",()=>{if($("new-project").checked)$("include-repo").checked=false;});
  $("new-job").addEventListener("click",()=>select(null));
  $("job-search").addEventListener("input",renderList);
  for(const [tab,showWork] of [["work-tab",true],["lab-tab",false]]){
    $(tab).addEventListener("click",()=>{
      $("work-view").hidden=!showWork;$("lab-view").hidden=showWork;
      $("work-tab").setAttribute("aria-pressed",String(showWork));$("lab-tab").setAttribute("aria-pressed",String(!showWork));
      if(showWork)refresh();
    });
  }
  refresh();setInterval(refresh,1500);
})();
