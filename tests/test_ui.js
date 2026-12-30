"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const html = fs.readFileSync("web/index.html", "utf8");
const allScripts = [...html.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g)].map(match => match[1]);
assert.ok(allScripts.some(source => source.includes("'/client-log'") && source.includes('unhandledrejection')),
  "loopback error reporter is installed before the app scripts");
const scripts = allScripts.filter(source => !source.includes("'/client-log'"));
assert.equal(scripts.length, 2, "controller script and embedded desktop-app script exist");
scripts.forEach((source, index) => new vm.Script(source, {filename:`lanloom-ui-${index}.js`}));
const inlineScript = [null, scripts[0]];
const appScript = scripts[1];
const ids = [...html.matchAll(/\bid="([^"]+)"/g)].map(match => match[1]);
assert.equal(new Set(ids).size, ids.length, "control ids must be unique");
const requiredControls = ["language","theme","state","dot","live-dot","view","screen","liveText","stats","msg","url","pin","connect","screen-picker","quality","qualityVal","reload","clip","fullscreen","fullscreen2","keyboardToggle","pick","file","fileMsg"];
for (const id of requiredControls) assert.ok(ids.includes(id), `interactive control exists: ${id}`);
const desktopControls = ["meshStart","meshAuto","meshLogin","meshLogout","meshStatus","netLive","netGo","netPeer","netStatus","netStats","netDown","netUp","netQuality","netAdvice","netTitle","tailBox","tailBadge","tailHint","tailRefresh","tailAddress","tailCopy","tailPick","tailAllow","tailOff","appTabs","tabHost","tabRemote","hostView","hostHeading","hostStateText","hostDot","hostVersion","hostAddress","hostAddressWarning","hostQrCard","hostQrIp","hostQrBox","hostQrUrl","hostQrVersion","copyAddress","hostPin","copyPin","rotatePin","editPin","pinEditor","newPin","savePin","cancelPin","pinFeedback","hostDiscovery","hostMac","deviceName","deviceTag","hostSleep","hostAuto","hostDisconnect","hostClients","hostQuit","hostToast","goRemote","controllerView"];
for (const id of desktopControls) assert.ok(ids.includes(id), `embedded desktop control exists: ${id}`);
for (const marker of ["prefers-reduced-motion",".glass","localStorage","frameTimeout","updateScreens","Blob"]) {
  assert.ok(html.includes(marker), `resilience and UI marker: ${marker}`);
}
assert.ok(/max-width:\s*740px/.test(html), "tablet layout exists");
assert.ok(/max-width:\s*390px/.test(html), "small phone layout exists");
assert.ok(inlineScript[1].includes("const dict={zh:{") && inlineScript[1].includes("en:{"), "both locales exist");
assert.ok(inlineScript[1].includes("video.focus"), "touch targets keyboard-ready display");
for (const marker of ["e.pointerType!=='mouse'", "video.onpointermove=e=>", "pressedPointers=new Map()", "e.button===1?'middle'", "video.onpointercancel=releasePointer", "kind:'scroll',dx,dy", "e.deltaX*scale", "document.addEventListener('keydown'"]) {
  assert.ok(inlineScript[1].includes(marker), `keyboard touchpad and pointer behavior: ${marker}`);
}
assert.ok(inlineScript[1].includes("two-finger horizontal/vertical scroll"), "Chinese and English controls explain touchpad scrolling");
for (const marker of ["/^\\/desktop\\/([^/]+)\\/?$/", "const token=decodeURIComponent(match[1])", "apiBase=location.origin", "body.classList.add('desktop-app')", "X-Lanloom-Host-Token", "apiBase+'/host/state'", "apiBase+'/host/action'", "apiBase+'/host/ready'", "body.dataset.view=next", "hostAction('set_sleep_guard'", "hostAction('set_autostart'", "hostAction('rotate_pin'", "hostAction('disconnect_all'", "hostAction('quit'", "copyByLang={zh:{", "en:{"]) {
  assert.ok(appScript.includes(marker), `embedded UI behavior: ${marker}`);
}
assert.ok(!html.includes('target="_blank"') && !html.includes("window.open"), "the app never opens a separate browser window from its UI");

