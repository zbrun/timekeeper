let me = null;
let bootstrap = null;
let sessionToken = '';
let editingId = null;
let currentRows = [];

const $ = id => document.getElementById(id);

// 支持挂在反向代理子路径下（如 IIS 的 /timekeeper），自动识别当前路径前缀
const PREFIX = location.pathname.replace(/\/(index\.html)?$/, '');

function request(path, opts = {}) {
  const headers = { 'Content-Type': 'application/json' };
  if (sessionToken) headers.Authorization = `Bearer ${sessionToken}`;
  return fetch(PREFIX + path, {
    method: opts.method || 'GET',
    headers,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
}

async function api(path, opts = {}) {
  const r = await request(path, opts);
  const j = await r.json();
  if (!r.ok || j.ok === false) throw new Error(j.error || '请求失败');
  return j;
}

function msg(el, text, ok) {
  el.textContent = text;
  el.className = 'msg ' + (ok ? 'ok' : 'err');
}

// 页面内确认：替代 window.confirm（部分内嵌预览面板会拦截原生弹窗）
let pendingConfirm = null;
function askConfirm(text, onYes, onNo) {
  pendingConfirm?.onNo?.();
  pendingConfirm = { onYes, onNo };
  $('confirmText').textContent = text;
  $('confirmBox').style.display = 'flex';
}
function closeConfirm() {
  pendingConfirm = null;
  $('confirmBox').style.display = 'none';
}
$('confirmYes').onclick = async () => {
  const fn = pendingConfirm?.onYes;
  closeConfirm();
  if (fn) await fn();
};
$('confirmNo').onclick = () => {
  const fn = pendingConfirm?.onNo;
  closeConfirm();
  if (fn) fn();
};

// 工作描述的多行编号规则：与导出器保持一致，仅展示，不改写数据库内容
const ROMAN = ['i','ii','iii','iv','v','vi','vii','viii','ix','x',
  'xi','xii','xiii','xiv','xv','xvi','xvii','xviii','xix','xx'];
function roman(n) { return ROMAN[n - 1] || String(n); }
function descLines(text) {
  return String(text || '').replace(/\r\n?/g, '\n').split('\n')
    .map(s => s.trim()).filter(Boolean);
}
function formatDesc(text) {
  const lines = descLines(text);
  return lines.length > 1
    ? lines.map((s, i) => `${roman(i + 1)}.${s}`).join('\n')
    : (lines[0] || '');
}
function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function updateDescPreview(input = $('desc'), el = $('descPreview')) {
  const lines = descLines(input.value);
  if (lines.length > 1) {
    el.className = 'desc-preview active';
    el.textContent = '汇总显示：\n' + lines.map((s, i) => `${roman(i + 1)}.${s}`).join('\n');
  } else {
    el.className = 'desc-preview';
    el.textContent = lines.length
      ? '单行内容：汇总时不加编号'
      : '提示：换行后每行会自动加 i. / ii. / iii. 编号';
  }
}
$('desc').addEventListener('input', () => updateDescPreview());
$('dailyDesc').addEventListener('input', () => updateDescPreview($('dailyDesc'), $('dailyPreview')));

async function init() {
  const { employees } = await api('/api/bootstrap');
  const sel = $('loginSelect');
  sel.replaceChildren(...employees.map(e => new Option(`${e.emp_no}. ${e.name}`, e.id)));
}

function initEmployeeForms() {
  fillWorkDates();
  $('missingWeek').value = bootstrap.week.week_start;
  $('summaryWeek').value = bootstrap.week.week_start;
  fillNodes();
}

// 仅为展示计算层级编号（1 / 1.1 / 1.1.1），不写入数据，不影响项目名与记录快照
function numberedNodes() {
  const counters = {};
  const prefixes = {};
  return bootstrap.nodes.map(n => {
    const pk = n.parent_id === null ? 'root' : String(n.parent_id);
    counters[pk] = (counters[pk] || 0) + 1;
    const prefix = n.parent_id === null ? '' : (prefixes[pk] || '') + '.';
    const num = prefix + counters[pk];
    prefixes[String(n.id)] = num;
    return { ...n, num };
  });
}

function nodeOptions(placeholder) {
  const listed = numberedNodes();
  const head = placeholder ? `<option value="">${placeholder}</option>` : '';
  return head + listed.map(n => {
    const bold = n.depth === 0 ? ' style="font-weight:bold"' : '';
    return `<option value="${n.id}"${bold}>${'　'.repeat(n.depth)}${n.num} ${esc(n.name)}</option>`;
  }).join('');
}

function fillNodes() {
  $('nodeSelect').innerHTML = nodeOptions(null);
  $('dailyProject').innerHTML = nodeOptions('请选择项目');
  $('parentNode').innerHTML = nodeOptions('（根节点）');
  $('branchSelect').innerHTML = nodeOptions('（全部分支）');
  $('reportBranch').innerHTML = nodeOptions('（全部项目）');
  $('trendNode').innerHTML = nodeOptions(null);
  renderNodeTree();
}

// 提交日期只给有限选项：上一周整周 + 本周一至今天
function fillWorkDates() {
  const days = bootstrap.allowed_dates || [];
  const options = days.map(x =>
    `<option value="${x.date}">${x.label}</option>`).join('');
  $('workDate').innerHTML = options;
  $('dailyDate').innerHTML = options;
}

function dateInfo(day) {
  return (bootstrap.allowed_dates || []).find(x => x.date === day);
}

function renderNodeTree() {
  $('nodeTree').innerHTML = numberedNodes().map(n =>
    `<div data-id="${n.id}" class="${n.depth === 0 ? 'root-node' : ''}" ` +
    `style="padding-left:${n.depth * 20}px">${'　'.repeat(n.depth)}${n.num} ${esc(n.name)}</div>`
  ).join('');
  $('nodeTree').querySelectorAll('div').forEach(d => {
    d.onclick = () => {
      $('nodeTree').querySelectorAll('div').forEach(x => x.classList.remove('selected'));
      d.classList.add('selected');
      $('parentNode').value = d.dataset.id;
    };
  });
}

// 角色判断：role 可能是逗号分隔的多角色
function myRoles() {
  return String(me?.role || '').split(',').map(s => s.trim()).filter(Boolean);
}
function myHas(role) { return myRoles().includes(role); }
function myCanManageUser() { return myHas('manager') || myHas('admin'); }

$('loginForm').onsubmit = async event => {
  event.preventDefault();
  const previousToken = sessionToken;
  let emp;
  $('loginBtn').disabled = true;
  try {
    const result = await api('/api/login', { method: 'POST', body: {
      id: Number($('loginSelect').value), password: $('loginPassword').value,
    } });
    sessionToken = result.token;
    bootstrap = await api('/api/bootstrap');
    emp = result.employee;
  } catch (e) {
    sessionToken = previousToken;
    msg($('loginMsg'), e.message, false);
    return;
  } finally {
    $('loginBtn').disabled = false;
    $('loginPassword').value = '';
  }
  $('loginMsg').textContent = '';
  if (me?.id !== emp.id) {
    initEmployeeForms();
    initWeekForm();
    resetForm();
    $('dailyForm').reset();
    updateDescPreview($('dailyDesc'), $('dailyPreview'));
    $('dailyMsg').textContent = '';
    currentRows = [];
    $('recordTable').querySelector('tbody').replaceChildren();
    $('recordsTotal').textContent = '列表合计：0h';
    $('formMsg').textContent = '';
  }
  me = emp;
  closePasswordForm();
  $('loginForm').hidden = true;
  $('changePasswordBtn').hidden = false;
  $('logoutBtn').hidden = false;
  const roleLabel = myRoles().join('+') || 'staff';
  $('whoami').textContent = `当前：${me.emp_no}.${me.name}（${roleLabel}）`;
  $('loginHint').style.display = 'none';
  $('tabs').style.display = 'flex';
  $('main').style.display = 'block';
  // 缺失与提醒：Staff 无此功能；周报汇总/管理：leader 及以上
  const canViewMissing = ['leader', 'manager', 'admin'].some(r => myHas(r));
  document.querySelectorAll('#tabs button').forEach(b => {
    let show = true;
    if (b.dataset.tab === 'missing') show = canViewMissing;
    else if (['summary', 'reports', 'admin'].includes(b.dataset.tab)) show = canViewMissing;
    b.style.display = show ? '' : 'none';
  });
  // 管理页子Tab：用户管理仅 manager/admin 可见；无权限用户默认停在项目管理
  const userTab = document.querySelector('#adminSubTabs button[data-subtab="users"]');
  userTab.style.display = myCanManageUser() ? '' : 'none';
  switchSubTab('projects');
  document.querySelector('#tabs button[data-tab="records"]').click();
};

$('logoutBtn').onclick = async () => {
  $('logoutBtn').disabled = true;
  try {
    await api('/api/logout', { method: 'POST' });
    sessionToken = '';
    window.location.reload();
  } catch (e) {
    msg($('loginMsg'), e.message, false);
    $('logoutBtn').disabled = false;
  }
};

function closePasswordForm() {
  $('passwordForm').reset();
  $('passwordForm').hidden = true;
  $('passwordMsg').textContent = '';
}

$('changePasswordBtn').onclick = () => {
  $('passwordForm').hidden = false;
  $('loginMsg').textContent = '';
  $('currentPassword').focus();
};
$('cancelPasswordBtn').onclick = closePasswordForm;

$('passwordForm').onsubmit = async event => {
  event.preventDefault();
  const newPassword = $('newPassword').value;
  if (newPassword !== $('confirmPassword').value) {
    msg($('passwordMsg'), '两次输入的新密码不一致', false);
    $('confirmPassword').focus();
    return;
  }
  const token = sessionToken;
  $('savePasswordBtn').disabled = true;
  $('logoutBtn').disabled = true;
  try {
    const result = await api('/api/password', { method: 'POST', body: {
      current_password: $('currentPassword').value, new_password: newPassword,
    } });
    if (token === sessionToken) sessionToken = result.token;
    closePasswordForm();
    msg($('loginMsg'), '密码已修改', true);
  } catch (e) {
    msg($('passwordMsg'), e.message, false);
  } finally {
    $('savePasswordBtn').disabled = false;
    $('logoutBtn').disabled = false;
  }
};

document.querySelectorAll('#tabs button').forEach(b => {
  b.onclick = () => {
    document.querySelectorAll('#tabs button').forEach(x => x.classList.remove('active'));
    b.classList.add('active');
    document.querySelectorAll('.tab').forEach(s => s.style.display = 'none');
    $('tab-' + b.dataset.tab).style.display = 'block';
    if (['records', 'daily'].includes(b.dataset.tab)) loadRecords();
    if (b.dataset.tab === 'weekly') refreshWeekProjects();
    if (b.dataset.tab === 'missing') loadMissing();
    if (b.dataset.tab === 'summary') loadSummary();
    if (b.dataset.tab === 'reports') switchReportSubTab('hours');
    if (b.dataset.tab === 'admin') {
      switchSubTab('projects');
    }
  };
});

function initWeekForm() {
  const weeks = new Map();
  for (const day of bootstrap.allowed_dates) {
    if (!weeks.has(day.week_start)) weeks.set(day.week_start, []);
    weeks.get(day.week_start).unshift(day);
  }
  $('fillWeek').replaceChildren();
  $('weekDays').replaceChildren();
  for (const [start, days] of weeks) {
    $('fillWeek').add(new Option(`${days[0].week_label}（${start} 至 ${days.at(-1).date}）`, start));
    const group = document.createElement('div');
    group.dataset.week = start;
    function createDay(day) {
      const section = document.createElement('fieldset');
      section.className = 'week-day';
      section.dataset.date = day.date;
      section.innerHTML = `<legend>${esc(day.label)}</legend>
        <div class="week-rows"></div><button type="button" class="mini">添加项目</button>`;
      section.querySelector('button').onclick = () => addWeekRow(section);
      addWeekRow(section);
      return section;
    }
    for (const day of days.filter(day => !['六', '日'].includes(day.weekday))) {
      group.append(createDay(day));
    }
    const weekend = document.createElement('div');
    weekend.className = 'form-row inline';
    for (const day of days.filter(day => ['六', '日'].includes(day.weekday))) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = `添加周${day.weekday}（${day.date}）`;
      button.onclick = () => {
        const nextDay = [...group.querySelectorAll('.week-day')]
          .find(section => section.dataset.date > day.date);
        const section = createDay(day);
        group.insertBefore(section, nextDay || weekend);
        button.remove();
        section.querySelector('select').focus();
      };
      weekend.append(button);
    }
    if (weekend.children.length) group.append(weekend);
    $('weekDays').append(group);
  }
  showSelectedWeek();
}

function addWeekRow(day) {
  const row = document.createElement('div');
  row.className = 'week-row';
  row.innerHTML = `<select class="week-project" aria-label="工作项目">${nodeOptions('请选择项目')}</select>
    <textarea rows="2" placeholder="工作描述" aria-label="工作描述"></textarea>
    <input type="number" min="0" max="24" step="any" placeholder="工时" aria-label="工时（小时）">
    <button type="button" class="mini">移除</button>`;
  row.querySelector('button').onclick = () => {
    const rows = row.parentElement;
    row.remove();
    if (!rows.children.length) addWeekRow(day);
  };
  day.querySelector('.week-rows').append(row);
}

function refreshWeekProjects() {
  const options = nodeOptions('请选择项目');
  $('weekDays').querySelectorAll('.week-project').forEach(select => {
    const project = select.value;
    select.innerHTML = options;
    select.value = [...select.options].some(o => o.value === project) ? project : '';
  });
}

function showSelectedWeek() {
  for (const group of $('weekDays').children) {
    group.hidden = group.dataset.week !== $('fillWeek').value;
    group.querySelectorAll('.week-day').forEach(day => { day.disabled = group.hidden; });
  }
  $('weekMsg').textContent = '';
}

$('fillWeek').onchange = showSelectedWeek;

$('weekForm').onsubmit = async event => {
  event.preventDefault();
  const employeeId = me.id;
  const week = $('fillWeek').value;
  const days = $('weekDays').querySelectorAll('[data-week]:not([hidden]) .week-day');
  const records = [];
  for (const day of days) {
    for (const row of day.querySelectorAll('.week-row')) {
      const node = row.querySelector('select');
      const desc = row.querySelector('textarea');
      const hours = row.querySelector('input');
      if (!node.value && !desc.value.trim() && hours.value === '') continue;
      const missing = [node, desc, hours].find(input => !input.value.trim());
      if (missing) {
        msg($('weekMsg'), `${day.dataset.date} 请填写项目、描述和工时`, false);
        missing.focus();
        return;
      }
      records.push({
        date: day.dataset.date, node_id: Number(node.value),
        description: desc.value, hours: Number(hours.value),
      });
    }
  }
  if (!records.length) {
    msg($('weekMsg'), '请至少填写一条工作记录', false);
    return;
  }

  const saveWeek = overtimeOk => api('/api/records/week', {
    method: 'POST',
    body: { employee_id: employeeId, week_start: week, records, overtime_ok: overtimeOk },
  });
  const controls = ['weekFields', 'submitWeek', 'logoutBtn'].map($);
  controls.forEach(el => { el.disabled = true; });
  try {
    let result = await saveWeek(false);
    if (result.need_confirm) {
      const confirmed = await new Promise(resolve =>
        askConfirm(result.message, () => resolve(true), () => resolve(false)));
      if (!confirmed) return;
      result = await saveWeek(true);
    }
    for (const day of days) {
      day.querySelector('.week-rows').replaceChildren();
      addWeekRow(day);
    }
    msg($('weekMsg'), result.message, true);
  } catch (e) {
    msg($('weekMsg'), e.message, false);
  } finally {
    controls.forEach(el => { el.disabled = false; });
  }
};

function switchSubTab(name) {
  document.querySelectorAll('#adminSubTabs button').forEach(x => x.classList.remove('active'));
  const btn = document.querySelector(`#adminSubTabs button[data-subtab="${name}"]`);
  if (btn) btn.classList.add('active');
  document.querySelectorAll('.subtab').forEach(s => s.style.display = 'none');
  $('subtab-' + name).style.display = 'block';
  if (name === 'users') loadUsers();
}
document.querySelectorAll('#adminSubTabs button').forEach(b => {
  b.onclick = () => switchSubTab(b.dataset.subtab);
});

// 与导出器工时异表同口径：当日总工时与 8h 的差额，正好 8h 不显示
function hoursDeltaTag(total) {
  const v = Math.round((Number(total) - 8) * 100) / 100;
  if (Math.abs(v) < 1e-9) return '';
  return `【工时${v > 0 ? '+' : '-'}${Math.abs(v)}h】`;
}

async function loadRecords() {
  const days = bootstrap.allowed_dates || [];
  const from = days.at(-1)?.date || '';
  const to = days[0]?.date || '';
  const employee = me;
  let rows;
  try {
    rows = await api(
      `/api/records?employee_id=${employee.id}&date_from=${from}&date_to=${to}`);
  } catch (e) {
    if (me === employee) msg($('formMsg'), e.message, false);
    return;
  }
  if (me !== employee) return;
  currentRows = rows;

  const byDate = {};
  rows.forEach(r => (byDate[r.work_date] = byDate[r.work_date] || []).push(r));
  const tbody = $('recordTable').querySelector('tbody');
  tbody.innerHTML = Object.keys(byDate).sort().reverse().map(d => {
    const label = dateInfo(d);
    const dayHours = byDate[d].reduce((s, r) => s + r.hours, 0);
    const delta = hoursDeltaTag(dayHours);
    const head = `<tr class="date-group"><td colspan="4">${label ? label.label : d}
      · 当日累计 ${dayHours}h${delta ? `<span class="delta-tag">${delta}</span>` : ''}</td></tr>`;
    const body = byDate[d].map(r => `
      <tr>
        <td>${esc(r.project_path)}</td>
        <td>${esc(formatDesc(r.description)).replace(/\n/g, '<br>')}</td>
        <td>${r.hours}h</td>
        <td><button class="mini" onclick="editRecord(${r.id})">编辑</button>
            <button class="mini" onclick="delRecord(${r.id})">删除</button></td>
      </tr>`).join('');
    return head + body;
  }).join('') || '<tr><td colspan="4" class="empty">暂无记录</td></tr>';

  const allTotal = rows.reduce((s, r) => s + r.hours, 0);
  $('recordsTotal').textContent = `列表合计：${allTotal}h`;
  updateDailyTotal();
}

function updateDailyTotal() {
  const date = $('dailyDate').value;
  const total = currentRows.filter(row => row.work_date === date)
    .reduce((sum, row) => sum + row.hours, 0);
  $('dailyTotal').textContent = `当日累计：${total}h`;
}

$('dailyDate').onchange = updateDailyTotal;

$('dailyForm').onsubmit = async event => {
  event.preventDefault();
  const payload = {
    employee_id: me.id,
    date: $('dailyDate').value,
    node_id: Number($('dailyProject').value),
    description: $('dailyDesc').value,
    hours: Number($('dailyHours').value),
    overtime_ok: false,
  };
  const controls = [...$('dailyForm').elements, $('logoutBtn')];
  controls.forEach(el => { el.disabled = true; });
  const save = () => api('/api/records', { method: 'POST', body: payload });
  try {
    let result = await save();
    if (result.need_confirm) {
      const confirmed = await new Promise(resolve =>
        askConfirm(result.message, () => resolve(true), () => resolve(false)));
      if (!confirmed) return;
      payload.overtime_ok = true;
      result = await save();
    }
    msg($('dailyMsg'), result.message, true);
    $('dailyDesc').value = '';
    $('dailyHours').value = 8;
    updateDescPreview($('dailyDesc'), $('dailyPreview'));
    await loadRecords();
  } catch (e) {
    msg($('dailyMsg'), e.message, false);
  } finally {
    controls.forEach(el => { el.disabled = false; });
  }
};

function resetForm() {
  editingId = null;
  $('recordEditor').hidden = true;
  $('editMsg').textContent = '';
}

window.editRecord = id => {
  const r = currentRows.find(x => x.id === id);
  if (!r) return;
  editingId = id;
  $('recordEditor').hidden = false;
  $('editMsg').textContent = '';
  $('formMsg').textContent = '';
  // 记录日期/项目若不在当前下拉选项里，临时补一项，避免赋值失败导致提交空值
  if (![...$('workDate').options].some(o => o.value === r.work_date)) {
    const label = dateInfo(r.work_date) ? dateInfo(r.work_date).label : r.work_date;
    $('workDate').insertAdjacentHTML('beforeend',
      `<option value="${r.work_date}">${esc(label)}</option>`);
  }
  $('workDate').value = r.work_date;
  if (![...$('nodeSelect').options].some(o => o.value === String(r.node_id))) {
    $('nodeSelect').insertAdjacentHTML('beforeend',
      `<option value="${r.node_id}">${esc(r.project_path)}</option>`);
  }
  $('nodeSelect').value = String(r.node_id);
  $('desc').value = r.description;
  $('hours').value = r.hours;
  updateDescPreview();
  $('desc').focus();
  $('desc').scrollIntoView({ behavior: 'smooth', block: 'center' });
};

$('cancelEditBtn').onclick = resetForm;

function finishSave(r) {
  msg($('formMsg'), r.message, true);
  resetForm();
  loadRecords();
}

$('saveRecordBtn').onclick = async () => {
  if (editingId === null) return;
  const payload = {
    id: editingId,
    employee_id: me.id,
    date: $('workDate').value,
    node_id: Number($('nodeSelect').value),
    description: $('desc').value,
    hours: Number($('hours').value),
    overtime_ok: false,
  };
  const url = '/api/records/update';
  try {
    const r = await api(url, { method: 'POST', body: payload });
    if (r.need_confirm) {
      askConfirm(r.message, async () => {
        payload.overtime_ok = true;
        try {
          const rr = await api(url, { method: 'POST', body: payload });
          finishSave(rr);
        } catch (e) {
          msg($('editMsg'), e.message, false);
        }
      });
      return;
    }
    finishSave(r);
  } catch (e) {
    msg($('editMsg'), e.message, false);
  }
};

window.delRecord = id => {
  askConfirm('确定删除这条记录？', async () => {
    try {
      await api('/api/records/delete', {
        method: 'POST', body: { id, employee_id: me.id },
      });
      if (editingId === id) resetForm();
      loadRecords();
    } catch (e) {
      msg($('formMsg'), e.message, false);
    }
  });
};

async function loadMissing() {
  const rep = await api(`/api/missing?week_start=${$('missingWeek').value}&viewer_id=${me.id}`);
  $('missingList').innerHTML = rep.items
    .filter(i => i.missing_count > 0)
    .map(i => `<div class="missing-item">
      <input type="checkbox" class="missChk" value="${i.employee_id}" checked>
      ${i.emp_no}. ${i.name}：<span class="dates">缺 ${i.missing_dates.join('、')}</span>
    </div>`).join('') || '<div>范围内本周无缺失</div>';
}

$('refreshMissing').onclick = loadMissing;

$('sendReminders').onclick = async () => {
  const ids = [...document.querySelectorAll('.missChk:checked')].map(x => Number(x.value));
  if (!ids.length) return alert('请先勾选要提醒的员工');
  try {
    const r = await api('/api/reminders', {
      method: 'POST',
      body: { viewer_id: me.id, week_start: $('missingWeek').value, employee_ids: ids },
    });
    alert(`已分发 ${r.sent} 条提醒（离职/休假用户已自动跳过；企微推送接入后此步会调用应用消息接口）`);
  } catch (e) { alert(e.message); }
};

async function loadSummary() {
  const branch = $('branchSelect').value;
  const week = $('summaryWeek').value;
  const r = await request(`/api/summary?branch_id=${branch}&week_start=${week}&format=text`);
  if (!r.ok) { $('summaryText').textContent = '生成失败'; return; }
  $('summaryText').textContent = await r.text();
}

$('refreshSummary').onclick = loadSummary;

$('copySummary').onclick = async () => {
  await navigator.clipboard.writeText($('summaryText').textContent);
  alert('已复制');
};

async function loadUsers() {
  const emps = await api('/api/employees');
  const roleDefs = [
    { key: 'leader', label: 'Leader' },
    { key: 'manager', label: 'Manager' },
    { key: 'admin', label: 'Admin' },
  ];
  const statusDefs = [
    { key: 'active', label: '在职' },
    { key: 'leave', label: '休假' },
    { key: 'resigned', label: '离职' },
  ];
  const isAdmin = myHas('admin');
  $('userList').innerHTML = emps.map(e => {
    const roles = String(e.role || '').split(',').map(s => s.trim());
    const readOnly = !isAdmin && roles.includes('admin');
    const disabled = readOnly ? ' disabled' : '';
    const checks = roleDefs.map(d =>
      `<label class="u-role"><input type="checkbox" class="uRole" data-eid="${e.id}" ` +
      `value="${d.key}" ${roles.includes(d.key) ? 'checked' : ''}${readOnly || (!isAdmin && d.key === 'admin') ? ' disabled' : ''}>${d.label}</label>`).join('');
    const status = e.status || (e.active ? 'active' : 'resigned');
    const statusSel = `<select class="uStatus" data-eid="${e.id}"${disabled}>` +
      statusDefs.map(d =>
        `<option value="${d.key}" ${status === d.key ? 'selected' : ''}>${d.label}</option>`
      ).join('') + `</select>`;
    const leaders = emps.filter(x => x.id !== e.id).map(x =>
      `<option value="${x.id}" ${x.id === e.leader_id ? 'selected' : ''}>${x.emp_no}. ${x.name}${x.status && x.status !== 'active' ? '（' + statusDefs.find(d => d.key === x.status)?.label + '）' : ''}</option>`).join('');
    const noneSel = e.leader_id ? '' : ' selected';
    const inactive = status !== 'active' ? ' is-inactive' : '';
    return `<div class="user-row${inactive}" data-eid="${e.id}" data-status="${status}" data-subs="${e.subordinate_count || 0}">
      <span class="u-name">${e.emp_no}. ${e.name}${e.subordinate_count ? '（下属 ' + e.subordinate_count + ' 人）' : ''}</span>
      ${checks}
      <label class="u-field">状态</label>${statusSel}
      <label class="u-field">成本系数</label>
      <input type="number" class="uCost" data-eid="${e.id}" min="0" max="1" step="0.05"${disabled}
             value="${Number(e.cost_factor ?? 0.4).toFixed(2)}" title="0~1，缺省：Staff 0.4 / Leader 0.8 / Manager 1">
      <label class="u-field">Leader</label>
      <select class="uLeader" data-eid="${e.id}"${disabled}>
        <option value=""${noneSel}>（无 Leader）</option>${leaders}
      </select>
      <div class="u-actions">
        <button type="button" onclick="saveUser(${e.id})"${disabled}>保存</button>
        ${isAdmin ? `<button type="button" class="u-password" data-employee="${e.id}">修改密码</button>` : ''}
        ${isAdmin && !roles.includes('admin') ? `<button type="button" class="u-delete" data-employee="${e.id}">删除</button>` : ''}
      </div>
      <span class="u-msg" id="uMsg-${e.id}"></span>
    </div>`;
  }).join('');
  $('userList').querySelectorAll('.u-password').forEach(button => {
    const employee = emps.find(e => e.id === Number(button.dataset.employee));
    button.onclick = () => {
      $('userPasswordForm').reset();
      $('userPasswordForm').dataset.employee = employee.id;
      $('userPasswordTitle').textContent = `修改 ${employee.emp_no}. ${employee.name} 的密码`;
      $('userPasswordMsg').textContent = '';
      $('userPasswordStatus').textContent = '';
      $('userPasswordDialog').showModal();
    };
  });
  $('userList').querySelectorAll('.u-delete').forEach(button => {
    const employee = emps.find(e => e.id === Number(button.dataset.employee));
    button.onclick = () => askConfirm(
      `确定删除 ${employee.emp_no}. ${employee.name}？删除后对方无法登录，历史工时会保留。`,
      async () => {
        try {
          await api('/api/employees/delete', { method: 'POST', body: { id: employee.id } });
          bootstrap = await api('/api/bootstrap');
          await loadUsers();
          msg($('userPasswordStatus'), `已删除 ${employee.name}`, true);
        } catch (e) {
          msg($('userPasswordStatus'), e.message, false);
        }
      });
  });
}

$('cancelUserPasswordBtn').onclick = () => $('userPasswordDialog').close();
$('userPasswordDialog').onclose = () => $('userPasswordForm').reset();
$('userPasswordDialog').oncancel = event => {
  if ($('saveUserPasswordBtn').disabled) event.preventDefault();
};

$('userPasswordForm').onsubmit = async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const newPassword = $('userNewPassword').value;
  if (newPassword !== $('userConfirmPassword').value) {
    msg($('userPasswordMsg'), '两次输入的新密码不一致', false);
    $('userConfirmPassword').focus();
    return;
  }
  const controls = [...form.elements];
  controls.forEach(control => { control.disabled = true; });
  try {
    const result = await api('/api/employees/password', { method: 'POST', body: {
      id: Number(form.dataset.employee), new_password: newPassword,
    } });
    if (result.token) sessionToken = result.token;
    $('userPasswordDialog').close();
    msg($('userPasswordStatus'), '密码已修改', true);
  } catch (e) {
    msg($('userPasswordMsg'), e.message, false);
  } finally {
    controls.forEach(control => { control.disabled = false; });
  }
};

