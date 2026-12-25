"use strict";
(()=>{
 const $=id=>document.getElementById(id);
 const apply=theme=>{document.documentElement.dataset.theme=theme;$("theme-toggle").textContent=theme==="light"?"Dark theme":"Light theme";};
 let theme="dark";try{theme=localStorage.getItem("floki-theme")==="light"?"light":"dark";}catch(e){}
 apply(theme);$("theme-toggle").onclick=()=>{theme=theme==="light"?"dark":"light";apply(theme);try{localStorage.setItem("floki-theme",theme);}catch(e){}};
 const Rec=window.SpeechRecognition||window.webkitSpeechRecognition;
 if(Rec){
   $("dictate").hidden=false;
   let recognition=null;
   $("dictate").onclick=()=>{
     if(recognition){recognition.stop();return;}
     if(!confirm("Use your browser's speech recognition? Audio may be processed by the browser provider. Do not dictate sensitive information."))return;
     recognition=new Rec();recognition.continuous=false;recognition.interimResults=false;
     recognition.lang=navigator.language||"en-US";
     recognition.onresult=e=>{const text=Array.from(e.results).map(r=>r[0].transcript).join(" ");$("objective").value=($("objective").value+" "+text).trim().slice(0,6000);};
     recognition.onerror=e=>{$("speech-status").textContent="Speech recognition unavailable: "+e.error;};
     recognition.onend=()=>{recognition=null;$("dictate").textContent="Dictate";if($("speech-status").textContent==="Listening…")$("speech-status").textContent="Dictation ended.";};
     try{recognition.start();$("dictate").textContent="Stop dictation";$("speech-status").textContent="Listening…";}catch(e){recognition=null;$("speech-status").textContent="Could not start microphone.";}
   };
 }
 window.flokiSpeakAvailable=()=>!!window.speechSynthesis?.getVoices().some(v=>v.localService);
 window.flokiSpeak=text=>{
   const voice=window.speechSynthesis?.getVoices().find(v=>v.localService&&v.lang.startsWith(navigator.language.split("-")[0]))||window.speechSynthesis?.getVoices().find(v=>v.localService);
   if(!voice)return;
   speechSynthesis.cancel();const utterance=new SpeechSynthesisUtterance(text.slice(0,12000));utterance.voice=voice;speechSynthesis.speak(utterance);
 };
})();
