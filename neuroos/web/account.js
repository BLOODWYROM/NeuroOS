"use strict";
(()=>{
 const token=document.querySelector('meta[name="neuroos-token"]').content;
 document.getElementById("logout").addEventListener("click",async()=>{
  const r=await fetch("/api/logout",{method:"POST",headers:{"Content-Type":"application/json","X-NeuroOS-Token":token},body:"{}"});if(r.ok)location.replace("/");
 });
})();