window.saveUser = async id => {
  const row = document.querySelector(`.user-row[data-eid="${id}"]`);
  const roles = [...row.querySelectorAll('.uRole:checked')].map(x => x.value);
  const leaderId = row.querySelector('.uLeader').value;
  const status = row.querySelector('.uStatus').value;
  const costFactor = row.querySelector('.uCost').value;
  const oldStatus = row.dataset.status || 'active';
  const subs = Number(row.dataset.subs || 0);

  const doSave = async () => {
    try {
      const saved = await api('/api/employees/update', {
        method: 'POST',
        body: { role: me.role, id, roles, leader_id: leaderId, status, cost_factor: costFactor },
      });
      bootstrap = await api('/api/bootstrap');
      await loadUsers();
      const cleared = (saved && saved.cleared_subordinates || []).length;
      const el = $('uMsg-' + id);
      el.textContent = cleared ? `已保存，已清空 ${cleared} 名下属的 Leader` : '已保存';
      el.style.color = '#0f6e56';
    } catch (e) {
      const el = $('uMsg-' + id);
      el.textContent = e.message;
      el.style.color = '#a32d2d';
    }
  };

  // 在职 → 休假/离职：下属汇报关系会被解除，先页面内确认（不依赖原生弹窗）
  if (status !== 'active' && oldStatus === 'active' && subs > 0) {
    const label = status === 'leave' ? '休假' : '离职';
    askConfirm(
      `该员工有 ${subs} 名直接下属。设为${label}后，其下属 Staff 的 Leader 字段将清空，需重新设定他人。确定保存？`,
      doSave);
    return;
  }
  await doSave();
};