const handlersStart = inlineScript[1].indexOf("let video=$('view')");
const handlersEnd = inlineScript[1].indexOf("document.addEventListener('keydown'", handlersStart);
assert.ok(handlersStart >= 0 && handlersEnd > handlersStart, "pointer and wheel handlers have a testable boundary");
const sent = [];
let clock = 20;
const captures = new Set();
const wheelHandlers = new Map();
const view = {
  clientHeight: 500,
  getBoundingClientRect: () => ({left:0,top:0,width:100,height:100}),
  setPointerCapture: id => captures.add(id),
  hasPointerCapture: id => captures.has(id),
  addEventListener: (name, handler, options) => wheelHandlers.set(name, {handler,options}),
  focus: () => {},
};
const documentStub = {};
const ctx = {
  $: id => id === "view" ? view : {naturalWidth:0,naturalHeight:0},
  connected: true,
  lastSent: 0,
  performance: {now: () => clock},
  send: event => sent.push(JSON.parse(JSON.stringify(event))),
  document: documentStub,
};
vm.runInNewContext(inlineScript[1].slice(handlersStart,handlersEnd), ctx, {filename:"touchpad-handlers.js"});
const pointer = (pointerId,pointerType,button=0) => ({pointerId,pointerType,button,clientX:25,clientY:75,preventDefault(){}});
view.onpointermove(pointer(1,"mouse"));
assert.equal(sent.length,1,"touchpad hover moves the remote pointer without a button press");
assert.equal(sent[0].kind,"move");
clock+=20;
view.onpointermove(pointer(2,"touch"));
assert.equal(sent.length,1,"uncaptured touch movement does not become unintended remote mouse movement");
for (const [button,name] of [[0,"left"],[1,"middle"],[2,"right"]]) {
  const event=pointer(10+button,"mouse",button);
  view.onpointerdown(event);
  view.onpointerup(event);
  assert.equal(sent.at(-2).kind,"down");
  assert.equal(sent.at(-2).button,name);
  assert.equal(sent.at(-1).kind,"up");
  assert.equal(sent.at(-1).button,name);
}
const cancel=pointer(20,"mouse",0);
view.onpointerdown(cancel);
view.onpointercancel(cancel);
assert.equal(sent.at(-1).kind,"up","cancelled drag releases the remote mouse button");
const wheel=wheelHandlers.get("wheel");
assert.ok(wheel && wheel.options.passive===false,"wheel input is non-passive so the page does not steal touchpad scrolling");
let prevented=false;
wheel.handler({deltaX:140,deltaY:-70,deltaMode:0,clientX:25,clientY:75,preventDefault(){prevented=true}});
assert.equal(prevented,true);
assert.equal(sent.at(-1).kind,"scroll");
assert.equal(sent.at(-1).dx,2,"horizontal trackpad scrolling is preserved");
assert.equal(sent.at(-1).dy,-1,"vertical trackpad scrolling is preserved");
console.log(`PASS · ${ids.length} unique UI controls · touchpad hover/click/drag/2-axis scroll behavior`);

