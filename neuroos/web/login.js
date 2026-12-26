"use strict";
const form=document.getElementById("login-form");
form.addEventListener("submit",async e=>{
 e.preventDefault();const b=document.getElementById("login-submit"),err=document.getElementById("login-error");b.disabled=true;err.textContent="";
 try{const r=await fetch("/api/login",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({username:document.getElementById("login-user").value,password:document.getElementById("login-password").value})});const v=await r.json();if(!r.ok)throw Error(v.error);location.replace("/");}
 catch(e){err.textContent=e.message;document.getElementById("login-password").value="";}finally{b.disabled=false;}
});