$('addNodeBtn').onclick = async () => {
  try {
    const r = await api('/api/nodes', {
      method: 'POST',
      body: {
        role: me.role, action: 'add',
        parent_id: $('parentNode').value ? Number($('parentNode').value) : null,
        name: $('newNodeName').value,
      },
    });
    bootstrap = await api('/api/bootstrap');
    fillNodes();
    msg($('formMsg'), '已新增节点 ' + r.id, true);
  } catch (e) { msg($('formMsg'), e.message, false); }
};

$('renameNodeBtn').onclick = async () => {
  const id = $('nodeTree').querySelector('.selected')?.dataset.id;
  if (!id) return alert('请先点选一个节点');
  try {
    await api('/api/nodes', {
      method: 'POST',
      body: { role: me.role, action: 'rename', id: Number(id), name: $('newNodeName').value },
    });
    bootstrap = await api('/api/bootstrap');
    fillNodes();
  } catch (e) { alert(e.message); }
};

$('deleteNodeBtn').onclick = () => {
  const id = $('nodeTree').querySelector('.selected')?.dataset.id;
  if (!id) return alert('请先点选一个节点');
  askConfirm('确定删除该节点？', async () => {
    try {
      await api('/api/nodes', {
        method: 'POST',
        body: { role: me.role, action: 'delete', id: Number(id) },
      });
      bootstrap = await api('/api/bootstrap');
      fillNodes();
    } catch (e) { msg($('formMsg'), e.message, false); }
  });
};

