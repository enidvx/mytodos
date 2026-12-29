const loginView = document.querySelector("#login-view");
const appView = document.querySelector("#app-view");
const loginForm = document.querySelector("#login-form");
const loginError = document.querySelector("#login-error");
const listNav = document.querySelector("#list-nav");
const listCount = document.querySelector("#list-count");
const workspace = document.querySelector(".workspace");
const listContent = document.querySelector("#list-content");
const emptyState = document.querySelector("#empty-state");
const itemList = document.querySelector("#item-list");
const toast = document.querySelector("#toast");
const themeToggle = document.querySelector("#theme-toggle");
const themeColor = document.querySelector('meta[name="theme-color"]');
const basePath = document.documentElement.dataset.basePath || "";

if (/Android/i.test(navigator.userAgent)) {
  document.documentElement.classList.add("android-device");
}
if (navigator.userAgent.includes("MyTodosAndroidApp")) {
  document.querySelector("#change-server-link").hidden = false;
}

const kindLabels = { grocery: "Groceries", chores: "Chores", todo: "To-do" };
let lists = [];
let activeListId = null;
let mobileView = "home";
let eventSource = null;
let toastTimer;

function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const switchTo = theme === "dark" ? "light" : "dark";
  themeToggle.setAttribute("aria-label", `Switch to ${switchTo} mode`);
  themeToggle.setAttribute("aria-pressed", String(theme === "dark"));
  themeToggle.title = `Switch to ${switchTo} mode`;
  themeToggle.firstElementChild.textContent = theme === "dark" ? "☼" : "☾";
  themeColor.content = theme === "dark" ? "#151c18" : "#f6f7f4";
  localStorage.setItem("mytodos-theme", theme);
}

setTheme(localStorage.getItem("mytodos-theme") === "light" ? "light" : "dark");
themeToggle.addEventListener("click", () => {
  setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
});

async function api(path, options = {}) {
  const response = await fetch(`${basePath}${path}`, {
    ...options,
    headers: {
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...options.headers,
    },
  });
  const data = response.status === 204 ? null : await response.json();
  if (response.status === 401 && path !== "/api/login") {
    showLogin();
    throw new Error("Your session has expired. Please sign in again.");
  }
  if (!response.ok) throw new Error(data?.error || "Something went wrong.");
  return data;
}

function showToast(message) {
  toast.textContent = message;
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toast.hidden = true; }, 3200);
}

function showLogin() {
  eventSource?.close();
  eventSource = null;
  mobileView = "home";
  workspace.dataset.mobileView = mobileView;
  appView.hidden = true;
  loginView.hidden = false;
}

async function loadLists() {
  lists = await api("/api/lists");
  if (!lists.some((list) => list.id === activeListId)) {
    activeListId = lists[0]?.id ?? null;
    if (mobileView === "list") mobileView = "home";
  }
  render();
}

async function persistItemOrder(listId, itemIds) {
  try {
    await api(`/api/lists/${listId}/items/order`, {
      method: "PATCH",
      body: JSON.stringify({ itemIds }),
    });
  } catch (error) {
    showToast(error.message);
    try {
      await loadLists();
    } catch (refreshError) {
      showToast(refreshError.message);
    }
  }
}

let activeItemDrag = null;

function getItemOrder() {
  return [...itemList.querySelectorAll(".item-row")]
    .map((row) => Number(row.dataset.itemId));
}

function moveItemRow(row, clientY) {
  const rows = [...itemList.querySelectorAll(".item-row")]
    .filter((itemRow) => itemRow !== row);
  const target = rows.find((itemRow) => {
    const bounds = itemRow.getBoundingClientRect();
    return clientY < bounds.top + bounds.height / 2;
  });
  if (target) itemList.insertBefore(row, target);
  else itemList.append(row);
}

