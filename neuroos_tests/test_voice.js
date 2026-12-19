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
