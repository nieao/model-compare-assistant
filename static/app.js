// ===== 状态 =====
const API = '';

let currentTemp = 0.7;
let selectedModels = ['gemma4', 'qwen'];  // 已选模型列表
let isGenerating = false;
let currentComparisonId = null;
let panelTexts = { a: '', b: '' };
let ratings = { a: {}, b: {} };


let MODEL_NAMES = {
  gemma4: 'Gemma 4',
  qwen: 'Qwen 3.5 27B',
  claude: 'Claude Sonnet',
};
let allModels = {}; // API 返回的完整模型信息

// ===== 初始化 =====
document.addEventListener('DOMContentLoaded', async () => {
  checkHealth();
  await loadModels();
  initTempSlider();
  initModelSelector();
  initStarRating();
  initHistory();
  initSettings();
  initFileUpload();
  syncKeysOnLoad();

  document.getElementById('btnSend').addEventListener('click', doGenerate);
  document.getElementById('btnExport').addEventListener('click', exportData);
  document.getElementById('inputTopic').addEventListener('keydown', e => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); doGenerate(); }
  });
});

// ===== 加载模型列表 =====
async function loadModels() {
  try {
    const res = await fetch(`${API}/models`);
    allModels = await res.json();
  } catch {
    allModels = {
      gemma4: { name: 'Gemma 4', type: 'ollama' },
      qwen: { name: 'Qwen 3.5 27B', type: 'ollama' },
      claude: { name: 'Claude Sonnet', type: 'claude' },
    };
  }

  MODEL_NAMES = {};
  for (const [key, info] of Object.entries(allModels)) {
    MODEL_NAMES[key] = info.name;
  }

  // 默认选前两个内置模型
  const priority = ['gemma4', 'qwen', 'claude'];
  const sorted = [...priority.filter(k => allModels[k]), ...Object.keys(allModels).filter(k => !priority.includes(k))];
  if (sorted.length >= 2) selectedModels = [sorted[0], sorted[1]];
  else if (sorted.length === 1) selectedModels = [sorted[0]];

  renderModelDropdown(sorted);
  updatePickerToggle();
}

function renderModelDropdown(sortedKeys) {
  const dropdown = document.getElementById('modelDropdown');
  // 分组：本地 vs 云端
  const local = sortedKeys.filter(k => allModels[k].type === 'ollama');
  const cloud = sortedKeys.filter(k => allModels[k].type !== 'ollama');

  let html = '';
  if (local.length) {
    html += `<div class="model-dropdown-section">
      <div class="model-dropdown-label">本地模型</div>
      ${local.map(k => modelOptionHTML(k)).join('')}
    </div>`;
  }
  if (cloud.length) {
    html += `<div class="model-dropdown-section">
      <div class="model-dropdown-label">云端模型</div>
      ${cloud.map(k => modelOptionHTML(k)).join('')}
    </div>`;
  }
  dropdown.innerHTML = html;

  // 绑定点击
  dropdown.querySelectorAll('.model-option').forEach(opt => {
    opt.addEventListener('click', () => {
      const model = opt.dataset.model;
      const idx = selectedModels.indexOf(model);
      if (idx >= 0) {
        if (selectedModels.length > 1) selectedModels.splice(idx, 1);
      } else {
        if (selectedModels.length >= 2) selectedModels[1] = model;
        else selectedModels.push(model);
      }
      updateDropdownSelection();
      updatePickerToggle();
    });
  });

  updateDropdownSelection();
}

function modelOptionHTML(key) {
  const info = allModels[key];
  const typeLabel = info.type === 'claude' ? 'CLI' : info.type === 'openai_compat' ? 'API' : 'Ollama';
  return `<div class="model-option" data-model="${key}">
    <div class="dot"></div>
    <span class="model-name">${info.name}</span>
    <span class="model-type">${typeLabel}</span>
  </div>`;
}

function updateDropdownSelection() {
  document.querySelectorAll('.model-option').forEach(opt => {
    const model = opt.dataset.model;
    opt.classList.remove('sel-a', 'sel-b');
    if (selectedModels[0] === model) opt.classList.add('sel-a');
    else if (selectedModels[1] === model) opt.classList.add('sel-b');
  });
}

