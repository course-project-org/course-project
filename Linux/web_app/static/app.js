/* global window, document, fetch */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const state = {
    lastLogId: 0,
    facesKey: "",
    shotsKey: "",
    mappingKey: "",
    polling: false,
    streamRetryTimer: null,
  };

  const AUTH_TEXT = {
    OWNER: "机主已认证",
    UNKNOWN: "陌生人",
    NONE: "画面无人脸",
    OFF: "身份校验未启用",
    INIT: "身份等待中",
  };

  function escapeHtml(text) {
    return String(text).replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[ch]));
  }

  function showToast(message, isError = false) {
    const el = $("toast");
    el.textContent = message;
    el.classList.toggle("error", isError);
    el.hidden = false;
    window.clearTimeout(showToast._timer);
    showToast._timer = window.setTimeout(() => { el.hidden = true; }, 2400);
  }

  async function requestJSON(url, options) {
    const resp = await fetch(url, options);
    let data = {};
    try { data = await resp.json(); } catch (_) { /* ignore */ }
    if (!resp.ok) {
      throw new Error(data.error || `请求失败（${resp.status}）`);
    }
    return data;
  }

  async function postJSON(url, body) {
    return requestJSON(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
  }

  function setPill(id, text, level) {
    const el = $(id);
    el.textContent = text;
    el.className = "pill" + (level ? " " + level : "");
  }

  function formatUptime(seconds) {
    const s = Math.max(0, Number(seconds) || 0);
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const sec = s % 60;
    if (h > 0) return `${h}h ${m}m ${sec}s`;
    if (m > 0) return `${m}m ${sec}s`;
    return `${sec}s`;
  }

  function appendLogs(logs) {
    if (!Array.isArray(logs) || !logs.length) return;
    const box = $("logBox");
    const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
    const frag = document.createDocumentFragment();
    logs.forEach((entry) => {
      const line = document.createElement("div");
      line.className = `log-line ${entry.kind || "event"}`;
      const time = document.createElement("span");
      time.className = "log-time";
      time.textContent = entry.time || "";
      const kind = document.createElement("span");
      kind.className = "log-kind";
      kind.textContent = (entry.kind || "log").toUpperCase();
      const text = document.createElement("span");
      text.className = "log-text";
      text.textContent = entry.text || "";
      line.append(time, kind, text);
      frag.appendChild(line);
    });
    box.appendChild(frag);
    while (box.children.length > 400) box.removeChild(box.firstChild);
    if (nearBottom) box.scrollTop = box.scrollHeight;
  }

  function updateStatus(data) {
    const serial = data.serial || {};
    const rt = data.runtime || {};
    const st = serial.state || {};
    const serialOk = !!serial.connected;

    setPill("pillSerial", serialOk ? `串口 ${serial.port} 已连接` : `串口 ${serial.port} 未连接`, serialOk ? "ok" : "bad");
    $("serialPort").textContent = `${serial.port} @ ${serial.baudrate || 115200}`;
    $("lastReply").textContent = serial.last_reply || "--";

    if (rt.camera_open) {
      setPill("pillCamera", `摄像头 ${rt.camera_index} 在线`, "ok");
    } else if (!rt.running) {
      setPill("pillCamera", "摄像头未启动", "warn");
    } else {
      setPill("pillCamera", "摄像头离线", "bad");
    }
    if (rt.voice_ready) {
      setPill("pillVoice", "语音已就绪", "ok");
    } else if (rt.voice_error) {
      setPill("pillVoice", "语音异常", "warn");
    } else {
      setPill("pillVoice", "语音启动中…", "warn");
    }

    const auth = rt.auth_status || "INIT";
    const authLevel = auth === "OWNER" ? "ok" : auth === "UNKNOWN" ? "bad" : "warn";
    setPill("pillAuth", AUTH_TEXT[auth] || auth, authLevel);
    $("liveAuth").textContent = `AUTH ${auth}`;
    $("liveAuth").className = "chip " + (auth === "OWNER" ? "chip-ok" : auth === "UNKNOWN" ? "chip-red" : "");
    $("liveFps").textContent = `FPS ${rt.fps != null ? Number(rt.fps).toFixed(1) : "--"}`;
    $("liveOwner").textContent = auth === "UNKNOWN" ? "陌生人" : auth === "OWNER" ? (rt.current_member || "默认机主") : "--";
    $("liveGesture").textContent = rt.gesture || "--";
    $("liveAction").textContent = rt.last_action || "--";

    // 状态卡片
    updateStateItem("stateLED", st.LED ? "开启" : "关闭", !!st.LED, false);
    updateStateItem("stateBLINK", st.BLINK ? "闪烁中" : "关闭", !!st.BLINK, false);
    const alarmActive = !!st.BEEP && String(rt.last_action || "").toLowerCase().includes("alarm");
    const beepText = alarmActive ? "持续报警" : st.BEEP ? "响铃中" : "静音";
    updateStateItem("stateBEEP", beepText, !!st.BEEP && !alarmActive, alarmActive);
    updateStateItem("stateUPTIME", formatUptime(st.UPTIME), false, false);

    const faces = Array.isArray(rt.faces) ? rt.faces : [];
    $("faceListText").textContent = faces.length
      ? faces.map((f) => f.label).join(" / ")
      : "--";

    const errorBox = $("streamError");
    if (rt.camera_open) {
      errorBox.classList.remove("show");
    } else {
      errorBox.classList.add("show");
      errorBox.querySelector("span").textContent = rt.camera_error || "请确认手机 iVCam 已连接，或检查摄像头索引";
    }

    $("serverClock").textContent = data.server_time || new Date().toLocaleTimeString();
  }

  function updateStateItem(id, valueText, active, alarm) {
    const el = $(id);
    el.querySelector(".state-value").textContent = valueText;
    el.classList.toggle("active", !!active);
    el.classList.toggle("alarm", !!alarm);
  }

  function renderFaces(info) {
    const key = JSON.stringify(info);
    if (key === state.facesKey) return;
    state.facesKey = key;
    const members = info.members || [];
    $("memberCount").textContent = `${info.total_members || 0} 人`;
    $("sampleCount").textContent = `${info.total_samples || 0} 张样本`;
    $("thresholdText").textContent = `阈值 ${Number(info.threshold || 0).toFixed(2)}`;
    const grid = $("memberGrid");
    if (!members.length) {
      grid.innerHTML = '<div class="shot-empty">尚未录入人脸模板，请运行 enroll_face.py 录入。</div>';
      return;
    }
    grid.innerHTML = members.map((m) => {
      const initial = m.default ? "机" : escapeHtml((m.name || "?").slice(0, 1));
      const badge = m.default ? '<span class="member-badge">默认机主</span>' : "";
      const err = m.error ? `<div class="member-meta" style="color:#fca5a5">读取失败：${escapeHtml(m.error)}</div>` : "";
      return `
        <div class="member-card">
          <div class="member-avatar ${m.default ? "default" : ""}">${initial}</div>
          <div class="member-info">
            <div class="member-name">${escapeHtml(m.name)}${badge}</div>
            <div class="member-meta">样本：${m.samples} 张 · 特征 ${m.dim} 维<br>更新：${escapeHtml(m.updated)}<br>文件：${escapeHtml(m.file)} · ${escapeHtml(m.size_text)}</div>
            ${err}
          </div>
        </div>`;
    }).join("");
  }

  function renderScreenshots(shots) {
    const key = (shots || []).map((s) => `${s.name}:${s.timestamp}`).join("|");
    if (key === state.shotsKey) return;
    state.shotsKey = key;
    $("shotCount").textContent = `${shots.length} 张`;
    const grid = $("shotGrid");
    if (!shots.length) {
      grid.innerHTML = '<div class="shot-empty">暂无陌生人报警截图。未录入人脸持续出现约 1 秒后会自动保存。</div>';
      return;
    }
    grid.innerHTML = "";
    shots.forEach((shot) => {
      const item = document.createElement("div");
      item.className = "shot-item";
      const img = document.createElement("img");
      img.src = shot.url;
      img.alt = shot.name;
      img.loading = "lazy";
      const overlay = document.createElement("div");
      overlay.className = "shot-overlay";
      const name = document.createElement("div");
      name.className = "shot-name";
      name.textContent = shot.name;
      const meta = document.createElement("div");
      meta.className = "shot-meta";
      meta.textContent = `${shot.time} · ${shot.size_text}`;
      overlay.append(name, meta);
      item.append(img, overlay);
      item.addEventListener("click", () => openLightbox(shot));
      grid.appendChild(item);
    });
  }

  function openLightbox(shot) {
    $("lightboxImg").src = shot.url;
    $("lightboxCaption").textContent = `${shot.name} · ${shot.time} · ${shot.size_text}`;
    $("lightbox").hidden = false;
  }

  function renderMappings(data) {
    const key = JSON.stringify([data.voice_commands, data.gesture_actions]);
    if (key === state.mappingKey) return;
    state.mappingKey = key;
    const voiceCommands = data.voice_commands || [];
    const chips = $("voiceChips");
    chips.innerHTML = "";
    $("voiceMapping").innerHTML = "";
    const preferred = ["开灯", "关灯", "闪烁", "报警", "停止报警"];
    const allKeywords = [];
    voiceCommands.forEach((group) => {
      group.keywords.forEach((kw) => allKeywords.push(kw));
      const row = document.createElement("div");
      row.className = "mapping-item";
      row.innerHTML = `<code>${escapeHtml(group.command)}</code><span>${escapeHtml(group.keywords.join(" / "))}</span>`;
      $("voiceMapping").appendChild(row);
    });
    preferred.filter((kw) => allKeywords.includes(kw)).forEach((kw) => {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "quick-chip";
      chip.textContent = kw;
      chip.addEventListener("click", () => {
        $("voiceInput").value = kw;
        sendVoice();
      });
      chips.appendChild(chip);
    });
    // 手势映射追加到映射区
    (data.gesture_actions || []).forEach((g) => {
      const row = document.createElement("div");
      row.className = "mapping-item";
      const commands = [g.command, ...(g.extra || [])].join(" + ");
      row.innerHTML = `<code>${escapeHtml(commands)}</code><span>手势 ${escapeHtml(g.gesture)}</span>`;
      $("voiceMapping").appendChild(row);
    });
  }

  async function sendCommand(command) {
    try {
      await postJSON("/api/command", { command });
      showToast(`已发送 ${command}`);
    } catch (err) {
      showToast(err.message || "发送失败", true);
    }
  }

  async function sendVoice() {
    const input = $("voiceInput");
    const text = input.value.trim();
    const result = $("voiceResult");
    if (!text) {
      result.textContent = "请先输入语音文本";
      result.className = "voice-result bad";
      return;
    }
    try {
      const data = await postJSON("/api/voice", { text });
      result.textContent = `“${text}” → ${data.command}（已发送）`;
      result.className = "voice-result ok";
      showToast(`语音匹配 ${data.command}`);
    } catch (err) {
      result.textContent = err.message || "未匹配到指令";
      result.className = "voice-result bad";
      showToast(err.message || "未匹配到指令", true);
    }
  }

  async function sendGesture(gesture) {
    try {
      const data = await postJSON("/api/gesture", { gesture });
      showToast(`手势 ${gesture} → ${(data.commands || []).join("+")}`);
    } catch (err) {
      showToast(err.message || "手势触发失败", true);
    }
  }

  async function pollState() {
    if (state.polling) return;
    state.polling = true;
    try {
      const data = await requestJSON(`/api/state?since=${state.lastLogId}`);
      if (!data.ok) throw new Error(data.error || "状态读取失败");
      updateStatus(data);
      renderFaces(data.faces_info || {});
      renderScreenshots(data.screenshots || []);
      renderMappings(data);
      appendLogs(data.logs || []);
      if (typeof data.log_id === "number") state.lastLogId = Math.max(state.lastLogId, data.log_id);
    } catch (err) {
      setPill("pillSerial", "服务连接中断", "bad");
    } finally {
      state.polling = false;
    }
  }

  function bindEvents() {
    document.querySelectorAll("[data-command]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const command = btn.getAttribute("data-command");
        btn.disabled = true;
        await sendCommand(command);
        btn.disabled = false;
      });
    });
    document.querySelectorAll("[data-gesture]").forEach((btn) => {
      btn.addEventListener("click", () => sendGesture(btn.getAttribute("data-gesture")));
    });
    $("btnVoiceSend").addEventListener("click", sendVoice);
    $("voiceInput").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") sendVoice();
    });
    $("btnReconnect").addEventListener("click", async () => {
      try {
        await postJSON("/api/serial/reconnect", {});
        showToast("已重新连接串口");
        await pollState();
      } catch (err) {
        showToast(err.message || "重连失败", true);
      }
    });
    $("refreshShots").addEventListener("click", async () => {
      state.shotsKey = "";
      await pollState();
      showToast("截图列表已刷新");
    });
    $("btnClearLog").addEventListener("click", () => { $("logBox").innerHTML = ""; });
    $("lightboxClose").addEventListener("click", () => { $("lightbox").hidden = true; });
    $("lightbox").addEventListener("click", (ev) => {
      if (ev.target === $("lightbox")) $("lightbox").hidden = true;
    });
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") $("lightbox").hidden = true;
    });
    const streamImg = $("streamImg");
    streamImg.addEventListener("error", () => {
      if (state.streamRetryTimer) return;
      state.streamRetryTimer = window.setTimeout(() => {
        state.streamRetryTimer = null;
        streamImg.src = `/api/stream?t=${Date.now()}`;
      }, 1500);
    });
  }

  bindEvents();
  pollState();
  window.setInterval(pollState, 800);
})();
