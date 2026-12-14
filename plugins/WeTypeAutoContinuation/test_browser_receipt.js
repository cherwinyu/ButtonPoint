// Exercise the published content script without installing a browser extension.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const {test} = require("node:test");
const script = fs.readFileSync(path.join(__dirname,"browser_receipt","receipt.js"),"utf8");

class Channel {
  constructor() { this.listeners = {}; }
  addEventListener(name,fn) { (this.listeners[name] ??= new Set()).add(fn); }
  removeEventListener(name,fn) { this.listeners[name]?.delete(fn); }
  emit(name,event) { for (const fn of this.listeners[name] ?? []) fn({type:name, isTrusted:true, ...event}); }
}
async function exercise({fakePaste=false,missingPaste=false,typed=false,fakeInsert=false,advance=true,rapidRetry=false,
                         checkedOutput=false,editable=false,rollback=false,unfocus=false,delay=700,short=false,
                         noname=true,hidden=false,temporary=false,denied=false,modifiers={},
                         outageMs=0,releaseGap=0,blurWhileOffline=false,
                         holdCode="AltRight", armedCode=holdCode, releaseCode=holdCode, holdFlags={},
                         literalSpace=false}={}) {
  class TextArea extends Channel {
    selectionStart=3; selectionEnd=3;
    contains(other) { return this === other; }
  }
  const el=new TextArea(), win=new Channel(), doc=new Channel(), messages=[];
  const timers = new Map();
  let id=0, now=100, changed=()=>{};
  el.isContentEditable=editable;
  class Range {
    constructor(start,end) { this.start=start; this.endOffset=end; this.endContainer=el; this.commonAncestorContainer=el; }
    get collapsed() { return this.start===this.endOffset; }
    cloneRange() { return new Range(this.start,this.endOffset); }
    setEnd(node,offset) { this.endOffset=offset; }
    compareBoundaryPoints(_,other) { return this.start-other.start; }
    getClientRects() { return hidden ? [] : [{width:4,height:8,left:0,top:0,right:4,bottom:8}]; }
  }
  const getSelection=()=>({isCollapsed:true,rangeCount:1,anchorNode:el,getRangeAt:()=>new Range(el.selectionStart,el.selectionStart)});
  Object.assign(doc,{activeElement:el,hasFocus:()=>true});
  vm.runInNewContext(script,{
    document:doc,window:win, HTMLTextAreaElement:TextArea, HTMLInputElement:class {},
    chrome:{runtime:{async sendMessage(m) {
      messages.push(m);
      if (m.op==="live" && temporary) {
        temporary=false;
        now+=outageMs;
        if (blurWhileOffline) win.emit("blur",{target:el});
        return {transportTemporary:true};
      }
      if (m.op==="live" && denied) return null;
      return m.op==="bind" ? (m.holdCode===armedCode ? {token:"owned",check:0} : null) : {check:0};
    }}},
    crypto:{randomUUID:()=>"fresh"},performance:{now:()=>now},Range,getSelection,innerHeight:200,innerWidth:400,
    MutationObserver:class { constructor(fn) {changed=fn;} observe() {} disconnect() {} },
    setTimeout:fn=>{timers.set(++id,fn); return id;},clearTimeout:i=>timers.delete(i)
  });
  const key=(name,props)=>win.emit(name,{target:el,...props});
  const event=(name,props={})=>el.emit(name,{target:el,...props});
  async function advanceWithHeartbeats(ms) {
    while (ms > 0) {
      const step = Math.min(ms, 150);
      now += step; ms -= step;
      for (const [id,fn] of [...timers.entries()]) {timers.delete(id); await fn();}
    }
  }
  const hold={code:holdCode,key:holdCode.startsWith("Alt")?"Alt":holdCode.startsWith("Control")?"Control":" ",
              altKey:holdCode.startsWith("Alt"),ctrlKey:holdCode.startsWith("Control"),...holdFlags};
  key("keydown",hold);
  await new Promise(setImmediate);
  if(temporary || denied) {
    const ids=[...timers.entries()];
    for(const [id,fn] of ids) {timers.delete(id); await fn();}
    for(const [id,fn] of [...timers.entries()]) {timers.delete(id); await fn();}
  }
  if(short){
    if(noname) key("keydown",{code:"",key:"Unidentified",keyCode:252,altKey:hold.altKey,ctrlKey:hold.ctrlKey});
    key("keyup",{...hold,code:releaseCode});
    event("compositionstart");
    if(typed) key("keydown",{key:"Process",code:"KeyN",keyCode:229,isComposing:true});
    if(advance) el.selectionStart=el.selectionEnd=9;
    event("input",{inputType:"insertCompositionText",isComposing:true,isTrusted:!fakeInsert});
    event("compositionend",{isTrusted:false});
    if(rollback) changed();
    if(unfocus) win.emit("blur",{target:el});
    await advanceWithHeartbeats(delay);
    for(const fn of [...timers.values()]) await fn();
    return messages.some(m=>checkedOutput ? m.retainedComposition===true : m.applied===true);
  }
  event("compositionstart");
  event("input",{inputType:"insertCompositionText",isComposing:true});
  now+=releaseGap;
  key("keyup",{...hold,code:releaseCode});
  event("compositionend",{isTrusted:false});
  if(typed) key("keydown",{code:"KeyQ",key:"q"});
  if(literalSpace) key("keydown",{code:"Space",key:" "});
  key("keydown",{code:"",key:"v",ctrlKey:true,keyCode:86,...modifiers});
  if(!missingPaste) event("paste",{isTrusted:!fakePaste});
  if(advance) el.selectionStart=el.selectionEnd=9;
  event("input",{inputType:"insertFromPaste",isComposing:false,isTrusted:!fakeInsert});
  if(rollback) changed();
  if(unfocus) win.emit("blur",{target:el});
  await advanceWithHeartbeats(delay);
  for(const fn of [...timers.values()]) await fn();
  if(rapidRetry) {
    key("keydown",hold);
    await new Promise(setImmediate);
    key("keyup",hold);
    key("keydown",hold);
    await new Promise(setImmediate);
    return messages.filter(m=>m.op==="bind").length;
  }
  return messages.some(m=>checkedOutput ? m.retained===true : m.applied===true);
}
test("cleanup hint and real terminal insert can advance the caret",async()=>assert.equal(await exercise(),true));
for(const code of ["ControlLeft","ControlRight","AltLeft"])
  test("receipt follows the armed " + code,async()=>assert.equal(await exercise({holdCode:code}),true));