async function finishItemDrag(commit) {
  const drag = activeItemDrag;
  if (!drag) return;
  activeItemDrag = null;
  drag.row.classList.remove("dragging");
  if (!commit) {
    render();
    return;
  }
  const itemIds = getItemOrder();
  if (itemIds.some((id, index) => id !== drag.originalOrder[index])) {
    await persistItemOrder(drag.listId, itemIds);
  }
}

itemList.addEventListener("pointerdown", (event) => {
  const handle = event.target.closest(".item-drag-handle");
  if (!handle || event.pointerType !== "touch" || !event.isPrimary) return;
  event.preventDefault();
  const row = handle.closest(".item-row");
  const list = lists.find((entry) => entry.id === activeListId);
  if (!row || !list || activeItemDrag) return;
  activeItemDrag = {
    row,
    listId: list.id,
    pointerId: event.pointerId,
    originalOrder: getItemOrder(),
  };
  row.classList.add("dragging");
  handle.setPointerCapture(event.pointerId);
});

window.addEventListener("pointermove", (event) => {
  if (
    !activeItemDrag
    || activeItemDrag.pointerId !== event.pointerId
    || event.pointerType !== "touch"
  ) return;
  event.preventDefault();
  moveItemRow(activeItemDrag.row, event.clientY);
});

window.addEventListener("pointerup", (event) => {
  if (activeItemDrag?.pointerId !== event.pointerId) return;
  moveItemRow(activeItemDrag.row, event.clientY);
  void finishItemDrag(true);
});

window.addEventListener("pointercancel", (event) => {
  if (activeItemDrag?.pointerId === event.pointerId) void finishItemDrag(false);
});

itemList.addEventListener("dragstart", (event) => {
  const handle = event.target.closest(".item-drag-handle");
  const row = handle?.closest(".item-row");
  const list = lists.find((entry) => entry.id === activeListId);
  if (!handle || !row || !list) {
    event.preventDefault();
    return;
  }
  activeItemDrag = {
    row,
    listId: list.id,
    originalOrder: getItemOrder(),
  };
  event.dataTransfer.effectAllowed = "move";
  event.dataTransfer.setData("text/plain", row.dataset.itemId);
  row.classList.add("dragging");
});

itemList.addEventListener("dragover", (event) => {
  if (!activeItemDrag || activeItemDrag.pointerId !== undefined) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = "move";
});

itemList.addEventListener("drop", (event) => {
  if (!activeItemDrag || activeItemDrag.pointerId !== undefined) return;
  event.preventDefault();
  moveItemRow(activeItemDrag.row, event.clientY);
  void finishItemDrag(true);
});

itemList.addEventListener("dragend", () => {
  if (activeItemDrag?.pointerId === undefined) void finishItemDrag(false);
});

function createListButton(list) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = `list-link${list.id === activeListId ? " active" : ""}`;
  button.setAttribute("aria-current", list.id === activeListId ? "page" : "false");

  const icon = document.createElement("span");
  icon.className = `list-icon ${list.kind}`;
  icon.setAttribute("aria-hidden", "true");
  icon.textContent = list.kind === "grocery" ? "G" : list.kind === "chores" ? "C" : "T";

  const name = document.createElement("span");
  name.className = "list-link-name";
  name.textContent = list.name;

  const copy = document.createElement("span");
  copy.className = "list-link-copy";
  copy.append(name);
  const deadline = createDeadline(list.dueDate);
  if (deadline) copy.append(deadline);

  const remaining = document.createElement("span");
  remaining.className = "list-link-count";
  remaining.textContent = String(list.items.filter((item) => !item.completed).length);

  button.append(icon, copy, remaining);
  button.addEventListener("click", () => {
    activeListId = list.id;
    mobileView = "list";
    render();
  });
  return button;
}

function calendarDayNumber(year, month, day) {
  const value = new Date(0);
  value.setUTCFullYear(year, month - 1, day);
  value.setUTCHours(0, 0, 0, 0);
  return value.getTime() / 86400000;
}