function updatePickerToggle() {
  const tagA = document.getElementById('tagA');
  const tagB = document.getElementById('tagB');
  const vs = tagB.previousElementSibling;

  tagA.textContent = MODEL_NAMES[selectedModels[0]] || '-';
  if (selectedModels.length >= 2) {
    tagB.textContent = MODEL_NAMES[selectedModels[1]] || '-';
    tagB.style.display = '';
    vs.style.display = '';
  } else {
    tagB.style.display = 'none';
    vs.style.display = 'none';
  }
}

// ===== 健康检查 =====
async function checkHealth() {
  try {
    const res = await fetch(`${API}/health`);
    const data = await res.json();
    document.getElementById('dotOllama').className = `status-dot ${data.ollama?.ok ? 'ok' : 'fail'}`;
    document.getElementById('dotLMStudio').className = `status-dot ${data.lmstudio?.ok ? 'ok' : 'fail'}`;
  } catch { /* 静默 */ }
}

// ===== 温度滑块 =====
function initTempSlider() {
  const tempSlider = document.getElementById('tempSlider');
  const tempValue = document.getElementById('tempValue');
  tempSlider.addEventListener('input', () => {
    currentTemp = parseInt(tempSlider.value) / 10;
    tempValue.textContent = currentTemp.toFixed(1);
  });
}

// ===== 模型选择器（折叠下拉） =====
function initModelSelector() {
  const picker = document.getElementById('modelPicker');
  const toggle = document.getElementById('modelPickerToggle');

  toggle.addEventListener('click', e => {
    e.stopPropagation();
    picker.classList.toggle('open');
  });

  // 点击外部关闭
  document.addEventListener('click', e => {
    if (!picker.contains(e.target)) picker.classList.remove('open');
  });
}

// ===== 设置面板 =====
function initSettings() {
  const overlay = document.getElementById('settingsOverlay');
  const panel = document.getElementById('settingsPanel');

  document.getElementById('btnSettings').addEventListener('click', () => {
    overlay.classList.add('open');
    panel.classList.add('open');
    loadSavedKeys();
  });

  const close = () => { overlay.classList.remove('open'); panel.classList.remove('open'); };
  document.getElementById('settingsClose').addEventListener('click', close);
  overlay.addEventListener('click', close);

  document.getElementById('btnSaveSettings').addEventListener('click', saveApiKeys);
}

function loadSavedKeys() {
  const keys = JSON.parse(localStorage.getItem('apiKeys') || '{}');
  document.getElementById('keyDashscope').value = keys.DASHSCOPE_API_KEY || '';
  document.getElementById('keyMinimax').value = keys.MINIMAX_API_KEY || '';
  document.getElementById('keyAnthropic').value = keys.ANTHROPIC_API_KEY || '';
  document.getElementById('keyOpenai').value = keys.OPENAI_API_KEY || '';
  document.getElementById('keyGemini').value = keys.GEMINI_API_KEY || '';
  document.getElementById('keyDeepseek').value = keys.DEEPSEEK_API_KEY || '';
  updateKeyStatus('statusDashscope', keys.DASHSCOPE_API_KEY);
  updateKeyStatus('statusMinimax', keys.MINIMAX_API_KEY);
  updateKeyStatus('statusAnthropic', keys.ANTHROPIC_API_KEY);
  updateKeyStatus('statusOpenai', keys.OPENAI_API_KEY);
  updateKeyStatus('statusGemini', keys.GEMINI_API_KEY);
  updateKeyStatus('statusDeepseek', keys.DEEPSEEK_API_KEY);

  // 恢复考官选择（多选）
  const judgeModels = JSON.parse(localStorage.getItem('judgeModels') || '["claude"]');
  restoreJudgeSelection(judgeModels);
  const judgeTemp = localStorage.getItem('judgeTemp') || '3';
  document.getElementById('judgeTemp').value = judgeTemp;
  document.getElementById('judgeTempValue').textContent = (parseInt(judgeTemp) / 10).toFixed(1);
}

