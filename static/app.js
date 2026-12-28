const shell = document.querySelector(".app-shell");
const currentUserId = Number(shell.dataset.userId);
const userList = document.querySelector("#userList");
const messagesEl = document.querySelector("#messages");
const chatTitle = document.querySelector("#chatTitle");
const chatSubtitle = document.querySelector("#chatSubtitle");
const chatAvatar = document.querySelector("#chatAvatar");
const connectionState = document.querySelector("#connectionState");
const chatForm = document.querySelector("#chatForm");
const messageInput = document.querySelector("#messageInput");
const sendButton = document.querySelector("#sendButton");
const fileInput = document.querySelector("#fileInput");
const uploadButton = document.querySelector("#uploadButton");
const weatherBox = document.querySelector("#weatherBox");
const refreshUsers = document.querySelector("#refreshUsers");

let selectedPeer = null;
let selectedPeerName = "";
let selectedPeerMeta = null;
let socket = null;

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function initials(name) {
  if (name === "Ollama") return "O";
  const parts = name.trim().split(/\s+/);
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

function avatarClass(user) {
  if (user.is_ai) return "ai-avatar";
  return "user-avatar";
}

function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function formatTime(isoTime) {
  return new Date(isoTime).toLocaleString([], { dateStyle: "short", timeStyle: "short" });
}

async function loadWeather() {
  try {
    const response = await fetch("/api/weather");
    if (!response.ok) throw new Error(`weather: ${response.status}`);
    const data = await response.json();
    weatherBox.innerHTML = `
      <span>${escapeHtml(data.city)}: ${escapeHtml(data.temperature)}°C</span>
      <span>Wind ${escapeHtml(data.wind)} km/h</span>
      <span>${escapeHtml(data.source)}</span>
    `;
  } catch (error) {
    weatherBox.remove(); // the chat works without it
  }
}

async function loadUsers() {
  const response = await fetch("/api/users");
  if (response.status === 401) {
    location.href = "/login";
    return;
  }
  if (!response.ok) return;
  const data = await response.json();
  userList.innerHTML = "";
  data.users.forEach((user) => {
    const button = document.createElement("button");
    button.className = "user-button";
    button.type = "button";
    button.dataset.peer = user.id;
    if (String(selectedPeer) === String(user.id)) button.classList.add("active");
    if (user.is_self) button.disabled = true;
    const label = user.is_self ? `${user.username} (you)` : user.username;
    button.innerHTML = `
      <span class="avatar ${avatarClass(user)}">
        ${escapeHtml(initials(user.username))}
        <span class="status-dot ${user.online ? "online" : ""}"></span>
      </span>
      <span class="contact-copy">
        <strong>${escapeHtml(label)}</strong>
        <small>${escapeHtml(user.subtitle || (user.online ? "Online" : "Offline"))}</small>
      </span>
    `;
    button.addEventListener("click", () => selectPeer(user));
    userList.appendChild(button);
  });
}

function selectPeer(user) {
  selectedPeer = user.id;
  selectedPeerName = user.username;
  selectedPeerMeta = user;
  chatTitle.textContent = user.username;
  chatSubtitle.textContent = user.subtitle || (user.online ? "Online" : "Offline");
  chatAvatar.textContent = initials(user.username);
  chatAvatar.className = `avatar avatar-large ${avatarClass(user)}`;
  messageInput.disabled = false;
  sendButton.disabled = false;
  const filesDisabled = Boolean(user.is_ai);
  fileInput.disabled = filesDisabled;
  uploadButton.disabled = true;
  uploadButton.textContent = filesDisabled ? "Files unavailable for Ollama" : "Upload selected file";
  loadUsers();
  loadHistory();
}

async function loadHistory() {
  if (!selectedPeer) return;
  const peer = selectedPeer;
  const response = await fetch(`/api/history/${peer}`);
  if (!response.ok) return;
  const data = await response.json();
  if (peer !== selectedPeer) return;
  renderMessages(data.messages);
}

function renderMessages(messages) {
  messagesEl.classList.remove("empty-state");
  messagesEl.innerHTML = "";
  if (!messages.length) {
    messagesEl.classList.add("empty-state");
    messagesEl.textContent = `No messages with ${selectedPeerName} yet.`;
    return;
  }
  messages.forEach(addMessage);
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function addMessage(message) {
  if (!selectedPeer) return;
  const belongsToOpenChat =
    String(selectedPeer) === "ollama"
      ? message.sender_id === 0 || message.receiver_id === 0
      : message.sender_id === Number(selectedPeer) || message.receiver_id === Number(selectedPeer);
  if (!belongsToOpenChat) return;

  messagesEl.classList.remove("empty-state");
  if (messagesEl.textContent.startsWith("No messages")) messagesEl.innerHTML = "";

  const item = document.createElement("article");
  item.className = "message";
  if (message.sender_id === currentUserId) item.classList.add("mine");
  if (message.is_ai) item.classList.add("ai");

  const fileLink = message.file
    ? `<a class="download-card" href="${message.file.url}">Download ${escapeHtml(message.file.name)} <span>${formatBytes(message.file.size)}</span></a>`
    : "";
  item.innerHTML = `
    <div>${escapeHtml(message.content)}</div>
    ${fileLink}
    <small>${escapeHtml(message.sender_name)} - ${escapeHtml(formatTime(message.created_at))}</small>
  `;
  messagesEl.appendChild(item);
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function connectSocket() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  socket = new WebSocket(`${proto}://${location.host}/ws`);
  socket.addEventListener("open", () => {
    connectionState.textContent = "Online";
    loadUsers();
    loadHistory();
  });
  socket.addEventListener("close", () => {
    connectionState.textContent = "Disconnected";
    setTimeout(reconnect, 1500);
  });
  socket.addEventListener("message", (event) => {
    const data = JSON.parse(event.data);
    if (data.type === "users") loadUsers();
    if (data.type === "message") addMessage(data.message);
    if (data.type === "error") alert(data.message);
  });
}

async function reconnect() {
  try {
    await loadUsers(); // goes to the login page if the session is over
  } catch (error) {
    // The server is still away. connectSocket fails too and schedules the next try.
  }
  connectSocket();
}

chatForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const content = messageInput.value.trim();
  if (!selectedPeer || !content || !socket || socket.readyState !== WebSocket.OPEN) return;
  socket.send(JSON.stringify({ type: "chat", receiver: selectedPeer, content }));
  messageInput.value = "";
});

fileInput.addEventListener("change", () => {
  if (!fileInput.files.length || !selectedPeer || String(selectedPeer) === "ollama") {
    uploadButton.disabled = true;
    uploadButton.textContent = "Upload selected file";
    return;
  }
  uploadButton.disabled = false;
  uploadButton.textContent = `Upload ${fileInput.files[0].name}`;
});

uploadButton.addEventListener("click", async () => {
  if (!selectedPeer || String(selectedPeer) === "ollama" || !fileInput.files.length) return;
  const body = new FormData();
  body.append("file", fileInput.files[0]);
  const response = await fetch(`/api/upload/${selectedPeer}`, { method: "POST", body });
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({}));
    alert(detail || "File upload failed.");
    return;
  }
  fileInput.value = "";
  uploadButton.disabled = true;
  uploadButton.textContent = "Upload selected file";
});

refreshUsers.addEventListener("click", loadUsers);

loadWeather();
loadUsers();
connectSocket();