function createDeadline(dueDateValue) {
  if (!dueDateValue) return null;

  const [year, month, day] = dueDateValue.split("-").map(Number);
  const dueDate = new Date(`${dueDateValue}T00:00:00`);
  const formattedDate = new Intl.DateTimeFormat(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  }).format(dueDate);
  const deadline = document.createElement("span");
  deadline.className = "list-deadline";

  const today = new Date();
  const daysRemaining = calendarDayNumber(year, month, day)
    - calendarDayNumber(today.getFullYear(), today.getMonth() + 1, today.getDate());
  if (daysRemaining < 0) {
    deadline.classList.add("overdue");
    const daysOverdue = Math.abs(daysRemaining);
    deadline.textContent = `Overdue by ${daysOverdue} ${daysOverdue === 1 ? "day" : "days"} · ${formattedDate}`;
  } else if (daysRemaining === 0) {
    deadline.classList.add("soon");
    deadline.textContent = `Due today · ${formattedDate}`;
  } else if (daysRemaining <= 14) {
    deadline.classList.add("soon");
    deadline.textContent = `${daysRemaining} ${daysRemaining === 1 ? "day" : "days"} left · ${formattedDate}`;
  } else {
    deadline.textContent = `${formattedDate} · ${daysRemaining} days left`;
  }
  return deadline;
}

function render() {
  workspace.dataset.mobileView = mobileView;
  listCount.textContent = String(lists.length);
  listNav.replaceChildren(...lists.map(createListButton));
  const list = lists.find((entry) => entry.id === activeListId);
  listContent.hidden = !list;
  emptyState.hidden = Boolean(list);
  if (!list) return;

  document.querySelector("#list-kind").textContent = kindLabels[list.kind];
  document.querySelector("#list-title").textContent = list.name;
  const mainDeadline = document.querySelector("#list-deadline");
  const deadline = createDeadline(list.dueDate);
  mainDeadline.replaceChildren();
  mainDeadline.hidden = !deadline;
  if (deadline) mainDeadline.append(deadline);
  const remaining = list.items.filter((item) => !item.completed).length;
  document.querySelector("#list-summary").textContent =
    `${remaining} ${remaining === 1 ? "item" : "items"} left · ${list.items.length} total`;

  itemList.replaceChildren();
  if (list.items.length === 0) {
    const empty = document.createElement("p");
    empty.className = "item-empty";
    empty.textContent = "Nothing here yet. Add the first item above.";
    itemList.append(empty);
    return;
  }

  for (const item of list.items) {
    const row = document.createElement("div");
    row.className = `item-row${item.completed ? " completed" : ""}`;
    row.dataset.itemId = String(item.id);

    const dragHandle = document.createElement("button");
    dragHandle.type = "button";
    dragHandle.className = "item-drag-handle";
    dragHandle.textContent = "⠿";
    dragHandle.draggable = true;
    dragHandle.setAttribute("aria-label", `Reorder ${item.text}`);
    dragHandle.title = "Drag to reorder; use the arrow keys to move";
    dragHandle.addEventListener("keydown", (event) => {
      const direction = event.key === "ArrowUp" ? -1 : event.key === "ArrowDown" ? 1 : 0;
      if (!direction) return;
      event.preventDefault();
      const rows = [...itemList.querySelectorAll(".item-row")];
      const index = rows.indexOf(row);
      const nextIndex = index + direction;
      if (nextIndex < 0 || nextIndex >= rows.length) return;
      [rows[index], rows[nextIndex]] = [rows[nextIndex], rows[index]];
      itemList.replaceChildren(...rows);
      void persistItemOrder(list.id, rows.map((itemRow) => Number(itemRow.dataset.itemId)));
    });

    const main = document.createElement("label");
    main.className = "item-main";

    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.checked = item.completed;
    checkbox.setAttribute("aria-label", `Mark ${item.text} ${item.completed ? "incomplete" : "complete"}`);
    checkbox.addEventListener("change", async () => {
      try {
        await api(`/api/items/${item.id}`, {
          method: "PATCH",
          body: JSON.stringify({ completed: checkbox.checked }),
        });
        await loadLists();
      } catch (error) {
        showToast(error.message);
      }
    });

    const text = document.createElement("span");
    text.className = "item-text";
    text.textContent = item.text;

    const copy = document.createElement("span");
    copy.className = "item-copy";
    copy.append(text);
    main.append(checkbox, copy);

    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "remove-item";
    remove.setAttribute("aria-label", `Remove ${item.text}`);
    remove.textContent = "×";
    remove.addEventListener("click", async () => {
      try {
        await api(`/api/items/${item.id}`, { method: "DELETE" });
        await loadLists();
      } catch (error) {
        showToast(error.message);
      }
    });

    row.append(dragHandle, main, remove);
    itemList.append(row);
  }
}

