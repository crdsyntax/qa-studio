(() => {
  "use strict";

  const VIEWS = ["projects", "cases", "intake", "device", "run", "results", "settings"];
  const STORAGE_KEY = "qa-studio-project";
  const POLL_MS = 1500;

  const state = {
    projects: [],
    project: null,
    target: null,
    device: null,
    deviceInfo: null,
    adbOverview: null,
    selectedSerial: "",
    view: "projects",
    job: null,
    logSeq: 0,
    pollTimer: null,
    runDetail: null,
    caseContext: null,
    casesPage: 1,
    casesPageSize: 25,
    casesTotal: 0,
    casesTotalPages: 1,
    runScope: "cases",
    runCasesCatalog: [],
    runSelectedCases: [],
    cloud: null,
    cloudResults: {}
  };

  const el = (id) => document.getElementById(id);
  const esc = (value) =>
    String(value === null || value === undefined ? "" : value).replace(/[&<>"']/g, (char) => {
      switch (char) {
        case "&":
          return "&amp;";
        case "<":
          return "&lt;";
        case ">":
          return "&gt;";
        case '"':
          return "&quot;";
        default:
          return "&#39;";
      }
    });

  async function api(path, options = {}) {
    const init = { ...options };
    if (init.body) {
      init.headers = { "Content-Type": "application/json", ...(init.headers || {}) };
    }
    const response = await fetch(path, init);
    const text = await response.text();
    let payload = null;
    if (text) {
      try {
        payload = JSON.parse(text);
      } catch (error) {
        payload = null;
      }
    }
    if (!response.ok) {
      const detail = payload && payload.error ? payload.error : {};
      const failure = new Error(detail.message || `HTTP ${response.status}`);
      failure.status = response.status;
      failure.code = detail.code || "";
      failure.field = detail.field || "";
      failure.payload = payload;
      throw failure;
    }
    return payload;
  }

  const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body || {}) });

  let toastTimer = null;
  let deviceRequestSeq = 0;
  function toast(message, kind = "") {
    const node = el("toast");
    node.textContent = message;
    node.className = "toast show" + (kind === "error" ? " error" : "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      node.className = "toast";
    }, 6000);
  }

  function setStatus(id, kind, message) {
    const node = el(id);
    if (!node) return;
    node.className = "status" + (kind ? ` ${kind}` : "");
    node.textContent = message || "";
  }

  async function withButtonFeedback(button, loadingText, action) {
    if (!button) return action();
    const originalText = button.textContent;
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    if (loadingText) button.textContent = loadingText;
    try {
      return await action();
    } finally {
      button.disabled = false;
      button.removeAttribute("aria-busy");
      button.textContent = originalText;
    }
  }

  function friendlyOutput(text) {
    return String(text || "")
      .split("\n")
      .filter(
        (line) =>
          !/^\s*File ".*", line \d+/.test(line) &&
          !/^Traceback \(most recent call last\):/.test(line)
      )
      .map((line) =>
        line.replace(/(?:\/[^/\s:]+)+\/(?=(?:functional|qa\/projects|docs\/reviews)\/)/g, "")
      )
      .join("\n");
  }

  function friendlyPath(path) {
    const clean = friendlyOutput(path);
    return clean || path;
  }

  const fmtDuration = (value) => {
    if (value === null || value === undefined || value === "") return "—";
    const number = Number(value);
    return Number.isFinite(number) ? `${number.toFixed(1)} s` : esc(value);
  };

  const fmtMetric = (value) => {
    const number = Number(value);
    return Number.isFinite(number) ? number.toFixed(1) : "—";
  };

  function fmtDate(value) {
    if (!value) return "—";
    const parsed = new Date(value);
    if (Number.isNaN(parsed.getTime())) return esc(value);
    return esc(parsed.toLocaleString("es-MX", { dateStyle: "short", timeStyle: "short" }));
  }

  const BADGE_LABELS = {
    implemented: "Automatizado",
    manual: "Manual",
    not_implemented: "Pendiente",
    deprecated: "Obsoleto",
    pass: "Aprobado",
    pass_flaky: "Inestable",
    fail: "Fallido",
    error_infra: "Error entorno",
    blocked: "Bloqueado",
    quarantined: "Cuarentena",
    queued: "En cola",
    running: "En curso",
    done: "Completado",
    failed: "Con fallos",
    planned: "Planificado",
    created: "Creado",
    skipped: "Omitido"
  };

  function badge(status) {
    if (!status) return '<span class="badge">—</span>';
    const clean = String(status).toLowerCase().replace(/[^a-z_]/g, "");
    const label = BADGE_LABELS[clean] || status;
    return `<span class="badge ${esc(clean)}">${esc(label)}</span>`;
  }

  function projectId() {
    return state.project ? state.project.id : "";
  }

  function rows(tbody, columns, message) {
    el(tbody).innerHTML = `<tr><td colspan="${columns}" class="muted">${esc(message)}</td></tr>`;
  }

  function parseHash() {
    const match = /^#\/([a-z]+)$/.exec(window.location.hash);
    return match && VIEWS.includes(match[1]) ? match[1] : "";
  }

  function activate(view, updateHash = true) {
    state.view = VIEWS.includes(view) ? view : "projects";
    document.querySelectorAll("[data-view-panel]").forEach((panel) => {
      panel.hidden = panel.dataset.viewPanel !== state.view;
    });
    document.querySelectorAll("[data-nav]").forEach((link) => {
      if (link.dataset.nav === state.view) {
        link.setAttribute("aria-current", "page");
      } else {
        link.removeAttribute("aria-current");
      }
    });
    if (updateHash && window.location.hash !== `#/${state.view}`) {
      window.location.hash = `#/${state.view}`;
    }
    document.title = `QA Studio · ${state.view}`;
  }

  function renderProjectSelect() {
    const select = el("project-select");
    select.innerHTML = state.projects
      .map(
        (project) =>
          `<option value="${esc(project.id)}" title="id: ${esc(project.id)}">${esc(project.name)}</option>`
      )
      .join("");
    select.disabled = state.projects.length === 0;
    if (state.project) select.value = state.project.id;
    renderTargetSelect();
  }

  function targets() {
    return state.project && Array.isArray(state.project.targets) ? state.project.targets : [];
  }

  function currentTarget() {
    return targets().find((target) => target.id === state.target) || targets()[0] || null;
  }

  function renderTargetSelect() {
    const select = el("target-select");
    if (!select) return;
    const available = targets();
    select.innerHTML = available
      .map(
        (target) =>
          `<option value="${esc(target.id)}">${esc(target.label || target.id)} · ${esc(target.platform)}</option>`
      )
      .join("");
    select.disabled = available.length < 2;
    if (!available.some((target) => target.id === state.target)) {
      state.target = available[0] ? available[0].id : null;
    }
    if (state.target) select.value = state.target;
  }

  function formatPlatformLabel(raw) {
    const map = { android: "Android", web: "Web", ios: "iOS" };
    return map[String(raw || "").toLowerCase()] || raw || "—";
  }

  function projectPlatforms(project) {
    const values = project.platforms && project.platforms.length
      ? project.platforms
      : [project.platform].filter(Boolean);
    return values.map(formatPlatformLabel).join(" + ") || "—";
  }

  function projectPrimaryTargetSummary(project) {
    const devices = project.devices || [];
    if (devices.length) {
      return {
        main: devices[0].label || devices[0].serial,
        sub: project.package || devices[0].serial
      };
    }
    const webTarget = (project.targets || []).find((target) => target.platform === "web");
    if (webTarget) {
      const cleanUrl = String(webTarget.baseUrl || "").replace(/^https?:\/\//i, "");
      return {
        main: webTarget.label || "Navegador Web",
        sub: cleanUrl || webTarget.browser || "Chromium"
      };
    }
    return { main: "Sin entorno configurado", sub: "—" };
  }

  function folderBasename(displayPath, fallback) {
    const clean = String(displayPath || "").replace(/[\\/]+$/, "");
    if (!clean || clean === ".") return fallback || "Directorio actual";
    const parts = clean.split(/[\\/]/).filter(Boolean);
    return parts[parts.length - 1] || clean;
  }

  function renderProjects() {
    const grid = el("projects-grid");
    if (!grid) return;
    if (!state.projects.length) {
      grid.innerHTML = `<div class="empty-state">
        <h3>Aún no hay proyectos configurados</h3>
        <p>Utilice el botón «Nuevo proyecto» o «Vincular carpeta existente» para comenzar.</p>
      </div>`;
      setStatus("projects-status", "", "");
      return;
    }
    grid.innerHTML = state.projects
      .map((project) => {
        const counts = project.cases || {};
        const total = Number(counts.total || 0);
        const states = counts.byState || {};
        const implemented = Number(states.implemented || 0);
        const pct = total > 0 ? Math.min(100, Math.round((implemented / total) * 100)) : 0;
        const smoke = counts.smoke ? ` · ${counts.smoke} rápidas` : "";
        const targetInfo = projectPrimaryTargetSummary(project);
        const last = project.lastRun;
        const lastPassed = last ? last.summary.pass + last.summary.pass_flaky : 0;
        const lastAuto = last ? last.summary.automated : 0;
        const lastMain = last ? `${lastPassed}/${lastAuto} aprobadas` : "Sin historial";
        const lastSub = last ? fmtDate(last.finished_at) : "Aún no ejecutado";
        const active = Boolean(state.project && state.project.id === project.id);
        const external = project.origin === "external";
        const sourceOk = Boolean(project.appRoot && project.appRoot.exists);
        const repoName = folderBasename(project.appRoot ? project.appRoot.display : "", project.id);
        const error = project.error
          ? `<div class="error-text">${esc(project.error)}</div>`
          : "";

        return `<article class="project-card${active ? " is-active" : ""}">
          <div class="project-card-head">
            <div>
              <h3 class="project-card-title">${esc(project.name)}</h3>
              <div class="project-card-sub">
                <span class="mono">${esc(project.id)}</span>
                <span>·</span>
                <span>${esc((project.modules || []).length)} módulos</span>
              </div>
              ${error}
            </div>
            <div class="project-card-badges">
              <span class="badge neutral">${esc(projectPlatforms(project))}</span>
              ${active ? '<span class="badge ok">En uso</span>' : ""}
              ${external ? '<span class="badge info">Vinculado</span>' : ""}
            </div>
          </div>

          <div class="project-metrics">
            <div class="metric-item">
              <span class="metric-label">Cobertura</span>
              <span class="metric-val">${esc(total)} casos</span>
              <span class="metric-sub">${esc(implemented)} auto${esc(smoke)}</span>
              <progress class="coverage-bar" max="100" value="${esc(pct)}"></progress>
            </div>
            <div class="metric-item">
              <span class="metric-label">Entorno</span>
              <span class="metric-val" title="${esc(targetInfo.main)}">${esc(targetInfo.main)}</span>
              <span class="metric-sub mono" title="${esc(targetInfo.sub)}">${esc(targetInfo.sub)}</span>
            </div>
            <div class="metric-item">
              <span class="metric-label">Última corrida</span>
              <span class="metric-val">${esc(lastMain)}</span>
              <span class="metric-sub">${lastSub}</span>
            </div>
          </div>

          <div class="project-env-row">
            <span class="env-pill" title="Ruta declarada: ${esc(project.appRoot ? project.appRoot.display : "")}">
              <span class="dot ${sourceOk ? "ok" : "bad"}" aria-hidden="true"></span>
              <span>${sourceOk ? "Código fuente disponible" : "Ruta de código no encontrada"} · <strong class="mono">${esc(repoName)}</strong></span>
            </span>
          </div>

          <div class="project-card-foot">
            <div class="actions">
              ${
                active
                  ? `<button type="button" class="button small primary" data-action="open-project-run" data-id="${esc(project.id)}">Ejecutar pruebas</button>`
                  : `<button type="button" class="button small primary" data-action="select-project" data-id="${esc(project.id)}">Seleccionar</button>
                     <button type="button" class="button small tonal" data-action="open-project-run" data-id="${esc(project.id)}">Ejecutar</button>`
              }
              <button type="button" class="button small tonal" data-action="open-project-cases" data-id="${esc(project.id)}">Casos</button>
              ${last ? `<button type="button" class="button small" data-action="open-project-results" data-id="${esc(project.id)}">Resultados</button>` : ""}
            </div>
            <div class="actions">
              <button type="button" class="button small ghost" data-action="validate-project" data-id="${esc(project.id)}">Comprobar</button>
              ${external ? `<button type="button" class="button small danger" data-action="unregister-project" data-id="${esc(project.id)}">Desvincular</button>` : ""}
            </div>
          </div>
        </article>`;
      })
      .join("");
    setStatus("projects-status", "", `${state.projects.length} proyecto(s) disponibles.`);
  }

  function fillModuleSelect(select, modules, includeAll) {
    const options = modules.map((module) => `<option value="${esc(module)}">${esc(module)}</option>`);
    if (includeAll) options.unshift('<option value="">Todos los módulos</option>');
    select.innerHTML = options.join("");
  }

  function populateProjectForms() {
    const modules = state.project ? state.project.modules || [] : [];
    fillModuleSelect(el("filter-module"), modules, true);
    fillModuleSelect(el("new-module"), modules, false);
    fillModuleSelect(el("import-module"), modules, false);
    if (el("declarative-module")) fillModuleSelect(el("declarative-module"), modules, false);
    if (el("run-case-module-filter")) fillModuleSelect(el("run-case-module-filter"), modules, true);
    state.runCasesCatalog = [];
    state.runSelectedCases = [];
    renderRunModulePills();
    const noteEl = el("project-note");
    if (noteEl) {
      if (state.project) {
        noteEl.textContent = `${modules.length} módulos`;
        noteEl.hidden = false;
      } else {
        noteEl.textContent = "";
        noteEl.hidden = true;
      }
    }
  }

  async function loadProjects(preserve = true) {
    const data = await api("/api/projects");
    state.projects = data.projects || [];
    if (preserve && state.project) {
      state.project = state.projects.find((project) => project.id === state.project.id) || null;
    }
    renderProjectSelect();
    renderProjects();
  }

  async function selectProject(id, render = true) {
    stopPolling();
    deviceRequestSeq += 1;
    state.job = null;
    state.logSeq = 0;
    state.runDetail = null;
    state.device = null;
    state.deviceInfo = null;
    state.adbOverview = null;
    state.selectedSerial = "";
    state.target = null;
    state.project = state.projects.find((project) => project.id === id) || null;
    if (state.project) {
      try {
        localStorage.setItem(STORAGE_KEY, state.project.id);
      } catch (error) {
        /* almacenamiento no disponible */
      }
    }
    el("project-select").value = state.project ? state.project.id : "";
    renderTargetSelect();
    populateProjectForms();
    clearJobPanel();
    if (render) await renderView(state.view);
  }

  function cloudShortSha(value) {
    return value ? String(value).slice(0, 12) : "—";
  }

  function cloudSize(value) {
    const number = Number(value);
    if (!Number.isFinite(number) || number <= 0) return "—";
    if (number < 1024) return `${number} B`;
    if (number < 1048576) return `${(number / 1024).toFixed(1)} KB`;
    return `${(number / 1048576).toFixed(1)} MB`;
  }

  function renderCloud(data) {
    state.cloud = data;
    const cloud = data.cloud || {};
    const mode = cloud.mode === "cloud" ? "cloud" : "local";
    el("cloud-mode").value = mode;
    const baseInput = el("cloud-base-url");
    if (document.activeElement !== baseInput) baseInput.value = cloud.base_url || "";
    const caInput = el("cloud-ca");
    if (document.activeElement !== caInput) caInput.value = cloud.ca_pem || "";
    el("cloud-auto-sync").checked = Boolean(cloud.auto_sync);
    const tokenInput = el("cloud-token");
    tokenInput.value = "";
    tokenInput.placeholder = cloud.has_token ? "•••• (token guardado)" : "Token de acceso";
    const hint = el("cloud-token-hint");
    hint.hidden = !cloud.has_token;
    hint.textContent = cloud.has_token
      ? "Hay un token guardado. Deje el campo vacío para conservarlo."
      : "";
    const projects = Array.isArray(data.projects) ? data.projects : [];
    if (!projects.length) {
      rows("cloud-projects-body", 5, "No hay proyectos registrados en el catálogo.");
      return;
    }
    const active = mode === "cloud";
    el("cloud-projects-body").innerHTML = projects
      .map((project) => {
        const local = project.local || {};
        const remote = project.remote || {};
        const localLabel = local.exists
          ? `${cloudShortSha(local.sha256)} · ${cloudSize(local.bytes)}`
          : "Sin registro local";
        const remoteLabel =
          remote && remote.name
            ? `v${remote.version} · ${cloudShortSha(remote.sha256)}`
            : project.remote_error
              ? "No disponible"
              : "Sin publicar";
        const resultLines = [];
        if (project.last_synced_at) {
          resultLines.push(
            `Última sincronización: ${project.last_synced_at} · v${project.last_version}`
          );
        } else {
          resultLines.push("Sin sincronizar");
        }
        if (project.conflict) resultLines.push("Hay cambios locales sin subir.");
        const result = state.cloudResults[project.id];
        if (result) resultLines.push(result);
        const pushDisabled = !active || !local.exists;
        const pullDisabled = !active || !(remote && remote.name);
        return `<tr>
          <td><strong>${esc(project.name || project.id)}</strong><br><span class="muted mono">${esc(
            project.remote_name || ""
          )}</span></td>
          <td class="mono">${esc(localLabel)}</td>
          <td class="mono">${esc(remoteLabel)}</td>
          <td class="muted">${resultLines.map((line) => esc(line)).join("<br>")}</td>
          <td>
            <div class="actions">
              <button type="button" class="button small primary" data-action="cloud-push" data-id="${esc(
                project.id
              )}"${pushDisabled ? " disabled" : ""}>Subir</button>
              <button type="button" class="button small tonal" data-action="cloud-pull" data-id="${esc(
                project.id
              )}"${pullDisabled ? " disabled" : ""}>Bajar</button>
            </div>
          </td>
        </tr>`;
      })
      .join("");
  }

  async function loadCloud() {
    setStatus("cloud-status", "working", "Consultando el estado de sincronización…");
    try {
      const data = await api("/api/cloud/status");
      renderCloud(data);
      const cloud = data.cloud || {};
      const failure = (data.projects || []).find((project) => project.remote_error);
      if (cloud.mode !== "cloud") {
        setStatus("cloud-status", "", "Modo local: el registro no se sincroniza con la nube.");
      } else if (failure) {
        setStatus("cloud-status", "error", failure.remote_error);
      } else {
        setStatus("cloud-status", "ok", `Conectado a ${cloud.base_url}.`);
      }
    } catch (error) {
      setStatus("cloud-status", "error", error.message);
      throw error;
    }
  }

  async function saveCloud(event) {
    event.preventDefault();
    const body = {
      mode: el("cloud-mode").value,
      base_url: el("cloud-base-url").value.trim(),
      ca_pem: el("cloud-ca").value.trim(),
      auto_sync: el("cloud-auto-sync").checked
    };
    const token = el("cloud-token").value.trim();
    if (token) body.token = token;
    setStatus("cloud-status", "working", "Guardando la configuración…");
    try {
      await post("/api/cloud/config", body);
      toast("Configuración de nube guardada.");
      await loadCloud();
    } catch (error) {
      setStatus("cloud-status", "error", error.message);
      toast(error.message, "error");
    }
  }

  async function testCloudConnection() {
    setStatus("cloud-status", "working", "Probando la conexión con el servidor…");
    try {
      const data = await post("/api/cloud/test", {});
      const connection = data.connection || {};
      const databases = Array.isArray(connection.databases) ? connection.databases.length : 0;
      setStatus(
        "cloud-status",
        "ok",
        `Conexión correcta con ${connection.service || "el servidor"} (${databases} base${
          databases === 1 ? "" : "s"
        } visible${databases === 1 ? "" : "s"}).`
      );
      toast("Conexión verificada.");
    } catch (error) {
      setStatus("cloud-status", "error", error.message);
      toast(error.message, "error");
    }
  }

  async function cloudSync(projectId, operation) {
    const verb = operation === "push" ? "Subiendo" : "Bajando";
    setStatus("cloud-status", "working", `${verb} el registro de ${projectId}…`);
    try {
      const result = await post(
        `/api/cloud/${operation}?project=${encodeURIComponent(projectId)}`,
        {}
      );
      let message = "";
      if (operation === "push") {
        message = `Registro de ${projectId} subido: versión ${result.version}.`;
      } else if (result.changed === false) {
        message = `${projectId}: el registro local ya coincide con la versión remota.`;
      } else {
        message = `Registro de ${projectId} descargado: versión ${result.version}${
          result.backup ? " (respaldo local creado)" : ""
        }.`;
      }
      const stamp = new Date().toLocaleTimeString("es-MX", { hour: "2-digit", minute: "2-digit" });
      state.cloudResults[projectId] = `${
        operation === "push" ? "Subida" : "Descarga"
      } correcta · ${stamp}`;
      toast(message);
      await loadCloud();
    } catch (error) {
      const stamp = new Date().toLocaleTimeString("es-MX", { hour: "2-digit", minute: "2-digit" });
      state.cloudResults[projectId] = `Error · ${stamp}: ${error.message}`;
      setStatus("cloud-status", "error", error.message);
      if (state.cloud) renderCloud(state.cloud);
      toast(error.message, "error");
    }
  }

  async function renderView(view) {
    if (view === "projects") {
      renderProjects();
      return;
    }
    if (view === "settings") {
      await loadCloud();
      return;
    }
    if (!state.project) {
      setStatus(`${view}-status`, "", "Seleccione un proyecto en la barra superior.");
      return;
    }
    if (view === "cases") {
      await loadCases();
    } else if (view === "intake") {
      setStatus("intake-status", "", `Proyecto ${state.project.id}: el alta escribirá en el plan y en functional/models.`);
    } else if (view === "device") {
      await loadDeviceInfo(false);
    } else if (view === "run") {
      await Promise.all([loadDevice(), loadJobs(), loadRunCatalog()]);
    } else if (view === "results") {
      await loadRuns();
    }
  }

  function caseReason(item) {
    return String(item.reason || "").trim();
  }

  function caseSkipHint(item) {
    if (item.state === "manual") {
      return "Caso manual: no hay modelo que compilar. Use «Convertir en automatizado» para crear el modelo.";
    }
    if (item.state === "not_implemented") {
      return "Caso no implementado: no hay pasos que compilar.";
    }
    if (item.state === "deprecated") {
      return "Caso obsoleto: no se compila.";
    }
    if (!item.model_path && item.source !== "model") {
      return "Flujo YAML directo: no requiere compilación declarativa.";
    }
    return "";
  }

  function canConvert(item) {
    return (
      !item.model_path &&
      !item.yaml_path &&
      ["manual", "not_implemented", "deprecated"].includes(item.state)
    );
  }

  async function loadCases(options = {}) {
    const silentStatus = options && options.silentStatus === true;
    const params = new URLSearchParams();
    const module = el("filter-module").value;
    const caseState = el("filter-state").value;
    const source = el("filter-source").value;
    const text = el("filter-text").value.trim();
    if (module) params.set("module", module);
    if (caseState) params.set("state", caseState);
    if (source) params.set("source", source);
    if (text) params.set("q", text);
    params.set("page", String(state.casesPage || 1));
    params.set("page_size", String(state.casesPageSize || 25));
    const suffix = params.toString() ? `?${params.toString()}` : "";
    if (!silentStatus) setStatus("cases-status", "working", "Consultando el registro…");
    try {
      const data = await api(`/api/projects/${encodeURIComponent(projectId())}/cases${suffix}`);
      state.casesTotal = data.total;
      state.casesPage = data.page || 1;
      state.casesPageSize = data.page_size || 25;
      state.casesTotalPages = data.total_pages || 1;
      renderPagination(data);
      const body = el("cases-body");
      if (!data.cases.length) {
        rows("cases-body", 6, "No se encontraron casos con los filtros seleccionados.");
      } else {
        body.innerHTML = data.cases
          .map((item) => {
            const reason = caseReason(item);
            const hint = caseSkipHint(item);
            const compileDisabled = Boolean(hint);
            const convert = canConvert(item);
            const sourceLabel = item.source === "model" ? "Modelo" : "Flujo YAML";
            const metaParts = [item.id, sourceLabel];
            if (item.jira_key && item.jira_key !== item.id) metaParts.push(item.jira_key);
            return `<tr>
              <td>
                <div class="case-cell-title">${esc(item.title || item.id)}</div>
                <div class="case-cell-meta mono">${esc(metaParts.join(" · "))}</div>
                ${reason ? `<p class="case-reason">${esc(reason)}</p>` : ""}
              </td>
              <td><span class="badge neutral">${esc(item.module)}</span></td>
              <td>${badge(item.state)}</td>
              <td>${item.last_status ? badge(item.last_status) : '<span class="muted">Sin ejecutar</span>'}</td>
              <td class="mono">${fmtDuration(item.last_duration_s)}</td>
              <td><div class="actions">
                ${item.state === "implemented" ? `<button type="button" class="button small primary" data-action="run-single-case" data-id="${esc(item.id)}">Ejecutar</button>` : ""}
                <button type="button" class="button small tonal" data-action="view-case" data-id="${esc(item.id)}">Detalle</button>
                <button type="button" class="button small ghost" data-action="validate-case" data-id="${esc(item.id)}">Validar</button>
                <button type="button" class="button small" data-action="compile-case" data-id="${esc(item.id)}"${compileDisabled ? ' disabled aria-disabled="true"' : ""}${hint ? ` title="${esc(hint)}"` : ""}>Compilar</button>
                ${convert ? `<button type="button" class="button small tonal" data-action="convert-case" data-id="${esc(item.id)}" data-module="${esc(item.module)}" data-title="${esc(item.title)}" data-parent="${esc(item.jira_parent || "")}">Convertir en automatizado</button>` : ""}
              </div></td>
            </tr>`;
          })
          .join("");
      }
      const counts = data.cases.reduce((acc, item) => {
        const label = BADGE_LABELS[item.state] || item.state;
        acc[label] = (acc[label] || 0) + 1;
        return acc;
      }, {});
      const detail = Object.keys(counts)
        .map((key) => `${key}: ${counts[key]}`)
        .join(" · ");
      if (!silentStatus) {
        setStatus("cases-status", "", `${data.total} caso(s) en total${detail ? ` · ${detail}` : ""}`);
      }
    } catch (error) {
      if (!silentStatus) {
        setStatus("cases-status", "error", error.message);
      }
      rows("cases-body", 6, error.message);
    }
  }

  function renderPagination(data) {
    const page = data.page || 1;
    const totalPages = data.total_pages || 1;
    const total = data.total || 0;
    const pageSize = data.page_size || 25;

    const pageInfo = el("cases-page-info");
    const pageRange = el("cases-page-range");
    const pageSizeSelect = el("cases-page-size");
    if (pageSizeSelect) pageSizeSelect.value = String(pageSize);

    if (total === 0) {
      if (pageInfo) pageInfo.textContent = "Sin resultados";
      if (pageRange) pageRange.textContent = "";
    } else {
      const start = (page - 1) * pageSize + 1;
      const end = Math.min(total, page * pageSize);
      if (pageInfo) pageInfo.textContent = `Página ${page} de ${totalPages}`;
      if (pageRange) pageRange.textContent = `(${start}–${end} de ${total})`;
    }

    const firstBtn = document.querySelector('[data-action="cases-first-page"]');
    const prevBtn = document.querySelector('[data-action="cases-prev-page"]');
    const nextBtn = document.querySelector('[data-action="cases-next-page"]');
    const lastBtn = document.querySelector('[data-action="cases-last-page"]');

    if (firstBtn) firstBtn.disabled = page <= 1;
    if (prevBtn) prevBtn.disabled = page <= 1;
    if (nextBtn) nextBtn.disabled = page >= totalPages;
    if (lastBtn) lastBtn.disabled = page >= totalPages;
  }

  function caseRowHtml(item, showOutput) {
    const reason = caseReason(item);
    const hint = caseSkipHint(item);
    const compileDisabled = Boolean(hint);
    const convert = canConvert(item);
    return `<dl class="detail-grid">
        <div><dt>ID</dt><dd class="mono">${esc(item.id)}</dd></div>
        <div><dt>Título</dt><dd>${esc(item.title)}</dd></div>
        <div><dt>Módulo</dt><dd>${esc(item.module)}</dd></div>
        <div><dt>Estado</dt><dd>${badge(item.state)}</dd></div>
        <div><dt>Origen</dt><dd>${esc(item.source)}</dd></div>
        <div><dt>En plan</dt><dd>${item.in_plan ? "sí" : "no"}</dd></div>
        <div><dt>Prioridad</dt><dd>${esc(item.priority || "—")}</dd></div>
        <div><dt>Jira</dt><dd class="mono">${esc(item.jira_key || "—")}${item.jira_parent ? ` · padre ${esc(item.jira_parent)}` : ""}</dd></div>
        <div><dt>Modelo</dt><dd class="mono">${esc(item.model_path || "—")}</dd></div>
        <div><dt>YAML</dt><dd class="mono">${esc(item.yaml_path || "—")}</dd></div>
        <div><dt>Último estado</dt><dd>${item.last_status ? badge(item.last_status) : "—"} ${fmtDuration(item.last_duration_s)}</dd></div>
        <div><dt>Última corrida</dt><dd class="mono">${esc(item.last_run_id || "—")}</dd></div>
      </dl>
      ${reason ? `<div class="case-reason-block"><strong>Motivo</strong><p>${esc(reason)}</p></div>` : ""}
      ${hint ? `<p class="case-hint muted">${esc(hint)}</p>` : ""}
      ${item.content ? `<div class="case-content-block"><strong>Definición en SQLite</strong><pre class="output-pre mono">${esc(item.content)}</pre></div>` : ""}
      <div class="actions modal-actions">
        ${item.state === "implemented" ? `<button type="button" class="button small primary" data-action="run-single-case" data-id="${esc(item.id)}">Ejecutar en dispositivo</button>` : ""}
        <button type="button" class="button small" data-action="validate-case-dialog" data-id="${esc(item.id)}">Validar</button>
        <button type="button" class="button small" data-action="compile-case-dialog" data-id="${esc(item.id)}"${compileDisabled ? ' disabled aria-disabled="true"' : ""}${hint ? ` title="${esc(hint)}"` : ""}>Compilar</button>
        ${convert ? `<button type="button" class="button small" data-action="convert-case" data-id="${esc(item.id)}" data-module="${esc(item.module)}" data-title="${esc(item.title)}" data-parent="${esc(item.jira_parent || "")}">Convertir en automatizado</button>` : ""}
        ${item.yaml_path ? `<button type="button" class="button small" data-action="copy-case-path" data-path="${esc(item.yaml_path)}">Copiar ruta YAML</button>` : ""}
        ${item.model_path ? `<button type="button" class="button small" data-action="copy-case-path" data-path="${esc(item.model_path)}">Copiar ruta del modelo</button>` : ""}
      </div>`;
  }

  function setDialogStatus(kind, message) {
    setStatus("case-dialog-status", kind, message);
  }

  function renderCaseDialog(item, showOutput) {
    el("case-dialog-title").textContent = `Caso ${item.id}`;
    el("case-dialog-body").innerHTML = caseRowHtml(item, showOutput);
    const technical = el("case-dialog-technical");
    technical.hidden = !showOutput;
    el("case-dialog-technical-title").textContent = "Salida de cases show";
    el("case-dialog-output").textContent = friendlyOutput(showOutput || "");
  }

  function renderCaseDialogError(caseId, message) {
    el("case-dialog-body").innerHTML = `<p class="status error">${esc(message)}</p>
      <div class="actions modal-actions"><button type="button" class="button small" data-action="retry-case" data-id="${esc(
        caseId
      )}">Reintentar</button></div>`;
    el("case-dialog-technical").hidden = true;
  }

  async function loadCaseDialog(caseId) {
    setDialogStatus("working", "Cargando el detalle del caso…");
    try {
      const data = await api(
        `/api/projects/${encodeURIComponent(projectId())}/cases/${encodeURIComponent(caseId)}`
      );
      renderCaseDialog(data.case, data.show.output || "");
      setDialogStatus(
        "",
        ["manual", "not_implemented", "deprecated"].includes(data.case.state)
          ? "Caso no automatizado: consulte el motivo y las acciones disponibles."
          : "Detalle del caso cargado."
      );
    } catch (error) {
      renderCaseDialogError(caseId, error.message);
      setDialogStatus("error", "No se pudo cargar el caso.");
    }
  }

  async function viewCase(caseId, trigger) {
    const dialog = el("case-dialog");
    const table = document.querySelector("#view-cases .table-wrap");
    state.caseContext = {
      id: caseId,
      trigger: trigger || document.activeElement,
      scrollY: window.scrollY,
      tableScroll: table ? table.scrollTop : 0
    };
    document.body.classList.add("modal-open");
    if (!dialog.open) dialog.showModal();
    el("case-dialog-title").textContent = `Caso ${caseId}`;
    el("case-dialog-body").innerHTML = '<p class="muted">Cargando…</p>';
    el("case-dialog-technical").hidden = true;
    el("case-dialog-output").textContent = "";
    el("case-dialog-title").focus({ preventScroll: true });
    await loadCaseDialog(caseId);
  }

  function closeCaseDialog(skipRestore = false) {
    state.skipCaseRestore = skipRestore;
    const dialog = el("case-dialog");
    if (dialog.open) dialog.close();
  }

  function restoreCaseContext() {
    const context = state.caseContext;
    const skipFocus = state.skipCaseRestore === true;
    state.skipCaseRestore = false;
    state.caseContext = null;
    document.body.classList.remove("modal-open");
    if (!context) return;
    const table = document.querySelector("#view-cases .table-wrap");
    if (table) table.scrollTop = context.tableScroll;
    window.scrollTo(0, context.scrollY);
    if (skipFocus) return;
    let target = context.trigger;
    if (!target || !target.isConnected) {
      target = document.querySelector(
        `[data-action="view-case"][data-id="${context.id}"]`
      );
    }
    if (target && typeof target.focus === "function") {
      target.focus({ preventScroll: true });
    }
  }

  function trapDialogFocus(event) {
    if (event.key !== "Tab") return;
    const dialog = el("case-dialog");
    const focusable = Array.from(
      dialog.querySelectorAll(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])'
      )
    ).filter((node) => node.offsetParent !== null);
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }

  function showCasesOutput(title, payload, extraText = "") {
    const panel = el("cases-output");
    panel.hidden = false;
    el("cases-output-title").textContent = title;
    el("cases-output-text").textContent = [extraText, friendlyOutput(payload.output || "")]
      .filter(Boolean)
      .join("\n\n");
  }

  function validationSummary(payload) {
    const skipped = Number(payload.skipped || 0);
    const parts = [
      `exit ${payload.exit_code}`,
      `${payload.errors} error(es)`,
      `${payload.warnings} advertencia(s)`
    ];
    if (skipped) parts.push(`${skipped} caso(s) omitido(s)`);
    return parts.join(" · ");
  }

  async function validateCurrent(target = "cases-output") {
    if (!state.project) return toast("Seleccione un proyecto.", "error");
    try {
      setStatus("cases-status", "working", "Ejecutando cases validate…");
      const payload = await post(`/api/projects/${encodeURIComponent(projectId())}/cases/validate`, {
        strict: true
      });
      if (target === "intake-output") {
        const node = el("intake-output");
        node.hidden = false;
        node.textContent = friendlyOutput(payload.output || "") || "(sin salida)";
        setStatus(
          "intake-status",
          payload.exit_code === 0 ? "ok" : "error",
          `cases validate: ${validationSummary(payload)}`
        );
      } else {
        const skipped = Number(payload.skipped || 0);
        showCasesOutput(
          "Validación de modelos (cases validate --strict)",
          payload,
          `errores=${payload.errors} advertencias=${payload.warnings}${
            skipped ? ` omitidos=${skipped}` : ""
          }`
        );
        const message = `Validación: ${validationSummary(payload)}`;
        setStatus(
          "cases-status",
          payload.exit_code === 0 ? "ok" : "error",
          message
        );
        toast(message, payload.exit_code === 0 ? "" : "error");
      }
      return payload;
    } catch (error) {
      toast(error.message, "error");
      if (target === "intake-output") setStatus("intake-status", "error", error.message);
      else setStatus("cases-status", "error", error.message);
      return null;
    }
  }

  async function validateCase(caseId, options = {}) {
    const modal = options.modal === true;
    if (modal) setDialogStatus("working", `Validando ${caseId}…`);
    else setStatus("cases-status", "working", `Validando ${caseId}…`);
    try {
      const payload = await post(`/api/projects/${encodeURIComponent(projectId())}/cases/validate`, {
        strict: true
      });
      const issues = (payload.issues || []).filter(
        (issue) => issue.path && issue.path.includes(caseId)
      );
      const omitted = (payload.skipped_cases || []).find((item) => item.id === caseId);
      const lines = issues.map(
        (issue) =>
          `${friendlyPath(issue.path)}${issue.line ? `:${issue.line}` : ""}: ${issue.severity} ${issue.rule}: ${issue.message}`
      );
      if (omitted) lines.push(`Omitido (${omitted.state}): ${omitted.reason}`);
      const summary = lines.length
        ? lines.join("\n")
        : `Sin hallazgos para ${caseId}.${
            omitted ? `\nMotivo: ${omitted.reason}` : ""
          }`;
      const statusText = `Validación de ${caseId}: exit ${payload.exit_code} · ${issues.length} hallazgo(s) en el caso`;
      if (modal) {
        const technical = el("case-dialog-technical");
        technical.hidden = false;
        el("case-dialog-technical-title").textContent = "Resultado de la validación";
        el("case-dialog-output").textContent = [
          summary,
          `errores=${payload.errors} advertencias=${payload.warnings} omitidos=${payload.skipped || 0}`
        ].join("\n\n");
        setDialogStatus(
          payload.exit_code === 0 ? "ok" : "error",
          `Validación de ${caseId}: ${validationSummary(payload)}`
        );
      } else {
        showCasesOutput(
          `Validación de ${caseId}`,
          payload,
          [
            summary,
            `errores=${payload.errors} advertencias=${payload.warnings} omitidos=${payload.skipped || 0}`
          ].join("\n")
        );
        setStatus("cases-status", payload.exit_code === 0 ? "ok" : "error", statusText);
      }
      toast(statusText, payload.exit_code === 0 ? "" : "error");
      await loadCases({ silentStatus: true });
      return payload;
    } catch (error) {
      if (modal) setDialogStatus("error", error.message);
      else setStatus("cases-status", "error", error.message);
      toast(error.message, "error");
      return null;
    }
  }

  function compileLines(payload) {
    return (payload.cases || []).map(
      (row) =>
        `${String(row.id).padEnd(10, " ")} ${String(row.status).padEnd(10, " ")} ${
          row.path || "-"
        }${row.reason ? `  ${row.reason}` : ""}`
    );
  }

  function compileSummary(payload, prefixId = "") {
    const rows = payload.cases || [];
    const skipped = rows.filter((row) => row.status === "skipped");
    const label = prefixId ? `Compilación de ${prefixId}` : "Compilación";
    if (payload.exit_code === 0 && rows.length && skipped.length === rows.length) {
      return {
        kind: "",
        message: `${label}: sin modelos que compilar (${skipped
          .map((row) => `${row.id} ${row.reason || "omitido"}`)
          .join("; ")})`
      };
    }
    return {
      kind: payload.exit_code === 0 ? "ok" : "error",
      message: `${label}: exit ${payload.exit_code}${
        skipped.length ? ` · ${skipped.length} omitido(s)` : ""
      }`
    };
  }

  async function compileCases(body, title, options = {}) {
    if (!state.project) return toast("Seleccione un proyecto.", "error");
    const modal = options.modal === true;
    const targetLabel = (body.case_ids && body.case_ids.length === 1) ? body.case_ids[0] : "modelos";
    if (modal) setDialogStatus("working", `Compilando ${targetLabel}…`);
    else setStatus("cases-status", "working", `Compilando ${targetLabel}…`);
    try {
      const payload = await post(`/api/projects/${encodeURIComponent(projectId())}/cases/compile`, body);
      const parsed = compileLines(payload);
      const summary = compileSummary(payload, targetLabel !== "modelos" ? targetLabel : "");
      if (modal) {
        const technical = el("case-dialog-technical");
        technical.hidden = false;
        el("case-dialog-technical-title").textContent = "Resultado de la compilación";
        el("case-dialog-output").textContent = [summary.message, parsed.join("\n")]
          .filter(Boolean)
          .join("\n\n");
        setDialogStatus(summary.kind, summary.message);
      } else {
        showCasesOutput(title, payload, [summary.message, parsed.join("\n")].filter(Boolean).join("\n\n"));
        setStatus("cases-status", summary.kind, summary.message);
      }
      toast(summary.message, summary.kind === "error" ? "error" : "");
      await loadCases({ silentStatus: true });
      return payload;
    } catch (error) {
      if (modal) setDialogStatus("error", error.message);
      else setStatus("cases-status", "error", error.message);
      toast(error.message, "error");
      return null;
    }
  }

  function convertToAutomated(caseId, module, title, parent) {
    closeCaseDialog(true);
    activate("intake");
    el("new-id").value = caseId;
    const select = el("new-module");
    if (module && Array.from(select.options).some((option) => option.value === module)) {
      select.value = module;
    }
    el("new-title-input").value = title || "";
    el("new-parent").value = parent || "";
    setStatus(
      "intake-status",
      "",
      `Alta de modelo para ${caseId}: complete los pasos en el YAML y ejecute «cases compile».`
    );
    el("new-id").focus();
  }

  async function copyToClipboard(value, label) {
    if (!value) return toast("El caso no declara esa ruta.", "error");
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(value);
      } else {
        const area = document.createElement("textarea");
        area.value = value;
        area.setAttribute("readonly", "readonly");
        area.style.position = "fixed";
        area.style.opacity = "0";
        document.body.appendChild(area);
        area.select();
        document.execCommand("copy");
        area.remove();
      }
      toast(`${label} copiada.`);
    } catch (error) {
      toast(`No se pudo copiar la ruta: ${error.message}`, "error");
    }
  }

  function parseIds(text) {
    return text
      .split(/[\s,;]+/)
      .map((value) => value.trim())
      .filter(Boolean);
  }

  function csvIds(text) {
    const lines = text.replace(/\r\n/g, "\n").split("\n").filter((line) => line.trim());
    if (!lines.length) return [];
    const header = lines[0].split(",").map((value) => value.trim().replace(/^\ufeff/, "").toLowerCase());
    const index = header.indexOf("id");
    if (index < 0) return [];
    return lines.slice(1).map((line) => (line.split(",")[index] || "").trim()).filter(Boolean);
  }

  function renderIntake(payload, requested) {
    const items = payload.items || [];
    const errors = payload.errors || [];
    const byId = new Map();
    items.forEach((item) => byId.set(item.id, { state: item.state, detail: item.path }));
    errors.forEach((error) => {
      const key = error.id || "(sin id)";
      byId.set(key, { state: "error", detail: error.message });
    });
    requested.forEach((id) => {
      if (!byId.has(id)) byId.set(id, { state: "sin resultado", detail: "" });
    });
    const body = el("intake-body");
    if (!byId.size) {
      body.innerHTML = '<tr><td colspan="3" class="muted">El motor no devolvió resultados por ID.</td></tr>';
    } else {
      body.innerHTML = Array.from(byId.entries())
        .map(
          ([id, entry]) => `<tr>
            <td class="mono">${esc(id)}</td>
            <td class="cell-state">${badge(entry.state === "created" ? "pass" : entry.state === "dry-run" ? "planned" : entry.state)}<span class="muted"> ${esc(entry.state)}</span></td>
            <td class="mono">${esc(entry.detail || "—")}</td>
          </tr>`
        )
        .join("");
    }
    const output = el("intake-output");
    output.hidden = false;
    output.textContent = friendlyOutput(payload.output || "") || "(sin salida)";
    const notes = (payload.notes || []).join(" · ");
    setStatus(
      "intake-status",
      payload.exit_code === 0 ? "ok" : "error",
      `exit ${payload.exit_code} · ${items.length} creado(s) · ${errors.length} error(es)${notes ? ` · ${notes}` : ""}`
    );
    return items.length;
  }

  function openNewDeclarativeCase() {
    if (!state.project) return toast("Seleccione un proyecto.", "error");
    const dialog = el("new-case-dialog");
    if (!dialog) return;
    const modules = state.project.modules || [];
    fillModuleSelect(el("declarative-module"), modules, false);
    const filterMod = el("filter-module").value;
    if (filterMod) el("declarative-module").value = filterMod;
    el("declarative-id").value = "";
    el("declarative-title").value = "";
    el("declarative-parent").value = "";
    el("declarative-priority").value = "media";
    el("declarative-preconditions").value = "";
    el("declarative-steps").value = "- tap: { testId: boton-accion }\n- assert: { testId: vista-resultado, state: visible }";
    el("declarative-compile").checked = true;
    setStatus("new-case-status", "", "");
    document.body.classList.add("modal-open");
    if (!dialog.open && typeof dialog.showModal === "function") {
      dialog.showModal();
    }
    el("declarative-id").focus({ preventScroll: true });
  }

  function closeNewCaseDialog() {
    const dialog = el("new-case-dialog");
    if (dialog && dialog.open) dialog.close();
    document.body.classList.remove("modal-open");
  }

  async function submitNewDeclarativeCase(event) {
    event.preventDefault();
    if (!state.project) return toast("Seleccione un proyecto.", "error");
    const form = event.currentTarget;
    const button = form.querySelector('button[type="submit"]');
    const body = {
      id: el("declarative-id").value.trim(),
      module: el("declarative-module").value,
      title: el("declarative-title").value.trim(),
      jira_parent: el("declarative-parent").value.trim(),
      priority: el("declarative-priority").value,
      steps_yaml: el("declarative-steps").value.trim(),
      compile: el("declarative-compile").checked
    };
    const prec = el("declarative-preconditions").value.trim();
    if (prec) body.preconditions = prec;

    button.disabled = true;
    setStatus("new-case-status", "working", "Guardando y registrando en SQLite…");
    try {
      const payload = await post(`/api/projects/${encodeURIComponent(projectId())}/cases/new`, body);
      if (payload.exit_code === 0) {
        closeNewCaseDialog();
        state.casesPage = 1;
        await loadProjects();
        await loadCases();
        toast(`Caso declarativo ${body.id} registrado en SQLite.`);
      } else {
        const errorMsg =
          (payload.errors && payload.errors[0] && payload.errors[0].message) ||
          payload.output ||
          "Error al registrar el caso";
        setStatus("new-case-status", "error", errorMsg);
        toast(errorMsg, "error");
      }
    } catch (error) {
      setStatus("new-case-status", "error", error.message);
      toast(error.message, "error");
    } finally {
      button.disabled = false;
    }
  }

  async function submitNew(event) {
    event.preventDefault();
    if (!state.project) return toast("Seleccione un proyecto.", "error");
    const form = event.currentTarget;
    const button = form.querySelector('button[type="submit"]');
    const body = {
      id: el("new-id").value.trim(),
      module: el("new-module").value,
      title: el("new-title-input").value.trim(),
      jira_parent: el("new-parent").value.trim(),
      priority: el("new-priority").value,
      dry_run: el("new-dry").checked
    };
    const stepsInput = el("new-steps");
    if (stepsInput && stepsInput.value.trim()) {
      body.steps_yaml = stepsInput.value.trim();
      body.compile = true;
    }
    button.disabled = true;
    setStatus("intake-status", "working", "Creando esqueleto o caso declarativo…");
    try {
      const payload = await post(`/api/projects/${encodeURIComponent(projectId())}/cases/new`, body);
      const created = renderIntake(payload, [body.id]);
      if (created) {
        await loadProjects();
        toast(`Caso ${body.id} registrado en SQLite.`);
      } else {
        toast(`El motor rechazó el alta de ${body.id}.`, "error");
      }
    } catch (error) {
      setStatus("intake-status", "error", error.message);
      toast(error.message, "error");
    } finally {
      button.disabled = false;
    }
  }

  async function submitImport(event) {
    event.preventDefault();
    if (!state.project) return toast("Seleccione un proyecto.", "error");
    const form = event.currentTarget;
    const button = form.querySelector('button[type="submit"]');
    const file = el("import-csv").files[0] || null;
    const ids = parseIds(el("import-ids").value);
    const body = {
      module: el("import-module").value,
      jira_parent: el("import-parent").value.trim(),
      priority: el("import-priority").value,
      dry_run: el("import-dry").checked
    };
    let requested = ids;
    if (file) {
      const text = await file.text();
      body.csv = text;
      requested = csvIds(text);
      delete body.module;
    } else {
      if (!ids.length) return toast("Indique IDs o seleccione un CSV.", "error");
      body.ids = ids;
    }
    button.disabled = true;
    setStatus("intake-status", "working", "Importando…");
    try {
      const payload = await post(`/api/projects/${encodeURIComponent(projectId())}/cases/import`, body);
      const created = renderIntake(payload, requested);
      if (created) {
        await loadProjects();
        toast(`${created} esqueleto(s) creado(s). No se generaron pasos.`);
      } else {
        toast("El motor rechazó la importación.", "error");
      }
    } catch (error) {
      setStatus("intake-status", "error", error.message);
      toast(error.message, "error");
    } finally {
      button.disabled = false;
    }
  }

  async function loadDevice() {
    try {
      await loadDeviceInfo(false);
    } catch (error) {
      el("device-banner").className = "banner error";
      el("device-banner").textContent = error.message;
    }
  }

  function fmtTransport(transport) {
    if (!transport) return "—";
    if (transport === "tcpip") return "Wi-Fi (TCP/IP)";
    if (transport === "usb") return "USB";
    if (transport === "browser") return "Navegador";
    return transport;
  }

  async function loadAdbOverview() {
    const targetObj = currentTarget();
    const panel = el("adb-wifi-panel");
    const runShortcut = el("run-wifi-shortcut");
    if (!targetObj || targetObj.platform !== "android") {
      state.adbOverview = null;
      if (panel) panel.hidden = true;
      if (runShortcut) runShortcut.hidden = true;
      return null;
    }
    if (panel) panel.hidden = false;
    if (runShortcut) runShortcut.hidden = false;
    try {
      const params = new URLSearchParams({ target: state.target || "" });
      const data = await api(
        `/api/projects/${encodeURIComponent(projectId())}/device/adb?${params.toString()}`
      );
      state.adbOverview = data;
      renderAdbWifiPanel();
      return data;
    } catch (error) {
      setStatus("adb-wifi-status", "error", error.message);
      return null;
    }
  }

  function activeDeviceSerial() {
    if (state.selectedSerial) return state.selectedSerial;
    const conn = state.deviceInfo && state.deviceInfo.info && state.deviceInfo.info.connection;
    return (conn && conn.serial) || "";
  }

  function renderAdbWifiPanel() {
    const overview = state.adbOverview;
    const listNode = el("adb-devices-list");
    const mdnsBox = el("adb-mdns-box");
    const mdnsList = el("adb-mdns-list");
    if (!listNode) return;
    if (!overview) {
      listNode.innerHTML = '<p class="muted">Consultando estado de ADB…</p>';
      if (mdnsBox) mdnsBox.hidden = true;
      return;
    }
    if (!overview.adb_available) {
      listNode.innerHTML =
        '<p class="status error">El binario ADB no está disponible en el sistema. Instale Android Platform Tools.</p>';
      if (mdnsBox) mdnsBox.hidden = true;
      return;
    }

    const activeSerial = activeDeviceSerial();
    const devices = overview.devices || [];
    if (!devices.length) {
      listNode.innerHTML =
        '<p class="muted">Ningún teléfono conectado actualmente. Conecte por cable USB o introduzca la IP y puerto Wi-Fi a la derecha.</p>';
    } else {
      listNode.innerHTML = devices
        .map((dev) => {
          const isWifi = dev.transport === "tcpip";
          const isCurrent = dev.serial === activeSerial && dev.connected;
          const isDefault = dev.serial === overview.default_serial;
          const stateText =
            dev.state === "device"
              ? "conectado"
              : dev.state === "unauthorized"
                ? "autorizar en teléfono"
                : dev.state === "offline"
                  ? "sin respuesta"
                  : "desconectado";
          const stateBadge =
            dev.state === "device"
              ? '<span class="badge ok">Conectado</span>'
              : dev.state === "unauthorized"
                ? '<span class="badge warn">Autorizar en pantalla</span>'
                : `<span class="badge neutral">${esc(stateText)}</span>`;
          const transportBadge = isWifi
            ? '<span class="badge info">Wi-Fi</span>'
            : '<span class="badge neutral">USB</span>';
          const currentBadge = isCurrent ? '<span class="badge ok">En uso</span>' : "";
          const defaultBadge = isDefault ? '<span class="badge neutral">Predeterminado</span>' : "";

          const rowActions = [];
          if (dev.connected && !isCurrent) {
            rowActions.push(
              `<button type="button" class="button small primary" data-action="adb-select-serial" data-serial="${esc(
                dev.serial
              )}">Usar este equipo</button>`
            );
          }
          if (dev.connected && !isWifi) {
            rowActions.push(
              `<button type="button" class="button small tonal" data-action="adb-usb-to-wifi" data-serial="${esc(
                dev.serial
              )}">Pasar a Wi-Fi</button>`
            );
          }
          if (dev.connected && !isDefault) {
            rowActions.push(
              `<button type="button" class="button small" data-action="adb-set-default" data-serial="${esc(
                dev.serial
              )}" data-label="${esc(dev.model || dev.label || dev.serial)}">Fijar en proyecto</button>`
            );
          }
          if (isWifi && dev.state !== "disconnected") {
            rowActions.push(
              `<button type="button" class="button small ghost danger" data-action="adb-disconnect" data-serial="${esc(
                dev.serial
              )}">Desconectar</button>`
            );
          }

          const displayLabel = dev.label || dev.model || dev.serial;
          const subDetails = [dev.serial];
          if (dev.hw_serial && dev.hw_serial !== dev.serial) {
            subDetails.push(`hw: ${dev.hw_serial}`);
          }

          return `<div class="adb-device-row${isCurrent ? " active" : ""}">
            <div class="adb-device-meta">
              <div class="adb-device-title">
                <span>${esc(displayLabel)}</span>
                ${transportBadge}
                ${stateBadge}
                ${currentBadge}
                ${defaultBadge}
              </div>
              <div class="adb-device-sub mono">${esc(subDetails.join(" · "))}</div>
            </div>
            <div class="actions">${rowActions.join("")}</div>
          </div>`;
        })
        .join("");
    }

    const mdns = overview.mdns || [];
    if (mdnsBox && mdnsList) {
      if (!mdns.length) {
        mdnsBox.hidden = true;
        mdnsList.innerHTML = "";
      } else {
        mdnsBox.hidden = false;
        mdnsList.innerHTML = mdns
          .map((svc) => {
            const isPairing = svc.kind === "pairing";
            const kindBadge = isPairing
              ? '<span class="badge warn">Listo para vincular</span>'
              : '<span class="badge info">Disponible Wi-Fi</span>';
            const btn = isPairing
              ? `<button type="button" class="button small tonal" data-action="adb-mdns-pair" data-endpoint="${esc(
                  svc.endpoint
                )}">Completar vinculación</button>`
              : `<button type="button" class="button small primary" data-action="adb-mdns-connect" data-endpoint="${esc(
                  svc.endpoint
                )}">Conectar</button>`;
            return `<div class="adb-device-row">
              <div class="adb-device-meta">
                <div class="adb-device-title">
                  <span>${esc(svc.name)}</span>
                  ${kindBadge}
                </div>
                <div class="adb-device-sub mono">${esc(svc.endpoint)}</div>
              </div>
              <div class="actions">${btn}</div>
            </div>`;
          })
          .join("");
      }
    }
  }

  async function submitAdbConnect(event) {
    event.preventDefault();
    if (!state.project) return toast("Seleccione un proyecto.", "error");
    const endpoint = el("adb-connect-endpoint").value.trim();
    if (!endpoint) return toast("Indique la dirección IP y puerto.", "error");
    setStatus("adb-wifi-status", "working", `Conectando por Wi-Fi a ${endpoint}…`);
    try {
      const res = await post(`/api/projects/${encodeURIComponent(projectId())}/device/connect`, {
        endpoint,
        target: state.target || ""
      });
      state.selectedSerial = res.serial || endpoint;
      state.adbOverview = res.adb || state.adbOverview;
      setStatus("adb-wifi-status", "ok", `Conectado a ${res.endpoint}.`);
      toast(`Dispositivo conectado por Wi-Fi (${res.endpoint}).`);
      await loadDeviceInfo(true);
    } catch (error) {
      setStatus("adb-wifi-status", "error", error.message);
      toast(error.message, "error");
    }
  }

  async function submitAdbPair(event) {
    event.preventDefault();
    if (!state.project) return toast("Seleccione un proyecto.", "error");
    const endpoint = el("adb-pair-endpoint").value.trim();
    const code = el("adb-pair-code").value.trim();
    const connectInput = el("adb-pair-connect-endpoint");
    const topConnectInput = el("adb-connect-endpoint");
    const connectEndpoint =
      (connectInput ? connectInput.value.trim() : "") ||
      (topConnectInput ? topConnectInput.value.trim() : "");
    if (!endpoint || !code) return toast("Indique IP:puerto de vinculación y el código de 6 dígitos.", "error");
    setStatus("adb-wifi-status", "working", `Vinculando con ${endpoint} y conectando…`);
    try {
      const res = await post(`/api/projects/${encodeURIComponent(projectId())}/device/pair`, {
        endpoint,
        code,
        connect_endpoint: connectEndpoint,
        target: state.target || ""
      });
      state.adbOverview = res.adb || state.adbOverview;
      el("adb-pair-code").value = "";
      const details = el("adb-pair-details");
      if (res.connection && res.connection.connected) {
        state.selectedSerial = res.connection.serial;
        if (details) details.open = false;
        setStatus(
          "adb-wifi-status",
          "ok",
          `Vinculado y conectado por Wi-Fi (${res.connection.endpoint}).`
        );
        toast(`Equipo vinculado y conectado (${res.connection.endpoint}).`);
      } else {
        const hostOnly = endpoint.includes(":") ? endpoint.split(":")[0] : "";
        if (hostOnly && topConnectInput && !topConnectInput.value.trim()) {
          topConnectInput.value = `${hostOnly}:`;
        }
        if (details) details.open = false;
        const connErr = res.connection && res.connection.error ? ` (${res.connection.error})` : "";
        setStatus(
          "adb-wifi-status",
          "ok",
          `Vinculación con ${endpoint} completada. Compruebe el puerto de conexión en la pantalla principal de Depuración inalámbrica y pulse «Conectar por Wi-Fi»${connErr}.`
        );
        toast("Dispositivo vinculado. Pulse «Conectar por Wi-Fi».");
        if (topConnectInput) topConnectInput.focus();
      }
      await loadDeviceInfo(true);
    } catch (error) {
      setStatus("adb-wifi-status", "error", error.message);
      toast(error.message, "error");
    }
  }

  async function connectMdnsEndpoint(endpoint) {
    el("adb-connect-endpoint").value = endpoint;
    setStatus("adb-wifi-status", "working", `Conectando a ${endpoint}…`);
    try {
      const res = await post(`/api/projects/${encodeURIComponent(projectId())}/device/connect`, {
        endpoint,
        target: state.target || ""
      });
      state.selectedSerial = res.serial || endpoint;
      state.adbOverview = res.adb || state.adbOverview;
      setStatus("adb-wifi-status", "ok", `Conectado a ${res.endpoint}.`);
      toast(`Dispositivo conectado (${res.endpoint}).`);
      await loadDeviceInfo(true);
    } catch (error) {
      setStatus("adb-wifi-status", "error", error.message);
      toast(error.message, "error");
    }
  }

  async function disconnectWifiDevice(serial) {
    if (!serial) return;
    setStatus("adb-wifi-status", "working", `Desconectando ${serial}…`);
    try {
      const res = await post(`/api/projects/${encodeURIComponent(projectId())}/device/disconnect`, {
        endpoint: serial,
        target: state.target || ""
      });
      if (state.selectedSerial === serial) state.selectedSerial = "";
      state.adbOverview = res.adb || state.adbOverview;
      setStatus("adb-wifi-status", "ok", `Desconectado ${serial}.`);
      toast(`Sesión Wi-Fi cerrada (${serial}).`);
      await loadDeviceInfo(true);
    } catch (error) {
      setStatus("adb-wifi-status", "error", error.message);
      toast(error.message, "error");
    }
  }

  async function switchUsbToWifi(serial) {
    if (!serial) return;
    setStatus("adb-wifi-status", "working", `Activando modo TCP/IP (5555) en ${serial}…`);
    try {
      const res = await post(`/api/projects/${encodeURIComponent(projectId())}/device/tcpip`, {
        serial,
        port: 5555,
        target: state.target || ""
      });
      state.adbOverview = res.adb || state.adbOverview;
      if (res.connected && res.endpoint) {
        state.selectedSerial = res.endpoint;
        setStatus(
          "adb-wifi-status",
          "ok",
          `Conectado por Wi-Fi en ${res.endpoint}. Ya puede retirar el cable USB.`
        );
        toast(`Conectado en ${res.endpoint}. Ya puede desconectar el cable USB.`);
      } else if (res.endpoint) {
        el("adb-connect-endpoint").value = res.endpoint;
        setStatus(
          "adb-wifi-status",
          "warn",
          `Modo TCP/IP activado (${res.endpoint}). Pulse «Conectar por Wi-Fi» tras desconectar el cable.`
        );
      } else {
        setStatus(
          "adb-wifi-status",
          "ok",
          "Modo TCP/IP (puerto 5555) habilitado. Introduzca la IP Wi-Fi del teléfono para conectar."
        );
      }
      await loadDeviceInfo(true);
    } catch (error) {
      setStatus("adb-wifi-status", "error", error.message);
      toast(error.message, "error");
    }
  }

  async function setDefaultProjectSerial(serial, label) {
    if (!serial) return;
    try {
      const res = await post(`/api/projects/${encodeURIComponent(projectId())}/device/default`, {
        serial,
        label: label || serial,
        target: state.target || ""
      });
      state.selectedSerial = serial;
      state.adbOverview = res.adb || state.adbOverview;
      await loadProjects(false);
      renderAdbWifiPanel();
      toast(`Dispositivo ${serial} guardado como predeterminado en el proyecto.`);
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function loadDeviceInfo(refresh) {
    if (!currentTarget()) {
      state.deviceInfo = null;
      setStatus("device-info-status", "error", "Seleccione un proyecto y un destino.");
      return null;
    }
    const requestProject = projectId();
    const requestTarget = state.target;
    const requestSeq = ++deviceRequestSeq;
    try {
      const params = new URLSearchParams({ refresh: refresh ? "1" : "0", target: requestTarget });
      if (state.selectedSerial) {
        params.set("serial", state.selectedSerial);
      }
      const [data] = await Promise.all([
        api(`/api/projects/${encodeURIComponent(requestProject)}/device/info?${params.toString()}`),
        loadAdbOverview()
      ]);
      if (
        requestSeq !== deviceRequestSeq ||
        requestTarget !== state.target ||
        requestProject !== projectId()
      ) {
        return data;
      }
      state.deviceInfo = data;
      state.device = {
        available: data.available,
        devices: (data.info && data.info.connection ? [data.info.connection] : []).map((item) => ({
          serial: item.serial,
          label: item.model || item.serial,
          connected: item.state === "device" || item.state === "web",
          state: item.state || "desconectado"
        }))
      };
      renderDeviceInfo();
      renderAdbWifiPanel();
      renderRunDevice();
      return data;
    } catch (error) {
      if (requestSeq === deviceRequestSeq) {
        state.deviceInfo = null;
        setStatus("device-info-status", "error", error.message);
        el("device-info-cards").innerHTML = `<p class="status error">${esc(error.message)}</p>`;
      }
      throw error;
    }
  }

  const showValue = (value) =>
    value === null || value === undefined || value === "" ? '<span class="muted">—</span>' : esc(value);

  const showBool = (value) => {
    if (value === null || value === undefined) return '<span class="muted">—</span>';
    return value
      ? '<span class="badge ok">sí</span>'
      : '<span class="badge bad">no</span>';
  };

  const showMb = (value) => {
    if (value === null || value === undefined) return '<span class="muted">—</span>';
    const number = Number(value);
    return Number.isFinite(number) ? `${number.toFixed(1)} MB` : esc(value);
  };

  function fmtAge(seconds) {
    if (seconds === null || seconds === undefined) return "antigüedad desconocida";
    const value = Number(seconds);
    if (!Number.isFinite(value)) return "antigüedad desconocida";
    if (value < 90) return `hace ${Math.round(value)} s`;
    if (value < 5400) return `hace ${Math.round(value / 60)} min`;
    return `hace ${Math.round(value / 3600)} h`;
  }

  function deviceCard(title, rows) {
    const body = rows
      .map(([label, value]) => `<div><dt>${esc(label)}</dt><dd>${value}</dd></div>`)
      .join("");
    return `<section class="panel device-card"><h3>${esc(title)}</h3><dl class="detail-grid">${body}</dl></section>`;
  }

  function deviceCards(info) {
    const connection = info.connection;
    const identity = info.identity || {};
    const display = info.display || {};
    const battery = info.battery || {};
    const storage = info.storage || {};
    const app = info.app || {};
    const environment = info.environment || {};
    const tools = info.tools || {};
    const screen =
      display.width && display.height ? `${display.width}×${display.height} px` : "—";
    const physical =
      display.physical_width && display.physical_height
        ? `${display.physical_width}×${display.physical_height} px`
        : "—";
    const override =
      display.override_width && display.override_height
        ? `${display.override_width}×${display.override_height} px`
        : "—";
    const dp =
      display.dp_width && display.dp_height ? `${display.dp_width}×${display.dp_height} dp` : "—";
    return [
      deviceCard("Conexión", [
        ["Serial", showValue(connection && connection.serial)],
        ["Estado", connection ? badge(connection.state || "desconectado") : showValue(null)],
        ["Transporte", showValue(connection && fmtTransport(connection.transport))],
        ["Modelo", showValue(connection && connection.model)],
        ["Producto", showValue(connection && connection.product)],
        ["transport_id", showValue(connection && connection.transport_id)]
      ]),
      deviceCard("Identidad", [
        ["Fabricante", showValue(identity.manufacturer)],
        ["Modelo", showValue(identity.model)],
        ["Marca", showValue(identity.brand)],
        ["Dispositivo", showValue(identity.device)],
        ["Android", showValue(identity.android_release)],
        ["SDK", showValue(identity.sdk)],
        ["Build", showValue(identity.build_id)],
        ["ABI", showValue(identity.abi)],
        ["Núcleos", showValue(identity.cpu_cores)],
        ["Locale", showValue(identity.locale)],
        ["Zona horaria", showValue(identity.timezone)]
      ]),
      deviceCard("Pantalla", [
        ["Tamaño efectivo", showValue(screen)],
        ["Físico", showValue(physical)],
        ["Override", showValue(override)],
        ["Densidad efectiva", display.density ? `${display.density} dpi` : showValue(null)],
        ["Densidad física", display.physical_density ? `${display.physical_density} dpi` : showValue(null)],
        ["Densidad override", display.override_density ? `${display.override_density} dpi` : showValue(null)],
        ["Orientación", showValue(display.orientation)],
        ["Tamaño en dp", showValue(dp)],
        ["Navegación", showValue(display.nav_mode)],
        ["Escala de fuente", showValue(display.font_scale)],
        ["Refresco", display.display_refresh_rate ? `${display.display_refresh_rate} Hz` : showValue(null)]
      ]),
      deviceCard("Batería", [
        ["Nivel", battery.level === null || battery.level === undefined ? showValue(null) : `${battery.level}%`],
        ["Estado", showValue(battery.status)],
        ["Temperatura", battery.temperature === null || battery.temperature === undefined ? showValue(null) : `${battery.temperature} °C`],
        ["Voltaje", battery.voltage === null || battery.voltage === undefined ? showValue(null) : `${battery.voltage} mV`],
        ["Cargando", showBool(battery.charging)]
      ]),
      deviceCard("Almacenamiento", [
        ["Datos totales", showMb(storage.data_total_mb)],
        ["Datos libres", showMb(storage.data_free_mb)],
        ["Memoria total", showMb(storage.mem_total_mb)],
        ["Memoria disponible", showMb(storage.mem_available_mb)]
      ]),
      deviceCard("App", [
        ["Instalada", showBool(app.installed)],
        ["versionName", showValue(app.versionName)],
        ["versionCode", showValue(app.versionCode)],
        ["minSdk", showValue(app.minSdk)],
        ["targetSdk", showValue(app.targetSdk)],
        ["debuggable", showBool(app.debuggable)],
        ["Primera instalación", showValue(app.first_install)],
        ["Última actualización", showValue(app.last_update)]
      ]),
      deviceCard("Entorno", [
        ["Pantalla encendida", showBool(environment.screen_on)],
        ["stay_awake", showBool(environment.stay_awake)],
        ["window_animation_scale", showValue(environment.window_animation_scale)],
        ["transition_animation_scale", showValue(environment.transition_animation_scale)],
        ["animator_duration_scale", showValue(environment.animator_duration_scale)],
        ["heads_up", showBool(environment.heads_up_enabled)],
        ["Actividad en primer plano", showValue(environment.foreground_activity)]
      ]),
      deviceCard("Herramientas", [
        ["adb", showValue(tools.adb_version)],
        ["Maestro presente", showBool(tools.maestro_present)],
        ["Maestro versión", showValue(tools.maestro_version)],
        ["JAVA_HOME", showValue(tools.java_home)]
      ])
    ].join("");
  }

  function webDeviceCards(data) {
    const info = data.info || {};
    const tools = info.tools || {};
    const environment = info.environment || {};
    return [
      deviceCard("Destino", [
        ["Target", showValue(data.target)],
        ["Plataforma", showValue("web")],
        ["URL", showValue(data.url)],
        ["Navegador", showValue(data.browser)],
        ["Headless", showBool(data.headless)],
        ["Viewport", showValue(data.viewport)],
        ["Maestro", showBool(data.available)]
      ]),
      deviceCard("Herramientas", [
        ["Maestro presente", showBool(tools.maestro_present)],
        ["Maestro versión", showValue(tools.maestro_version)],
        ["JAVA_HOME", showValue(tools.java_home)],
        ["Modo", showValue(environment.headless === undefined ? null : environment.headless ? "headless" : "con ventana")]
      ])
    ].join("");
  }

  function renderDeviceInfo() {
    const data = state.deviceInfo;
    if (!data) {
      el("device-info-cards").innerHTML = "";
      return;
    }
    const info = data.info || {};
    const banner = el("device-info-banner");
    const saveButton = document.querySelector('[data-action="device-save"]');
    if (data.platform === "web") {
      if (saveButton) saveButton.disabled = true;
      if (data.available) {
        banner.className = "banner ok";
        banner.textContent = `Destino web listo: ${data.url} · ${data.browser}${
          data.headless ? " (headless)" : ""
        } · viewport ${data.viewport || "por defecto"}.`;
      } else {
        banner.className = "banner warn";
        banner.textContent = "Maestro no está disponible: no se puede lanzar el navegador.";
      }
      setStatus(
        "device-info-status",
        data.available ? "ok" : "error",
        [
          `destino: ${data.target}`,
          `plataforma: web`,
          `maestro: ${data.available ? "disponible" : "ausente"}`,
          `url: ${data.url}`
        ].join(" · ")
      );
      el("device-info-cards").innerHTML = webDeviceCards(data);
      const warnings = data.warnings || [];
      el("device-warnings-panel").hidden = warnings.length === 0;
      el("device-warnings").innerHTML = warnings
        .map(
          (warning) =>
            `<li><code>${esc(warning.command || "maestro")}</code> — ${esc(warning.error || "")}</li>`
        )
        .join("");
      el("device-json").textContent = JSON.stringify(info, null, 2);
      return;
    }
    const connection = info.connection || {};
    const identity = info.identity || {};
    const display = info.display || {};
    const battery = info.battery || {};
    if (saveButton) saveButton.disabled = false;
    const sourceLabel =
      data.source === "cache" ? "caché" : data.source === "live" ? "lectura en vivo" : "sin datos";
    if (data.available) {
      banner.className = "banner ok";
      banner.textContent = `Dispositivo conectado: ${connection.model || connection.serial} · Android ${
        identity.android_release || "—"
      } · ${display.width || "—"}×${display.height || "—"} px · ${display.density || "—"} dpi · batería ${
        battery.level === null || battery.level === undefined ? "—" : `${battery.level}%`
      }.`;
    } else if (data.source === "cache") {
      banner.className = "banner warn";
      banner.textContent = `Dispositivo desconectado. Datos del último snapshot del ${fmtDate(
        data.collected_at
      )} (${fmtAge(data.age_s)}).`;
    } else {
      banner.className = "banner warn";
      banner.textContent = "Dispositivo desconectado y sin snapshot guardado.";
    }
    setStatus(
      "device-info-status",
      data.available ? "ok" : data.source === "cache" ? "warn" : "error",
      [
        `origen: ${sourceLabel}`,
        `collected_at: ${data.collected_at || "—"}`,
        data.source === "cache" ? fmtAge(data.age_s) : "",
        `ttl: ${data.cache_ttl_s}s`,
        `snapshot: ${data.snapshot}`
      ]
        .filter(Boolean)
        .join(" · ")
    );
    el("device-info-cards").innerHTML = deviceCards(info);
    const warnings = data.warnings || [];
    el("device-warnings-panel").hidden = warnings.length === 0;
    el("device-warnings").innerHTML = warnings
      .map(
        (warning) =>
          `<li><code>${esc(warning.command || "adb")}</code> — ${esc(warning.error || "")}</li>`
      )
      .join("");
    el("device-json").textContent = JSON.stringify(info, null, 2);
  }

  function renderRunDevice() {
    const node = el("device-banner");
    const data = state.deviceInfo;
    const summary = el("run-device-summary");
    if (!data) {
      node.hidden = false;
      node.className = "banner";
      node.textContent = "Consultando el destino…";
      summary.innerHTML = "";
      syncRunActionState();
      return;
    }
    if (data.platform === "web") {
      node.hidden = Boolean(data.available);
      node.className = data.available ? "banner ok" : "banner warn";
      node.textContent = data.available
        ? `Destino web listo: ${data.url} · ${data.browser}${data.headless ? " (headless)" : ""}.`
        : "Maestro no está disponible: la corrida web está bloqueada; use dry-run.";
      summary.innerHTML = `<div class="device-strip ${data.available ? "" : "warn"}">
        <div class="device-strip-main">
          <span class="device-dot" aria-hidden="true"></span>
          <span class="device-strip-model">${esc(data.browser || "chromium")}</span>
          <span class="badge ${data.available ? "ok" : "warn"}">${data.available ? "Listo" : "Sin Maestro"}</span>
          <span class="device-strip-serial mono" title="${esc(data.url || "")}">${esc(data.url || "—")}</span>
        </div>
        <div class="device-strip-meta">
          <span class="device-meta-chip">${data.headless ? "Headless" : "Con ventana"}</span>
          <span class="device-meta-chip">${esc(data.viewport || "Viewport por defecto")}</span>
        </div>
      </div>`;
      syncRunActionState();
      return;
    }
    const info = data.info || {};
    const connection = info.connection || {};
    const identity = info.identity || {};
    const display = info.display || {};
    const battery = info.battery || {};
    if (data.available) {
      node.hidden = true;
      node.className = "banner ok";
      node.textContent = `Dispositivo listo: ${connection.model || connection.serial} (${connection.serial}) · vía ${fmtTransport(connection.transport)}.`;
    } else if (data.source === "cache") {
      node.hidden = false;
      node.className = "banner warn";
      node.textContent = `Dispositivo desconectado. Snapshot de ${fmtDate(
        data.collected_at
      )} (${fmtAge(data.age_s)}). La ejecución real está bloqueada; conecte por USB/Wi-Fi o use dry-run.`;
    } else {
      node.hidden = false;
      node.className = "banner warn";
      node.textContent =
        "Dispositivo no detectado y sin snapshot. La ejecución real está bloqueada; conecte por USB/Wi-Fi o use dry-run.";
    }
    const modelName = connection.model || identity.model || "Sin dispositivo";
    const serial = connection.serial || "—";
    const transport = fmtTransport(connection.transport);
    const chips = [];
    if (identity.android_release) chips.push(`Android ${identity.android_release}`);
    if (display.width && display.height) {
      chips.push(`${display.width}×${display.height}${display.density ? ` · ${display.density} dpi` : ""}`);
    }
    if (battery.level !== null && battery.level !== undefined) {
      chips.push(`Batería ${battery.level}%${battery.charging ? " ⚡" : ""}`);
    }
    summary.innerHTML = `<div class="device-strip ${data.available ? "" : "warn"}">
      <div class="device-strip-main">
        <span class="device-dot" aria-hidden="true"></span>
        <span class="device-strip-model">${esc(modelName)}</span>
        <span class="badge ${data.available ? "ok" : "warn"}">${esc(data.available ? transport : "Desconectado")}</span>
        <span class="device-strip-serial mono" title="${esc(serial)}">${esc(serial)}</span>
      </div>
      <div class="device-strip-meta">
        ${chips.map((c) => `<span class="device-meta-chip">${esc(c)}</span>`).join("")}
      </div>
    </div>`;
    syncRunActionState();
  }

  function renderRunModulePills() {
    const container = el("run-modules");
    if (!container) return;
    const modules = state.project ? state.project.modules || [] : [];
    const counts = {};
    state.runCasesCatalog.forEach((item) => {
      counts[item.module] = (counts[item.module] || 0) + 1;
    });
    const checked = new Set(
      Array.from(container.querySelectorAll('input[name="modules"]:checked')).map((input) => input.value)
    );
    container.innerHTML = modules.length
      ? modules
          .map(
            (module, index) =>
              `<label class="module-pill"><input type="checkbox" name="modules" value="${esc(module)}" id="run-module-${index}"${
                checked.has(module) ? " checked" : ""
              }> <span>${esc(module)}</span><span class="module-pill-count">${counts[module] || 0}</span></label>`
          )
          .join("")
      : '<span class="muted">El proyecto no declara módulos.</span>';
  }

  async function loadRunCatalog() {
    if (!state.project) return;
    try {
      const data = await api(
        `/api/projects/${encodeURIComponent(projectId())}/cases?state=implemented&limit=1000`
      );
      state.runCasesCatalog = data.cases || [];
      const validIds = new Set(state.runCasesCatalog.map((c) => c.id));
      state.runSelectedCases = state.runSelectedCases.filter((id) => validIds.has(id));
      const badgeEl = el("run-ready-count");
      if (badgeEl) {
        badgeEl.textContent = `${state.runCasesCatalog.length} automatizados ejecutables`;
      }
      renderRunModulePills();
      renderRunCasePicker();
      syncRunScopeUI();
    } catch (error) {
      const listEl = el("run-case-list");
      if (listEl) listEl.innerHTML = `<div class="case-picker-empty">${esc(error.message)}</div>`;
    }
  }

  function renderRunCasePicker() {
    const listEl = el("run-case-list");
    const chipsEl = el("run-selected-chips");
    const hiddenCases = el("run-cases");
    if (!listEl) return;
    if (hiddenCases) hiddenCases.value = state.runSelectedCases.join(", ");

    if (chipsEl) {
      if (state.runSelectedCases.length) {
        chipsEl.hidden = false;
        chipsEl.innerHTML = state.runSelectedCases
          .map(
            (cid) =>
              `<span class="case-chip mono">${esc(cid)} <button type="button" data-action="run-remove-case" data-id="${esc(
                cid
              )}" aria-label="Quitar ${esc(cid)}">×</button></span>`
          )
          .join("");
      } else {
        chipsEl.hidden = true;
        chipsEl.innerHTML = "";
      }
    }

    const query = (el("run-case-search") ? el("run-case-search").value : "").trim().toLowerCase();
    const modFilter = el("run-case-module-filter") ? el("run-case-module-filter").value : "";
    const selectedSet = new Set(state.runSelectedCases);
    const filtered = state.runCasesCatalog.filter((item) => {
      if (modFilter && item.module !== modFilter) return false;
      if (!query) return true;
      return (
        item.id.toLowerCase().includes(query) ||
        (item.title || "").toLowerCase().includes(query) ||
        (item.module || "").toLowerCase().includes(query)
      );
    });

    if (!filtered.length) {
      listEl.innerHTML = `<div class="case-picker-empty">${
        state.runCasesCatalog.length
          ? "Ningún caso automatizado coincide con la búsqueda."
          : "No hay casos automatizados compilados en este proyecto."
      }</div>`;
      return;
    }

    listEl.innerHTML = filtered
      .map(
        (item) => `<label class="case-picker-row">
          <input type="checkbox" name="run_case_pick" value="${esc(item.id)}"${selectedSet.has(item.id) ? " checked" : ""}>
          <span class="case-picker-id mono">${esc(item.id)}</span>
          <span class="case-picker-title" title="${esc(item.title || item.id)}">${esc(item.title || item.id)}</span>
          <span class="badge neutral">${esc(item.module)}</span>
        </label>`
      )
      .join("");
  }

  function syncRunScopeUI() {
    const checkedRadio = document.querySelector('input[name="run_scope"]:checked');
    const scope = checkedRadio ? checkedRadio.value : state.runScope || "cases";
    state.runScope = scope;
    const tierInput = el("run-tier");
    if (tierInput) {
      tierInput.value = scope === "cases" ? "full" : scope;
    }
    const panelCases = el("run-panel-cases");
    const panelModule = el("run-panel-module");
    const panelPreset = el("run-panel-preset");
    if (panelCases) panelCases.hidden = scope !== "cases";
    if (panelModule) panelModule.hidden = scope !== "module";
    if (panelPreset) panelPreset.hidden = scope !== "smoke" && scope !== "full";

    const presetDesc = el("run-preset-desc");
    if (presetDesc) {
      if (scope === "smoke") {
        presetDesc.textContent =
          "Ejecutará el subconjunto crítico (humo) declarado en tiers.json para una verificación rápida del flujo principal.";
      } else if (scope === "full") {
        presetDesc.textContent = `Ejecutará los ${state.runCasesCatalog.length} casos automatizados compilados del proyecto (excluyendo cuarentena salvo que se habilite en opciones avanzadas).`;
      }
    }
    syncRunActionState();
  }

  function updateRunAdvancedSummary() {
    const summaryEl = el("run-advanced-summary");
    if (!summaryEl) return;
    const shotSelect = el("run-screenshots");
    const modeSelect = el("run-mode");
    const shotText = shotSelect ? shotSelect.options[shotSelect.selectedIndex].text.toLowerCase() : "solo en caso de fallo";
    const modeText = modeSelect && modeSelect.value === "single" ? "aislada caso por caso" : "agrupada por módulo";
    const extras = [];
    if (el("run-quarantine") && el("run-quarantine").checked) extras.push("con cuarentena");
    if (el("run-dry") && el("run-dry").checked) extras.push("modo simulación");
    summaryEl.textContent = `Opciones avanzadas · Capturas: ${shotText} · Estrategia: ${modeText}${
      extras.length ? ` · ${extras.join(" · ")}` : ""
    }`;
    syncRunActionState();
  }

  function syncRunActionState() {
    const submit = el("run-submit");
    const summaryEl = el("run-selection-summary");
    const data = state.deviceInfo;
    const available = Boolean(data && data.available);
    const isDry = Boolean(el("run-dry") && el("run-dry").checked);
    const scope = state.runScope || "cases";

    let validSelection = true;
    let text = "";
    if (scope === "cases") {
      const count = state.runSelectedCases.length;
      if (!count) {
        validSelection = false;
        text = "Seleccione al menos un caso de la lista para iniciar.";
      } else {
        const preview = state.runSelectedCases.slice(0, 4).join(", ");
        text = `Se ${count === 1 ? "ejecutará 1 caso" : `ejecutarán ${count} casos`}: ${preview}${
          count > 4 ? ` (+${count - 4} más)` : ""
        }.`;
      }
    } else if (scope === "module") {
      const mods = Array.from(document.querySelectorAll('#run-modules input[name="modules"]:checked')).map(
        (input) => input.value
      );
      if (!mods.length) {
        validSelection = false;
        text = "Seleccione al menos un módulo para iniciar.";
      } else {
        const totalInMods = state.runCasesCatalog.filter((c) => mods.includes(c.module)).length;
        text = `Se ejecutarán ${totalInMods} caso(s) automatizado(s) en: ${mods.join(", ")}.`;
      }
    } else if (scope === "smoke") {
      text = "Se ejecutará el subconjunto de verificación rápida (humo).";
    } else {
      text = `Se ejecutará la suite completa (${state.runCasesCatalog.length} casos automatizados).`;
    }

    if (summaryEl) {
      summaryEl.textContent = text;
      summaryEl.className = validSelection ? "run-selection-summary" : "run-selection-summary warn";
    }

    if (submit) {
      const canRun = (available || isDry) && validSelection;
      submit.disabled = !canRun;
      if (!available && !isDry) {
        submit.title = "Conecte el dispositivo por USB o Depuración Wi-Fi, o use Simular selección (dry-run).";
      } else if (!validSelection) {
        submit.title = text;
      } else {
        submit.title = "";
      }
    }
  }

  async function openRunForCase(caseId) {
    closeCaseDialog(true);
    state.runScope = "cases";
    state.runSelectedCases = [caseId];
    const radio = document.querySelector('input[name="run_scope"][value="cases"]');
    if (radio) radio.checked = true;
    activate("run");
    await Promise.all([loadDevice(), loadJobs(), loadRunCatalog()]);
    if (!state.runSelectedCases.includes(caseId)) {
      state.runSelectedCases = [caseId];
      renderRunCasePicker();
      syncRunScopeUI();
    }
    const submit = el("run-submit");
    if (submit && !submit.disabled) submit.focus({ preventScroll: true });
  }

  function renderScreenshotPreview(item) {
    const img = el("screenshot-preview");
    const empty = el("screenshot-empty");
    const dl = el("screenshot-download");
    const meta = el("screenshot-meta");
    if (!item) {
      if (img) {
        img.hidden = true;
        img.removeAttribute("src");
      }
      if (empty) empty.hidden = false;
      if (dl) dl.hidden = true;
      if (meta) meta.textContent = "";
      return;
    }
    if (img) {
      img.src = item.url;
      img.hidden = false;
    }
    if (empty) empty.hidden = true;
    if (dl) {
      dl.href = item.url;
      dl.download = item.filename || "captura.png";
      dl.hidden = false;
    }
    if (meta) {
      const kb = item.bytes ? `${(item.bytes / 1024).toFixed(1)} KB` : "";
      const parts = [item.filename, kb, item.captured_at ? fmtDate(item.captured_at) : ""].filter(Boolean);
      meta.textContent = parts.join(" · ");
    }
  }

  function renderScreenshotGallery(items, activeFilename) {
    const wrap = el("screenshot-gallery-wrap");
    const gallery = el("screenshot-gallery");
    if (!wrap || !gallery) return;
    if (!items || !items.length) {
      wrap.hidden = true;
      gallery.innerHTML = "";
      return;
    }
    wrap.hidden = false;
    gallery.innerHTML = items
      .map(
        (item) => `<button type="button" class="screenshot-thumb${
          item.filename === activeFilename ? " active" : ""
        }" data-action="select-screenshot" data-filename="${esc(item.filename)}" data-url="${esc(
          item.url
        )}" data-bytes="${esc(item.bytes || 0)}" data-at="${esc(item.captured_at || "")}" title="${esc(
          item.filename
        )}">
          <img src="${esc(item.url)}" alt="${esc(item.filename)}" loading="lazy">
          <span class="mono">${esc(item.filename.replace(/\.png$/, ""))}</span>
        </button>`
      )
      .join("");
  }

  async function captureDeviceScreenshot() {
    if (!state.project) return toast("Seleccione un proyecto.", "error");
    const labelInput = el("screenshot-label");
    const body = { target: state.target || "" };
    if (state.selectedSerial) body.serial = state.selectedSerial;
    if (labelInput && labelInput.value.trim()) body.label = labelInput.value.trim();

    setStatus("screenshot-dialog-status", "working", "Capturando pantalla del dispositivo…");
    try {
      const payload = await post(
        `/api/projects/${encodeURIComponent(projectId())}/device/screenshot`,
        body
      );
      const shot = payload.screenshot;
      renderScreenshotPreview(shot);
      renderScreenshotGallery(payload.screenshots || [], shot ? shot.filename : "");
      setStatus("screenshot-dialog-status", "ok", `Captura guardada: ${shot.filename}`);
      toast(`Captura ${shot.filename} guardada.`);
    } catch (error) {
      setStatus("screenshot-dialog-status", "error", error.message);
      toast(error.message, "error");
      try {
        const listData = await api(
          `/api/projects/${encodeURIComponent(projectId())}/device/screenshots${targetQuery()}`
        );
        renderScreenshotGallery(listData.screenshots || [], "");
      } catch (_ignored) {
        // Sin galería previa disponible
      }
    }
  }

  async function openScreenshotDialog() {
    if (!state.project) return toast("Seleccione un proyecto.", "error");
    const dialog = el("screenshot-dialog");
    if (!dialog) return;
    const labelInput = el("screenshot-label");
    if (labelInput && !labelInput.value.trim() && state.runSelectedCases.length === 1) {
      labelInput.value = state.runSelectedCases[0];
    }
    document.body.classList.add("modal-open");
    if (!dialog.open && typeof dialog.showModal === "function") {
      dialog.showModal();
    }
    await captureDeviceScreenshot();
  }

  function closeScreenshotDialog() {
    const dialog = el("screenshot-dialog");
    if (dialog && dialog.open) dialog.close();
    document.body.classList.remove("modal-open");
  }

  async function saveDeviceSnapshot() {
    if (!state.project) return toast("Seleccione un proyecto.", "error");
    try {
      const body = { target: state.target };
      if (state.selectedSerial) body.serial = state.selectedSerial;
      const payload = await post(
        `/api/projects/${encodeURIComponent(projectId())}/device/snapshot`,
        body
      );
      toast(`Snapshot guardado en ${payload.path}.`);
      await loadDeviceInfo(false);
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function copyDeviceJson() {
    if (!state.deviceInfo) return toast("No hay datos del dispositivo.", "error");
    const text = JSON.stringify(state.deviceInfo.info || {}, null, 2);
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
        toast("JSON del dispositivo copiado.");
      } else {
        toast("El portapapeles no está disponible; seleccione el JSON de la pantalla.", "error");
      }
    } catch (error) {
      toast(`No se pudo copiar: ${error.message}`, "error");
    }
  }

  function runPayload(forceDryRun) {
    const scope = state.runScope || "cases";
    const modules =
      scope === "module"
        ? Array.from(document.querySelectorAll('#run-modules input[name="modules"]:checked')).map(
            (input) => input.value
          )
        : [];
    const cases = scope === "cases" ? [...state.runSelectedCases] : [];
    const tier = scope === "cases" ? "full" : scope;
    return {
      target: state.target,
      tier,
      modules,
      cases,
      screenshots: el("run-screenshots").value,
      mode: el("run-mode").value,
      include_quarantine: el("run-quarantine").checked,
      dry_run: forceDryRun || el("run-dry").checked
    };
  }

  async function submitRun(event) {
    event.preventDefault();
    if (!state.project) return toast("Seleccione un proyecto.", "error");
    const submitter = event.submitter;
    const forceDryRun = Boolean(submitter && submitter.dataset.action === "submit-dry-run");
    const body = runPayload(forceDryRun);
    if (state.deviceInfo && !state.deviceInfo.available && !body.dry_run) {
      const web = state.deviceInfo.platform === "web";
      toast(
        web
          ? "Maestro no está disponible: instale Maestro o use Solo simular (dry-run)."
          : "Dispositivo desconectado: conecte por USB o Depuración Wi-Fi, o use Solo simular (dry-run).",
        "error"
      );
      return;
    }
    const form = event.currentTarget;
    form.querySelectorAll("button").forEach((button) => {
      button.disabled = true;
    });
    setStatus("job-status", "working", "Enviando la corrida al motor…");
    try {
      const data = await post(`/api/projects/${encodeURIComponent(projectId())}/runs`, body);
      state.job = data.job;
      state.logSeq = 0;
      el("run-log").textContent = "";
      renderJob(data.job);
      startPolling(data.job.id);
      await loadJobs();
    } catch (error) {
      setStatus("job-status", "error", error.message);
      toast(error.message, "error");
    } finally {
      form.querySelectorAll("button").forEach((button) => {
        button.disabled = false;
      });
      renderRunDevice();
    }
  }

  function clearJobPanel() {
    state.job = null;
    state.logSeq = 0;
    el("run-log").textContent = "";
    el("job-cases").innerHTML = '<tr><td colspan="5" class="muted">Sin trabajo seleccionado.</td></tr>';
    el("job-summary").innerHTML = "";
    el("job-results-link").textContent = "";
    setStatus("job-status", "", "");
  }

  function summaryCards(summary, durations) {
    const cards = [
      ["Total", summary.total, ""],
      ["Aprobados", summary.pass, "ok"],
      ["Inestables", summary.pass_flaky, summary.pass_flaky ? "warn" : ""],
      ["Fallidos", summary.fail, summary.fail ? "bad" : ""],
      ["Error entorno", summary.error_infra, summary.error_infra ? "bad" : ""]
    ];
    if (summary.blocked) {
      cards.push(["Bloqueados", summary.blocked, "bad"]);
    }
    cards.push(["Pendientes", summary.not_implemented, ""]);
    cards.push(["Manuales", summary.manual, ""]);
    cards.push(["Cuarentena", summary.quarantined, summary.quarantined ? "warn" : ""]);
    if (durations) {
      cards.push(["Media", `${fmtMetric(durations.mean_s)} s`, ""]);
      cards.push(["Mediana", `${fmtMetric(durations.median_s)} s`, ""]);
      cards.push(["Percentil 95", `${fmtMetric(durations.p95_s)} s`, ""]);
    }
    return cards
      .map(
        ([label, value, kind]) =>
          `<div class="card ${kind}"><span class="label">${esc(label)}</span><span class="value">${esc(
            value === undefined || value === null ? "—" : value
          )}</span></div>`
      )
      .join("");
  }

  function renderJob(job) {
    if (!job) return;
    const stateLabel = job.state === "queued" ? `en cola (posición ${job.position})` : job.state;
    setStatus(
      "job-status",
      job.state === "failed" ? "error" : job.state === "running" ? "working" : job.state === "done" ? "ok" : "",
      `Trabajo ${job.id}: ${stateLabel}${job.exit_code !== null && job.exit_code !== undefined ? ` · exit ${job.exit_code}` : ""}`
    );
    el("job-summary").innerHTML = job.summary ? summaryCards(job.summary, null) : "";
    const body = el("job-cases");
    if (!job.cases || !job.cases.length) {
      body.innerHTML = '<tr><td colspan="5" class="muted">Sin casos en la selección todavía.</td></tr>';
    } else {
      body.innerHTML = job.cases
        .map(
          (item) => `<tr>
            <td class="mono">${esc(item.id)}</td>
            <td>${esc(item.module || "—")}</td>
            <td class="cell-state">${badge(item.status)}</td>
            <td class="mono">${fmtDuration(item.duration_s)}</td>
            <td>${esc(item.reason || "")}</td>
          </tr>`
        )
        .join("");
    }
    const link = el("job-results-link");
    if (job.run_name && (job.state === "done" || job.state === "failed")) {
      link.innerHTML = `Corrida publicada. <button type="button" class="button small" data-action="open-run" data-run="${esc(
        job.run_name
      )}">Ver en Resultados</button>`;
    } else if (job.error) {
      link.textContent = job.error;
    } else {
      link.textContent = job.command ? `Comando: ${job.command.join(" ")}` : "";
    }
  }

  function appendLog(lines) {
    if (!lines || !lines.length) return;
    const log = el("run-log");
    const nearBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
    const text = lines.map((entry) => entry.text).join("\n");
    log.textContent = log.textContent ? `${log.textContent}\n${text}` : text;
    if (nearBottom) log.scrollTop = log.scrollHeight;
  }

  function stopPolling() {
    if (state.pollTimer) {
      clearTimeout(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function startPolling(jobId) {
    stopPolling();
    const tick = async () => {
      try {
        const data = await api(
          `/api/jobs/${encodeURIComponent(jobId)}?since=${encodeURIComponent(state.logSeq)}`
        );
        state.job = data;
        appendLog(data.lines);
        state.logSeq = data.next_seq;
        renderJob(data);
        if (data.state === "queued" || data.state === "running") {
          state.pollTimer = setTimeout(tick, POLL_MS);
        } else {
          await loadJobs();
          if (data.state === "done" && data.run_name) {
            setStatus("results-status", "", "La corrida terminó y quedó registrada en el historial.");
          }
        }
      } catch (error) {
        setStatus("job-status", "error", error.message);
        state.pollTimer = setTimeout(tick, POLL_MS * 2);
      }
    };
    tick();
  }

  async function loadJobs() {
    if (!state.project) return;
    try {
      const data = await api(`/api/projects/${encodeURIComponent(projectId())}/jobs`);
      const jobs = data.jobs || [];
      const body = el("jobs-body");
      if (!jobs.length) {
        rows("jobs-body", 5, "Sin trabajos en esta sesión del Studio.");
        return;
      }
      body.innerHTML = jobs
        .map(
          (job) => `<tr>
            <td class="mono">${esc(job.id)}</td>
            <td class="cell-state">${badge(job.state)}${job.position ? ` <span class="muted">posición ${job.position}</span>` : ""}</td>
            <td>${fmtDate(job.created_at)}</td>
            <td class="mono">${esc(job.out_rel || "—")}</td>
            <td><div class="actions">
              <button type="button" class="button small" data-action="open-job" data-id="${esc(job.id)}">Ver</button>
              ${job.run_name && (job.state === "done" || job.state === "failed") ? `<button type="button" class="button small" data-action="open-run" data-run="${esc(job.run_name)}">Resultados</button>` : ""}
            </div></td>
          </tr>`
        )
        .join("");
    } catch (error) {
      rows("jobs-body", 5, error.message);
    }
  }

  async function openJob(jobId) {
    try {
      state.logSeq = 0;
      el("run-log").textContent = "";
      const data = await api(`/api/jobs/${encodeURIComponent(jobId)}?since=0`);
      state.job = data;
      appendLog(data.lines);
      state.logSeq = data.next_seq;
      renderJob(data);
      if (data.state === "queued" || data.state === "running") startPolling(jobId);
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function loadRuns() {
    if (!state.project) return;
    setStatus("results-status", "working", "Consultando historial de ejecuciones…");
    try {
      const data = await api(`/api/projects/${encodeURIComponent(projectId())}/runs?limit=50`);
      const runs = data.runs || [];
      const body = el("runs-body");
      if (!runs.length) {
        rows(
          "runs-body",
          7,
          `Aún no existen ejecuciones registradas para ${state.project.name || state.project.id}.`
        );
        setStatus("results-status", "", "0 ejecuciones registradas.");
        return;
      }
      const tierLabels = { smoke: "Rápida", module: "Por módulo", full: "Completa" };
      body.innerHTML = runs
        .map((run) => {
          const summary = run.summary;
          const duration = run.durations;
          const passed = (summary.pass || 0) + (summary.pass_flaky || 0);
          const auto = summary.automated || 0;
          const allOk = summary.fail === 0 && summary.error_infra === 0 && passed > 0;
          const statusKind = summary.fail > 0 || summary.error_infra > 0 ? "bad" : allOk ? "ok" : "neutral";
          const breakdown = [];
          if (summary.fail) breakdown.push(`${summary.fail} fallidos`);
          if (summary.pass_flaky) breakdown.push(`${summary.pass_flaky} inestables`);
          if (summary.error_infra) breakdown.push(`${summary.error_infra} error entorno`);
          if (summary.manual) breakdown.push(`${summary.manual} manuales`);
          if (summary.quarantined) breakdown.push(`${summary.quarantined} cuarentena`);
          const tierName = tierLabels[run.tier] || run.tier || "—";
          const targetDesc = run.target ? `${formatPlatformLabel(run.platform)} (${run.target})` : formatPlatformLabel(run.platform);
          return `<tr>
            <td>
              <div class="case-cell-title">${esc(run.label || run.name)}</div>
              <div class="case-cell-meta mono">${esc(run.name)}</div>
            </td>
            <td>${fmtDate(run.finished_at)}</td>
            <td>${esc(tierName)} · <span class="muted">${esc(targetDesc)}</span></td>
            <td><span class="badge ${statusKind}">${esc(passed)}/${esc(auto)} aprobados (${esc(summary.pass_rate_pct ?? 0)}%)</span></td>
            <td class="muted">${esc(breakdown.join(" · ") || "Sin incidencias")}</td>
            <td class="mono">${fmtMetric(duration.mean_s)} s / ${fmtMetric(duration.p95_s)} s</td>
            <td><button type="button" class="button small tonal" data-action="open-run" data-run="${esc(run.name)}">Ver reporte</button></td>
          </tr>`;
        })
        .join("");
      setStatus("results-status", "", `${runs.length} ejecución(es) en el historial.`);
    } catch (error) {
      setStatus("results-status", "error", error.message);
      rows("runs-body", 7, error.message);
    }
  }

  function evidenceLink(runName, evidence) {
    const url = `/api/projects/${encodeURIComponent(projectId())}/runs/${encodeURIComponent(
      runName
    )}/file?path=${encodeURIComponent(evidence)}`;
    return `<a href="${esc(url)}" target="_blank" rel="noopener">${esc(evidence)}</a>`;
  }

  async function openRun(runName) {
    if (!state.project) return;
    activate("results");
    const panel = el("run-detail");
    panel.hidden = false;
    el("run-detail-title").textContent = `Corrida ${runName}`;
    el("run-detail-body").innerHTML = '<p class="muted">Cargando…</p>';
    el("run-detail-cases").innerHTML = "";
    try {
      const data = await api(
        `/api/projects/${encodeURIComponent(projectId())}/runs/${encodeURIComponent(runName)}`
      );
      const run = data.run;
      state.runDetail = run;
      const reportLink = run.report_exists
        ? `<a class="button small" href="/api/projects/${encodeURIComponent(
            projectId()
          )}/runs/${encodeURIComponent(runName)}/file?path=report.md" target="_blank" rel="noopener">report.md</a>`
        : '<span class="muted">sin report.md</span>';
      el("run-detail-body").innerHTML = `
        <div class="summary-cards">${summaryCards(run.summary, run.durations)}</div>
        <dl class="detail-grid">
          <div><dt>run_id</dt><dd class="mono">${esc(run.run_id)}</dd></div>
          <div><dt>Inicio</dt><dd>${fmtDate(run.started_at)}</dd></div>
          <div><dt>Fin</dt><dd>${fmtDate(run.finished_at)}</dd></div>
          <div><dt>Tier / modo</dt><dd>${esc(run.tier || "—")} · ${esc(run.mode || "—")}</dd></div>
          <div><dt>Destino</dt><dd>${esc(run.target || "—")} · ${esc(run.platform || "—")}</dd></div>
          <div><dt>Dispositivo</dt><dd>${
            run.platform === "web"
              ? `${esc(run.device.model || "chromium")} · ${esc(run.device.url || "—")}`
              : `${esc(run.device.model || "—")} ${esc(run.device.android ? `· Android ${run.device.android}` : "")}`
          }</dd></div>
          <div><dt>Duración total</dt><dd>${fmtMetric(run.total_s)} s</dd></div>
          <div><dt>Fuente de duraciones</dt><dd>${esc(run.duration_source)}</dd></div>
          <div><dt>Exit code</dt><dd>${run.exit_code === null || run.exit_code === undefined ? "—" : esc(run.exit_code)}</dd></div>
          <div><dt>Reporte</dt><dd>${reportLink}</dd></div>
        </dl>`;
      const cases = (run.cases || []).concat(
        (run.quarantined_cases || []).map((item) => ({
          id: item.id,
          title: item.title,
          module: item.module,
          status: "quarantined",
          duration_s: null,
          attempt_count: 0,
          reason: item.reason,
          failure: { step: "", message: "" },
          evidence: []
        }))
      );
      const body = el("run-detail-cases");
      if (!cases.length) {
        body.innerHTML = '<tr><td colspan="6" class="muted">results.json no contiene casos.</td></tr>';
      } else {
        body.innerHTML = cases
          .map((item) => {
            const evidence = (item.evidence || []).map((entry) => evidenceLink(runName, entry));
            const reason = item.failure && item.failure.message ? item.failure.message : item.reason || "";
            return `<tr>
              <td class="mono">${esc(item.id)}</td>
              <td>${esc(item.module || "—")}</td>
              <td class="cell-state">${badge(item.status)}</td>
              <td class="mono">${fmtDuration(item.duration_s)}</td>
              <td>${esc(item.attempt_count || 0)}</td>
              <td>${reason ? `<div>${esc(reason)}</div>` : ""}${evidence.length ? `<div class="muted">${evidence.join("<br>")}</div>` : ""}</td>
            </tr>`;
          })
          .join("");
      }
      panel.scrollIntoView({ block: "start", behavior: "smooth" });
    } catch (error) {
      el("run-detail-body").innerHTML = `<p class="status error">${esc(error.message)}</p>`;
    }
  }

  async function validateProjectById(id) {
    const target = id || projectId();
    if (!target) return toast("Seleccione un proyecto.", "error");
    try {
      setStatus("projects-status", "working", `Validando ${target}…`);
      const payload = await post(`/api/projects/${encodeURIComponent(target)}/validate`, {});
      const panel = el("project-output");
      panel.hidden = false;
      el("project-output-title").textContent = `Validación del proyecto ${target}`;
      el("project-output-text").textContent = friendlyOutput(payload.output || "") || "(sin salida)";
      const message = `Proyecto ${target}: ${payload.valid ? "contrato válido" : `inválido (exit ${payload.exit_code})`}`;
      setStatus(
        "projects-status",
        payload.valid ? "ok" : "error",
        message
      );
      toast(message, payload.valid ? "" : "error");
      if (state.view !== "projects") activate("projects");
      await loadProjects();
      return payload;
    } catch (error) {
      setStatus("projects-status", "error", `${target}: ${error.message}`);
      toast(error.message, "error");
      return null;
    }
  }

  function togglePanel(panelId, otherId) {
    const panel = el(panelId);
    const other = otherId ? el(otherId) : null;
    if (!panel) return;
    const nextHidden = !panel.hidden;
    panel.hidden = nextHidden;
    if (!nextHidden && other) other.hidden = true;
  }

  function syncProjectPlatformFields() {
    const select = el("proj-platform");
    if (!select) return;
    const isAndroid = select.value === "android";
    const webFields = el("proj-web-fields");
    const androidFields = el("proj-android-fields");
    if (webFields) webFields.hidden = isAndroid;
    if (androidFields) androidFields.hidden = !isAndroid;
  }

  function normalizeBaseUrl(raw) {
    const trimmed = String(raw || "").trim();
    if (!trimmed) return "";
    if (/^https?:\/\//i.test(trimmed)) return trimmed;
    return `http://${trimmed}`;
  }

  async function submitCreateProject(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const platform = el("proj-platform").value;
    const modules = String(el("proj-modules").value || "")
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean);
    const payload = {
      id: el("proj-id").value.trim(),
      name: el("proj-name").value.trim(),
      platform,
      modules,
      app_root: el("proj-app-root").value.trim() || "."
    };
    const externalDir = el("proj-external-dir").value.trim();
    if (externalDir) payload.external_dir = externalDir;
    if (platform === "android") {
      payload.package = el("proj-package").value.trim();
      const serial = el("proj-serial").value.trim();
      if (serial) payload.serial = serial;
    } else {
      payload.base_url = normalizeBaseUrl(el("proj-base-url").value);
      const viewport = el("proj-viewport").value.trim();
      if (viewport) payload.viewport = viewport;
    }
    try {
      setStatus("projects-status", "working", `Inicializando proyecto ${payload.id}…`);
      const response = await post("/api/projects", payload);
      form.reset();
      syncProjectPlatformFields();
      el("new-project-panel").hidden = true;
      await loadProjects(false);
      if (response.project && response.project.id) {
        await selectProject(response.project.id);
      }
      setStatus("projects-status", "ok", `Proyecto ${payload.id} inicializado.`);
      toast(`Proyecto ${payload.id} creado.`);
    } catch (error) {
      setStatus("projects-status", "error", error.message);
      toast(error.message, "error");
    }
  }

  async function submitRegisterProject(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const pathValue = el("register-path").value.trim();
    try {
      setStatus("projects-status", "working", "Vinculando proyecto externo…");
      const response = await post("/api/projects/register", { path: pathValue });
      form.reset();
      el("register-project-panel").hidden = true;
      await loadProjects(false);
      if (response.project && response.project.id) {
        await selectProject(response.project.id);
      }
      setStatus("projects-status", "ok", `Proyecto ${response.project.id} vinculado.`);
      toast(`Proyecto ${response.project.id} vinculado.`);
    } catch (error) {
      setStatus("projects-status", "error", error.message);
      toast(error.message, "error");
    }
  }

  async function unregisterProjectById(id) {
    if (!id) return;
    try {
      setStatus("projects-status", "working", `Desvinculando ${id}…`);
      await post(`/api/projects/${encodeURIComponent(id)}/unregister`, {});
      const wasActive = state.project && state.project.id === id;
      await loadProjects(!wasActive);
      if (wasActive) {
        const next = state.projects[0] ? state.projects[0].id : "";
        await selectProject(next);
      }
      setStatus("projects-status", "ok", `Proyecto externo ${id} desvinculado.`);
      toast(`Proyecto ${id} desvinculado.`);
    } catch (error) {
      setStatus("projects-status", "error", error.message);
      toast(error.message, "error");
    }
  }

  function renderUpdateBody(info) {
    const body = el("update-dialog-body");
    const applyBtn = el("update-apply-btn");
    const downloadBtn = el("update-download-btn");
    if (!body) return;
    if (!info) {
      body.innerHTML = "";
      if (applyBtn) applyBtn.hidden = true;
      if (downloadBtn) downloadBtn.hidden = true;
      return;
    }
    const artifact = info.artifact || {};
    const sizeKb = artifact.size ? `${(artifact.size / 1024).toFixed(1)} KB` : "—";
    body.innerHTML = `<dl class="kv">
      <div><dt>Versión instalada</dt><dd class="mono">${esc(info.current_version || "—")}</dd></div>
      <div><dt>Última en Cloudflare</dt><dd class="mono">${esc(info.latest_version || "—")}</dd></div>
      <div><dt>Publicación</dt><dd>${esc(fmtDate(info.pub_date) || info.pub_date || "—")}</dd></div>
      <div><dt>Paquete</dt><dd class="mono">${esc(artifact.filename || "—")} (${esc(sizeKb)})</dd></div>
      <div><dt>SHA-256</dt><dd class="mono">${esc(artifact.sha256 || "—")}</dd></div>
      ${info.notes ? `<div><dt>Notas</dt><dd>${esc(info.notes)}</dd></div>` : ""}
    </dl>`;
    const hasUpdate = Boolean(info.update_available);
    if (applyBtn) applyBtn.hidden = !(hasUpdate && info.can_pkexec);
    if (downloadBtn) downloadBtn.hidden = !hasUpdate;
    const btn = el("update-button");
    if (btn) {
      const labelSpan = btn.querySelector("span");
      if (hasUpdate) {
        if (labelSpan) labelSpan.textContent = `Actualizar a v${info.latest_version}`;
        else btn.textContent = `Actualizar a v${info.latest_version}`;
        btn.classList.remove("ghost");
        btn.classList.add("primary");
      } else {
        if (labelSpan) labelSpan.textContent = "Actualizaciones";
        else btn.textContent = "Actualizaciones";
        btn.classList.remove("primary");
        btn.classList.add("ghost");
      }
    }
  }

  async function checkUpdates(silent = false) {
    try {
      if (!silent) {
        setStatus("update-dialog-status", "working", "Consultando manifiesto en Cloudflare…");
      }
      const response = await api("/api/update");
      const info = response.update;
      state.updateInfo = info;
      renderUpdateBody(info);
      if (!silent) {
        setStatus(
          "update-dialog-status",
          info.update_available ? "info" : "ok",
          info.update_available
            ? `Nueva versión disponible: v${info.latest_version}`
            : `QA Studio está al día (v${info.current_version}).`
        );
      }
    } catch (error) {
      if (!silent) {
        setStatus("update-dialog-status", "error", error.message);
      }
    }
  }

  async function openUpdateDialog() {
    const dialog = el("update-dialog");
    if (!dialog) return;
    if (!dialog.open && typeof dialog.showModal === "function") {
      dialog.showModal();
    }
    await checkUpdates(false);
  }

  function closeUpdateDialog() {
    const dialog = el("update-dialog");
    if (dialog && dialog.open) dialog.close();
  }

  async function downloadUpdatePackage() {
    try {
      setStatus("update-dialog-status", "working", "Descargando y verificando SHA-256 del paquete .deb…");
      const res = await post("/api/update/download", {});
      setStatus(
        "update-dialog-status",
        "ok",
        `Descargado y verificado (${res.filename}). Instale con: ${res.cacheCommand}`
      );
      toast(`Paquete ${res.filename} verificado.`);
    } catch (error) {
      setStatus("update-dialog-status", "error", error.message);
      toast(error.message, "error");
    }
  }

  async function applySystemUpdate() {
    try {
      setStatus("update-dialog-status", "working", "Descargando, verificando SHA-256 y solicitando autorización…");
      const res = await post("/api/update/apply", {});
      const info = res.update || {};
      setStatus(
        "update-dialog-status",
        "ok",
        `Actualizado a v${info.installed_version}. Reinicie QA Studio para cargar la nueva versión.`
      );
      toast(`Actualizado a v${info.installed_version}. Reinicie la aplicación.`);
    } catch (error) {
      setStatus("update-dialog-status", "error", error.message);
      toast(error.message, "error");
    }
  }

  document.addEventListener("click", (event) => {
    const trigger = event.target.closest("[data-action]");
    if (!trigger) return;
    const action = trigger.dataset.action;
    if (action === "submit-dry-run") return;
    event.preventDefault();
    const id = trigger.dataset.id || "";
    const runName = trigger.dataset.run || "";
    const handlers = {
      "reload-projects": () => loadProjects(),
      "close-project-output": () => {
        el("project-output").hidden = true;
      },
      "close-cases-output": () => {
        el("cases-output").hidden = true;
      },
      "toggle-new-project": () => togglePanel("new-project-panel", "register-project-panel"),
      "toggle-register-project": () => togglePanel("register-project-panel", "new-project-panel"),
      "select-project": () => selectProject(id),
      "validate-project": () => withButtonFeedback(trigger, "Validando…", () => validateProjectById(id)),
      "unregister-project": () => unregisterProjectById(id),
      "open-project-cases": async () => {
        await selectProject(id, false);
        activate("cases");
        await loadCases();
      },
      "open-project-run": async () => {
        await selectProject(id, false);
        activate("run");
        await Promise.all([loadDevice(), loadJobs(), loadRunCatalog()]);
      },
      "open-project-results": async () => {
        await selectProject(id, false);
        activate("results");
        await loadRuns();
      },
      "validate-current": () => withButtonFeedback(trigger, "Validando…", () => validateCurrent("cases-output")),
      "validate-current-intake": () => withButtonFeedback(trigger, "Validando…", () => validateCurrent("intake-output")),
      "compile-check": () => withButtonFeedback(trigger, "Verificando…", () => compileCases({ check: true }, "Compilación --check de todos los modelos")),
      "clear-filters": () => {
        el("filter-module").value = "";
        el("filter-state").value = "";
        el("filter-source").value = "";
        el("filter-text").value = "";
        state.casesPage = 1;
        loadCases();
      },
      "open-new-declarative-case": () => openNewDeclarativeCase(),
      "close-new-case-dialog": () => closeNewCaseDialog(),
      "cases-first-page": () => {
        if (state.casesPage > 1) {
          state.casesPage = 1;
          loadCases();
        }
      },
      "cases-prev-page": () => {
        if (state.casesPage > 1) {
          state.casesPage--;
          loadCases();
        }
      },
      "cases-next-page": () => {
        if (state.casesPage < state.casesTotalPages) {
          state.casesPage++;
          loadCases();
        }
      },
      "cases-last-page": () => {
        if (state.casesPage < state.casesTotalPages) {
          state.casesPage = state.casesTotalPages;
          loadCases();
        }
      },
      "view-case": () => viewCase(id, trigger),
      "run-single-case": () => openRunForCase(id),
      "run-remove-case": () => {
        state.runSelectedCases = state.runSelectedCases.filter((cid) => cid !== id);
        renderRunCasePicker();
        syncRunActionState();
      },
      "run-clear-cases": () => {
        state.runSelectedCases = [];
        if (el("run-case-search")) el("run-case-search").value = "";
        if (el("run-case-module-filter")) el("run-case-module-filter").value = "";
        renderRunCasePicker();
        syncRunActionState();
      },
      "validate-case": () => withButtonFeedback(trigger, "Validando…", () => validateCase(id)),
      "compile-case": () => withButtonFeedback(trigger, "Compilando…", () => compileCases({ case_ids: [id] }, `Compilación de ${id}`)),
      "validate-case-dialog": () => withButtonFeedback(trigger, "Validando…", () => validateCase(id, { modal: true })),
      "compile-case-dialog": () =>
        withButtonFeedback(trigger, "Compilando…", () => compileCases({ case_ids: [id] }, `Compilación de ${id}`, { modal: true })),
      "retry-case": () => loadCaseDialog(id),
      "close-case-dialog": () => closeCaseDialog(),
      "convert-case": () =>
        convertToAutomated(
          id,
          trigger.dataset.module || "",
          trigger.dataset.title || "",
          trigger.dataset.parent || ""
        ),
      "copy-case-path": () => copyToClipboard(trigger.dataset.path || "", "Ruta"),
      "refresh-device": () => loadDeviceInfo(true),
      "device-refresh": () => loadDeviceInfo(true),
      "device-save": () => saveDeviceSnapshot(),
      "device-copy": () => copyDeviceJson(),
      "capture-screenshot": () => openScreenshotDialog(),
      "take-screenshot-now": () => withButtonFeedback(trigger, "Capturando…", () => captureDeviceScreenshot()),
      "close-screenshot-dialog": () => closeScreenshotDialog(),
      "select-screenshot": () => {
        const item = {
          filename: trigger.dataset.filename || "",
          url: trigger.dataset.url || "",
          bytes: Number(trigger.dataset.bytes || 0),
          captured_at: trigger.dataset.at || ""
        };
        renderScreenshotPreview(item);
        document.querySelectorAll(".screenshot-thumb").forEach((node) => {
          node.classList.toggle("active", node.dataset.filename === item.filename);
        });
      },
      "adb-scan": () => loadDeviceInfo(true),
      "adb-select-serial": async () => {
        const serial = trigger.dataset.serial || "";
        if (!serial) return;
        await post(`/api/projects/${encodeURIComponent(projectId())}/device/select`, {
          serial,
          target: state.target || ""
        });
        state.selectedSerial = serial;
        toast(`Usando dispositivo ${serial}.`);
        await loadDeviceInfo(true);
      },
      "adb-set-default": () =>
        setDefaultProjectSerial(trigger.dataset.serial || "", trigger.dataset.label || ""),
      "adb-usb-to-wifi": () => switchUsbToWifi(trigger.dataset.serial || ""),
      "adb-disconnect": () => disconnectWifiDevice(trigger.dataset.serial || ""),
      "adb-mdns-connect": () => connectMdnsEndpoint(trigger.dataset.endpoint || ""),
      "adb-mdns-pair": () => {
        const endpoint = trigger.dataset.endpoint || "";
        const details = el("adb-pair-details");
        if (details) details.open = true;
        if (endpoint) el("adb-pair-endpoint").value = endpoint;
        el("adb-pair-code").focus();
      },
      "go-device-wifi": async () => {
        activate("device");
        await loadDeviceInfo(false);
        const input = el("adb-connect-endpoint");
        if (input) input.focus();
      },
      "reload-jobs": () => loadJobs(),
      "refresh-job": () => (state.job ? openJob(state.job.id) : toast("Sin trabajo seleccionado.")),
      "open-job": () => openJob(id),
      "open-run": () => openRun(runName),
      "reload-runs": () => loadRuns(),
      "open-update-dialog": () => openUpdateDialog(),
      "close-update-dialog": () => closeUpdateDialog(),
      "check-update": () => checkUpdates(false),
      "download-update": () => downloadUpdatePackage(),
      "apply-update": () => applySystemUpdate(),
      "reload-cloud": () => loadCloud(),
      "cloud-test": () => withButtonFeedback(trigger, "Probando…", () => testCloudConnection()),
      "cloud-push": () => withButtonFeedback(trigger, "Subiendo…", () => cloudSync(id, "push")),
      "cloud-pull": () => withButtonFeedback(trigger, "Bajando…", () => cloudSync(id, "pull")),
      "close-run": () => {
        el("run-detail").hidden = true;
      }
    };
    const handler = handlers[action];
    if (!handler) return;
    Promise.resolve(handler()).catch((error) => toast(error.message, "error"));
  });

  const caseDialog = el("case-dialog");
  caseDialog.addEventListener("click", (event) => {
    if (event.target === caseDialog) closeCaseDialog();
  });
  caseDialog.addEventListener("cancel", (event) => {
    event.preventDefault();
    closeCaseDialog();
  });
  caseDialog.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      closeCaseDialog();
      return;
    }
    trapDialogFocus(event);
  });
  caseDialog.addEventListener("close", restoreCaseContext);

  const screenshotDialog = el("screenshot-dialog");
  if (screenshotDialog) {
    screenshotDialog.addEventListener("click", (event) => {
      if (event.target === screenshotDialog) closeScreenshotDialog();
    });
    screenshotDialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      closeScreenshotDialog();
    });
  }

  const updateDialog = el("update-dialog");
  if (updateDialog) {
    updateDialog.addEventListener("click", (event) => {
      if (event.target === updateDialog) closeUpdateDialog();
    });
    updateDialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      closeUpdateDialog();
    });
  }

  el("project-select").addEventListener("change", (event) => {
    selectProject(event.target.value).catch((error) => toast(error.message, "error"));
  });

  el("target-select").addEventListener("change", (event) => {
    state.target = event.target.value;
    deviceRequestSeq += 1;
    state.deviceInfo = null;
    state.adbOverview = null;
    state.selectedSerial = "";
    renderRunDevice();
    if (state.view === "device" || state.view === "run") {
      loadDeviceInfo(false).catch((error) => toast(error.message, "error"));
    }
  });

  el("cases-filters").addEventListener("submit", (event) => {
    event.preventDefault();
    state.casesPage = 1;
    loadCases();
  });

  const casesPageSizeSelect = el("cases-page-size");
  if (casesPageSizeSelect) {
    casesPageSizeSelect.addEventListener("change", (event) => {
      state.casesPageSize = parseInt(event.target.value, 10) || 25;
      state.casesPage = 1;
      loadCases();
    });
  }

  const newCaseDialog = el("new-case-dialog");
  if (newCaseDialog) {
    newCaseDialog.addEventListener("click", (event) => {
      if (event.target === newCaseDialog) closeNewCaseDialog();
    });
    newCaseDialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      closeNewCaseDialog();
    });
  }

  const newCaseForm = el("new-case-form");
  if (newCaseForm) {
    newCaseForm.addEventListener("submit", submitNewDeclarativeCase);
  }

  el("new-form").addEventListener("submit", submitNew);
  el("import-form").addEventListener("submit", submitImport);
  el("run-form").addEventListener("submit", submitRun);
  document.querySelectorAll('input[name="run_scope"]').forEach((radio) => {
    radio.addEventListener("change", syncRunScopeUI);
  });
  if (el("run-case-search")) {
    el("run-case-search").addEventListener("input", renderRunCasePicker);
  }
  if (el("run-case-module-filter")) {
    el("run-case-module-filter").addEventListener("change", renderRunCasePicker);
  }
  if (el("run-case-list")) {
    el("run-case-list").addEventListener("change", (event) => {
      const box = event.target;
      if (!box || box.name !== "run_case_pick") return;
      const cid = box.value;
      if (box.checked) {
        if (!state.runSelectedCases.includes(cid)) state.runSelectedCases.push(cid);
      } else {
        state.runSelectedCases = state.runSelectedCases.filter((item) => item !== cid);
      }
      renderRunCasePicker();
      syncRunActionState();
    });
  }
  if (el("run-modules")) {
    el("run-modules").addEventListener("change", syncRunActionState);
  }
  ["run-screenshots", "run-mode", "run-quarantine", "run-dry"].forEach((fieldId) => {
    const node = el(fieldId);
    if (node) node.addEventListener("change", updateRunAdvancedSummary);
  });
  if (el("adb-connect-form")) {
    el("adb-connect-form").addEventListener("submit", submitAdbConnect);
  }
  if (el("adb-pair-form")) {
    el("adb-pair-form").addEventListener("submit", submitAdbPair);
  }
  if (el("proj-platform")) {
    el("proj-platform").addEventListener("change", syncProjectPlatformFields);
  }
  if (el("project-create-form")) {
    el("project-create-form").addEventListener("submit", submitCreateProject);
  }
  if (el("project-register-form")) {
    el("project-register-form").addEventListener("submit", submitRegisterProject);
  }
  if (el("cloud-form")) {
    el("cloud-form").addEventListener("submit", saveCloud);
  }

  window.addEventListener("hashchange", () => {
    const view = parseHash();
    if (!view || view === state.view) return;
    activate(view, false);
    renderView(view).catch((error) => toast(error.message, "error"));
  });

  async function init() {
    const initial = parseHash() || document.body.dataset.view || "projects";
    activate(initial, true);
    try {
      await loadProjects(false);
    } catch (error) {
      toast(`No se pudo leer /api/projects: ${error.message}`, "error");
    }
    let saved = "";
    try {
      saved = localStorage.getItem(STORAGE_KEY) || "";
    } catch (error) {
      saved = "";
    }
    const chosen = state.projects.find((project) => project.id === saved) || state.projects[0] || null;
    if (chosen) await selectProject(chosen.id, false);
    else populateProjectForms();
    await renderView(state.view);
    api("/api/health")
      .then((health) => {
        const badgeEl = el("app-version");
        if (badgeEl && health && health.version) {
          badgeEl.textContent = `v${health.version}`;
          badgeEl.hidden = false;
        }
      })
      .catch(() => {});
    checkUpdates(true);
  }

  init().catch((error) => toast(error.message, "error"));
})();
