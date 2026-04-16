/**
 * 🤖 Memory AI Chatbot - Frontend JavaScript
 * Handles chat, memory management, and UI interactions
 */

const API_BASE = 'http://127.0.0.1:8000';

/* ─────────────────────────────────────────────────────────────── */
/* DOM ELEMENTS */
/* ─────────────────────────────────────────────────────────────── */

const messagesEl = document.getElementById('messages');
const msgInput = document.getElementById('msgInput');
const sendBtn = document.getElementById('sendBtn');
const userIdInput = document.getElementById('userId');
const factList = document.getElementById('factList');
const loadMemBtn = document.getElementById('loadMemoryBtn');
const modelBadge = document.getElementById('modelBadge');
const welcomeArea = document.getElementById('welcomeArea');
const helpModal = document.getElementById('helpModal');
const helpBtn = document.querySelector('[title="Help"]');

/* ─────────────────────────────────────────────────────────────── */
/* STATE */
/* ─────────────────────────────────────────────────────────────── */

let currentUserId = 'u1';

/* ─────────────────────────────────────────────────────────────── */
/* EVENT LISTENERS */
/* ─────────────────────────────────────────────────────────────── */

// Auto-resize textarea
msgInput.addEventListener('input', () => {
  msgInput.style.height = 'auto';
  msgInput.style.height = Math.min(msgInput.scrollHeight, 160) + 'px';
});

// Send on Enter (Shift+Enter = newline)
msgInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    sendMessage();
  }
});

// Send button click
sendBtn.addEventListener('click', sendMessage);

// Load memory button
loadMemBtn.addEventListener('click', loadMemory);

// User ID change
userIdInput.addEventListener('change', (e) => {
  currentUserId = e.target.value.trim() || 'u1';
  userIdInput.value = currentUserId;
  messagesEl.innerHTML = '';
  welcomeArea.style.display = 'flex';
  loadMemory();
});

// Help modal
if (helpBtn) {
  helpBtn.addEventListener('click', () => {
    helpModal.classList.add('show');
  });
}

if (helpModal) {
  helpModal.addEventListener('click', (e) => {
    if (e.target === helpModal) {
      helpModal.classList.remove('show');
    }
  });
}

/* ─────────────────────────────────────────────────────────────── */
/* HELPER FUNCTIONS */
/* ─────────────────────────────────────────────────────────────── */

function scrollBottom() {
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function now() {
  return new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

function appendMessage(role, text, memoryWrites = []) {
  // Hide welcome area when first message arrives
  if (role === 'ai') {
    welcomeArea.style.display = 'none';
  }

  const wrap = document.createElement('div');
  wrap.className = `msg ${role}`;

  const bubble = document.createElement('div');
  bubble.className = 'bubble';
  bubble.textContent = text;

  const meta = document.createElement('div');
  meta.className = 'msg-meta';
  meta.textContent = now();

  wrap.appendChild(bubble);
  wrap.appendChild(meta);

  if (role === 'ai' && memoryWrites.length > 0) {
    const tag = document.createElement('div');
    tag.className = 'memory-tag';
    tag.textContent = `✓ Remembered ${memoryWrites.length} fact(s)`;
    wrap.appendChild(tag);
  }

  messagesEl.appendChild(wrap);
  scrollBottom();
  return wrap;
}

function showTyping() {
  const wrap = document.createElement('div');
  wrap.className = 'msg ai';
  wrap.id = 'typing-indicator';

  const bubble = document.createElement('div');
  bubble.className = 'bubble typing-dots';
  bubble.innerHTML = '<span></span><span></span><span></span>';

  wrap.appendChild(bubble);
  messagesEl.appendChild(wrap);
  scrollBottom();
}

function removeTyping() {
  const el = document.getElementById('typing-indicator');
  if (el) el.remove();
}

/* ─────────────────────────────────────────────────────────────── */
/* CHAT FUNCTIONALITY */
/* ─────────────────────────────────────────────────────────────── */

async function sendMessage() {
  const text = msgInput.value.trim();
  if (!text) return;

  // Add user message
  appendMessage('user', text);
  msgInput.value = '';
  msgInput.style.height = 'auto';
  sendBtn.disabled = true;

  showTyping();

  try {
    const res = await fetch(`${API_BASE}/chat`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ userId: currentUserId, message: text }),
    });

    if (!res.ok) {
      const err = await res.text();
      throw new Error(`Server error: ${res.status}`);
    }

    const data = await res.json();
    removeTyping();

    // Add AI response
    const reply = data.reply || '❌ No response received';
    appendMessage('ai', reply, data.memoryWrites || []);

    // Refresh facts sidebar
    refreshFactsSidebar();
  } catch (err) {
    removeTyping();
    console.error('Chat error:', err);
    appendMessage('ai', `⚠️ Error: ${err.message}`);
  } finally {
    sendBtn.disabled = false;
    msgInput.focus();
  }
}

/* ─────────────────────────────────────────────────────────────── */
/* MEMORY FUNCTIONALITY */
/* ─────────────────────────────────────────────────────────────── */

async function loadMemory() {
  await refreshFactsSidebar();
}

async function refreshFactsSidebar() {
  try {
    const res = await fetch(`${API_BASE}/memory/${currentUserId}`);
    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`);
    }

    const data = await res.json();
    factList.innerHTML = '';

    if (!data.facts || data.facts.length === 0) {
      const li = document.createElement('li');
      li.textContent = '📝 No memories yet';
      li.style.opacity = '0.6';
      factList.appendChild(li);
      return;
    }

    data.facts.forEach((fact) => {
      const li = document.createElement('li');
      li.textContent = fact.text || fact;
      factList.appendChild(li);
    });
  } catch (err) {
    console.error('Memory error:', err);
    factList.innerHTML = '<li>⚠️ Could not load memories</li>';
  }
}

/* ─────────────────────────────────────────────────────────────── */
/* INITIALIZATION */
/* ─────────────────────────────────────────────────────────────── */

async function init() {
  // Get initial user ID
  currentUserId = userIdInput.value.trim() || 'u1';
  userIdInput.value = currentUserId;

  // Update model badge
  try {
    const res = await fetch(`${API_BASE}/health`);
    if (res.ok) {
      const data = await res.json();
      if (data.model) {
        modelBadge.textContent = `Model: ${data.model}`;
      }
    }
  } catch (err) {
    console.error('Health check error:', err);
    modelBadge.textContent = 'Model: Ready';
  }

  // Load initial facts
  await refreshFactsSidebar();

  // Focus input
  msgInput.focus();
}

// Run on page load
window.addEventListener('load', init);
