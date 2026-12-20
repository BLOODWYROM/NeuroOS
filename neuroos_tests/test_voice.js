"use strict";
const {test} = require("node:test");
const assert = require("node:assert/strict");
const VoiceInput = require("../neuroos/web/voice.js");
class Recognition {
  static latest;
  constructor(){Recognition.latest=this;}
  start(){this.onstart?.();}
  abort(){this.aborted=true;this.onend?.();}
  result(text,isFinal=true){
    const part=[{transcript:text}];part.isFinal=isFinal;
    this.onresult?.({results:[part]});
  }
}
function fixture(timeout=1000,Type=Recognition) {
  const completed=[],statuses=[],transcripts=[],changes=[];
  const voice=new VoiceInput(Type,{
    complete:(...data)=>completed.push(data),
    status:m=>statuses.push(m),
    transcript:t=>transcripts.push(t),
    change:l=>changes.push(l)
  },timeout);
  return {voice,completed,statuses,transcripts,changes};
}
test("final command executes exactly once after recognition ends",()=>{
  const f=fixture();
  assert.equal(f.voice.start({execute:true}),true);
  const r=Recognition.latest;
  assert.equal(r.lang,"en-IN");
  assert.equal(r.continuous,false);
  assert.equal(f.voice.start(),false);
  r.result("Open you",false);
  assert.deepEqual(f.completed,[]);
  r.result("Open YouTube");
  assert.deepEqual(f.completed,[]);
  r.onend();r.onend();
  assert.deepEqual(f.completed,[["Open YouTube",true]]);
  assert.deepEqual(f.changes,[true,false]);
});
test("dictation mode does not authorize execution",()=>{
  const f=fixture();
  f.voice.start({execute:false});
  Recognition.latest.result("Open Finder");
  Recognition.latest.onend();
  assert.deepEqual(f.completed,[["Open Finder",false]]);
});
test("cancel after final result blocks dispatch and stale callbacks",()=>{
  const f=fixture();
  f.voice.start({execute:true});
  const r=Recognition.latest;
  r.result("Open YouTube"); f.voice.cancel();
  r.onend();r.result("Open Maps");
  assert.equal(r.aborted,true);
  assert.deepEqual(f.completed,[]);
  assert.equal(f.voice.active,false);
});
test("permission denial and network error do not dispatch",()=>{
  for(const error of ["not-allowed","network","audio-capture","no-speech"]) {
    const f=fixture();
    f.voice.start({execute:true});
    const r=Recognition.latest;
    r.result("Open Finder");r.onerror({error});r.onend();
    assert.deepEqual(f.completed,[]);
    assert.equal(f.voice.active,false);
  }
});
test("incomplete or oversized speech is never executed",()=>{
  for(const [text,final] of [["Open",false],["x".repeat(1101),true],["",true]]) {
    const f=fixture();
    f.voice.start({execute:true});
    Recognition.latest.result(text,final);
    Recognition.latest.onend();
    assert.deepEqual(f.completed,[]);
  }
});
test("timeout cancels even when browser never ends",async()=>{
  const f=fixture(10);
  f.voice.start({execute:true});
  Recognition.latest.result("Open Finder");
  await new Promise(resolve=>setTimeout(resolve,30));
  assert.equal(f.voice.active,false);
  assert.deepEqual(f.completed,[]);
});
test("constructor errors do not leave microphone active",()=>{
  const f=fixture(1000,class {constructor(){throw Error("unavailable");}});
  assert.equal(f.voice.start(),false);
  assert.equal(f.voice.active,false);
  assert.match(f.statuses.at(-1),/Could not start/);
});