for(const rejected of [{holdCode:"Space"}, {holdCode:"ControlRight",armedCode:"AltRight"},
                       {holdCode:"ControlRight",releaseCode:"ControlLeft"},
                       {holdCode:"ControlRight",holdFlags:{shiftKey:true}}, {literalSpace:true}])
  test("wrong hold or unrelated edit cannot authorize " + JSON.stringify(rejected),
       async()=>assert.equal(await exercise(rejected),false));
test("one transient transport failure is recoverable inside the foreground lease",async()=>
  assert.equal(await exercise({temporary:true}),true));
test("same held document resumes after a 2.4 second local transport stall", async()=>
  assert.equal(await exercise({temporary:true,outageMs:2400}),true));
for (const config of [{releaseGap:651},{temporary:true,outageMs:4100},
                      {temporary:true,outageMs:2400,blurWhileOffline:true}]) {
  test("a stale release or lost editor cannot be revived " + JSON.stringify(config),
    async()=>assert.equal(await exercise(config),false));
}
test("explicit native or browser refusal revokes the target",async()=>
  assert.equal(await exercise({denied:true}),false));
test("retry binds after an empty probe with the previous receipt still live",
  async()=>assert.equal(await exercise({rapidRetry:true}),3));
for (const config of [{fakePaste:true},{missingPaste:true},{fakeInsert:true},{typed:true},{advance:false},
                      {modifiers:{altKey:true}},{modifiers:{shiftKey:true}},{modifiers:{metaKey:true}}]) {
  test("cleanup alone cannot confirm " + JSON.stringify(config),async()=>assert.equal(await exercise(config),false));
}
test("a retained DOM range produces a storage-only receipt",async()=>
  assert.equal(await exercise({editable:true,checkedOutput:true}),true));
