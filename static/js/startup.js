// ── Startup Items tab (read-only inventory, separate from uninstall) ──

async function fetchStartupItems() {
  const gen = ++fetchGeneration;
  const isCurrent = () => gen === fetchGeneration && currentTab === "startup";
  appListEl.innerHTML =
    '<div class="loading-files"><span class="spinner"></span> Reading startup sources...</div>';
  try {
    const data = await fetchJson("/api/startup-items");
    if (!isCurrent()) return;
    startupSources = data.sources || [];
    startupItems = data.items || [];
  } catch (e) {
    if (isCurrent()) {
      appListEl.innerHTML = `<div class="loading-files">Could not read startup items: ${escHtml(e.message)}</div>`;
    }
    return;
  }
  renderStartupList();
}

function startupStateText(value, yes, no) {
  if (value === true) return yes;
  if (value === false) return no;
  return "unknown";
}

function renderStartupList() {
  const q = searchBox.value.toLowerCase().trim();
  let filtered = [...startupItems];
  if (q) {
    filtered = filtered.filter((item) =>
      [item.name, item.label, item.target, item.attributed_app, item.kind]
        .join(" ")
        .toLowerCase()
        .includes(q),
    );
  }
  const sort = sortSelect.value;
  if (sort === "name") filtered.sort((a, b) => a.name.localeCompare(b.name));
  // Problems first: confirmed missing target, then the rest by name
  else filtered.sort((a, b) => b.missing_target - a.missing_target || a.name.localeCompare(b.name));

  let html = `<div class="startup-note">Read-only inventory of the startup sources Sweepr can read. Viewing or refreshing this list changes nothing on this Mac, and nothing here can be removed from this tab.</div>`;
  for (const source of startupSources) {
    const items = filtered.filter((item) => item.source === source.id);
    html += `<div class="startup-source">${escHtml(source.label)}<span class="startup-source-count">${items.length}</span></div>`;
    if (source.status === "could_not_read") {
      html += `<div class="startup-source-state">Could not read this source. ${escHtml(source.error || "")}</div>`;
    } else if (source.status === "partial") {
      html += `<div class="startup-source-state">Partly read. ${escHtml(source.note || "")}</div>`;
    } else if (source.status === "not_present") {
      html += `<div class="startup-source-state">${escHtml(source.note || "Not present on this Mac.")}</div>`;
    }
    if (items.length === 0 && source.status === "ok") {
      html += '<div class="startup-source-state">No entries found in this source.</div>';
    }
    for (const item of items) {
      const sel = selectedStartupItem && selectedStartupItem.id === item.id ? " selected" : "";
      const badges =
        (item.missing_target
          ? '<span class="system-badge" style="background:var(--danger)">missing target</span>'
          : "") +
        (item.is_system ? '<span class="system-badge">system</span>' : "") +
        (item.enabled === false ? '<span class="system-badge">disabled</span>' : "") +
        (item.parse_error
          ? '<span class="system-badge" style="background:var(--warning)">unreadable</span>'
          : "");
      html += `<div class="app-item${sel}" data-id="${escHtml(item.id)}" onclick="selectStartupItem(this.dataset.id)">
        <div class="brew-icon">${item.missing_target ? "&#9888;" : "&#9881;"}</div>
        <div class="app-info">
          <div class="app-name">${escHtml(item.name)}${badges}</div>
          <div class="app-meta">${escHtml(item.kind)} · ${escHtml(item.attributed_app)}${item.running ? " · Running" : ""}</div>
        </div>
      </div>`;
    }
  }
  appListEl.innerHTML = html;
  const missingCount = filtered.filter((item) => item.missing_target).length;
  document.getElementById("tabCount").textContent =
    filtered.length +
    " startup item" +
    (filtered.length !== 1 ? "s" : "") +
    (missingCount ? ` · ${missingCount} missing target` : "");
}

function selectStartupItem(id) {
  selectedStartupItem = startupItems.find((item) => item.id === id);
  if (!selectedStartupItem) return;
  renderStartupList();
  renderStartupDetail();
}

function renderStartupDetail() {
  const item = selectedStartupItem;
  if (!item) return;
  const targetExists =
    item.target_exists === null
      ? "unknown (not checkable from what Sweepr can read)"
      : item.target_exists
        ? "Yes"
        : "No (confirmed missing)";
  detailPanel.innerHTML = `
    <div class="detail-header">
      <div class="brew-icon" style="width:64px;height:64px;border-radius:14px;font-size:30px;margin-right:16px">${item.missing_target ? "&#9888;" : "&#9881;"}</div>
      <div>
        <div class="detail-title">${escHtml(item.name)}</div>
        <div class="detail-version">${escHtml(item.kind)}${item.is_system ? " · system entry" : ""}</div>
        <div class="detail-dates">
          Source: ${escHtml(item.source_label)}${item.also_seen_in.length ? ` (also seen in ${escHtml(item.also_seen_in.join(", "))})` : ""}<br>
          Configured: ${startupStateText(item.configured, "Yes", "No")}<br>
          Enabled: ${startupStateText(item.enabled, "Yes", "No")}<br>
          Running: ${startupStateText(item.running, item.pid ? `Yes (pid ${item.pid})` : "Yes", "No")}<br>
          Attributed app: ${escHtml(item.attributed_app)}<br>
          Target: ${escHtml(item.target || "unknown")}<br>
          Target exists: ${targetExists}
          ${item.note ? `<br>${escHtml(item.note)}` : ""}
          ${item.parse_error ? `<br>Could not read its configuration: ${escHtml(item.parse_error)}` : ""}
        </div>
      </div>
    </div>
    ${
      item.config_path
        ? `<div class="section-title">Configuration</div>
    <div class="files-list">
      <div class="file-item">
        <span class="file-category">${escHtml(item.kind)}</span>
        <span class="file-path">${escHtml(item.config_path)}</span>
      </div>
    </div>`
        : ""
    }
    <div class="startup-note">This tab is read-only. Looking at this entry has not changed anything, and there is no remove or disable action here.</div>
  `;
}