function updateKeyStatus(elId, key) {
  const el = document.getElementById(elId);
  if (key) {
    el.textContent = '已配置 (' + key.slice(0, 6) + '...)';
    el.className = 'key-status ok';
  } else {
    el.textContent = '未配置';
    el.className = 'key-status missing';
  }
}

async function saveApiKeys() {
  const keys = {
    DASHSCOPE_API_KEY: document.getElementById('keyDashscope').value.trim(),
    MINIMAX_API_KEY: document.getElementById('keyMinimax').value.trim(),
    ANTHROPIC_API_KEY: document.getElementById('keyAnthropic').value.trim(),
    OPENAI_API_KEY: document.getElementById('keyOpenai').value.trim(),
    GEMINI_API_KEY: document.getElementById('keyGemini').value.trim(),
    DEEPSEEK_API_KEY: document.getElementById('keyDeepseek').value.trim(),
  };
  localStorage.setItem('apiKeys', JSON.stringify(keys));

  // 考官配置（多选）
  const judgeModels = getSelectedJudges();
  const judgeTemp = parseInt(document.getElementById('judgeTemp').value) / 10;
  localStorage.setItem('judgeModels', JSON.stringify(judgeModels));
  localStorage.setItem('judgeTemp', document.getElementById('judgeTemp').value);

  // 同步生成模型 Key 到后端
  try {
    await fetch(`${API}/set_keys`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ DASHSCOPE_API_KEY: keys.DASHSCOPE_API_KEY, MINIMAX_API_KEY: keys.MINIMAX_API_KEY }),
    });
  } catch { /* 静默 */ }

  // 同步考官配置到后端
  try {
    await fetch(`${API}/judge_config`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        models: judgeModels,
        temperature: judgeTemp,
        api_keys: {
          ANTHROPIC_API_KEY: keys.ANTHROPIC_API_KEY,
          OPENAI_API_KEY: keys.OPENAI_API_KEY,
          GEMINI_API_KEY: keys.GEMINI_API_KEY,
        },
      }),
    });
  } catch { /* 静默 */ }

  loadSavedKeys();

  // 关闭面板
  document.getElementById('settingsOverlay').classList.remove('open');
  document.getElementById('settingsPanel').classList.remove('open');
}

// ===== 考官模型切换（多选） =====
function toggleJudgeModel(model) {
  const btn = document.querySelector(`.judge-model-btn[data-judge="${model}"]`);
  if (!btn) return;
  btn.classList.toggle('active');

  // 确保至少选一个
  const selected = getSelectedJudges();
  if (selected.length === 0) {
    btn.classList.add('active');
  }

  // 根据选中状态显示对应 Key 输入
  updateJudgeKeyFields();
}

function getSelectedJudges() {
  return [...document.querySelectorAll('.judge-model-btn.active')].map(b => b.dataset.judge);
}

function updateJudgeKeyFields() {
  const selected = getSelectedJudges();
  document.getElementById('fieldAnthropicKey').style.display = selected.includes('claude') ? '' : 'none';
  document.getElementById('fieldOpenaiKey').style.display = selected.includes('gpt') ? '' : 'none';
  document.getElementById('fieldGeminiKey').style.display = selected.includes('gemini') ? '' : 'none';
  document.getElementById('fieldDeepseekKey').style.display = selected.includes('deepseek') ? '' : 'none';
}

function restoreJudgeSelection(models) {
  document.querySelectorAll('.judge-model-btn').forEach(b => b.classList.remove('active'));
  for (const m of models) {
    const btn = document.querySelector(`.judge-model-btn[data-judge="${m}"]`);
    if (btn) btn.classList.add('active');
  }
  updateJudgeKeyFields();
}