// ============ 统计报表 ============
let reportData = null;
let reportView = 'list';

function switchReportSubTab(name) {
  document.querySelectorAll('#reportSubTabs button').forEach(x => x.classList.remove('active'));
  const btn = document.querySelector(`#reportSubTabs button[data-subtab="${name}"]`);
  if (btn) btn.classList.add('active');
  document.querySelectorAll('#subtab-report-hours, #subtab-report-trend')
    .forEach(s => s.style.display = 'none');
  $('subtab-report-' + name).style.display = 'block';
}
document.querySelectorAll('#reportSubTabs button').forEach(b => {
  b.onclick = () => switchReportSubTab(b.dataset.subtab);
});

async function runReportHours() {
  const branch = $('reportBranch').value;
  const from = $('reportFrom').value;
  const to = $('reportTo').value;
  const qs = new URLSearchParams({
    viewer_id: me.id,
    branch_id: branch,
    date_from: from,
    date_to: to,
    use_cost: $('hoursUseCost').checked ? '1' : '0',
  });
  try {
    reportData = await api('/api/reports/project-hours?' + qs.toString());
    const range = (from || to) ? `${from || '不限'} ~ ${to || '不限'}` : '不限';
    const mode = reportData.use_cost ? '折算工时' : '原始工时';
    $('reportHoursMeta').textContent =
      `分支：${reportData.branch_name} ｜ 时间范围：${range} ｜ 口径：${mode} ｜ 累计：${reportData.total_hours}h ｜ 节点 ${reportData.items.length} 个`;
    renderReportHours();
  } catch (e) {
    $('reportHoursMeta').textContent = '生成失败：' + e.message;
    $('reportHoursList').innerHTML = '';
  }
}

