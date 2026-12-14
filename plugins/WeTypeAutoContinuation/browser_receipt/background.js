const endpoint = "http://127.0.0.1:47862/receipt";

function siteId(origin) {
  return "site_" + Array.from(new TextEncoder().encode(origin), n => n.toString(16).padStart(2,"0")).join("");
}

chrome.action.onClicked.addListener(async tab => {
  const page = new URL(tab.url);
  if (!["https:", "http:"].includes(page.protocol)) return;
  const origin = page.protocol + "//" + page.hostname + "/*";
  const id = siteId(origin);
  // Request in the extension-action gesture, before waiting for storage/IPC.
  if (!(await chrome.permissions.request({origins:[origin]}))) return;
  const existing = await chrome.scripting.getRegisteredContentScripts({ids:[id]});
  if (existing.length) {
    // Keep the matching tab IDs before removing the site's URL permission.
    const siteTabs = await chrome.tabs.query({url: origin});
    const tabIds = new Set([tab.id]);
    for (const candidate of siteTabs) {
      if (candidate.id != null && candidate.url && siteOrigin(candidate.url) === origin) {
        tabIds.add(candidate.id);
      }
    }
    await chrome.scripting.unregisterContentScripts({ids:[id]});
    await chrome.permissions.remove({origins:[origin]});
    await Promise.allSettled(Array.from(tabIds, tabId =>
      chrome.action.setBadgeText({tabId, text:"OFF"})
    ));
    return;
  }
  await chrome.scripting.registerContentScripts([{id, matches:[origin], js:["receipt.js"], runAt:"document_start", persistAcrossSessions:true}]);
  await chrome.scripting.executeScript({target:{tabId:tab.id}, files:["receipt.js"]});
  await chrome.action.setBadgeText({tabId:tab.id, text:"ON"});
});

chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (sender.id !== chrome.runtime.id || sender.frameId !== 0 || !sender.tab || !sender.documentId) return;
  (async () => {
    const origin = new URL(sender.url);
    const allowed = origin.protocol + "//" + origin.hostname + "/*";
    const tab = await chrome.tabs.get(sender.tab.id);
    const window = await chrome.windows.get(tab.windowId);
    if (!(await chrome.permissions.contains({origins:[allowed]}))) return null;
    if (!(await chrome.scripting.getRegisteredContentScripts({ids:[siteId(allowed)]})).length) return null;
    // An already bound document may revoke its own token after losing focus.
    // Bind and live challenges always require foreground ownership.
    if (msg.op !== "lost" && (!tab.active || !window.focused)) return null;
    const event = {op:msg.op, client:tab.id + "/" + sender.documentId + "/" + msg.id};
    if (msg.op === "bind") event.holdCode = msg.holdCode;
    if (Number.isInteger(msg.stage)) event.stage=msg.stage;
    if (msg.op === "lost") event.reason=msg.reason;
    if (msg.op !== "bind") Object.assign(event,{token:msg.token, rev:msg.rev, ack:msg.ack, applied:msg.applied, pasteKey:msg.pasteKey,retained:msg.retained,retainedComposition:msg.retainedComposition});
    let response;
    try {
      response = await fetch(endpoint, {
        method:"POST", cache:"no-store", redirect:"error", credentials:"omit",
        headers:{"Content-Type":"application/json","X-ClickPilot-Witness":"1"},
        body:JSON.stringify(event), signal:AbortSignal.timeout(300)
      });
    } catch {
      return {transportTemporary:true};
    }
    if (response.status >= 500) return {transportTemporary:true};
    return response.ok ? response.json() : null;
  })().then(reply, () => reply({transportTemporary:true}));
  return true;
});

function siteOrigin(url) {
  const page = new URL(url);
  if (!["https:", "http:"].includes(page.protocol)) return null;
  return page.protocol + "//" + page.hostname + "/*";
}

async function registeredOrigins() {
  const scripts = await chrome.scripting.getRegisteredContentScripts();
  const origins = new Set();
  for (const script of scripts) {
    for (const match of script.matches || []) origins.add(match);
  }
  return origins;
}

async function refreshSiteBadges(tabId) {
  const origins = await registeredOrigins();
  const tabs = tabId == null ? await chrome.tabs.query({}) : [await chrome.tabs.get(tabId)];
  for (const tab of tabs) {
    if (!tab || !tab.id || !tab.url) continue;
    let origin;
    try { origin = siteOrigin(tab.url); } catch { continue; }
    if (origin && origins.has(origin)) {
      await chrome.action.setBadgeText({tabId: tab.id, text: "ON"});
    }
  }
}

chrome.runtime.onStartup.addListener(() => refreshSiteBadges());
chrome.runtime.onInstalled.addListener(() => refreshSiteBadges());
chrome.tabs.onUpdated.addListener((tabId, info) => {
  if (info.status === "complete" || info.url) return refreshSiteBadges(tabId);
});