async function startApp() {
  const user = await api("/api/me");
  document.querySelector("#household-name").textContent = user.household;
  document.querySelector("#username-label").textContent = user.username;
  loginView.hidden = true;
  appView.hidden = false;
  await loadLists();
  eventSource?.close();
  eventSource = new EventSource(`${basePath}/api/events`);
  eventSource.addEventListener("refresh", () => {
    loadLists().catch((error) => showToast(error.message));
  });
}

loginForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  loginError.textContent = "";
  const form = new FormData(loginForm);
  try {
    await api("/api/login", {
      method: "POST",
      body: JSON.stringify({
        username: form.get("username"),
        password: form.get("password"),
      }),
    });
    loginForm.reset();
    await startApp();
  } catch (error) {
    loginError.textContent = error.message;
  }
});

document.querySelector("#logout-button").addEventListener("click", async () => {
  try {
    await api("/api/logout", { method: "POST", body: "{}" });
    showLogin();
  } catch (error) {
    showToast(error.message);
  }
});

document.querySelector("#new-list-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const nameInput = document.querySelector("#new-list-name");
  const errorLabel = document.querySelector("#sidebar-error");
  errorLabel.textContent = "";
  try {
    await api("/api/lists", {
      method: "POST",
      body: JSON.stringify({
        name: nameInput.value,
        kind: document.querySelector("#new-list-kind").value,
        dueDate: document.querySelector("#new-list-due").value || null,
      }),
    });
    nameInput.value = "";
    document.querySelector("#new-list-due").value = "";
    await loadLists();
    activeListId = lists[lists.length - 1]?.id ?? activeListId;
    mobileView = "list";
    render();
  } catch (error) {
    errorLabel.textContent = error.message;
  }
});

document.querySelector("#mobile-home-button").addEventListener("click", () => {
  mobileView = "home";
  render();
});

document.querySelector("#new-item-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const list = lists.find((entry) => entry.id === activeListId);
  if (!list) return;
  const input = document.querySelector("#new-item-text");
  try {
    await api(`/api/lists/${list.id}/items`, {
      method: "POST",
      body: JSON.stringify({ text: input.value }),
    });
    input.value = "";
    await loadLists();
    input.focus();
  } catch (error) {
    showToast(error.message);
  }
});

document.querySelector("#rename-list-button").addEventListener("click", async () => {
  const list = lists.find((entry) => entry.id === activeListId);
  if (!list) return;
  const name = window.prompt("Rename this list", list.name);
  if (name === null || !name.trim()) return;
  try {
    await api(`/api/lists/${list.id}`, {
      method: "PATCH",
      body: JSON.stringify({ name }),
    });
    await loadLists();
  } catch (error) {
    showToast(error.message);
  }
});

document.querySelector("#delete-list-button").addEventListener("click", async () => {
  const list = lists.find((entry) => entry.id === activeListId);
  if (!list || !window.confirm(`Delete "${list.name}" and all its items?`)) return;
  try {
    await api(`/api/lists/${list.id}`, { method: "DELETE" });
    mobileView = "home";
    await loadLists();
  } catch (error) {
    showToast(error.message);
  }
});

startApp().catch((error) => {
  if (!error.message.includes("Sign in")) showToast(error.message);
  showLogin();
});