function renderReportHours() {
  if (!reportData) return;
  const max = Math.max(1, ...reportData.items.map(x => x.total_hours));
  if (reportView === 'list') {
    $('reportHoursList').innerHTML = '<div class="hours-tree">' + reportData.tree.map(n =>
      renderHoursNode(n, max)).join('') + '</div>';
  } else {
    const ranked = [...reportData.items].filter(x => x.total_hours > 0)
      .sort((a, b) => b.total_hours - a.total_hours);
    $('reportHoursList').innerHTML = ranked.length
      ? '<div class="hours-chart">' + ranked.map(x => `
        <div class="hc-row">
          <span class="hc-label" title="${esc(x.path)}">${esc(x.path)}</span>
          <div class="hc-bar" style="width:${Math.max(2, x.total_hours / max * 100)}%"></div>
          <span class="hc-val">${x.total_hours}h</span>
        </div>`).join('') + '</div>'
      : '<div class="hint">该范围内没有工时数据</div>';
  }
}

function renderHoursNode(n, max) {
  const indent = '　'.repeat(n.depth);
  const label = n.depth === 0 ? `${indent}${n.name}` : `${indent}└ ${n.name}`;
  const barW = Math.max(0, n.total_hours / max * 100);
  const kids = (n.children || []).map(c => renderHoursNode(c, max)).join('');
  return `<div class="hours-node${n.depth === 0 ? ' root-level' : ''}">
    <span class="h-path">${esc(label)}</span>
    <span class="h-direct">直接 ${n.direct_hours}h</span>
    <span class="h-total">累计 ${n.total_hours}h</span>
    <div class="h-bar-wrap"><div class="h-bar" style="width:${barW}%"></div></div>
  </div>${kids}`;
}

