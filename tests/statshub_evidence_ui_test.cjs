const assert = require("node:assert/strict");
const fs = require("fs");
class Node {
  constructor(tag, props, kids) { this.tag=tag; this.props=props||{}; this.kids=kids.flat(Infinity).filter(x=>x!=null&&x!==false&&x!==true); this.value=String(this.props.value??""); this.disabled=false; }
  replaceChildren(...kids) { this.kids=kids.flat(Infinity).filter(x=>x!=null&&x!==false&&x!==true); }
  append(...kids){this.kids.push(...kids);}
  addEventListener(event, callback){this.props["on"+event]=callback;}
}
const h = (tag,props,...kids)=>new Node(tag,props,kids);
const walk = (n, check)=>Array.isArray(n)?n.flatMap(x=>walk(x,check)):n instanceof Node?[...(check(n)?[n]:[]),...walk(n.kids,check)]:[];
let requests=[], route;
const t = {title:"Recorded test board",columns:["Observed","Value"],rows:[["Player A",3]]};
global.HQ={
  h,T:x=>"/t/1/"+x, show:x=>x==null?"–":String(x),
  get: async url=>{ requests.push(url); if(url.endsWith("/players"))return {players:[{tid:1,name:"Player A"},{tid:1,name:"Player B"},{tid:2,name:"Other"}]};
    return {category:new URL(url,"http://local").searchParams.get("category"),tables:[t],note:"Observed only",covered:1,total:2,fixtures:[{id:42,number:4}],summary:{Wins:1,Losses:0}}; },
  select:(label,items,value,pick)=>h("select",{label,items,value,pick}),
  section:(title,more,...kids)=>h("section",{title},kids), grid:(cols,rows)=>h("table",null,rows.map(r=>cols.map(c=>c[1](r)))),
  note:(x)=>h("p",null,x),empty:(title,text)=>h("p",null,title,text),
  go:(path)=>{route=path;},
};
require("../static/statshub/evidence.js");
(async()=>{
  const ov={tournament:{id:1},teams:[{id:1,name:"Team A"},{id:2,name:"Team B"}]};
  let body=await HQ.evidence({args:["evidence"]},ov);
  const selector=walk(body,n=>n.tag==="select"&&n.props.label==="Report")[0];
  const categories=selector.props.items.flatMap(g=>g.items.map(x=>x[0]));
  assert.equal(categories.length,17);
  for(const category of categories.filter(x=>x!=="dependency")){
    body=await HQ.evidence({args:["evidence",category]},ov);
    assert.ok(walk(body,n=>n.tag==="table").length,category);
    assert.ok(requests.at(-1).includes("category="+category),category);
  }
  body=await HQ.evidence({args:["evidence","investment","draft"]},ov);
  assert.match(requests.at(-1),/category=investment&source=draft/);
  walk(body,n=>n.tag==="select"&&n.props.label==="Acquisition")[0].props.pick("auction");
  assert.equal(route,"/t/1/stats/evidence/investment/auction");
  body=await HQ.evidence({args:["evidence","rating"]},ov);
  walk(body,n=>n.tag==="input")[0].value="82";
  walk(body,n=>n.tag==="form")[0].props.onsubmit({preventDefault(){}});
  assert.equal(route,"/t/1/stats/evidence/rating/82");
  body=await HQ.evidence({args:["evidence","qual","strength","42"]},ov);
  assert.match(requests.at(-1),/model=strength&fixture=42/);
  walk(body,n=>n.tag==="select"&&n.props.label==="Forecast model")[0].props.pick("neutral");
  assert.equal(route,"/t/1/stats/evidence/qual/neutral/42");
  body=await HQ.evidence({args:["evidence","dependency"]},ov);
  let checks=walk(body,n=>n.props.type==="checkbox");
  assert.equal(checks.length,2);
  checks.forEach(n=>n.props.onchange({target:{checked:true}}));
  walk(body,n=>n.props.type==="number")[0].value="30";
  walk(body,n=>n.tag==="form")[0].props.onsubmit({preventDefault(){}});
  await new Promise(resolve=>setImmediate(resolve));
  assert.match(requests.at(-1),/category=dependency&team=1&player=Player\+A&player=Player\+B&threshold=30/);
  assert.ok(walk(body,n=>n.tag==="table").length);
  walk(body,n=>n.tag==="select"&&n.props.label==="Team")[0].props.pick("2");
  assert.equal(walk(body,n=>n.props.type==="checkbox").length,1);
  console.log("JS interaction check: 17 categories, investment source, rating, forecast model/fixture, dependency query, team change.");
})().catch(err=>{console.error(err);process.exit(1)});