// 绑定考官按钮
document.addEventListener('DOMContentLoaded', () => {
  document.querySelectorAll('.judge-model-btn').forEach(btn => {
    btn.addEventListener('click', () => toggleJudgeModel(btn.dataset.judge));
  });

  // 考官温度滑块
  const jt = document.getElementById('judgeTemp');
  const jtv = document.getElementById('judgeTempValue');
  if (jt) jt.addEventListener('input', () => { jtv.textContent = (parseInt(jt.value) / 10).toFixed(1); });

  // 评分规则上传
  const rulesInput = document.getElementById('rulesUpload');
  if (rulesInput) {
    rulesInput.addEventListener('change', async () => {
      if (!rulesInput.files.length) return;
      const formData = new FormData();
      formData.append('file', rulesInput.files[0]);
      const status = document.getElementById('rulesStatus');
      const clearBtn = document.getElementById('btnClearRules');
      status.textContent = '上传中...';
      try {
        const res = await fetch(`${API}/upload_judge_rules`, { method: 'POST', body: formData });
        const data = await res.json();
        if (data.ok) {
          status.textContent = `${data.filename} (${data.char_count}字)`;
          clearBtn.style.display = 'inline-block';
        } else {
          status.textContent = data.error || '上传失败';
        }
      } catch { status.textContent = '上传失败'; }
      rulesInput.value = '';
    });
  }
});