$('viewList').onclick = () => setReportView('list');
$('viewChart').onclick = () => setReportView('chart');
function setReportView(v) {
  reportView = v;
  $('viewList').classList.toggle('active', v === 'list');
  $('viewChart').classList.toggle('active', v === 'chart');
  renderReportHours();
}
$('runReportHours').onclick = runReportHours;

// ---- 周期曲线（纯 SVG 折线图，零第三方依赖）----
async function runTrend() {
  const qs = new URLSearchParams({
    viewer_id: me.id,
    node_id: $('trendNode').value,
    period: $('trendPeriod').value,
    date_from: $('trendFrom').value,
    date_to: $('trendTo').value,
    include_desc: $('trendIncludeDesc').checked ? '1' : '0',
    use_cost: $('trendUseCost').checked ? '1' : '0',
  });
  try {
    const r = await api('/api/reports/period-series?' + qs.toString());
    const periodLabel = { day: '天', week: '周', month: '月', year: '年' }[r.period];
    const range = (r.date_from || r.date_to) ? `${r.date_from || '不限'} ~ ${r.date_to || '不限'}` : '不限';
    const mode = r.use_cost ? '折算工时' : '原始工时';
    $('trendMeta').textContent =
      `项目：${r.node_name}${r.include_desc ? '（含子项目）' : ''} ｜ 周期：${periodLabel} ｜ 范围：${range} ｜ 口径：${mode} ｜ 合计：${r.total_hours}h`;
    $('trendChart').innerHTML = renderLineChart(r.series, r.period);
  } catch (e) {
    $('trendMeta').textContent = '生成失败：' + e.message;
    $('trendChart').innerHTML = '';
  }
}