for(const config of [{rollback:true},{delay:250},{unfocus:true},{editable:false},{fakeInsert:true},{missingPaste:true}]) {
  test("unproved retained text preserves audio " + JSON.stringify(config),async()=>
    assert.equal(await exercise({editable:true,checkedOutput:true,...config}),false));
}
test("retained short composition can only inform storage",async()=>{
  assert.equal(await exercise({short:true,editable:true,checkedOutput:true}),true);
  assert.equal(await exercise({short:true,editable:true}),false);
});
for(const config of [{rollback:true},{hidden:true},{delay:300},{unfocus:true},{editable:false},{fakeInsert:true},{typed:true},{advance:false}]) {
  test("short composition requires actual retained range " + JSON.stringify(config),async()=>
    assert.equal(await exercise({short:true,editable:true,checkedOutput:true,...config}),false));
}


test("manifest ships English and Chinese chrome catalogs and keeps the packed key", () => {
  const root = path.join(__dirname, "browser_receipt");
  const manifest = JSON.parse(fs.readFileSync(path.join(root, "manifest.json"), "utf8"));
  assert.equal(manifest.default_locale, "en");
  assert.equal(manifest.name, "__MSG_extensionName__");
  assert.equal(manifest.description, "__MSG_extensionDescription__");
  assert.equal(manifest.action.default_title, "__MSG_actionTitle__");
  assert.ok(manifest.key && manifest.key.startsWith("MIIBIjAN"));
  const en = JSON.parse(fs.readFileSync(path.join(root, "_locales/en/messages.json"), "utf8"));
  const zh = JSON.parse(fs.readFileSync(path.join(root, "_locales/zh_CN/messages.json"), "utf8"));
  assert.match(en.extensionName.message, /WeType/);
  assert.match(zh.extensionName.message, /微信语音接续/);
  assert.equal(en.actionTitle.message, "Enable or disable voice text receipts for this site");
  assert.equal(zh.actionTitle.message, "启用或停用当前网站的语音出字回执");
});

test("startup restores site badges and turning a site off updates all its tabs", async () => {
  const background = fs.readFileSync(path.join(__dirname, "browser_receipt", "background.js"), "utf8");
  const listeners = {};
  const event = name => ({addListener: fn => { listeners[name] = fn; }});
  const badges = new Map();
  const site = "https://example.com/*";
  const siteId = "site_" + Buffer.from(site).toString("hex");
  const otherSite = "https://other.example/*";
  const registered = new Map([[siteId, site], ["site_other", otherSite]]);
  const tabs = [
    {id: 11, url: "https://example.com/app", site},
    {id: 12, url: "https://example.com/second", site},
    {id: 13, url: "https://other.example/app", site: otherSite},
    {id: 14},
  ];
  let sitePermission = true;
  const chrome = {
    action: {
      onClicked: event("click"),
      setBadgeText: async ({tabId, text}) => { badges.set(tabId, text); },
    },
    runtime: {onMessage: event("message"), onStartup: event("startup"), onInstalled: event("installed")},
    scripting: {
      getRegisteredContentScripts: async ({ids} = {}) =>
        Array.from(registered, ([id, match]) => ({id, matches: [match]}))
          .filter(({id}) => !ids || ids.includes(id)),
      unregisterContentScripts: async ({ids}) => { for (const id of ids) registered.delete(id); },
    },
    tabs: {
      query: async ({url} = {}) => tabs.filter(tab => !url || tab.site === url).map(tab =>
        tab.site === site && !sitePermission ? {id: tab.id} : tab
      ),
      onUpdated: event("updated"),
    },
    permissions: {
      request: async () => true,
      remove: async ({origins}) => { if (origins.includes(site)) sitePermission = false; },
    },
  };
  vm.runInNewContext(background, {chrome, URL, Set, TextEncoder});
  await listeners.startup();
  assert.deepEqual([...badges], [[11, "ON"], [12, "ON"], [13, "ON"]]);

  await listeners.click(tabs[0]);
  assert.equal(registered.has(siteId), false);
  assert.equal(sitePermission, false);
  assert.deepEqual([...badges], [[11, "OFF"], [12, "OFF"], [13, "ON"]]);
});
