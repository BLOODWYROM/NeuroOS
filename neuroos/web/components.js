"use strict";
(() => {
  function node(tag, value, className) {
    const result = document.createElement(tag);
    if (value !== undefined) result.textContent = value;
    if (className) result.className = className;
    return result;
  }
  function downloadComponent(name,value){
    const url=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)+"\n"],{type:"application/json"}));
    const link=node("a");link.href=url;link.download=name;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  function interactiveTable(block,component){
    const controls=node("div",undefined,"component-controls"),filter=node("input");filter.type="search";filter.placeholder="Filter rows";filter.setAttribute("aria-label","Filter "+component.title);
    const sort=node("select");sort.setAttribute("aria-label","Sort "+component.title);const unsorted=node("option","Original order");unsorted.value="";sort.append(unsorted);
    component.columns.forEach((name,i)=>{for(const direction of ["asc","desc"]){const opt=node("option",name+(direction==="asc"?" ↑":" ↓"));opt.value=i+":"+direction;sort.append(opt);}});
    const exportButton=node("button","Download JSON");exportButton.type="button";controls.append(filter,sort,exportButton);
    const table=node("table"),head=node("thead"),tr=node("tr"),body=node("tbody"),count=node("p",undefined,"muted");
    component.columns.forEach(x=>tr.append(node("th",x)));head.append(tr);table.append(head,body);
    let visible=[];
    function refreshRows(){
      const query=filter.value.trim().toLocaleLowerCase();visible=component.rows.filter(r=>!query||r.some(v=>String(v??"").toLocaleLowerCase().includes(query)));
      if(sort.value){const [n,d]=sort.value.split(":");visible.sort((a,b)=>{const x=a[Number(n)],y=b[Number(n)];const cmp=typeof x==="number"&&typeof y==="number"?x-y:String(x??"").localeCompare(String(y??""),undefined,{numeric:true});return d==="asc"?cmp:-cmp;});}
      body.replaceChildren(...visible.map(row=>{const tr=node("tr");row.forEach(x=>tr.append(node("td",x??"")));return tr;}));
      count.textContent=visible.length+" of "+component.rows.length+" rows";
    }
    filter.oninput=refreshRows;sort.onchange=refreshRows;
    exportButton.onclick=()=>downloadComponent("floki-table.json",{title:component.title,columns:component.columns,rows:visible});
    block.append(controls,count,table);refreshRows();
  }
  function lineChart(block,component){
    const items=component.items,values=items.map(x=>x.value),min=Math.min(...values),max=Math.max(...values);
    const ns="http://www.w3.org/2000/svg",svg=document.createElementNS(ns,"svg");svg.setAttribute("viewBox","0 0 480 190");svg.setAttribute("role","img");svg.setAttribute("aria-label",component.title+" line chart");svg.classList.add("component-line");
    function shape(tag,attrs){const el=document.createElementNS(ns,tag);Object.entries(attrs).forEach(([k,v])=>el.setAttribute(k,String(v)));svg.append(el);return el;}
    const x=i=>32+i*432/(items.length-1),y=v=>min===max?90:160-(v-min)*140/(max-min);
    shape("line",{x1:32,y1:160,x2:464,y2:160,stroke:"currentColor","stroke-opacity":".28"});
    shape("line",{x1:32,y1:20,x2:32,y2:160,stroke:"currentColor","stroke-opacity":".28"});
    shape("polyline",{points:items.map((p,i)=>x(i)+","+y(p.value)).join(" "),fill:"none",stroke:"#42a99b","stroke-width":3,"stroke-linejoin":"round"});
    items.forEach((p,i)=>{const dot=shape("circle",{cx:x(i),cy:y(p.value),r:4,fill:"#42a99b"});const title=document.createElementNS(ns,"title");title.textContent=p.label+": "+p.value;dot.append(title);});
    const range=node("div",undefined,"component-range");range.append(node("span",items[0].label),node("span",items[items.length-1].label));
    const numbers=node("details");numbers.append(node("summary","View chart data"));const list=node("ul");items.forEach(p=>list.append(node("li",p.label+": "+p.value)));numbers.append(list);
    block.append(node("p","Range: "+min+" to "+max,"muted"),svg,range,numbers);
  }
  function calculator(block,component){
    const fields=node("div",undefined,"component-fields"),entries=new Map(),output=node("output");output.setAttribute("aria-live","polite");output.className="component-result";
    const reset=node("button","Reset");reset.type="button";
    function evaluate(){
      try{
        const values=new Map();
        for(const field of component.inputs){const input=entries.get(field.id),v=Number(input.value);if(!input.value.trim()||!Number.isFinite(v)||v<field.min||v>field.max)throw Error("Enter a value within the stated range.");values.set(field.id,v);}
        const stack=[];
        for(const token of component.program){
          if(Object.hasOwn(token,"input"))stack.push(values.get(token.input));
          else if(Object.hasOwn(token,"number"))stack.push(token.number);
          else{const b=stack.pop(),a=stack.pop();if(token.op==="/"&&b===0)throw Error("Division by zero.");const v=token.op==="+"?a+b:token.op==="-"?a-b:token.op==="*"?a*b:a/b;if(!Number.isFinite(v)||Math.abs(v)>1e12)throw Error("Result is outside the supported range.");stack.push(v);}
        }
        output.textContent=component.result_label+": "+new Intl.NumberFormat(undefined,{maximumSignificantDigits:12}).format(stack[0]);
      }catch(e){output.textContent=e.message;}
    }
    for(const field of component.inputs){const label=node("label",field.label),input=node("input");input.type="number";input.setAttribute("aria-label",field.label);input.step="any";input.min=field.min;input.max=field.max;input.value=field.default;label.append(input,node("small",field.min+" – "+field.max));fields.append(label);entries.set(field.id,input);input.oninput=evaluate;}
    reset.onclick=()=>{component.inputs.forEach(f=>entries.get(f.id).value=f.default);evaluate();};
    block.append(fields,output,reset);evaluate();
  }
  function localForm(block,component){
    const fields=node("div",undefined,"component-fields"),entries=new Map(),exportButton=node("button","Download responses (JSON)");exportButton.type="button";
    for(const field of component.fields){
      const label=node("label",field.label);let input;
      if(field.kind==="choice"){input=node("select");field.options.forEach(v=>{const option=node("option",v);option.value=v;input.append(option);});input.value=field.default;}
      else{input=node("input");input.type=field.kind==="check"?"checkbox":"text";if(field.kind==="check")input.checked=field.default;else{input.maxLength=500;input.value=field.default;}}
      input.setAttribute("aria-label",field.label);if(field.kind==="check")label.classList.add("component-check");label.append(input);fields.append(label);entries.set(field.id,input);
    }
    exportButton.onclick=()=>downloadComponent("floki-responses.json",{title:component.title,fields:component.fields.map(f=>({id:f.id,label:f.label,value:f.kind==="check"?entries.get(f.id).checked:entries.get(f.id).value.slice(0,500)}))});
    block.append(node("p","Responses stay in this browser until you download them.","muted"),fields,exportButton);
  }

  function pointMap(block,component){
    const ns="http://www.w3.org/2000/svg",svg=document.createElementNS(ns,"svg");
    svg.setAttribute("viewBox","-25 -20 774 406");
    svg.setAttribute("aria-label",component.title+" coordinate map");
    svg.setAttribute("role","img");svg.setAttribute("width","100%");
    function shape(tag,attrs){
      const el=document.createElementNS(ns,tag);
      for(const [name,value] of Object.entries(attrs))el.setAttribute(name,value);
      svg.append(el);return el;
    }
    shape("rect",{width:720,height:360,fill:"#0c2740",rx:10});
    for(let x=60;x<720;x+=60){
      shape("line",{x1:x,x2:x,y1:0,y2:360,stroke:x===360?"#75a8bc":"#385068"});
      shape("text",{x,y:380,"text-anchor":"middle",fill:"currentColor"}).textContent=(x/2-180)+"°";
    }
    for(let y=60;y<360;y+=60){
      shape("line",{x1:0,x2:720,y1:y,y2:y,stroke:y===180?"#75a8bc":"#385068"});
      shape("text",{x:6,y:y-5,fill:"#d6effc"}).textContent=(90-y/2)+"°";
    }
    const choices=node("select"),output=node("p"),controls=node("div",undefined,"component-controls");
    choices.setAttribute("aria-label","Select point on "+component.title);
    const pins=component.points.map((p,i)=>{
      const option=node("option",p.label);option.value=String(i);choices.append(option);
      const dot=shape("circle",{cx:360+2*p.lon,cy:180-2*p.lat,r:7,fill:"#51e5bc",stroke:"#071b2b","stroke-width":2,cursor:"pointer"});
      const title=document.createElementNS(ns,"title");title.textContent=p.label;dot.append(title);
      dot.onclick=()=>{choices.value=String(i);highlight();};return dot;
    });
    function highlight(){
      const i=choices.selectedIndex,p=component.points[i];
      pins.forEach((el,k)=>{el.setAttribute("r",i===k?11:7);el.setAttribute("fill",i===k?"#ffbd51":"#51e5bc");});
      svg.append(pins[i]);output.textContent=p.label+" · Latitude "+p.lat+"° · Longitude "+p.lon+"°";
    }
    choices.onchange=highlight;highlight();
    const save=node("button","Download GeoJSON");save.type="button";
    save.onclick=()=>downloadComponent("floki-points.geojson",{type:"FeatureCollection",
      features:component.points.map(p=>({type:"Feature",properties:{name:p.label},
        geometry:{type:"Point",coordinates:[p.lon,p.lat]}}))});
    controls.append(choices,save);block.append(node("p","Longitude and latitude · offline projection","muted"),svg,controls,output);
  }
  window.renderFlokiComponents = function(container,items){
    container.replaceChildren(...items.map(component=>{
      const block=node("section",undefined,"generated-component");block.append(node("h3",component.title));
      if(component.type==="table")interactiveTable(block,component);
      else if(component.type==="bars"){
        const max=Math.max(1,...component.items.map(x=>x.value));for(const x of component.items){const row=node("div",undefined,"bar-row");row.append(node("span",x.label));const meter=node("meter");meter.min=0;meter.max=max;meter.value=x.value;row.append(meter,node("strong",String(x.value)));block.append(row);}
      }else if(component.type==="line")lineChart(block,component);
      else if(component.type==="calculator")calculator(block,component);
      else if(component.type==="form")localForm(block,component);
      else if(component.type==="map")pointMap(block,component);
      return block;
    }));
  };
})();