(async () => {
  function makeEl(id) {
    const classes = new Set();
    return {
      id, dataset:{}, hidden:false, disabled:false, value:"", textContent:"", className:"",
      attrs:{}, listeners:{},
      classList:{
        add:(...items) => items.forEach(item => classes.add(item)),
        remove:(...items) => items.forEach(item => classes.delete(item)),
        toggle:(item, force) => { if(force===undefined) classes.has(item)?classes.delete(item):classes.add(item); else if(force) classes.add(item); else classes.delete(item); },
        contains:item => classes.has(item),
      },
      setAttribute(key, value) { this.attrs[key] = String(value); },
      getAttribute(key) { return this.attrs[key] ?? null; },
      addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); },
      click() { for (const fn of this.listeners.click || []) fn({}); },
      appendChild() {}, focus() {}, select() {}, remove() {},
      setPointerCapture() {}, hasPointerCapture() { return false; },
      style:{},
    };
  }
  const elements = new Map();
  for (const id of desktopControls.concat(["language","url","pin"])) elements.set(id, makeEl(id));
  const heading = makeEl("heading");
  heading.dataset.d = "hostHeading";
  const body = makeEl("body");
  body.classList = {
    values:new Set(),
    add(...items) { items.forEach(item => this.values.add(item)); },
    remove(...items) { items.forEach(item => this.values.delete(item)); },
    toggle(item, force) { if (force === undefined ? !this.values.has(item) : force) this.values.add(item); else this.values.delete(item); return this.values.has(item); },
    contains(item) { return this.values.has(item); },
  };
  const document = {
    body, hidden:false, pointerLockElement:null, fullscreenElement:null,
    getElementById: id => elements.get(id) || null,
    querySelectorAll: selector => selector === ".app-tab" ? [elements.get("tabHost"), elements.get("tabRemote")] : selector === "[data-d]" ? [heading] : [],
    addEventListener() {}, createElement: () => makeEl("temp"),
    exitPointerLock() {}, exitFullscreen() {},
  };
  elements.get("tabHost").dataset.view = "host";
  elements.get("tabRemote").dataset.view = "remote";
  elements.get("url").value = "";
  elements.get("pin").value = "";
  elements.get("language").value = "zh";
  let state = {name:"Lanloom Flow", version:"0.2.0", port:8765, address:"http://192.168.1.8:8765", pin:"123456", sleep_guard:false, autostart:false, clients:1, ready:true, error:"", desktop_page_ready:false, install_url:"http://192.168.1.8:8765/install?v=1.0.18", install_qr:'<svg xmlns="http://www.w3.org/2000/svg"></svg>', apk_available:true, apk_version:"1.0.18", address_conflicts:[]};
  const fetchCalls = [];
  const actions = [];
  const clipboard = { value:"" };
  const apiBase = "http://127.0.0.1:8765";
  const respond = data => ({ok:true, status:200, json:async () => data});
  async function fetchMock(url, options = {}) {
    fetchCalls.push({url, options});
    if (url === apiBase + "/host/state") return respond({...state});
    if (url === apiBase + "/host/ready") return respond({ok:true});
    if (url === apiBase + "/host/action") {
      const payload = JSON.parse(options.body);
      actions.push(payload);
      if (payload.action === 'net_start') state={...state,meter:{...state.meter,serial:1,phase:'udp',active:payload.value}};
      if (payload.action === 'net_cancel') state={...state,meter:{...state.meter,phase:'cancelled',active:''}};
      if (payload.action === "set_sleep_guard") state = {...state, sleep_guard:payload.value};
      if (payload.action === "set_autostart") state = {...state, autostart:payload.value};
      if (payload.action === "rotate_pin") state = {...state, pin:"654321", clients:0};
      if (payload.action === "set_pin") state = {...state, pin:payload.value, clients:0};
      if (payload.action === "set_discovery") state = {...state, discovery:payload.value};
      if (payload.action === "set_share_mac") state = {...state, share_mac:payload.value};
      if (payload.action === "disconnect_all") state = {...state, clients:0};
      return respond({...state});
    }
    throw Error("unexpected URL " + url);
  }
  const windowStub = {};
  const desktopContext = {
    document, location:{pathname:"/desktop/test-token/", origin:apiBase},
    window:windowStub, navigator:{clipboard:{writeText:async text => { clipboard.value = text; }}},
    confirm:() => true, fetch:fetchMock, setTimeout, clearTimeout, setInterval:() => 1, clearInterval(){},
    URL, Blob, performance:{now:() => 20},
  };
  vm.runInNewContext(appScript, desktopContext, {filename:"desktop-app-ui.js"});
  const flush = async () => { await new Promise(resolve => setImmediate(resolve)); await Promise.resolve(); };
  await flush();
  assert.equal(elements.get("appTabs").hidden, false, "embedded app navigation becomes visible inside the executable window");
  assert.equal(body.dataset.view, "host");
  assert.equal(body.classList.contains("desktop-app"), true);
  assert.equal(elements.get("hostAddress").textContent, "http://192.168.1.8:8765");
  assert.equal(elements.get("hostPin").textContent, "123 456");
  assert.equal(elements.get("hostStateText").textContent, "1 台设备已连接");
  assert.equal(elements.get("url").value, "http://127.0.0.1:8765", "remote tab points at the embedded local host");
  assert.equal(elements.get("pin").value, "123456");
  assert.equal(elements.get("hostDisconnect").disabled, false);
  assert.ok(fetchCalls.some(call => call.url === apiBase + "/host/ready" && call.options.method === "POST"), "embedded page announces it is loaded inside WebView");
  assert.equal(fetchCalls[0].options.headers["X-Lanloom-Host-Token"], "test-token");
  assert.equal(windowStub.__lanloomDesktop.state().pin, "123456");
  assert.equal(elements.get("hostAddressWarning").hidden, true, "no subnet warning on a clean LAN");
  assert.equal(elements.get("hostQrIp").textContent, "192.168.1.8", "QR card shows the bare computer address");
  assert.equal(elements.get("hostQrUrl").textContent, "http://192.168.1.8:8765/install?v=1.0.18", "QR card shows the versioned install URL");
  assert.equal(elements.get("hostQrVersion").textContent, "控制端版本 · v1.0.18", "QR card shows the controller version");
  assert.ok(elements.get("hostQrBox").innerHTML.includes("<svg"), "QR SVG from the host snapshot is rendered in the host card");
  assert.equal(elements.get("hostQrCard").classList.contains("off"), false, "QR card is active when a LAN address exists");

  state = {...state, address_conflicts:[{kind:"tether", adapter:"以太网 4", address:"192.168.0.2", subnet:"192.168.0.0/24"}]};
  await windowStub.__lanloomDesktop.refresh();
  assert.equal(elements.get("hostAddressWarning").hidden, false, "a same-subnet tether conflict is surfaced on the host page");
  assert.match(elements.get("hostAddressWarning").textContent, /USB 网络共享/, "the warning names the tethering adapter kind");
  assert.match(elements.get("hostAddressWarning").textContent, /以太网 4/, "the warning names the offending adapter");
  assert.match(elements.get("hostAddressWarning").textContent, /192\.168\.0\.0\/24/, "the warning shows the colliding subnet");
  state = {...state, address_conflicts:[]};
  await windowStub.__lanloomDesktop.refresh();
  assert.equal(elements.get("hostAddressWarning").hidden, true, "unplugging the tether clears the warning on the next poll");

  elements.get("hostSleep").click();
  await flush();
  assert.deepEqual(actions.at(-1), {action:"set_sleep_guard", value:true});
  assert.equal(elements.get("hostSleep").getAttribute("aria-pressed"), "true");
  assert.equal(elements.get("hostToast").textContent, "设置已保存");

  elements.get("hostAuto").click();
  await flush();
  assert.deepEqual(actions.at(-1), {action:"set_autostart", value:true});
  assert.equal(elements.get("hostAuto").getAttribute("aria-pressed"), "true");

  elements.get("copyAddress").click();
  await flush();
  assert.equal(clipboard.value, "http://192.168.1.8:8765");
  assert.equal(elements.get("hostToast").textContent, "地址已复制");

  elements.get("tabRemote").click();
  assert.equal(body.dataset.view, "remote");
  assert.equal(elements.get("tabRemote").classList.contains("active"), true);
  assert.equal(elements.get("tabHost").getAttribute("aria-selected"), "false");
  elements.get("tabHost").click();
  assert.equal(body.dataset.view, "host");
  await flush();

  elements.get("rotatePin").click();
  await flush();
  assert.equal(actions.at(-1).action, "rotate_pin");
  assert.equal(elements.get("hostPin").textContent, "654 321");
  assert.equal(elements.get("pin").value, "654321", "new code updates the pre-filled local connection field");
  assert.equal(elements.get("hostDisconnect").disabled, true, "no disconnect action when there are no clients");
  assert.equal(elements.get("hostToast").textContent, "新配对码已生效");

  elements.get('editPin').click();
  assert.equal(elements.get('pinEditor').hidden, false);
  const submitPin = () => elements.get('pinEditor').listeners.submit[0]({preventDefault(){}});
  elements.get('newPin').value = '123';
  await submitPin();
  assert.equal(elements.get('pinFeedback').hidden, false);
  assert.equal(actions.at(-1).action, 'rotate_pin');
  elements.get('newPin').value = '001249';
  await submitPin();
  await flush();
  assert.deepEqual(actions.at(-1), {value:'001249',action:'set_pin'});
  assert.equal(elements.get('pinEditor').hidden, true);
  assert.equal(elements.get('newPin').value, '');
  assert.equal(elements.get('hostPin').textContent, '001 249');
  elements.get('hostDiscovery').click();
  await flush();
  assert.equal(actions.at(-1).action,'set_discovery');
  assert.equal(elements.get('hostMac').disabled,false);
  elements.get('hostMac').click();
  await flush();
  assert.equal(actions.at(-1).action,'set_share_mac');
  state={...state,tail:{state:'ready',address:'100.65.1.1:8765',choices:[{name:'Phone',ip:'100.65.1.2'}]}};
  assert.equal(elements.get('netGo').disabled,true);
  state.meter={phase:'idle',devices:[{id:'paired-1',ip:'100.65.1.2',stream:{target:3.2,mbps:2.46,fps:53.1,ack:101,measured:true}}]};
  await windowStub.__lanloomDesktop.refresh();
  assert.equal(elements.get('netGo').disabled,false);
  assert.ok(elements.get('netLive').textContent.includes('测速调节中'));
  assert.ok(elements.get('netLive').textContent.includes('2.46 Mbps / 53.1 FPS'));
  elements.get('netGo').click();await flush();
  assert.deepEqual(actions.at(-1),{value:'paired-1',action:'net_start'});
  assert.equal(elements.get('netGo').textContent,'取消测速');
  elements.get('netGo').click();await flush();
  assert.deepEqual(actions.at(-1),{value:1,action:'net_cancel'});
  state.meter={...state.meter,phase:'done',result:{extended:true,multi:42.5,udpRate:20.8,offered:23.9,burstLoss:13,down:32.54,up:4.98,rtt:80,loaded:264,jitter:11,loss:2.5,total:40,received:39,route:'direct',initial:'direct',at:'20:00:00',peer:'100.65.1.2'}};
  await windowStub.__lanloomDesktop.refresh();
  assert.equal(elements.get('netDown').textContent,'32.5 Mbps');
  assert.ok(elements.get('netQuality').textContent.includes('39/40'));
  assert.ok(elements.get('netQuality').textContent.includes('264.0 ms'));
  assert.ok(elements.get('netQuality').textContent.includes('四路 TCP 42.5 Mbps'));
  assert.ok(elements.get('netQuality').textContent.includes('UDP 20.8 Mbps / 实发 23.9 Mbps'));
  state.meter.result.target=3.6;await windowStub.__lanloomDesktop.refresh();
  assert.ok(elements.get('netQuality').textContent.includes('3.6 Mbps'));
  assert.ok(elements.get('netAdvice').textContent.includes('拥堵'));
  Object.assign(state.meter.result,{videoTransport:'UDP',down:3.37,udpRate:23.68,burstLoss:0.99,loaded:79,loss:0,target:15});
  await windowStub.__lanloomDesktop.refresh();
  assert.equal(elements.get('netDown').textContent,'23.7 Mbps · UDP');
  assert.ok(elements.get('netQuality').textContent.includes('单路 TCP 3.4 Mbps'));
  assert.ok(elements.get('netAdvice').textContent.includes('2K'));
  state.meter.devices[0].stream={transport:'UDP',codec:'H.265',directUdp:true,mode:3,encoded:14.5,sent:14.1,rx:13.8,rxFps:59.8,mbps:12.8,fps:56.4,ack:88,target:15};
  await windowStub.__lanloomDesktop.refresh();
  assert.ok(elements.get('netLive').textContent.includes('自定义'));
  assert.ok(elements.get('netLive').textContent.includes('移动端实收 13.80 Mbps / 59.8 FPS'));
  state.meter.result.received=0;state.meter.result.loss=null;await windowStub.__lanloomDesktop.refresh();
  assert.ok(elements.get('netQuality').textContent.includes('不能判定'));
  elements.get('meshStart').click();await flush();assert.equal(actions.at(-1).action,'mesh_start');
  state.mesh={enabled:true,login:true,state:'NeedsLogin'};await windowStub.__lanloomDesktop.refresh();
  assert.equal(elements.get('meshLogin').hidden,false);
  elements.get('meshLogin').click();await flush();assert.equal(actions.at(-1).action,'mesh_login');
  elements.get('meshAuto').click();await flush();assert.deepEqual(actions.at(-1),{action:'mesh_auto',value:true});
  state.mesh={enabled:true,login:false,state:'Running',auto:true,remembered:true};await windowStub.__lanloomDesktop.refresh();
  assert.equal(elements.get('meshAuto').getAttribute('aria-pressed'),'true');
  assert.equal(elements.get('tailOff').hidden,false);
  assert.equal(elements.get('tailAllow').textContent,'允许并记住');
  assert.equal(elements.get('meshLogout').hidden,false);assert.equal(elements.get('meshLogin').hidden,true);
  elements.get('meshLogout').click();await flush();assert.equal(actions.at(-1).action,'mesh_logout');
  state.mesh={enabled:false};await windowStub.__lanloomDesktop.refresh();
  elements.get('tailRefresh').click(); await flush();
  assert.equal(actions.at(-1).action,'tail_refresh');
  assert.equal(elements.get('tailAddress').textContent,'100.65.1.1:8765');
  assert.equal(elements.get('tailAllow').disabled,true);
  elements.get('tailPick').value='100.65.1.2';
  elements.get('tailPick').listeners.change[0]();
  state.tail.peer='100.65.1.2';state.tail.route='direct';
  elements.get('tailAllow').click();await flush();
  assert.deepEqual(actions.at(-1),{value:'100.65.1.2',action:'tail_allow'});
  assert.ok(elements.get('tailBadge').textContent.includes('直连'));
  elements.get('tailOff').click();await flush();
  assert.deepEqual(actions.at(-1),{value:'',action:'tail_allow'});
  elements.get("language").value = "en";
  for (const handler of elements.get("language").listeners.change || []) handler({});
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.equal(heading.textContent, "Your PC, ready when you are.");
  assert.equal(elements.get("hostStateText").textContent, "Waiting for a device");
  elements.get("hostSleep").click();
  await flush();
  assert.equal(actions.at(-1).action, "set_sleep_guard");
  assert.equal(actions.at(-1).value, false, "the toggle uses the new server state after a language redraw");
  assert.equal(elements.get("hostToast").textContent, "Settings saved");
  state = {...state, address_conflicts:[{kind:"tether", adapter:"Ethernet 4", address:"192.168.0.2", subnet:"192.168.0.0/24"}]};
  await windowStub.__lanloomDesktop.refresh();
  assert.match(elements.get("hostAddressWarning").textContent, /USB tethering/, "conflict warning is bilingual");
  assert.match(elements.get("hostAddressWarning").textContent, /Ethernet 4/);
  state = {...state, install_url:"", install_qr:""};
  await windowStub.__lanloomDesktop.refresh();
  assert.equal(elements.get("hostQrCard").classList.contains("off"), true, "QR card hides itself when no LAN address is available");
  assert.equal(elements.get("hostQrBox").innerHTML, "", "stale QR image is cleared");
  console.log("PASS · embedded desktop host UI · token auth · tabs · toggles · copy · rotate PIN · bilingual");
})().catch(error => { console.error(error); process.exitCode = 1; });
