(() => {
  if (globalThis.__wechatVoiceReceiptInstalled) return;
  globalThis.__wechatVoiceReceiptInstalled = true;
  const sessions = new Set();
  const holdCodes = new Set(["AltLeft","AltRight","ControlLeft","ControlRight"]);
  function soleHoldModifier(code, ev) {
    if (!holdCodes.has(code) || ev.shiftKey || ev.metaKey) return false;
    return code.startsWith("Alt") ? ev.altKey && !ev.ctrlKey : ev.ctrlKey && !ev.altKey;
  }
  function emptyAttempt(s) {
    return s.released && !s.applied && !s.composing && !s.interim && !s.end && !s.shortStarted;
  }

  function editor() {
    const el = document.activeElement;
    if (!el || !document.hasFocus() || document.hidden) return null;
    if (el.isContentEditable) return el;
    if ((el instanceof HTMLTextAreaElement || el instanceof HTMLInputElement && ["text","search"].includes(el.type))
        && !el.disabled && !el.readOnly) return el;
    return null;
  }
  function caret(el) {
    if (!el.isContentEditable) return el.selectionStart === el.selectionEnd ? el.selectionStart : null;
    const sel = getSelection();
    if (!sel || !sel.isCollapsed || !sel.rangeCount || !el.contains(sel.anchorNode)) return null;
    return sel.getRangeAt(0).cloneRange();
  }
  function advanced(el, before) {
    const after = caret(el);
    if (before === null || after === null) return false;
    return typeof after === "number" ? after > before :
        before.compareBoundaryPoints(Range.START_TO_START, after) < 0;
  }
  function live(s) {return sessions.has(s) && s.el === editor();}
  function rememberInsert(s, before) {
    const after = caret(s.el);
    // Script can replace a textarea's value without firing any event or
    // changing its length. Only a live, observed DOM range qualifies here.
    if (s.el.isContentEditable) {
      const span = before.cloneRange();
      span.setEnd(after.endContainer,after.endOffset);
      s.output = span;
      // A field can keep the same length while its application replaces all
      // inserted nodes. Any subsequent mutation conservatively revokes proof.
      s.outputObserver = new MutationObserver(() => {s.output = null;});
      s.outputObserver.observe(s.el,{characterData:true,childList:true,subtree:true});
    }
    s.writtenAt = performance.now();
  }
  function retained(s) {
    if (!s.output || performance.now()-s.writtenAt < 600 || !live(s)) return false;
    if (s.output.collapsed || !s.el.contains(s.output.commonAncestorContainer)) return false;
    if (s.el.checkVisibility && !s.el.checkVisibility({opacityProperty:true,visibilityProperty:true})) return false;
    return [...s.output.getClientRects()].some(r=>r.width>0 && r.height>0 &&
      r.bottom>0 && r.right>0 && r.top<innerHeight && r.left<innerWidth);
  }
  function cancel(s,reason="target") {
    if (!sessions.delete(s)) return;
    s.outputObserver?.disconnect();
    for (const type of editEvents) s.el.removeEventListener(type,s.observe,true);
    clearTimeout(s.timer);
    if (s.token) chrome.runtime.sendMessage({op:"lost",id:s.id,token:s.token,reason,stage:s.stage}).catch(()=>{});
  }
  function connectionExpired(s) {
    return s.token && performance.now()-s.lastReply >= (s.released ? 650 : 4000);
  }
  async function poll(s) {
    if (!live(s)) {cancel(s); return;}
    if (connectionExpired(s)) {cancel(s,"transport_expired"); return;}
    let timeout;
    try {
      const visible = retained(s);
      const msg = {op:s.token ? "live" : "bind", id:s.id, token:s.token, rev:++s.rev, ack:s.ack, applied:s.applied, pasteKey:s.pasteKey,stage:s.stage,retained:visible && s.applied,retainedComposition:visible && s.shortFinal === true};
      if (!s.token) msg.holdCode = s.code;
      // A service-worker reply can be delayed independently of its loopback
      // fetch. Retire that request without accepting a late reply for a new rev.
      const result = await Promise.race([chrome.runtime.sendMessage(msg), new Promise(resolve => {
        timeout = setTimeout(()=>resolve({transportTemporary:true}), 550);
      })]);
      if (!live(s)) {cancel(s); return;}
      if (connectionExpired(s)) {cancel(s,"transport_expired"); return;}
      if (result?.transportTemporary) {retryTransport(s); return;}
      if (!result || (!s.token && !result.token)) {cancel(s); return;}
      s.lastReply = performance.now();
      if (result.token) {
        s.token = result.token;
        // Local host matched both the armed side-specific key and its unchanged
        // hardware revision. An ordinary Ctrl cannot retire another receipt.
        for (const other of sessions)
          if (other !== s && other.code === s.code && emptyAttempt(other)) cancel(other,"no_composition");
      }
      const changed = s.ack !== result.check;
      s.ack = result.check;
      s.timer = setTimeout(()=>poll(s), changed ? 0 : (s.released ? 90 : 350));
    } catch {retryTransport(s);}
    finally {clearTimeout(timeout);}
  }
  function retryTransport(s) {
    if (!sessions.has(s)) return;
    const now = performance.now();
    // Pre-release retries observe only the same still-live editor. The host
    // cannot authorize any key before release, a fresh echo and a real paste.
    const canObserve = s.released ? now-s.lastReply < 600 :
      now-s.lastReply < 4000 && now-s.started < 125000;
    if (s.token && live(s) && canObserve)
      s.timer = setTimeout(()=>poll(s),s.released ? 40 : 150);
    else cancel(s,"transport_expired");
  }
  const editEvents = ["compositionstart","compositionend","paste","input"];
  window.addEventListener("keydown", ev => {
    if (!ev.isTrusted || ev.repeat) return;
    // Windows reserves VK_NONAME. The host's own health probe can send
    // this inert edge immediately before the real right-Alt release.
    if (ev.key === "Unidentified" && ev.keyCode === 252 &&
        [...sessions].some(s=>!s.released && soleHoldModifier(s.code,ev))) return;
    for (const s of sessions) if (s.released) {
      s.shortBlocked = true;
      if (s.shortFinal) s.output = null;
    }
    if (soleHoldModifier(ev.code,ev)) {
      const candidates = [...sessions];
      if (sessions.size >= 3 || candidates.some(s=>!s.released) ||
          candidates.filter(s=>s.code !== ev.code || !emptyAttempt(s)).length >= 2) return;
      const el = editor();
      if (!el || !el.contains(ev.target) || caret(el) === null) return;
      const s = {el, code:ev.code, id:crypto.randomUUID(), rev:0, ack:0, token:null, released:false, started:performance.now(),
                   composing:false, interim:false, end:0, paste:0, before:null, applied:false,stage:0};
      s.observe = ev => {
        const type = ev.type;
        if (type==="compositionstart") s.stage |= ev.isTrusted ? 1 : 2;
        if (type==="compositionend") s.stage |= ev.isTrusted ? 4 : 8;
        // Chromium can dispatch WeType's composition cleanup as untrusted. It
        // only starts a short correlation window. The OS paste and the actual
        // insertion into this editor must both be trusted and follow it.
        if (ev.isTrusted || type==="compositionend") observe(s,type,ev);
      };
      for (const type of editEvents) el.addEventListener(type,s.observe,true);
      sessions.add(s);
      poll(s);
    } else if (!ev.isComposing && !["ControlLeft","ControlRight","ShiftLeft","ShiftRight","Process"].includes(ev.code)) {
      for (const s of sessions) {
        if (s.released && !s.applied && (ev.code==="KeyV" || ev.key.toLowerCase()==="v" || ev.keyCode===86) &&
            ev.ctrlKey && !ev.altKey && !ev.metaKey && !ev.shiftKey) s.pasteKey=true;
        else if (!["Alt","Control","Shift","Process"].includes(ev.key))
          cancel(s,s.end ? "other_key_after_end" : "other_key_before_end");
      }
    }
  },true);
  window.addEventListener("keyup", ev => {
    if (ev.isTrusted && holdCodes.has(ev.code)) for (const s of sessions) {
      if (s.code !== ev.code) continue;
      if (!s.released) {
        s.upAt = performance.now();
        if (!s.token || s.upAt-s.lastReply >= 650) {cancel(s,"transport_expired"); continue;}
      }
      s.released = true;
    }
  },true);
  for (const type of ["pointerdown","pagehide","focusout","blur","contextmenu"]) {
    window.addEventListener(type, ev => {if (ev.isTrusted) for (const s of sessions) cancel(s);},true);
  }
  document.addEventListener("visibilitychange",()=>{if(document.hidden) for (const s of sessions) cancel(s);},true);
  function observe(s,type,ev) {
      if (!live(s) || !s.el.contains(ev.target)) return;
      if (s.applied || s.shortFinal) {
        if (type === "input" || type === "compositionstart") s.output = null;
        return;
      }
      if (type === "compositionstart") {
        if (s.released) {
          if (s.shortBlocked || s.composing || s.interim || s.end || s.shortStarted || performance.now()-s.upAt > 4000) {
            cancel(s,"late_composition"); return;
          }
          s.shortStarted = true;
          s.shortBase = caret(s.el);
          return;
        }
        s.composing = true;s.stage |= 16;
      } else if (type === "input" && ev.inputType === "insertCompositionText") {
        if (s.composing && !s.released && ev.isComposing) {s.interim = true;s.stage |= 32;}
        if (s.shortStarted && !s.shortBlocked && ev.isComposing) s.shortInput = true;
      } else if (type === "compositionend") {
        // The end event is only a timing hint. A separate storage-only result
        // requires real interim typing, retained DOM and a native idle stamp.
        if (s.shortStarted && !s.shortBlocked && s.shortInput && s.el.isContentEditable && advanced(s.el,s.shortBase)) {
          rememberInsert(s,s.shortBase);
          s.shortFinal = true;
          return;
        }
        if (!s.composing || !s.released || !s.interim) {cancel(s,"unpaired_composition"); return;}
        s.composing = false;
        s.end = performance.now();s.stage |= 64;
      } else if (type === "paste") {
        if (!s.end || s.composing || !s.pasteKey || performance.now()-s.end > 1500 || s.paste) {cancel(s,"unexpected_paste"); return;}
        s.paste = performance.now();s.stage |= 128;
        s.before = caret(s.el);
      } else if (type === "input" && ev.inputType === "insertFromPaste" && !ev.isComposing &&
                 s.paste && performance.now()-s.paste < 400 && advanced(s.el,s.before)) {
        s.applied = true;
        rememberInsert(s,s.before);
      } else {cancel(s,"unexpected_edit");}
  }
})();