function periodLabel(key, period) {
  if (period === 'month') return key.slice(0, 7);
  if (period === 'year') return key.slice(0, 4);
  if (period === 'week') return key.slice(5); // 周一 MM-DD
  return key.slice(5); // 日 MM-DD
}

function renderLineChart(series, period) {
  if (!series || !series.length) return '<div class="hint">该范围内没有工时数据</div>';
  const W = 920, H = 360, L = 64, R = 24, T = 24, B = 64;
  const plotW = W - L - R, plotH = H - T - B;
  const vals = series.map(x => x.hours);
  const vmax = Math.max(8, Math.ceil(Math.max(...vals) / 4) * 4);
  const n = series.length;
  const xAt = i => n === 1 ? L + plotW / 2 : L + i * plotW / (n - 1);
  const yAt = v => T + plotH - (v / vmax) * plotH;

  // 网格与 Y 轴刻度
  let svg = `<svg viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg">`;
  const steps = 4;
  for (let s = 0; s <= steps; s++) {
    const v = vmax * s / steps;
    const y = yAt(v);
    svg += `<line x1="${L}" y1="${y}" x2="${W - R}" y2="${y}" stroke="#eef1f4" stroke-width="1"/>`;
    svg += `<text x="${L - 8}" y="${y + 4}" text-anchor="end" font-size="11" fill="#888">${v}h</text>`;
  }
  // X 轴标签（点多时抽稀）
  const maxLabels = 12;
  const stride = Math.max(1, Math.ceil(n / maxLabels));
  series.forEach((x, i) => {
    if (i % stride === 0 || i === n - 1) {
      svg += `<text x="${xAt(i)}" y="${H - B + 20}" text-anchor="middle" font-size="11" fill="#666">${esc(periodLabel(x.key, period))}</text>`;
    }
  });
  // 折线 + 面积
  const pts = series.map((x, i) => `${xAt(i)},${yAt(x.hours)}`).join(' ');
  if (n > 1) {
    svg += `<polygon points="${L},${T + plotH} ${pts} ${xAt(n - 1)},${T + plotH}" fill="#185fa5" opacity="0.08"/>`;
  }
  svg += `<polyline points="${pts}" fill="none" stroke="#185fa5" stroke-width="2.5" stroke-linejoin="round"/>`;
  // 数据点（悬浮显示数值）
  series.forEach((x, i) => {
    const cx = xAt(i), cy = yAt(x.hours);
    svg += `<circle cx="${cx}" cy="${cy}" r="4" fill="#fff" stroke="#185fa5" stroke-width="2"><title>${esc(x.key)}：${x.hours}h</title></circle>`;
    if (n <= 20 || i % stride === 0) {
      svg += `<text x="${cx}" y="${cy - 10}" text-anchor="middle" font-size="10" fill="#0f6e56">${x.hours}</text>`;
    }
  });
  // 坐标轴
  svg += `<line x1="${L}" y1="${T}" x2="${L}" y2="${T + plotH}" stroke="#ccd3da"/>`;
  svg += `<line x1="${L}" y1="${T + plotH}" x2="${W - R}" y2="${T + plotH}" stroke="#ccd3da"/>`;
  svg += '</svg>';
  return svg;
}

$('runTrend').onclick = runTrend;

init().catch(e => alert('初始化失败：' + e.message));
