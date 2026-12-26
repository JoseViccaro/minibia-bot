// MiniBia Bot HUD Client Application
document.addEventListener("DOMContentLoaded", () => {
  // DOM Elements - Status & Badges
  const badgeStatus = document.getElementById("badge-status");
  const badgeFsm = document.getElementById("badge-fsm");
  const badgeMode = document.getElementById("badge-mode");
  const badgeFps = document.getElementById("badge-fps");

  // DOM Elements - Controls
  const btnStart = document.getElementById("btn-start");
  const btnPause = document.getElementById("btn-pause");
  const btnResume = document.getElementById("btn-resume");
  const btnEmergencyStop = document.getElementById("btn-emergency-stop");
  const modeSelect = document.getElementById("mode-select");
  const btnSetMode = document.getElementById("btn-set-mode");

  // DOM Elements - Vitals & Telemetry
  const hpBar = document.getElementById("hp-bar");
  const hpText = document.getElementById("hp-text");
  const manaBar = document.getElementById("mana-bar");
  const manaText = document.getElementById("mana-text");
  const coordX = document.getElementById("coord-x");
  const coordY = document.getElementById("coord-y");
  const coordZ = document.getElementById("coord-z");

  // DOM Elements - Combat
  const targetName = document.getElementById("target-name");
  const engagementStatus = document.getElementById("engagement-status");
  const targetHp = document.getElementById("target-hp");

  // DOM Elements - Route Manager
  const routeSelect = document.getElementById("route-select");
  const btnLoadRoute = document.getElementById("btn-load-route");
  const activeRouteName = document.getElementById("active-route-name");
  const activeRouteProgress = document.getElementById("active-route-progress");
  const recordRouteName = document.getElementById("record-route-name");
  const btnRecordToggle = document.getElementById("btn-record-toggle");

  // DOM Elements - Stream & Canvas
  const streamCanvas = document.getElementById("stream-canvas");
  const canvasCtx = streamCanvas.getContext("2d");
  const streamStatus = document.getElementById("stream-status");
  const streamStatusText = document.getElementById("stream-status-text");

  // DOM Elements - Footer
  const hudMessageLog = document.getElementById("hud-message-log");
  const hudClock = document.getElementById("hud-clock");

  let isRecording = false;

  // Clock update
  function updateClock() {
    const now = new Date();
    hudClock.textContent = now.toTimeString().split(" ")[0];
  }
  setInterval(updateClock, 1000);
  updateClock();

  function logMsg(msg, isError = false) {
    hudMessageLog.textContent = msg;
    hudMessageLog.style.color = isError ? "var(--accent-red)" : "var(--text-muted)";
  }

  // Dashboard auth token: entered by the user (printed in the server console
  // when ephemeral, or set via DASHBOARD_TOKEN) and kept only in
  // sessionStorage. It is never put in a URL.
  const TOKEN_KEY = "minibiaDashboardToken";
  function getToken() {
    let token = sessionStorage.getItem(TOKEN_KEY);
    if (!token) {
      token = window.prompt(
        "Dashboard token (shown in the server console, or your DASHBOARD_TOKEN):"
      );
      if (token) sessionStorage.setItem(TOKEN_KEY, token.trim());
    }
    return token ? token.trim() : "";
  }
  function forgetToken() {
    sessionStorage.removeItem(TOKEN_KEY);
  }

  // REST API Client Helpers
  async function apiCall(endpoint, method = "GET", body = null, retried = false) {
    try {
      const options = {
        method,
        headers: {
          "Content-Type": "application/json",
          "X-Dashboard-Token": getToken(),
        },
      };
      if (body) {
        options.body = JSON.stringify(body);
      }
      const res = await fetch(endpoint, options);
      if (res.status === 401 && !retried) {
        forgetToken();
        return apiCall(endpoint, method, body, true);
      }
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail?.message || data.detail || `HTTP Error ${res.status}`);
      }
      return data;
    } catch (err) {
      logMsg(`API Error: ${err.message}`, true);
      throw err;
    }
  }

  // Update Status Badges
  function updateStatusBadges(status, mode, fsm, fps, degradedReason) {
    if (status) {
      badgeStatus.textContent = status;
      badgeStatus.className = `badge-value status-${status.toLowerCase()}`;
    }
    if (mode) {
      // mode is the effective mode; flag degradation so a requested
      // active mode that fell back to observe-only is never hidden.
      badgeMode.textContent = degradedReason ? `${mode} (degraded)` : mode;
      badgeMode.title = degradedReason || "";
    }
    if (fsm) {
      badgeFsm.textContent = fsm;
    }
    if (fps !== undefined) {
      badgeFps.textContent = parseFloat(fps).toFixed(1);
    }
  }

  // Update Telemetry UI
  function handleTelemetry(t) {
    updateStatusBadges(t.status, t.mode, t.fsm_state, t.fps, t.control_degraded_reason);

    // Player Vitals: null means unknown (detector failed), not 0%/100%.
    if (t.player) {
      const hpKnown = t.player.hp_percent !== null && t.player.hp_percent !== undefined;
      const hp = hpKnown ? Math.max(0, Math.min(100, t.player.hp_percent)) : 0;
      hpBar.style.width = `${hp}%`;
      hpText.textContent = hpKnown ? `${hp.toFixed(1)}%` : "unknown";

      const manaKnown = t.player.mana_percent !== null && t.player.mana_percent !== undefined;
      const mana = manaKnown ? Math.max(0, Math.min(100, t.player.mana_percent)) : 0;
      manaBar.style.width = `${mana}%`;
      manaText.textContent = manaKnown ? `${mana.toFixed(1)}%` : "unknown";

      coordX.textContent = t.player.x !== null && t.player.x !== undefined ? t.player.x : "?";
      coordY.textContent = t.player.y !== null && t.player.y !== undefined ? t.player.y : "?";
      coordZ.textContent = t.player.z !== null && t.player.z !== undefined ? t.player.z : "?";
    }

    // Perception reliability: log transitions so failures are visible.
    if (t.perception) {
      const failures = (t.perception.critical_failures || []).join(",");
      const signature = failures || "ok";
      if (signature !== handleTelemetry._perceptionSignature) {
        handleTelemetry._perceptionSignature = signature;
        if (failures) {
          logMsg(`Perception degraded (${failures}); actuation blocked.`);
        } else {
          logMsg("Perception reliable.");
        }
      }
    }

    // Combat
    if (t.combat) {
      targetName.textContent = t.combat.target_name || "None";
      engagementStatus.textContent = t.combat.engagement_status || "IDLE";
      const targetHpKnown = t.combat.target_hp_percent !== null && t.combat.target_hp_percent !== undefined;
      targetHp.textContent = targetHpKnown ? `${t.combat.target_hp_percent.toFixed(0)}%` : "unknown";
    }

    // Route
    if (t.route) {
      activeRouteName.textContent = t.route.name || "None";
      activeRouteProgress.textContent = `WP: ${t.route.waypoint_index || 0} / ${t.route.total_waypoints || 0}`;
    }
  }

  // WebSockets Setup with Auto-Reconnect
  let telemetryWs = null;
  let streamWs = null;

  function connectTelemetryWs() {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const host = window.location.host || "127.0.0.1:8000";
    telemetryWs = new WebSocket(`${protocol}//${host}/ws/telemetry`, ["minibia-dashboard", `token.${getToken()}`]);

    telemetryWs.onopen = () => {
      logMsg("Telemetry WebSocket connected.");
    };

    telemetryWs.onmessage = (event) => {
      try {
        const telemetry = JSON.parse(event.data);
        handleTelemetry(telemetry);
      } catch (e) {
        // Ignored or ping responses
      }
    };

    telemetryWs.onclose = (event) => {
      if (event.code === 4401) forgetToken();
      setTimeout(connectTelemetryWs, 2000);
    };

    telemetryWs.onerror = () => {
      telemetryWs.close();
    };
  }

  function connectStreamWs() {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const host = window.location.host || "127.0.0.1:8000";
    streamWs = new WebSocket(`${protocol}//${host}/ws/stream`, ["minibia-dashboard", `token.${getToken()}`]);
    streamWs.binaryType = "blob";

    streamWs.onopen = () => {
      streamStatus.className = "indicator-dot connected";
      streamStatusText.textContent = "CONNECTED";
    };

    streamWs.onmessage = (event) => {
      if (event.data instanceof Blob) {
        const img = new Image();
        const url = URL.createObjectURL(event.data);
        img.onload = () => {
          canvasCtx.clearRect(0, 0, streamCanvas.width, streamCanvas.height);
          canvasCtx.drawImage(img, 0, 0, streamCanvas.width, streamCanvas.height);
          URL.revokeObjectURL(url);
        };
        img.src = url;
      }
    };

    streamWs.onclose = (event) => {
      if (event.code === 4401) forgetToken();
      streamStatus.className = "indicator-dot disconnected";
      streamStatusText.textContent = "DISCONNECTED";
      setTimeout(connectStreamWs, 2000);
    };

    streamWs.onerror = () => {
      streamWs.close();
    };
  }

  // Route List Loader
  async function refreshRoutes() {
    try {
      const data = await apiCall("/api/routes");
      routeSelect.innerHTML = '<option value="">-- Select Saved Route --</option>';
      if (data.routes && data.routes.length > 0) {
        data.routes.forEach((r) => {
          const opt = document.createElement("option");
          opt.value = r.id;
          opt.textContent = `${r.name} (${r.waypoint_count} wps)`;
          routeSelect.appendChild(opt);
        });
      }
    } catch (e) {
      logMsg("Failed to refresh routes list.", true);
    }
  }

  // Initial Status Fetch
  async function fetchInitialStatus() {
    try {
      const data = await apiCall("/api/status");
      updateStatusBadges(data.status, data.mode, data.telemetry?.fsm_state, data.fps, data.control_degraded_reason);
      if (data.telemetry) {
        handleTelemetry(data.telemetry);
      }
      if (data.requested_mode || data.mode) {
        modeSelect.value = data.requested_mode || data.mode;
      }
      if (data.loaded_route) {
        activeRouteName.textContent = data.loaded_route;
      }
    } catch (e) {
      logMsg("Failed fetching initial status", true);
    }
  }

  // Event Listeners - Bot Controls
  btnStart.addEventListener("click", async () => {
    try {
      const res = await apiCall("/api/control/start", "POST");
      logMsg(res.message);
      updateStatusBadges("RUNNING");
    } catch (e) {}
  });

  btnPause.addEventListener("click", async () => {
    try {
      const res = await apiCall("/api/control/pause", "POST");
      logMsg(res.message);
      updateStatusBadges("PAUSED");
    } catch (e) {}
  });

  btnResume.addEventListener("click", async () => {
    try {
      const res = await apiCall("/api/control/resume", "POST");
      logMsg(res.message);
      updateStatusBadges("RUNNING");
    } catch (e) {}
  });

  btnEmergencyStop.addEventListener("click", async () => {
    try {
      const res = await apiCall("/api/control/emergency-stop", "POST");
      logMsg(res.message, true);
      updateStatusBadges("STOPPED", null, "EMERGENCY_STOP");
    } catch (e) {}
  });

  btnSetMode.addEventListener("click", async () => {
    const selectedMode = modeSelect.value;
    try {
      const res = await apiCall("/api/control/mode", "POST", { mode: selectedMode });
      logMsg(res.message);
      badgeMode.textContent = selectedMode;
    } catch (e) {}
  });

  // Event Listeners - Route Management
  btnLoadRoute.addEventListener("click", async () => {
    const routeId = routeSelect.value;
    if (!routeId) {
      logMsg("Please select a route to load.", true);
      return;
    }
    try {
      const res = await apiCall(`/api/routes/${routeId}/load`, "POST");
      logMsg(`Route '${res.name}' loaded.`);
      activeRouteName.textContent = res.name;
    } catch (e) {}
  });

  btnRecordToggle.addEventListener("click", async () => {
    if (!isRecording) {
      const name = recordRouteName.value.trim() || `route_${Date.now()}`;
      try {
        await apiCall("/api/routes/record/start", "POST", { name });
        isRecording = true;
        btnRecordToggle.textContent = "⏹ Stop & Save";
        btnRecordToggle.classList.add("recording");
        logMsg(`Recording route '${name}'...`);
      } catch (e) {}
    } else {
      try {
        const res = await apiCall("/api/routes/record/stop", "POST");
        isRecording = false;
        btnRecordToggle.textContent = "⏺ Record";
        btnRecordToggle.classList.remove("recording");
        recordRouteName.value = "";
        logMsg(res.status === "DISCARDED"
          ? res.message
          : `Route '${res.name}' recorded & saved.`);
        refreshRoutes();
      } catch (e) {}
    }
  });

  // Start connections and polling
  fetchInitialStatus();
  refreshRoutes();
  connectTelemetryWs();
  connectStreamWs();
});