// ===== 核心：生成/对比 =====
async function doGenerate() {
  const question = document.getElementById('inputTopic').value.trim();
  if (!question || isGenerating) return;

  isGenerating = true;
  document.getElementById('btnSend').disabled = true;

  // 切换界面
  document.getElementById('welcome').classList.add('hidden');
  const grid = document.getElementById('compareGrid');
  grid.classList.add('active');
  const isSingle = selectedModels.length === 1;
  grid.classList.toggle('single-mode', isSingle);

  // 重置面板
  resetPanel('a', selectedModels[0]);
  if (!isSingle) {
    resetPanel('b', selectedModels[1]);
    document.getElementById('panelB').style.display = '';
  } else {
    document.getElementById('panelB').style.display = 'none';
  }

  // 重置投票
  const voteBar = document.getElementById('voteBar');
  voteBar.classList.toggle('active', !isSingle);
  document.querySelectorAll('.btn-vote').forEach(b => b.classList.remove('voted'));
  if (!isSingle) {
    document.getElementById('voteA').textContent = MODEL_NAMES[selectedModels[0]] + ' 胜';
    document.getElementById('voteB').textContent = MODEL_NAMES[selectedModels[1]] + ' 胜';
  }

  // 入场动画
  setTimeout(() => {
    document.getElementById('panelA').classList.add('reveal');
    if (!isSingle) setTimeout(() => document.getElementById('panelB').classList.add('reveal'), 100);
  }, 50);

  // 发请求
  const endpoint = isSingle ? '/generate' : '/compare';
  const body = {
    topic: question,
    question: question,
    mode: 'explain',
    level: 5,
    temperature: currentTemp,
  };

  if (isSingle) {
    body.model = selectedModels[0];
  } else {
    body.model_a = selectedModels[0];
    body.model_b = selectedModels[1];
  }

  try {
    const res = await fetch(`${API}${endpoint}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop();

      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        try {
          const evt = JSON.parse(line.slice(6));
          handleSSE(evt, isSingle);
        } catch { /* 忽略解析错误 */ }
      }
    }
  } catch (err) {
    console.error('请求失败:', err);
  }

  isGenerating = false;
  document.getElementById('btnSend').disabled = false;
}

function resetPanel(panel, modelKey) {
  const name = MODEL_NAMES[modelKey] || modelKey;
  document.getElementById(`panel${panel.toUpperCase()}Name`).textContent = name;
  document.getElementById(`panel${panel.toUpperCase()}Status`).textContent = '生成中...';
  document.getElementById(`panel${panel.toUpperCase()}Status`).className = 'panel-status streaming';
  document.getElementById(`panel${panel.toUpperCase()}Content`).innerHTML = '';
  document.getElementById(`metric${panel.toUpperCase()}Time`).textContent = '-';
  document.getElementById(`metric${panel.toUpperCase()}Chars`).textContent = '-';
  document.getElementById(`metric${panel.toUpperCase()}Speed`).textContent = '-';
  document.getElementById(`panel${panel.toUpperCase()}Rating`).classList.remove('active');
  document.getElementById(`panel${panel.toUpperCase()}`).classList.remove('reveal');
  panelTexts[panel] = '';
  ratings[panel] = {};
}

function handleSSE(evt, isSingle) {
  if (evt.all_done) {
    currentComparisonId = evt.comparison_id;
    return;
  }

  if (evt.error) {
    const panel = getPanel(evt.model, isSingle);
    document.getElementById(`panel${panel}Content`).innerHTML +=
      `<span style="color:#c66">${evt.error}</span>`;
    return;
  }

  const panel = getPanel(evt.model, isSingle);

  if (evt.text) {
    panelTexts[panel.toLowerCase()] += evt.text;
    appendChar(panel, evt.text);
  }

  if (evt.done) {
    document.getElementById(`panel${panel}Status`).textContent = '完成';
    document.getElementById(`panel${panel}Status`).className = 'panel-status';

    if (evt.time_ms !== undefined) {
      document.getElementById(`metric${panel}Time`).textContent = (evt.time_ms / 1000).toFixed(1) + 's';
    }
    if (evt.char_count !== undefined) {
      document.getElementById(`metric${panel}Chars`).textContent = evt.char_count;
    }
    if (evt.tokens_per_second !== undefined) {
      document.getElementById(`metric${panel}Speed`).textContent = evt.tokens_per_second + ' t/s';
    }

    // 显示评分区
    document.getElementById(`panel${panel}Rating`).classList.add('active');
  }
}

function getPanel(modelKey, isSingle) {
  if (isSingle) return 'A';
  return modelKey === selectedModels[0] ? 'A' : 'B';
}

function appendChar(panel, text) {
  const container = document.getElementById(`panel${panel}Content`);
  for (const ch of text) {
    const span = document.createElement('span');
    span.className = 'char';
    span.textContent = ch;
    span.style.animationDelay = '0ms';
    container.appendChild(span);
  }
  container.scrollTop = container.scrollHeight;
}

// ===== 星级评分 =====
function initStarRating() {
  document.querySelectorAll('.stars').forEach(group => {
    group.querySelectorAll('.star').forEach(star => {
      star.addEventListener('click', () => {
        const panel = group.dataset.panel;
        const dim = group.dataset.dim;
        const val = parseInt(star.dataset.val);
        ratings[panel][dim] = val;

        group.querySelectorAll('.star').forEach(s => {
          s.classList.toggle('active', parseInt(s.dataset.val) <= val);
        });
      });

      // hover 预览
      star.addEventListener('mouseenter', () => {
        const val = parseInt(star.dataset.val);
        group.querySelectorAll('.star').forEach(s => {
          s.style.color = parseInt(s.dataset.val) <= val ? 'var(--warm)' : '';
        });
      });

      group.addEventListener('mouseleave', () => {
        const panel = group.dataset.panel;
        const dim = group.dataset.dim;
        const saved = ratings[panel][dim] || 0;
        group.querySelectorAll('.star').forEach(s => {
          s.style.color = '';
          s.classList.toggle('active', parseInt(s.dataset.val) <= saved);
        });
      });
    });
  });
}

// ===== 投票 =====
document.addEventListener('DOMContentLoaded', () => {
  ['voteA', 'voteTie', 'voteB'].forEach(id => {
    document.getElementById(id).addEventListener('click', async () => {
      const winner = id === 'voteA' ? selectedModels[0] : id === 'voteB' ? selectedModels[1] : 'tie';
      document.querySelectorAll('.btn-vote').forEach(b => b.classList.remove('voted'));
      document.getElementById(id).classList.add('voted');

      if (currentComparisonId) {
        await fetch(`${API}/rate`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            comparison_id: currentComparisonId,
            winner,
            scores: ratings,
          }),
        });
      }
    });
  });
});

// ===== 历史面板 =====
function initHistory() {
  document.getElementById('btnHistory').addEventListener('click', openHistory);
  document.getElementById('historyClose').addEventListener('click', closeHistory);
  document.getElementById('historyOverlay').addEventListener('click', closeHistory);
}

async function openHistory() {
  document.getElementById('historyOverlay').classList.add('open');
  document.getElementById('historyDrawer').classList.add('open');

  try {
    const res = await fetch(`${API}/history`);
    const data = await res.json();
    renderHistoryStats(data.stats, data.total);
    renderHistoryList(data.items);
  } catch { /* 静默 */ }
}

function closeHistory() {
  document.getElementById('historyOverlay').classList.remove('open');
  document.getElementById('historyDrawer').classList.remove('open');
}

function renderHistoryStats(stats, total) {
  const container = document.getElementById('historyStats');
  let html = `<div class="stat-item"><div class="stat-value">${total}</div><div class="stat-label">总对比</div></div>`;
  for (const [model, wins] of Object.entries(stats)) {
    const name = MODEL_NAMES[model] || model;
    html += `<div class="stat-item"><div class="stat-value">${wins}</div><div class="stat-label">${name} 胜</div></div>`;
  }
  container.innerHTML = html;
}

function renderHistoryList(items) {
  const container = document.getElementById('historyList');
  if (!items.length) {
    container.innerHTML = '<div style="text-align:center;color:var(--gray-300);padding:40px">暂无记录</div>';
    return;
  }

  container.innerHTML = items.map(item => {
    const nameA = MODEL_NAMES[item.model_a] || item.model_a;
    const nameB = MODEL_NAMES[item.model_b] || item.model_b;
    let winBadge = '';
    if (item.winner === item.model_a) winBadge = `<span class="winner-badge a">${nameA} 胜</span>`;
    else if (item.winner === item.model_b) winBadge = `<span class="winner-badge b">${nameB} 胜</span>`;
    else if (item.winner === 'tie') winBadge = '<span class="winner-badge tie">平局</span>';

    return `<div class="history-item">
      <div class="history-item-time">${item.timestamp || ''}</div>
      <div class="history-item-topic">${item.question || item.topic || ''}</div>
      <div class="history-item-meta">
        <span>${nameA} vs ${nameB}</span>
        <span>${item.mode || ''}</span>
        ${winBadge}
      </div>
    </div>`;
  }).join('');
}

// ===== 标签页切换 =====
document.querySelectorAll('.page-tab').forEach(tab => {
  tab.addEventListener('click', () => {
    document.querySelectorAll('.page-tab').forEach(t => t.classList.remove('active'));
    document.querySelectorAll('.page-content').forEach(p => p.classList.remove('active'));
    tab.classList.add('active');
    document.getElementById('page' + tab.dataset.page.charAt(0).toUpperCase() + tab.dataset.page.slice(1)).classList.add('active');

    // 进入聊天页时，同步模型名称
    if (tab.dataset.page === 'chat') {
      updateChatPanels();
    }
  });
});

// ===== 多轮对话 =====
const chatHistories = { a: [], b: [] };
let chatStreaming = { a: false, b: false };

function updateChatPanels() {
  const container = document.getElementById('chatContainer');
  const isSingle = selectedModels.length === 1;
  container.classList.toggle('single', isSingle);
  document.getElementById('chatPanelB').style.display = isSingle ? 'none' : '';

  document.getElementById('chatNameA').textContent = MODEL_NAMES[selectedModels[0]] || '-';
  if (selectedModels[1]) {
    document.getElementById('chatNameB').textContent = MODEL_NAMES[selectedModels[1]] || '-';
  }

  // 同步输入：单模型只用 A，双模型同步输入
  const inputA = document.getElementById('chatInputA');
  const inputB = document.getElementById('chatInputB');
  if (!isSingle) {
    inputB.addEventListener('keydown', e => {
      if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendBothChats(); }
    });
  }
  inputA.addEventListener('keydown', e => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      if (isSingle) sendChat('a');
      else sendBothChats();
    }
  });
}

function sendBothChats() {
  const text = document.getElementById('chatInputA').value.trim();
  if (!text) return;
  document.getElementById('chatInputA').value = '';
  document.getElementById('chatInputB').value = '';
  _doSendChat('a', text, selectedModels[0]);
  _doSendChat('b', text, selectedModels[1]);
}

function sendChat(panel) {
  const input = document.getElementById(`chatInput${panel.toUpperCase()}`);
  const text = input.value.trim();
  if (!text) return;
  input.value = '';
  const modelIdx = panel === 'a' ? 0 : 1;
  _doSendChat(panel, text, selectedModels[modelIdx]);
}

async function _doSendChat(panel, text, modelKey) {
  if (chatStreaming[panel]) return;
  chatStreaming[panel] = true;

  const msgsEl = document.getElementById(`chatMsgs${panel.toUpperCase()}`);
  const sendBtn = document.getElementById(`chatSend${panel.toUpperCase()}`);
  sendBtn.disabled = true;

  // 添加用户消息
  chatHistories[panel].push({ role: 'user', content: text });
  appendChatMsg(msgsEl, 'user', text);

  // 添加助手占位
  const assistantEl = appendChatMsg(msgsEl, 'assistant', '');
  assistantEl.classList.add('streaming');

  // 构造 messages
  const messages = [...chatHistories[panel]];

  try {
    const res = await fetch(`${API}/chat`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ messages, model: modelKey, temperature: currentTemp }),
    });

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let fullText = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop();
      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        try {
          const evt = JSON.parse(line.slice(6));
          if (evt.text) {
            fullText += evt.text;
            assistantEl.textContent = fullText;
            msgsEl.scrollTop = msgsEl.scrollHeight;
          }
          if (evt.done) break;
        } catch {}
      }
    }

    chatHistories[panel].push({ role: 'assistant', content: fullText });
    assistantEl.classList.remove('streaming');
  } catch (err) {
    assistantEl.textContent = `[错误] ${err.message}`;
    assistantEl.classList.remove('streaming');
  }

  chatStreaming[panel] = false;
  sendBtn.disabled = false;
}

function appendChatMsg(container, role, text) {
  const div = document.createElement('div');
  div.className = `chat-msg ${role}`;
  div.textContent = text;
  container.appendChild(div);
  container.scrollTop = container.scrollHeight;
  return div;
}

function clearChat(panel) {
  chatHistories[panel] = [];
  document.getElementById(`chatMsgs${panel.toUpperCase()}`).innerHTML = '';
}

// ===== 启动时同步 API Key =====
async function syncKeysOnLoad() {
  const keys = JSON.parse(localStorage.getItem('apiKeys') || '{}');

  // 同步生成模型 Key
  const genKeys = { DASHSCOPE_API_KEY: keys.DASHSCOPE_API_KEY, MINIMAX_API_KEY: keys.MINIMAX_API_KEY };
  if (Object.values(genKeys).some(v => v)) {
    try {
      await fetch(`${API}/set_keys`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(genKeys),
      });
    } catch { /* 静默 */ }
  }

  // 同步考官配置
  const judgeModels = JSON.parse(localStorage.getItem('judgeModels') || '["claude"]');
  const judgeTemp = (parseInt(localStorage.getItem('judgeTemp') || '3')) / 10;
  try {
    await fetch(`${API}/judge_config`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        models: judgeModels,
        temperature: judgeTemp,
        api_keys: {
          ANTHROPIC_API_KEY: keys.ANTHROPIC_API_KEY || '',
          OPENAI_API_KEY: keys.OPENAI_API_KEY || '',
          GEMINI_API_KEY: keys.GEMINI_API_KEY || '',
          DEEPSEEK_API_KEY: keys.DEEPSEEK_API_KEY || '',
        },
      }),
    });
  } catch { /* 静默 */ }
}

// ===== 清除评分规则 =====
async function clearJudgeRules() {
  await fetch(`${API}/judge_rules/clear`, { method: 'POST' });
  document.getElementById('rulesStatus').textContent = '';
  document.getElementById('btnClearRules').style.display = 'none';
}

// ===== 批量导出数据 =====
function exportData() {
  window.open(`${API}/export_data`, '_blank');
}

// ===== 文件上传 =====
function initFileUpload() {
  const input = document.getElementById('fileUpload');
  const status = document.getElementById('knowledgeStatus');
  input.addEventListener('change', async () => {
    if (!input.files.length) return;
    const file = input.files[0];
    const formData = new FormData();
    formData.append('file', file);
    status.textContent = '上传中...';
    try {
      const res = await fetch(`${API}/upload_knowledge`, { method: 'POST', body: formData });
      const data = await res.json();
      if (data.ok) {
        status.textContent = `${data.filename} (${data.char_count}字)`;
        status.title = data.preview;
      } else {
        status.textContent = data.error || '上传失败';
      }
    } catch {
      status.textContent = '上传失败';
    }
    input.value = '';
  });
}
