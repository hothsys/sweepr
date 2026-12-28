// ── History tab: what was moved to the Trash, and putting it back ──

let removals = [];

const HISTORY_NOTES = {
  restored: "Restored",
  gone: "No longer in the Trash",
  not_restorable: "Can't be restored from Sweepr. Look in the Trash",
};

async function fetchHistory() {
  const gen = ++fetchGeneration;
  try {
    removals = (await fetchJson("/api/history")).items || [];
  } catch (e) {
    if (gen === fetchGeneration && currentTab === "history") {
      appListEl.innerHTML = `<div class="loading-files">Could not load the history: ${escHtml(e.message)}</div>`;
    }
    return;
  }
  if (gen === fetchGeneration && currentTab === "history") renderHistoryList();
}

function renderHistoryList() {
  const q = searchBox.value.toLowerCase().trim();
  const shown = removals.filter((r) => !q || r.path.toLowerCase().includes(q));
  const html = shown
    .map((r) => {
      const name = r.path.split("/").pop();
      const when = new Date(r.removed_at * 1000).toLocaleString();
      const note = HISTORY_NOTES[r.state];
      const action =
        r.state === "restorable"
          ? `<button class="btn-refresh" data-id="${escHtml(r.id)}" onclick="restoreRemoval(this)">Restore</button>`
          : "";
      return `<div class="app-item">
      <div class="app-info">
        <div class="app-name">${escHtml(name)}</div>
        <div class="app-meta" title="${escHtml(r.path)}">${escHtml(r.path)}</div>
        <div class="app-meta">Removed ${escHtml(when)}${note ? ` · ${escHtml(note)}` : ""}</div>
      </div>${action}
    </div>`;
    })
    .join("");
  appListEl.innerHTML = html || '<div class="loading-files">Nothing removed yet</div>';
  document.getElementById("tabCount").textContent =
    `${shown.length} removal${shown.length !== 1 ? "s" : ""}`;
}

async function restoreRemoval(button) {
  button.disabled = true;
  try {
    const result = await postJson("/api/history/restore", { id: button.dataset.id });
    showToast(
      result.ok ? "Restored. Refresh its tab to see it again" : result.message,
      result.ok ? "success" : "error",
    );
  } catch (e) {
    showToast(`Could not restore: ${e.message}`, "error");
  }
  if (currentTab === "history") fetchHistory();
}