// Exercise the actual dashboard's speech response integration with a mock DOM.
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
function dashboardFixture() {
  const nodes=new Map(), spoken=[], listeners={};
  function node(id) {
    if(!nodes.has(id)) nodes.set(id,{
      id,hidden:false,checked:true,textContent:"",dataset:{},
      classList:{toggle(){},add(){}},setAttribute(){},replaceChildren(){},append(){},
      addEventListener(name,fn){listeners[id+":"+name]=fn;}
    });
    return nodes.get(id);
  }
  const synthesis={
    cancel(){},
    getVoices(){return [{lang:"en-IN",localService:true}]},
    speak(utterance){spoken.push(utterance);}
  };
  class Utterance {constructor(text){this.text=text;}}
  const document={
    getElementById:node,
    querySelector(){return {content:"fake"};},
    querySelectorAll(){return [];},
    createElement(tag){return node("generated-"+tag+"-"+nodes.size);},
    addEventListener(){}
  };
  const context=vm.createContext({
    document,window:{SpeechRecognition:Recognition,speechSynthesis:synthesis,SpeechSynthesisUtterance:Utterance,addEventListener(){}},
    VoiceInput,SpeechSynthesisUtterance:Utterance,console,
    fetch:()=>new Promise(()=>{}),setInterval(){},setTimeout,clearTimeout
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname,"../neuroos/web/app.js"),"utf8"),context);
  function render(id,result,voice=true,busy=false,status="completed") {
    context.testState={id,status,intent:result.intent,mission_result:result,conversation:[],
        live:{automatic:true,busy,notice:""}};
    context.voiceId=voice?id:null;
    vm.runInContext("voiceRunId=voiceId; renderLive(testState);",context);
  }
  return {node,spoken,render,listeners,context};
}
test("spoken answer is read once, not repeated on polling",()=>{
  const f=dashboardFixture();
  const result={intent:"answer",summary:"Floki replied",text:"Happy birthday, dear sister!",status:"completed"};
  f.render("run1",result);
  f.render("run1",result);
  assert.equal(f.spoken.length,1);
  assert.equal(f.spoken[0].text,result.text);
  assert.equal(f.node("resultText").textContent,result.text);
  assert.equal(f.node("resultHeading").textContent,"Floki response");
});
test("typed or muted replies remain visible without audio; task speaks summary",()=>{
  const f=dashboardFixture();
  const result={intent:"answer",summary:"Floki replied",text:"A neural network learns patterns.",status:"completed"};
  f.render("run2",result,false);
  assert.equal(f.spoken.length,0);
  assert.equal(f.node("resultText").textContent,result.text);
  f.node("speakReplies").checked=false;
  f.render("run3",result);
  assert.equal(f.spoken.length,0);
  f.node("speakReplies").checked=true;
  f.render("run4",{intent:"task",summary:"3 of 3 launches accepted",status:"reported_done"});
  assert.equal(f.spoken.length,1);
  assert.equal(f.spoken[0].text,"3 of 3 launches accepted");
});
test("reply is not spoken before completion or after stop",()=>{
  const f=dashboardFixture();
  const result={intent:"answer",summary:"Floki replied",text:"A reply.",status:"completed"};
  f.render("run5",result,true,true,"running");
  assert.equal(f.spoken.length,0);
  f.render("run5",result,true,false,"stopped");
  assert.equal(f.spoken.length,0);
});

test("wake mode requires explicit wake phrase and keeps consequential actions manual",()=>{
  assert.equal(VoiceInput.wakeCommand("Hey NeuroOS, research AI internships"),"research AI internships");
  assert.equal(VoiceInput.wakeCommand("ordinary conversation"),"");
  assert.equal(VoiceInput.safeWakeAuto("Research neural networks"),true);
  assert.equal(VoiceInput.safeWakeAuto("Open Safari"),true);
  for(const command of ["Send WhatsApp to Riya: hi","Open Notes and create a note","Edit file in place","Research jobs and compare with my resume","Buy a shirt","Remember my phone number"])
    assert.equal(VoiceInput.safeWakeAuto(command),false,command);
});

test("long speech waits for Finish and keeps every final segment",()=>{
  const f=fixture();
  f.voice.start({continuous:true,execute:true});
  const r=Recognition.latest;
  r.stop=()=>r.onend();
  r.result("Open Notes");
  assert.deepEqual(f.completed,[]);
  const parts=["Open Notes","then open Calendar"].map(transcript=>Object.assign([{transcript}],{isFinal:true}));
  r.onresult({results:parts});
  f.voice.endCommand();
  assert.deepEqual(f.completed,[["Open Notes then open Calendar",true]]);
  f.voice.start({continuous:true,execute:true});
  Recognition.latest.result("Open Notes");
  Recognition.latest.onend();
  assert.equal(f.completed.length,1);
  assert.equal(VoiceInput.safeWakeAuto("Open Telegram, message Pat saying Hello"),false);
});

test("Floki recognizes one breath, a wake alone, and preserves the body",()=>{
  assert.equal(VoiceInput.wakeCommand("Floki open Notes"),"open Notes");
  assert.equal(VoiceInput.wakeCommand("HEY, FLOKI! Open YouTube"),"Open YouTube");
  assert.equal(VoiceInput.wakeCommand("Floki write a note: Hey Floki!"),"write a note: Hey Floki!");
  for (const wake of ["Hey Floki", "Floki.", "Floki open it", "Hey Floki, open this"])
    assert.equal(VoiceInput.wakeTail(wake),"");
  for (const noise of ["talk to Floki open Notes","Flokiverse", "Loki open Notes", "Open Notes"])
    assert.equal(VoiceInput.wakeTail(noise),null);
});

test("a standalone Floki starts just one follow-up and keeps review rules",()=>{
  const f=dashboardFixture();
  vm.runInContext('current={status:"idle",live:{automatic:true}}; rearmWake()',f.context);
  const first=Recognition.latest;
  first.result("background conversation",false);
  assert.equal(f.node("goal").value,"");
  first.result("Hey Floki");
  first.onend();
  const second=Recognition.latest;
  assert.notEqual(first,second);
  second.result("Send WhatsApp to Riya: hi");
  second.onend();
  assert.equal(f.node("goal").value,"Send WhatsApp to Riya: hi");
  assert.equal(f.node("wakeMode").checked,false);
  assert.match(f.node("voiceState").textContent,/Press Start/);
});
