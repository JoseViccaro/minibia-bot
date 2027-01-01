// VitaShield client application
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

  // Local panel session: opening 127.0.0.1 in Safari, Chrome or another
  // browser creates an HttpOnly cookie, so no token is copied by hand or
  // shared between people. A manual token is only a fallback for an
  // installation with an explicit DASHBOARD_TOKEN; it stays in
  // sessionStorage and is never put in a URL.
  const TOKEN_KEY = "minibiaDashboardToken";
  let localSessionReady = false;
  function storedToken() {
    const token = sessionStorage.getItem(TOKEN_KEY);
    return token ? token.trim() : "";
  }
  function getToken() {
    let token = storedToken();
    if (!token && !localSessionReady) {
      token = window.prompt(
        "Clave de TU panel en este ordenador. No uses la de otra persona; " +
        "si no la tienes, cierra esto y abre Minibia Assist:"
      );
      if (token) sessionStorage.setItem(TOKEN_KEY, token.trim());
    }
    return token ? token.trim() : "";
  }
  function forgetToken() {
    sessionStorage.removeItem(TOKEN_KEY);
    localSessionReady = false;
  }
  async function bootstrapLocalSession() {
    if (storedToken() || localSessionReady) return localSessionReady;
    try {
      const res = await fetch("/api/local-session", { method: "POST" });
      localSessionReady = res.ok;
    } catch (e) {
      localSessionReady = false;
    }
    return localSessionReady;
  }
  function websocketProtocols() {
    const token = storedToken();
    return token
      ? ["minibia-dashboard", `token.${token}`]
      : ["minibia-dashboard"];
  }

  // Mac app entry: it opens the dashboard with a one-time local
  // code in the URL fragment (#login=...), which browsers never
  // send to the server. Exchange it for the token so Jose never
  // copies anything; the fragment is cleared immediately.
  async function bootstrapLocalLogin() {
    const match = window.location.hash.match(/login=([A-Za-z0-9._~-]+)/);
    if (!match) return;
    history.replaceState(null, "", window.location.pathname);
    try {
      const res = await fetch("/api/local-login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code: match[1] }),
      });
      if (res.ok) {
        const data = await res.json();
        if (data.token) sessionStorage.setItem(TOKEN_KEY, data.token);
      }
    } catch (e) { /* fall back to the token prompt */ }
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
        await bootstrapLocalSession();
        return apiCall(endpoint, method, body, true);
      }
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail?.message || data.detail || `HTTP Error ${res.status}`);
      }
      return data;
    } catch (err) {
      logMsg(`Error: ${err.message}`, true);
      throw err;
    }
  }

  const STATUS_ES = { IDLE: "En espera", RUNNING: "En marcha",
    PAUSED: "En pausa", STOPPED: "Parado",
    EMERGENCY_STOP: "Parada de emergencia" };
  const MODE_ES = { OBSERVE_ONLY: "Solo observar",
    MANUAL_ASSIST: "Asistencia manual", TARGETING_ONLY: "Solo objetivos",
    CAVEBOT: "Cavebot (avanzado)", AUTONOMOUS: "Autónomo (avanzado)" };

  // Iniciar/Pausar/Reanudar follow the coordinator status. RESUME
  // only resumes after PAUSE (the server answers 409 otherwise);
  // leaving it always enabled made it look broken in IDLE/RUNNING
  // (Jose, 2026-12-29). Disabled buttons say why, in Spanish.
  function updateControlButtons(status) {
    const states = {
      IDLE: [
        [false, "Arranca VitaShield"],
        [true, "Pausar solo funciona con VitaShield en marcha: pulsa Iniciar primero"],
        [true, "Reanudar solo sigue tras Pausar: pulsa Iniciar para arrancar"],
      ],
      STOPPED: [
        [false, "Arranca VitaShield"],
        [true, "Pausar solo funciona con VitaShield en marcha: pulsa Iniciar primero"],
        [true, "Reanudar solo sigue tras Pausar: pulsa Iniciar para arrancar"],
      ],
      RUNNING: [
        [true, "Ya está en marcha"],
        [false, "Pausa VitaShield: deja de curar hasta pulsar Reanudar"],
        [true, "Ya está en marcha; Reanudar es para después de Pausar"],
      ],
      PAUSED: [
        [true, "Está en pausa: pulsa Reanudar para seguir"],
        [true, "Ya está en pausa"],
        [false, "Sigue donde estaba, tras la pausa"],
      ],
    };
    const cfg = states[status];
    if (!cfg) return;
    [btnStart, btnPause, btnResume].forEach((btn, i) => {
      if (!btn) return;
      btn.disabled = cfg[i][0];
      btn.title = cfg[i][1];
    });
  }

  // Update Status Badges
  function updateStatusBadges(status, mode, fsm, fps, degradedReason) {
    if (status) {
      badgeStatus.textContent = STATUS_ES[status] || status;
      badgeStatus.className = `badge-value status-${status.toLowerCase()}`;
      updateControlButtons(status);
    }
    if (mode) {
      // mode is the effective mode; flag degradation so a requested
      // active mode that fell back to observe-only is never hidden.
      badgeMode.textContent = (MODE_ES[mode] || mode) + (degradedReason ? " (reducido)" : "");
      badgeMode.title = degradedReason || "";
    }
    if (fsm) {
      badgeFsm.textContent = STATUS_ES[fsm] || fsm;
    }
    if (fps !== undefined) {
      badgeFps.textContent = parseFloat(fps).toFixed(1);
    }
  }

  // Heal readiness banner: green only when healing would really
  // fire; otherwise every blocker with its fix, in Spanish.
  const healthBanner = document.getElementById("health-banner");
  // Hysteresis: while configuring a character the game window
  // gains/loses focus and ready/blocked can alternate every
  // re-check. A new state must stay stable this long before it
  // replaces the banner, so it does not flicker; a persistent
  // blocker still shows, just seconds later. Hard failures
  // (permissions) apply at once.
  const HEALTH_STABLE_MS = 4000;
  let healthDisplayedKey = null;
  let healthPendingKey = null;
  let healthPendingTimer = null;
  function applyHealthBanner(className, text, key) {
    if (healthPendingTimer) clearTimeout(healthPendingTimer);
    healthPendingTimer = null;
    healthPendingKey = null;
    healthDisplayedKey = key;
    healthBanner.className = className;
    healthBanner.textContent = text;
  }
  // stateKey identifies the state (ready, or the blocker codes),
  // not the exact text: progress like «Confirmando tu vida
  // (2/3)» updates in place instead of restarting the wait.
  function showHealthBanner(className, text, stateKey) {
    const key = stateKey || className;
    if (key === healthDisplayedKey) {
      // Same state: refresh text (progress) and cancel any
      // pending flip back.
      if (healthPendingTimer) clearTimeout(healthPendingTimer);
      healthPendingTimer = null;
      healthPendingKey = null;
      healthBanner.className = className;
      healthBanner.textContent = text;
      return;
    }
    // Green shows as soon as the readings gate allows it: the
    // stabilization count already proved the readings, so an
    // extra 4 s here was pure unexplained delay (Jose,
    // 2027-01-01). Hard failures also apply at once. Only a
    // new blocked state waits, so configuring does not flicker.
    if (healthDisplayedKey === null
        || className.includes("health-fail")
        || className.includes("health-ready")) {
      applyHealthBanner(className, text, key);
      return;
    }
    if (key === healthPendingKey) return; // already counting stability
    healthPendingKey = key;
    if (healthPendingTimer) clearTimeout(healthPendingTimer);
    healthPendingTimer = setTimeout(() => {
      if (healthPendingKey === key) applyHealthBanner(className, text, key);
    }, HEALTH_STABLE_MS);
  }
  function renderHealth(health) {
    if (!healthBanner || !health) return;
    const heal = health.heal || {};
    const failed = (health.checks || []).filter((c) => c.status === "fail");
    if (heal.ready && failed.length === 0) {
      showHealthBanner(
        "health-banner health-ready",
        `✓ Curación lista: si tu vida baja del umbral, curo solo con ${heal.heal_key || "tu tecla"}.`,
        "ready"
      );
      return;
    }
    // One short line per blocker, deduplicated: permission
    // failures already named by a blocker are not repeated.
    const lines = [];
    const seen = new Set();
    const add = (text) => {
      const key = text.toLowerCase();
      if (!seen.has(key)) { seen.add(key); lines.push(text); }
    };
    (heal.blockers || []).forEach((b) => {
      add("• " + b.message + (b.action ? ` ${b.action}` : ""));
    });
    const blockerText = lines.join(" ").toLowerCase();
    failed.forEach((c) => {
      const topic = c.name === "accessibility" ? "accesibilidad"
        : c.name === "screen_recording" ? "grabación" : null;
      if (topic && blockerText.includes(topic)) return;
      add("• " + c.message + (c.action ? ` ${c.action}` : ""));
    });
    const codes = (heal.blockers || []).map((b) => b.code).join(",");
    showHealthBanner(
      "health-banner " + (failed.length ? "health-fail" : "health-blocked"),
      "⚠ Ahora mismo NO curaría:\n" +
        (lines.join("\n") || "sin datos todavía."),
      "blocked:" + codes + ":" + failed.map((c) => c.name).join(",")
    );
  }

  // Update Telemetry UI
  function handleTelemetry(t) {
    if (t.health) renderHealth(t.health);
    updateStatusBadges(t.status, t.mode, t.fsm_state, t.fps, t.control_degraded_reason);

    // Player Vitals: null means unknown (detector failed), not 0%/100%.
    if (t.player) {
      const hpKnown = t.player.hp_percent !== null && t.player.hp_percent !== undefined;
      const hp = hpKnown ? Math.max(0, Math.min(100, t.player.hp_percent)) : 0;
      hpBar.style.width = `${hp}%`;
      hpText.textContent = hpKnown ? `${hp.toFixed(1)}%` : "sin lectura";

      const manaKnown = t.player.mana_percent !== null && t.player.mana_percent !== undefined;
      const mana = manaKnown ? Math.max(0, Math.min(100, t.player.mana_percent)) : 0;
      manaBar.style.width = `${mana}%`;
      manaText.textContent = manaKnown ? `${mana.toFixed(1)}%` : "sin lectura";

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
          logMsg(`Percepción reducida (${failures}); no se actúa.`);
        } else {
          logMsg("Percepción fiable.");
        }
      }
    }

    // Combat
    if (t.combat) {
      targetName.textContent = t.combat.target_name || "Ninguno";
      engagementStatus.textContent = STATUS_ES[t.combat.engagement_status] || t.combat.engagement_status || "En espera";
      const targetHpKnown = t.combat.target_hp_percent !== null && t.combat.target_hp_percent !== undefined;
      targetHp.textContent = targetHpKnown ? `${t.combat.target_hp_percent.toFixed(0)}%` : "sin lectura";
    }

    if (t.profile && typeof renderProfileSummary === "function") {
      renderProfileSummary(t.profile);
    }
    if (t.script && typeof renderScriptSummary === "function") {
      renderScriptSummary(t.script);
    }

    // Route
    if (t.route) {
      activeRouteName.textContent = t.route.name || "Ninguna";
      activeRouteProgress.textContent = `Punto: ${t.route.waypoint_index || 0} / ${t.route.total_waypoints || 0}`;
    }
  }

  // WebSockets Setup with Auto-Reconnect
  let telemetryWs = null;
  let streamWs = null;

  function connectTelemetryWs() {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const host = window.location.host || "127.0.0.1:8000";
    telemetryWs = new WebSocket(`${protocol}//${host}/ws/telemetry`, websocketProtocols());

    telemetryWs.onopen = () => {
      logMsg("Panel conectado.");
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
      if (event.code === 4401) {
        forgetToken();
        bootstrapLocalSession().finally(
          () => setTimeout(connectTelemetryWs, 2000));
      } else {
        setTimeout(connectTelemetryWs, 2000);
      }
    };

    telemetryWs.onerror = () => {
      telemetryWs.close();
    };
  }

  function connectStreamWs() {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const host = window.location.host || "127.0.0.1:8000";
    streamWs = new WebSocket(`${protocol}//${host}/ws/stream`, websocketProtocols());
    streamWs.binaryType = "blob";

    streamWs.onopen = () => {
      streamStatus.className = "indicator-dot connected";
      streamStatusText.textContent = "Conectado";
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
      if (event.code === 4401) {
        forgetToken();
        bootstrapLocalSession();
      }
      streamStatus.className = "indicator-dot disconnected";
      streamStatusText.textContent = "Desconectado";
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
      routeSelect.innerHTML = '<option value="">-- Elige ruta guardada --</option>';
      if (data.routes && data.routes.length > 0) {
        data.routes.forEach((r) => {
          const opt = document.createElement("option");
          opt.value = r.id;
          opt.textContent = `${r.name} (${r.waypoint_count} puntos)`;
          routeSelect.appendChild(opt);
        });
      }
    } catch (e) {
      logMsg("No se pudo cargar la lista de rutas.", true);
    }
  }

  // Initial Status Fetch
  async function fetchInitialStatus() {
    try {
      const data = await apiCall("/api/status");
      updateStatusBadges(data.status, data.mode, data.telemetry?.fsm_state, data.fps, data.control_degraded_reason);
      if (data.health) renderHealth(data.health);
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
      logMsg("No se pudo cargar el estado inicial.", true);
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

  const btnShutdown = document.getElementById("btn-shutdown");
  if (btnShutdown) btnShutdown.addEventListener("click", async () => {
    if (!window.confirm("¿Apagar VitaShield del todo? Dejará de curar.")) return;
    try {
      const res = await apiCall("/api/control/shutdown", "POST");
      logMsg(res.message, true);
      if (healthBanner) {
        applyHealthBanner(
          "health-banner health-fail",
          "VitaShield apagado. Ábrelo desde Aplicaciones (Minibia Assist) para volver."
        );
      }
    } catch (e) {}
  });

  btnSetMode.addEventListener("click", async () => {
    const selectedMode = modeSelect.value;
    try {
      const res = await apiCall("/api/control/mode", "POST", { mode: selectedMode });
      logMsg(res.message);
      badgeMode.textContent = MODE_ES[selectedMode] || selectedMode;
    } catch (e) {}
  });

  // Actualización desde el panel: buscar, y solo si hay versión
  // nueva se activa «Actualizar ahora». El estado tiene altura
  // fija en CSS para que el panel no se mueva.
  const btnUpdateCheck = document.getElementById("btn-update-check");
  const btnUpdateApply = document.getElementById("btn-update-apply");
  const updateStatus = document.getElementById("update-status");
  let pendingUpdateCommit = "";
  function setUpdateStatus(msg) {
    if (updateStatus) updateStatus.textContent = msg;
    logMsg(msg);
  }
  if (btnUpdateCheck) btnUpdateCheck.addEventListener("click", async () => {
    btnUpdateCheck.disabled = true;
    setUpdateStatus("Buscando actualización…");
    try {
      const res = await apiCall("/api/update/check");
      pendingUpdateCommit = res.available ? res.latest_commit : "";
      if (btnUpdateApply) {
        btnUpdateApply.disabled = !res.available;
        btnUpdateApply.title = res.available
          ? "Descarga la versión nueva y reinicia VitaShield"
          : "Primero pulsa «Buscar actualización»";
      }
      setUpdateStatus(res.message);
    } catch (e) {
      setUpdateStatus("No pude buscar la actualización. No he cambiado nada.");
    } finally {
      btnUpdateCheck.disabled = false;
    }
  });
  if (btnUpdateApply) btnUpdateApply.addEventListener("click", async () => {
    if (!pendingUpdateCommit) return;
    if (!window.confirm("¿Actualizar VitaShield ahora? Se reiniciará solo y el panel se reabrirá. Tus personajes y permisos se conservan.")) return;
    btnUpdateApply.disabled = true;
    btnUpdateCheck.disabled = true;
    setUpdateStatus("Descargando y aplicando la actualización… no cierres VitaShield.");
    try {
      const res = await apiCall("/api/update/apply", "POST",
        { commit: pendingUpdateCommit });
      setUpdateStatus(res.message);
    } catch (e) {
      setUpdateStatus("La actualización no se aplicó. Sigues con la versión anterior.");
      btnUpdateCheck.disabled = false;
    }
  });

  // Event Listeners - Route Management
  btnLoadRoute.addEventListener("click", async () => {
    const routeId = routeSelect.value;
    if (!routeId) {
      logMsg("Elige una ruta para cargar.", true);
      return;
    }
    try {
      const res = await apiCall(`/api/routes/${routeId}/load`, "POST");
      logMsg(`Ruta «${res.name}» cargada.`);
      activeRouteName.textContent = res.name;
    } catch (e) {}
  });

  btnRecordToggle.addEventListener("click", async () => {
    if (!isRecording) {
      const name = recordRouteName.value.trim() || `route_${Date.now()}`;
      try {
        await apiCall("/api/routes/record/start", "POST", { name });
        isRecording = true;
        btnRecordToggle.textContent = "⏹ Parar y guardar";
        btnRecordToggle.classList.add("recording");
        logMsg(`Grabando la ruta «${name}»…`);
      } catch (e) {}
    } else {
      try {
        const res = await apiCall("/api/routes/record/stop", "POST");
        isRecording = false;
        btnRecordToggle.textContent = "⏺ Grabar";
        btnRecordToggle.classList.remove("recording");
        recordRouteName.value = "";
        logMsg(res.status === "DISCARDED"
          ? res.message
          : `Ruta «${res.name}» grabada y guardada.`);
        refreshRoutes();
      } catch (e) {}
    }
  });

  // Character Profiles
  const badgeProfile = document.getElementById("badge-profile");
  const profileSelect = document.getElementById("profile-select");
  const profileSummary = document.getElementById("profile-summary");
  const btnSelectProfile = document.getElementById("btn-select-profile");
  const btnConfirmProfile = document.getElementById("btn-confirm-profile");
  const btnClearProfile = document.getElementById("btn-clear-profile");
  const btnEditProfile = document.getElementById("btn-edit-profile");
  const profileEditor = document.getElementById("profile-editor");
  const btnSaveProfile = document.getElementById("btn-save-profile");
  let profilesById = {};
  let activeProfileId = null;

  function renderProfileSummary(data) {
    const active = data.active;
    activeProfileId = active ? active.id : null;
    btnConfirmProfile.disabled = !data.pending_confirmation;
    if (!active) {
      badgeProfile.textContent = "sin personaje";
      profileSummary.textContent = "Sin personaje activo. Crea el tuyo para empezar.";
      return;
    }
    badgeProfile.textContent = data.pending_confirmation
      ? `${active.name} (¿confirmar?)` : active.name;
    profileSelect.value = active.id;
    profileSummary.textContent =
      `${active.name}` +
      `${active.vocation ? ` · ${active.vocation}` : ""} — ` +
      `cura con ${active.heal_hotkey} al bajar la vida de ` +
      `${active.heal_hp_threshold_percent}%` +
      (data.pending_confirmation
        ? " · en pausa: confirma el personaje para activarlo"
        : " · confirmado") +
      (data.route_warning ? ` · ⚠ ${data.route_warning}` : "");
  }

  async function refreshProfiles() {
    try {
      const data = await apiCall("/api/profiles");
      profilesById = {};
      profileSelect.innerHTML = '<option value="">-- Elige personaje --</option>';
      (data.profiles || []).forEach((p) => {
        profilesById[p.id] = p;
        const opt = document.createElement("option");
        opt.value = p.id;
        opt.textContent = p.name;
        profileSelect.appendChild(opt);
      });
      renderProfileSummary(data);
      if (!data.active) {
        document.getElementById("profile-wizard").hidden = false;
      }
    } catch (e) {
      logMsg("No se pudieron cargar los personajes.", true);
    }
  }

  btnSelectProfile.addEventListener("click", async () => {
    if (!profileSelect.value) { logMsg("Elige un personaje primero.", true); return; }
    try {
      const res = await apiCall(`/api/profiles/${profileSelect.value}/select`, "POST");
      renderProfileSummary(res);
      modeSelect.value = "OBSERVE_ONLY";
      badgeMode.textContent = MODE_ES.OBSERVE_ONLY;
      logMsg(res.message);
    } catch (e) {}
  });

  btnConfirmProfile.addEventListener("click", async () => {
    try {
      const res = await apiCall("/api/profiles/confirm", "POST");
      renderProfileSummary(res);
      modeSelect.value = res.requested_mode ||
        (res.active && res.active.initial_mode) || modeSelect.value;
      badgeMode.textContent = MODE_ES[modeSelect.value] || modeSelect.value;
      logMsg(`${res.message} Pulsa Iniciar o Reanudar cuando estés listo.`);
    } catch (e) {}
  });

  btnClearProfile.addEventListener("click", async () => {
    try {
      const res = await apiCall("/api/profiles/clear", "POST");
      renderProfileSummary(res);
      logMsg(res.message);
    } catch (e) {}
  });

  const wizard = document.getElementById("profile-wizard");
  const wz = (id) => document.getElementById(id);
  let wizardStep = 1;
  const WIZARD_TITLES = ["Tu personaje", "Curación", "Revisar y permisos"];
  function wizardError(msg) { wz("wizard-error").textContent = msg || ""; }
  function renderWizardStep() {
    document.querySelectorAll("[data-wizard-step]").forEach((el) => {
      el.hidden = Number(el.dataset.wizardStep) !== wizardStep;
    });
    wz("wizard-progress").textContent =
      `Paso ${wizardStep} de 3 · ${WIZARD_TITLES[wizardStep - 1]}`;
    wz("wizard-bar-fill").style.width = `${wizardStep * 100 / 3}%`;
    wz("btn-wizard-back").disabled = wizardStep === 1;
    wz("btn-wizard-next").hidden = wizardStep === 3;
    wz("btn-wizard-save").hidden = wizardStep !== 3;
    if (wizardStep === 3) {
      const vocation = wz("wz-vocation").value.trim()
        ? ` · ${wz("wz-vocation").value.trim()}` : "";
      wz("wizard-summary").textContent =
        `${wz("wz-name").value.trim()}${vocation} — cura con ` +
        `${wz("wz-heal-key").value} al bajar la vida de ${wz("wz-threshold").value}%`;
    }
  }
  function validWizardStep() {
    wizardError("");
    if (wizardStep === 1 && !wz("wz-name").value.trim()) {
      wizardError("Escribe el nombre de tu personaje para seguir.");
      wz("wz-name").focus(); return false;
    }
    if (wizardStep === 2) {
      const t = Number(wz("wz-threshold").value);
      if (!Number.isFinite(t) || t < 10 || t > 95) {
        wizardError("El umbral debe estar entre 10 % y 95 %.");
        wz("wz-threshold").focus(); return false;
      }
    }
    return true;
  }
  document.getElementById("btn-wizard").addEventListener("click", () => {
    wizard.hidden = !wizard.hidden;
    if (!wizard.hidden) { wizardStep = 1; wizardError(""); renderWizardStep(); }
  });
  wz("btn-wizard-back").addEventListener("click", () => {
    if (wizardStep > 1) { wizardStep -= 1; wizardError(""); renderWizardStep(); }
  });
  wz("btn-wizard-next").addEventListener("click", () => {
    if (!validWizardStep()) return;
    if (wizardStep < 3) { wizardStep += 1; renderWizardStep(); }
  });
  wz("btn-wizard-save").addEventListener("click", async () => {
    try {
      const res = await apiCall("/api/profiles/wizard", "POST", {
        name: wz("wz-name").value.trim(),
        vocation: wz("wz-vocation").value.trim(),
        heal_hotkey: wz("wz-heal-key").value,
        heal_hp_threshold_percent: Number(wz("wz-threshold").value),
        window: wz("wz-window").value,
      });
      wizard.hidden = true;
      await refreshProfiles();
      renderProfileSummary(res);
      modeSelect.value = "OBSERVE_ONLY";
      badgeMode.textContent = MODE_ES.OBSERVE_ONLY;
      logMsg(res.message);
    } catch (e) { wizardError(e.message); }
  });
  renderWizardStep();

  const pf = (id) => document.getElementById(id);
  btnEditProfile.addEventListener("click", () => {
    const p = profilesById[profileSelect.value || activeProfileId];
    if (!p) { logMsg("Elige un personaje para editar.", true); return; }
    pf("pf-name").value = p.name;
    pf("pf-vocation").value = p.vocation || "";
    pf("pf-layout").value = p.layout;
    pf("pf-heal").value = p.heal_hotkey;
    pf("pf-heal-threshold").value = p.heal_hp_threshold_percent;
    profileEditor.hidden = !profileEditor.hidden;
  });
  pf("btn-cancel-profile").addEventListener("click", () => {
    profileEditor.hidden = true;
  });
  btnSaveProfile.addEventListener("click", async () => {
    const id = profileSelect.value || activeProfileId;
    if (!id) return;
    if (!pf("pf-name").value.trim()) {
      logMsg("El nombre del personaje no puede quedar vacío.", true); return;
    }
    const threshold = Number(pf("pf-heal-threshold").value);
    if (!Number.isFinite(threshold) || threshold < 10 || threshold > 95) {
      logMsg("El umbral debe estar entre 10 % y 95 %.", true); return;
    }
    try {
      // Solo cambian los campos sencillos; el servidor sincroniza
      // las reglas de curación con esta tecla/umbral (son la fuente
      // única) y conserva guion y modos existentes.
      const body = {
        ...profilesById[id],
        name: pf("pf-name").value.trim(),
        vocation: pf("pf-vocation").value.trim(),
        layout: pf("pf-layout").value,
        heal_hotkey: pf("pf-heal").value,
        heal_hp_threshold_percent: threshold,
      };
      const res = await apiCall(`/api/profiles/${id}`, "PUT", body);
      logMsg(`Personaje ${res.profile.name} guardado.` +
        (res.pending_confirmation ? " Vuelve a confirmarlo para reactivar la curación." : ""));
      profileEditor.hidden = true;
      await refreshProfiles();
    } catch (e) { logMsg(`No se pudo guardar: ${e.message}`, true); }
  });

  const scriptSummary = document.getElementById("script-summary");
  function renderScriptSummary(sc) {
    if (!scriptSummary) return;
    const cur = sc.current_action
      ? `${sc.current_action.type}${sc.current_action.label ? ":" + sc.current_action.label : ""}`
      : "-";
    scriptSummary.textContent =
      `Guion de cueva: ${sc.name || "ninguno"} · ${sc.status} · ` +
      `paso ${sc.index}/${sc.total_actions} · ${cur}` +
      (sc.pause_reason ? ` · ⚠ ${sc.pause_reason}` : "") +
      (sc.supplies_result ? ` · provisiones: ${sc.supplies_result.result}` : "");
  }
  window.renderScriptSummary = renderScriptSummary;
  const scriptBtn = (id, path) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("click", async () => {
      try {
        const res = await apiCall(path, "POST");
        renderScriptSummary(res.script);
        logMsg(`Guion de cueva: ${res.script.status}`);
      } catch (e) { logMsg(`Guion: ${e.message}`, true); }
    });
  };
  scriptBtn("btn-script-start", "/api/script/start");
  scriptBtn("btn-script-pause", "/api/script/pause");
  scriptBtn("btn-script-reset", "/api/script/reset");

  // Start connections and polling (after the one-time local
  // login exchange, so no token prompt appears from the app).
  bootstrapLocalLogin().then(bootstrapLocalSession).then(() => {
    fetchInitialStatus();
    refreshProfiles();
    refreshRoutes();
    connectTelemetryWs();
    connectStreamWs();
  });
});
