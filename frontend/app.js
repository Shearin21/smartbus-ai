(() => {
  const state = {
    buses: [],
    routes: [],
    stops: [],
    graph: { nodes: [], edges: [], model_metrics: {} },
    notifications: [],
    selectedBusId: "BUS-101A",
    selectedRouteId: "R101-FWD",
    selectedStopId: "S07",
    searchQuery: "",
    viewMode: "street", // "street" | "graph"
    map: null,
    leafletReady: false,
    busMarkers: {},
    stopMarkers: {},
    routeLayers: [],
    ws: null,
  };

  const els = {
    wsStatus: document.getElementById("wsStatus"),
    searchInput: document.getElementById("searchInput"),
    busList: document.getElementById("busList"),
    busCountLabel: document.getElementById("busCountLabel"),
    routeSelect: document.getElementById("routeSelect"),
    routeDetails: document.getElementById("routeDetails"),
    stopSelect: document.getElementById("stopSelect"),
    stopSequenceList: document.getElementById("stopSequenceList"),
    alertsList: document.getElementById("alertsList"),
    alertCountBadge: document.getElementById("alertCountBadge"),
    liveBanner: document.getElementById("liveBanner"),
    mapContainer: document.getElementById("mapContainer"),
    graphSvg: document.getElementById("graphSvg"),
    btnStreetMap: document.getElementById("btnStreetMap"),
    btnGraphView: document.getElementById("btnGraphView"),
    selectedStopTitle: document.getElementById("selectedStopTitle"),
    selectedStopMeta: document.getElementById("selectedStopMeta"),
    stopCongestionBadge: document.getElementById("stopCongestionBadge"),
    stopArrivalsBoard: document.getElementById("stopArrivalsBoard"),
    selectedBusTitle: document.getElementById("selectedBusTitle"),
    selectedBusMeta: document.getElementById("selectedBusMeta"),
    selectedBusSource: document.getElementById("selectedBusSource"),
    busInspector: document.getElementById("busInspector"),
    consoleModal: document.getElementById("consoleModal"),
    toggleConsoleBtn: document.getElementById("toggleConsoleBtn"),
    closeConsoleBtn: document.getElementById("closeConsoleBtn"),
    consoleBackdrop: document.getElementById("consoleBackdrop"),
    gnnMetricsBox: document.getElementById("gnnMetricsBox"),
    delayForm: document.getElementById("delayForm"),
    delayBusSelect: document.getElementById("delayBusSelect"),
    delayReasonSelect: document.getElementById("delayReasonSelect"),
    delayMinutesInput: document.getElementById("delayMinutesInput"),
    delayVerifiedCheck: document.getElementById("delayVerifiedCheck"),
    clearDelaysBtn: document.getElementById("clearDelaysBtn"),
    injectHwPacketBtn: document.getElementById("injectHwPacketBtn"),
    telemetryLogsTable: document.getElementById("telemetryLogsTable"),
    refreshLogsBtn: document.getElementById("refreshLogsBtn"),
  };

  function sourceBadge(bus) {
    if (bus.source === "esp32_hardware" || bus.source === "serial_bridge") {
      return `<span class="pill pill-hw">📡 LIVE HARDWARE GPS</span>`;
    }
    if (bus.source === "simulator") {
      return `<span class="pill pill-sim">🛰️ Live Telemetry</span>`;
    }
    return `<span class="pill pill-neutral">⏱️ Initialized</span>`;
  }

  async function apiGet(url) {
    const res = await fetch(url);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  async function apiPost(url, body) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  function initMap() {
    if (typeof L === "undefined") {
      // Offline fallback: default to GNN Graph View cleanly
      setViewMode("graph");
      return;
    }
    state.map = L.map("mapContainer", { zoomControl: true }).setView([11.019, 76.976], 13);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "&copy; OpenStreetMap contributors",
      maxZoom: 18,
    }).addTo(state.map);
    state.leafletReady = true;
  }

  function setViewMode(mode) {
    state.viewMode = mode;
    if (mode === "street" && state.leafletReady) {
      els.mapContainer.classList.remove("hidden");
      els.graphSvg.classList.add("hidden");
      els.btnStreetMap.classList.add("active");
      els.btnGraphView.classList.remove("active");
      setTimeout(() => state.map && state.map.invalidateSize(), 60);
    } else {
      els.mapContainer.classList.add("hidden");
      els.graphSvg.classList.remove("hidden");
      els.btnStreetMap.classList.remove("active");
      els.btnGraphView.classList.add("active");
      renderGraphSvg();
    }
  }

  function renderMapOverlays() {
    if (state.leafletReady) {
      // Draw routes once
      if (state.routeLayers.length === 0 && state.routes.length > 0) {
        state.routes.forEach((r) => {
          const latlngs = r.stops.map((s) => [s.lat, s.lon]);
          const line = L.polyline(latlngs, {
            color: r.color,
            weight: 4,
            opacity: 0.55,
          }).addTo(state.map);
          line.bindTooltip(`Route ${r.route_number}: ${r.name}`);
          state.routeLayers.push(line);
        });
      }

      // Update stop markers
      state.stops.forEach((s) => {
        const cong = s.congestion_index || 0.2;
        const fillColor = cong > 0.65 ? "#dc2626" : cong > 0.42 ? "#d97706" : "#0f172a";
        if (!state.stopMarkers[s.stop_id]) {
          const marker = L.circleMarker([s.lat, s.lon], {
            radius: s.is_hub ? 8 : 6,
            color: "#ffffff",
            weight: 2,
            fillColor,
            fillOpacity: 0.95,
          }).addTo(state.map);
          marker.bindTooltip(`${s.name} (${s.code})`);
          marker.on("click", () => selectStop(s.stop_id));
          state.stopMarkers[s.stop_id] = marker;
        } else {
          state.stopMarkers[s.stop_id].setStyle({ fillColor });
        }
      });

      // Update live bus markers
      state.buses.forEach((b) => {
        const bg = b.is_delayed ? "#dc2626" : b.route_color || "#2563eb";
        const icon = L.divIcon({
          className: "bus-marker-icon",
          html: `<div class="bus-badge" style="background:${bg}">${b.bus_id}</div>`,
          iconSize: [78, 24],
          iconAnchor: [39, 12],
        });
        const popupHtml = `
          <strong>${b.bus_id} (${b.bus_number})</strong><br/>
          Route ${b.route_number} — ${b.direction}<br/>
          Speed: ${b.speed_kmh} km/h | Next: ${b.next_stop_name}<br/>
          ${b.is_delayed ? `<span style="color:#dc2626">Delayed ~${b.delay_minutes} min</span>` : "On Schedule"}
        `;
        if (!state.busMarkers[b.bus_id]) {
          const m = L.marker([b.lat, b.lon], { icon }).addTo(state.map);
          m.bindPopup(popupHtml);
          m.on("click", () => selectBus(b.bus_id));
          state.busMarkers[b.bus_id] = m;
        } else {
          state.busMarkers[b.bus_id].setLatLng([b.lat, b.lon]);
          state.busMarkers[b.bus_id].setIcon(icon);
          state.busMarkers[b.bus_id].setPopupContent(popupHtml);
        }
      });
    }

    if (state.viewMode === "graph" || !state.leafletReady) {
      renderGraphSvg();
    }
  }

  function renderGraphSvg() {
    const svg = els.graphSvg;
    const nodes = state.graph.nodes || [];
    const edges = state.graph.edges || [];
    if (!nodes.length) return;

    const lats = nodes.map((n) => n.lat);
    const lons = nodes.map((n) => n.lon);
    const minLat = Math.min(...lats), maxLat = Math.max(...lats);
    const minLon = Math.min(...lons), maxLon = Math.max(...lons);

    const project = (lat, lon) => {
      const x = 75 + ((lon - minLon) / Math.max(0.001, maxLon - minLon)) * 750;
      const y = 460 - ((lat - minLat) / Math.max(0.001, maxLat - minLat)) * 400;
      return { x, y };
    };

    const posMap = {};
    nodes.forEach((n) => {
      posMap[n.stop_id] = project(n.lat, n.lon);
    });

    let html = "";
    // Graph edges
    edges.forEach((e) => {
      const a = posMap[e.from_stop];
      const b = posMap[e.to_stop];
      if (!a || !b) return;
      html += `<line x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}" stroke="#94a3b8" stroke-width="2.5" stroke-opacity="0.55" />`;
    });

    // Graph nodes (stops)
    nodes.forEach((n) => {
      const p = posMap[n.stop_id];
      const cong = n.congestion_index || 0.2;
      const fill = cong > 0.65 ? "#dc2626" : cong > 0.42 ? "#d97706" : "#1e293b";
      const isSelected = n.stop_id === state.selectedStopId;
      html += `
        <g class="svg-stop" data-stop="${n.stop_id}" style="cursor:pointer">
          <circle cx="${p.x}" cy="${p.y}" r="${isSelected ? 11 : n.is_hub ? 9 : 7}" fill="${fill}" stroke="${isSelected ? "#2563eb" : "#fff"}" stroke-width="${isSelected ? 3.5 : 2}" />
          <text x="${p.x}" y="${p.y - 12}" text-anchor="middle" font-size="11" font-weight="600" fill="#0f172a">${n.code} · ${n.name}</text>
        </g>
      `;
    });

    // Live buses on graph
    state.buses.forEach((b) => {
      const p = project(b.lat, b.lon);
      const bg = b.is_delayed ? "#dc2626" : b.route_color || "#2563eb";
      html += `
        <g class="svg-bus" data-bus="${b.bus_id}" style="cursor:pointer">
          <rect x="${p.x - 30}" y="${p.y - 11}" width="60" height="22" rx="11" fill="${bg}" stroke="#fff" stroke-width="2" />
          <text x="${p.x}" y="${p.y + 4}" text-anchor="middle" font-size="10.5" font-weight="700" fill="#fff">${b.bus_id}</text>
        </g>
      `;
    });

    svg.innerHTML = html;
    svg.querySelectorAll(".svg-stop").forEach((el) => {
      el.addEventListener("click", () => selectStop(el.dataset.stop));
    });
    svg.querySelectorAll(".svg-bus").forEach((el) => {
      el.addEventListener("click", () => selectBus(el.dataset.bus));
    });
  }

  function renderBusList() {
    const q = state.searchQuery.trim().toLowerCase();
    const filtered = state.buses.filter((b) => {
      if (!q) return true;
      return (
        b.bus_id.toLowerCase().includes(q) ||
        b.bus_number.toLowerCase().includes(q) ||
        b.route_number.toLowerCase().includes(q) ||
        b.route_name.toLowerCase().includes(q) ||
        (b.stops_served || []).some((s) => s.stop_name.toLowerCase().includes(q))
      );
    });

    els.busCountLabel.textContent = `${filtered.length} active`;
    els.busList.innerHTML = filtered
      .map((b) => {
        const nextEta = b.upcoming_stops && b.upcoming_stops[0];
        const etaText = nextEta
          ? `Next: ${nextEta.stop_name} (${nextEta.eta_display_minutes} min)`
          : "Completing route";
        const delayPill = b.is_delayed
          ? `<span class="pill pill-delay">Delayed ~${Math.round(b.delay_minutes)}m</span>`
          : `<span class="pill pill-live">On Time</span>`;
        const delayReasonLine = b.is_delayed
          ? `<div class="bus-sub" style="color:#b91c1c;font-weight:600;">${
              b.delay_reason_verified ? `Reason: ${b.delay_reason}` : b.delay_reason
            }</div>`
          : "";

        return `
          <div class="bus-card ${b.bus_id === state.selectedBusId ? "selected" : ""}" data-bus-id="${b.bus_id}">
            <div class="bus-card-top">
              <span class="bus-title">${b.bus_id} · Route ${b.route_number}</span>
              ${delayPill}
            </div>
            <div class="bus-sub">${b.bus_number} · ${b.direction}</div>
            <div class="bus-sub">${etaText}</div>
            ${delayReasonLine}
            <div class="bus-card-meta">
              ${sourceBadge(b)}
              <span class="pill pill-neutral">${b.speed_kmh} km/h</span>
            </div>
          </div>
        `;
      })
      .join("");

    els.busList.querySelectorAll(".bus-card").forEach((card) => {
      card.addEventListener("click", () => selectBus(card.dataset.busId));
    });
  }

  function renderRoutesAndStops() {
    if (!state.routes.length) return;
    if (!els.routeSelect.options.length) {
      els.routeSelect.innerHTML = state.routes
        .map((r) => `<option value="${r.route_id}">Route ${r.route_number}: ${r.name} (${r.direction})</option>`)
        .join("");
      els.routeSelect.value = state.selectedRouteId;
    }
    if (!els.stopSelect.options.length && state.stops.length) {
      els.stopSelect.innerHTML = state.stops
        .map((s) => `<option value="${s.stop_id}">${s.name} (${s.code})</option>`)
        .join("");
      els.stopSelect.value = state.selectedStopId;
    }

    const route = state.routes.find((r) => r.route_id === state.selectedRouteId) || state.routes[0];
    if (!route) return;
    els.routeDetails.innerHTML = `
      <div class="muted" style="margin-bottom:8px;">
        <strong>${route.direction}</strong><br/>
        ${route.description}<br/>
        Buses: ${route.assigned_buses.join(", ") || "None"}
      </div>
    `;

    els.stopSequenceList.innerHTML = route.stops
      .map(
        (s, idx) => `
        <div class="stop-step ${s.stop_id === state.selectedStopId ? "active" : ""}" data-stop-id="${s.stop_id}">
          <span>${idx + 1}. ${s.name}</span>
          <span class="muted">${s.code}</span>
        </div>
      `
      )
      .join("");

    els.stopSequenceList.querySelectorAll(".stop-step").forEach((el) => {
      el.addEventListener("click", () => selectStop(el.dataset.stopId));
    });
  }

  function renderAlerts() {
    const notifs = state.notifications || [];
    els.alertCountBadge.textContent = String(notifs.length);

    const delayedBuses = state.buses.filter((b) => b.is_delayed);
    if (delayedBuses.length > 0) {
      const first = delayedBuses[0];
      const reasonText = first.delay_reason_verified
        ? first.delay_reason
        : "Reason unavailable (not verified)";
      els.liveBanner.classList.remove("hidden");
      els.liveBanner.innerHTML = `
        <div>
          <strong>⚠ Live Delay Alert:</strong> ${first.bus_id} (Route ${first.route_number}) delayed ~${Math.round(first.delay_minutes)} min — <em>${reasonText}</em>
        </div>
        <button class="btn btn-sm btn-outline" id="bannerInspectBtn" type="button">View Alternatives</button>
      `;
      document.getElementById("bannerInspectBtn").addEventListener("click", () => {
        selectBus(first.bus_id);
      });
    } else {
      els.liveBanner.classList.add("hidden");
    }

    if (!notifs.length) {
      els.alertsList.innerHTML = `<p class="muted">No delay or significant ETA shift notifications right now.</p>`;
      return;
    }

    els.alertsList.innerHTML = notifs
      .map((n) => {
        const isDelay = n.alert_type === "DELAY_ALERT";
        const timeStr = n.created_at ? new Date(n.created_at).toLocaleTimeString() : "";
        return `
          <div class="alert-item ${isDelay ? "is-delay" : ""}">
            <div style="display:flex;justify-content:space-between;gap:6px;">
              <strong>${n.title}</strong>
              <span class="muted">${timeStr}</span>
            </div>
            <div style="margin-top:3px;">${n.message}</div>
            ${
              n.reason && n.alert_type !== "DELAY_ALERT"
                ? `<div class="muted" style="margin-top:2px;">${
                    n.reason_verified ? `Verified Reason: ${n.reason}` : n.reason
                  }</div>`
                : ""
            }
          </div>
        `;
      })
      .join("");
  }

  async function renderStopBoard() {
    try {
      const data = await apiGet(`/api/v1/stops/${state.selectedStopId}/arrivals`);
      const stop = data.stop;
      els.selectedStopTitle.textContent = `${stop.name} (${stop.code})`;
      els.selectedStopMeta.textContent = `Zone: ${stop.zone} · Stop ID: ${stop.stop_id}`;
      const cong = stop.congestion_index;
      els.stopCongestionBadge.textContent =
        cong > 0.65 ? "Traffic: Heavy" : cong > 0.4 ? "Traffic: Moderate" : "Traffic: Smooth";
      els.stopCongestionBadge.className = `pill ${cong > 0.65 ? "pill-delay" : cong > 0.4 ? "pill-warn" : "pill-live"}`;

      if (!data.arrivals.length) {
        els.stopArrivalsBoard.innerHTML = `<p class="muted">No buses currently approaching this stop.</p>`;
        return;
      }

      els.stopArrivalsBoard.innerHTML = data.arrivals
        .map((a) => {
          const altHtml =
            a.is_delayed && a.alternative_buses && a.alternative_buses.length
              ? `<div class="alt-callout">
                   <strong>Alternative Same-Route Bus:</strong> ${a.alternative_buses[0].message}
                 </div>`
              : "";
          const delayHtml = a.is_delayed
            ? `<div class="delay-reason-box">
                 <strong>Delayed ~${Math.round(a.delay_minutes)} min</strong> ·
                 ${a.delay_reason_verified ? `Verified Reason: ${a.delay_reason}` : a.delay_reason}
               </div>`
            : "";

          return `
            <div class="arrival-row ${a.is_delayed ? "delayed" : ""}">
              <div class="arrival-top">
                <div>
                  <strong>${a.bus_id}</strong> · Route ${a.route_number} (${a.bus_number})
                  <div class="muted">${a.direction}</div>
                </div>
                <div class="eta-big">${a.eta_display_minutes} min</div>
              </div>
              <p class="eta-sentence">${a.message}</p>
              ${delayHtml}
              ${altHtml}
            </div>
          `;
        })
        .join("");
    } catch (err) {
      els.stopArrivalsBoard.innerHTML = `<p class="muted">Unable to load stop arrivals.</p>`;
    }
  }

  function renderBusInspector() {
    const bus = state.buses.find((b) => b.bus_id === state.selectedBusId) || state.buses[0];
    if (!bus) return;
    state.selectedBusId = bus.bus_id;

    els.selectedBusTitle.textContent = `${bus.bus_id} (${bus.bus_number})`;
    els.selectedBusMeta.textContent = `Route ${bus.route_number}: ${bus.route_name} · ${bus.direction}`;
    els.selectedBusSource.outerHTML = `<span id="selectedBusSource">${sourceBadge(bus)}</span>`;
    els.selectedBusSource = document.getElementById("selectedBusSource");

    const delayBanner = bus.is_delayed
      ? `<div class="alert-item is-delay" style="margin-bottom:10px;">
           <strong>Bus Delayed (~${Math.round(bus.delay_minutes)} min)</strong><br/>
           <span>${bus.delay_reason_verified ? `Verified Cause: ${bus.delay_reason}` : bus.delay_reason}</span>
         </div>`
      : "";

    const altsHtml =
      bus.alternative_buses && bus.alternative_buses.length
        ? `<div class="alt-callout" style="margin-bottom:10px;">
             <strong>Next Same-Route Bus:</strong> ${bus.alternative_buses[0].message}
           </div>`
        : "";

    const stopsHtml = (bus.upcoming_stops || [])
      .slice(0, 4)
      .map(
        (s) => `
        <div class="stop-step" data-stop-jump="${s.stop_id}">
          <span>${s.message}</span>
          <strong>${s.eta_display_minutes} min</strong>
        </div>
      `
      )
      .join("");

    els.busInspector.innerHTML = `
      ${delayBanner}
      ${altsHtml}
      <div class="bus-inspector-grid">
        <div class="stat-tile"><div class="k">Speed</div><div class="v">${bus.speed_kmh} km/h</div></div>
        <div class="stat-tile"><div class="k">GPS Fix</div><div class="v">${bus.fix_valid ? `${bus.satellites} sats` : "Searching"}</div></div>
        <div class="stat-tile"><div class="k">Device ID</div><div class="v">${bus.device_id}</div></div>
      </div>
      <div class="field-label">Upcoming Stop ETAs (ST-GNN Prediction)</div>
      <div class="stop-sequence">${stopsHtml || '<span class="muted">At terminal stop</span>'}</div>
    `;

    els.busInspector.querySelectorAll("[data-stop-jump]").forEach((el) => {
      el.addEventListener("click", () => selectStop(el.dataset.stopJump));
    });
  }

  function selectBus(busId) {
    state.selectedBusId = busId;
    const bus = state.buses.find((b) => b.bus_id === busId);
    if (bus && state.leafletReady && state.map) {
      state.map.panTo([bus.lat, bus.lon], { animate: true });
    }
    renderBusList();
    renderBusInspector();
  }

  function selectStop(stopId) {
    state.selectedStopId = stopId;
    if (els.stopSelect) els.stopSelect.value = stopId;
    renderRoutesAndStops();
    renderStopBoard();
    if (state.viewMode === "graph" || !state.leafletReady) renderGraphSvg();
  }

  async function loadConsoleData() {
    try {
      const [graphRes, logsRes] = await Promise.all([
        apiGet("/api/v1/graph"),
        apiGet("/api/v1/telemetry/logs?limit=15"),
      ]);
      state.graph = graphRes;
      const m = graphRes.model_metrics || {};
      els.gnnMetricsBox.innerHTML = `
        <div><strong>Architecture:</strong> ${m.architecture || "ST-GNN"}</div>
        <div><strong>Stop Graph Nodes / Edges:</strong> ${graphRes.nodes.length} stops / ${graphRes.edges.length} directed roads</div>
        <div><strong>Validation MAE:</strong> ${m.best_val_mae_minutes ?? "—"} min</div>
        <div><strong>Validation RMSE:</strong> ${m.final_val_rmse_minutes ?? "—"} min</div>
        <div><strong>Training Samples:</strong> ${m.total_samples ?? "—"}</div>
      `;

      if (!els.delayBusSelect.options.length && state.buses.length) {
        els.delayBusSelect.innerHTML = state.buses
          .map((b) => `<option value="${b.bus_id}">${b.bus_id} (Route ${b.route_number})</option>`)
          .join("");
      }

      const logs = logsRes.logs || [];
      els.telemetryLogsTable.innerHTML = logs.length
        ? logs
            .map(
              (l) => `
              <div class="log-row">
                <strong>${l.bus_id}</strong> [${l.device_id} · ${l.source}]
                lat=${Number(l.lat).toFixed(5)}, lon=${Number(l.lon).toFixed(5)},
                spd=${l.speed_kmh} km/h, sats=${l.satellites}, valid=${Boolean(l.fix_valid)}
              </div>
            `
            )
            .join("")
        : `<p class="muted">No telemetry packets logged yet.</p>`;
    } catch (err) {
      console.error(err);
    }
  }

  function applyStateUpdate(buses, notifications) {
    if (Array.isArray(buses)) state.buses = buses;
    if (Array.isArray(notifications)) state.notifications = notifications;
    renderBusList();
    renderAlerts();
    renderMapOverlays();
    renderBusInspector();
    renderStopBoard();
  }

  function connectWebSocket() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${location.host}/ws/live`);
    state.ws = ws;

    ws.onopen = () => {
      els.wsStatus.textContent = "Live Connected";
      els.wsStatus.className = "pill pill-live";
    };

    ws.onmessage = (event) => {
      const msg = JSON.parse(event.data);
      if (msg.buses) {
        applyStateUpdate(msg.buses, msg.notifications);
      }
      if (Array.isArray(msg.alerts) && msg.alerts.length && "Notification" in window && Notification.permission === "granted") {
        msg.alerts.forEach((a) => {
          new Notification(a.title || "SmartBus Alert", {
            body: a.message,
            icon: "/static/icon-192.png",
          });
        });
      }
    };

    ws.onclose = () => {
      els.wsStatus.textContent = "Reconnecting...";
      els.wsStatus.className = "pill pill-warn";
      setTimeout(connectWebSocket, 2500);
    };
  }

  async function bootstrap() {
    initMap();

    const [busesRes, routesRes, stopsRes, graphRes, notifsRes] = await Promise.all([
      apiGet("/api/v1/buses"),
      apiGet("/api/v1/routes"),
      apiGet("/api/v1/stops"),
      apiGet("/api/v1/graph"),
      apiGet("/api/v1/notifications"),
    ]);

    state.routes = routesRes.routes;
    state.stops = stopsRes.stops;
    state.graph = graphRes;
    applyStateUpdate(busesRes.buses, notifsRes.notifications);
    renderRoutesAndStops();
    connectWebSocket();

    // Wire tabs
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
        document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
        btn.classList.add("active");
        document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
      });
    });

    els.searchInput.addEventListener("input", (e) => {
      state.searchQuery = e.target.value;
      renderBusList();
    });

    els.routeSelect.addEventListener("change", (e) => {
      state.selectedRouteId = e.target.value;
      renderRoutesAndStops();
    });

    els.stopSelect.addEventListener("change", (e) => {
      selectStop(e.target.value);
    });

    els.btnStreetMap.addEventListener("click", () => setViewMode("street"));
    els.btnGraphView.addEventListener("click", () => setViewMode("graph"));

    // Console modal controls
    els.toggleConsoleBtn.addEventListener("click", () => {
      els.consoleModal.classList.remove("hidden");
      loadConsoleData();
    });
    els.closeConsoleBtn.addEventListener("click", () => els.consoleModal.classList.add("hidden"));
    els.consoleBackdrop.addEventListener("click", () => els.consoleModal.classList.add("hidden"));
    els.refreshLogsBtn.addEventListener("click", loadConsoleData);

    els.delayForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const reason = els.delayReasonSelect.value;
      const verified =
        reason.startsWith("Unverified") ? false : els.delayVerifiedCheck.checked;
      await apiPost("/api/v1/events/delay", {
        bus_id: els.delayBusSelect.value,
        reason,
        extra_delay_minutes: Number(els.delayMinutesInput.value || 6),
        verified,
        operator_name: "Central Dispatch Console",
      });
      await loadConsoleData();
    });

    els.clearDelaysBtn.addEventListener("click", async () => {
      await apiPost("/api/v1/events/delay/clear", {});
      await loadConsoleData();
    });

    els.injectHwPacketBtn.addEventListener("click", async () => {
      await apiPost("/api/v1/telemetry/gps", {
        bus_id: "BUS-101A",
        device_id: "HW-ESP32-01",
        lat: 11.0285,
        lon: 76.9710,
        speed_kmh: 22.4,
        heading_deg: 55.0,
        satellites: 10,
        hdop: 0.95,
        fix_valid: true,
        source: "esp32_hardware",
        operator_button_delay: false,
      });
      await loadConsoleData();
    });
  }

  let deferredInstallPrompt = null;
  const installBtn = document.getElementById("installAppBtn");

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferredInstallPrompt = e;
    if (installBtn) installBtn.classList.remove("hidden");
  });

  if (installBtn) {
    installBtn.addEventListener("click", async () => {
      if ("Notification" in window && Notification.permission === "default") {
        Notification.requestPermission().catch(() => {});
      }
      if (!deferredInstallPrompt) return;
      deferredInstallPrompt.prompt();
      await deferredInstallPrompt.userChoice;
      deferredInstallPrompt = null;
      installBtn.classList.add("hidden");
    });
  }

  bootstrap().catch(console.error);
})();
