import { api, setUnauthorizedHandler, resetApiSession } from './api.js';
// DocAnalyzer AMR/RMS — веб-интерфейс. Статический, без сборки: все файлы лежат в web/.
import { app, refreshStatus } from './app-state.js';
import { button, codeBlock, emptyState } from './components.js';
import { copyText, h, mount } from './dom.js';
import { icon } from './icons.js';
import { JOB_LABELS, JOB_PAGES, jobEvents, jobPercent, jobs, resume, resetJobs } from './jobs.js';
import { closeOverlay } from './overlay.js';
import { createArchivePage } from './pages/archive.js';
import { createAskPage } from './pages/ask.js';
import { createFactsPage } from './pages/facts.js';
import { createHistoryPage } from './pages/history.js';
import { createProfilePage } from './pages/profile.js';
import { createReportPage } from './pages/report.js';
import { createSystemsPage } from './pages/systems.js';
import { getTheme, toggleTheme } from './theme.js';
import { getProfile, setProfile, isProfileAllowed } from './profile-mode.js';
import { toast } from './toast.js';

const ROUTES = [
  { path: '/archive', label: 'Архив и обработка', create: createArchivePage },
  { path: '/ask', label: 'Вопросы к архиву', create: createAskPage },
  { path: '/facts', label: 'Факты и ревью', create: createFactsPage, profiles: ['rms'] },
  { path: '/systems', label: 'Логистика и системы', create: createSystemsPage, profiles: ['rms'] },
  { path: '/report', label: 'Отчёт', create: createReportPage, profiles: ['rms'] },
  { path: '/history', label: 'Журнал', create: createHistoryPage },
  { path: '/profile', label: 'Личный кабинет', create: createProfilePage },
];

// ───────── шапка ─────────
function brandMark() {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 20 20');
  svg.setAttribute('width', '20');
  svg.setAttribute('height', '20');
  svg.setAttribute('aria-hidden', 'true');
  svg.innerHTML = '<g fill="#fff"><rect x="3" y="4" width="2.4" height="12" rx="1.2"/><rect x="7.4" y="7" width="2.4" height="9" rx="1.2" opacity=".85"/><rect x="11.8" y="3" width="2.4" height="13" rx="1.2"/><rect x="16.2" y="9" width="1.6" height="7" rx=".8" opacity=".7"/></g>';
  return svg;
}

const nav = h('nav', { class: 'pillnav', 'aria-label': 'Разделы' });
function renderNav() {
  const profile = getProfile();
  const routes = ROUTES.filter((r) => !['/history', '/profile'].includes(r.path) && isProfileAllowed(r, profile));
  mount(nav, routes.map((r) => h('a', { class: 'pillnav__item', href: `#${r.path}`, dataset: { path: r.path } }, r.label)));
}

// статус Ollama
const statusDot = h('span', { class: 'statuschip__dot' });
const statusLabel = h('span');
const statusModel = h('span', { class: 'statuschip__model' });
const statusBtn = h('button', { class: 'statuschip', type: 'button', 'aria-haspopup': 'dialog', 'aria-expanded': 'false', onClick: () => (popover ? closePopover() : openPopover()) },
  statusDot, statusLabel, statusModel);
let popover = null;
const statusWrap = h('div', { style: { position: 'relative' } }, statusBtn);

function renderStatusChip() {
  const s = app.get().status;
  statusBtn.className = 'statuschip';
  statusModel.textContent = '';
  if (!s) { statusLabel.textContent = workingError ? 'Рабочие разделы недоступны' : 'Проверяю Ollama…'; return; }
  if (s.state === 'ok') {
    statusBtn.classList.add('statuschip--ok');
    statusLabel.textContent = 'Ollama';
    statusModel.textContent = s.chat_model || '';
  } else if (s.state === 'unreachable') {
    statusBtn.classList.add('statuschip--bad');
    statusLabel.textContent = 'Ollama не отвечает';
  } else {
    statusBtn.classList.add('statuschip--warn');
    statusLabel.textContent = 'Не хватает моделей';
  }
}

function popoverContent() {
  const s = app.get().status;
  const body = [];
  if (!s) return [h('p', { class: 'muted' }, workingError ? 'Подсистема анализа недоступна. Личный кабинет работает независимо.' : 'Проверяю…'), button({ label: 'Проверить снова', onClick: checkWorkspace })];
  if (s.state === 'ok') {
    body.push(h('div', { class: 'card__title' }, 'Ollama работает'),
      h('dl', null, h('dt', null, 'LLM'), h('dd', null, s.chat_model), h('dt', null, 'Эмбеддинги'), h('dd', null, s.embed_model)));
  } else if (s.state === 'unreachable') {
    body.push(h('div', { class: 'card__title' }, 'Ollama не отвечает'),
      h('p', { class: 'muted', style: { marginTop: '8px' } }, 'Запустите Ollama (значок в трее Windows) и нажмите «Проверить снова».'),
      h('p', { class: 'field__hint', style: { marginTop: '8px' } }, 'Без модели работают загрузка, каталог и поиск по словам.'),
      s.error && h('p', { class: 'field__hint', style: { marginTop: '8px', wordBreak: 'break-word' } }, s.error));
  } else {
    body.push(h('div', { class: 'card__title' }, 'Не скачаны модели'),
      h('p', { class: 'muted', style: { margin: '8px 0 12px' } }, s.missing.join(', ')),
      h('div', { class: 'stack', style: { gap: '8px' } }, s.pull_commands.map((c) => codeBlock(c, async () => toast(await copyText(c) ? 'Команда скопирована' : 'Не удалось скопировать', { type: 'info' })))));
  }
  const again = button({
    label: 'Проверить снова', icon: 'refresh-cw', variant: 'secondary', size: 'sm',
    onClick: async () => {
      again.disabled = true;
      try { await refreshStatus(true); } catch (e) { toast(e.message, { type: 'error' }); }
      again.disabled = false;
    },
  });
  body.push(h('div', { class: 'row row--between', style: { marginTop: '16px', gap: '12px' } },
    h('span', { class: 'field__hint' }, 'Документы обрабатываются только на этом компьютере.'), again));
  return body;
}

function openPopover() {
  popover = h('div', { class: 'popover', role: 'dialog', 'aria-label': 'Статус Ollama', style: { right: 0, top: 'calc(100% + 10px)' } }, popoverContent());
  statusWrap.appendChild(popover);
  statusBtn.setAttribute('aria-expanded', 'true');
  setTimeout(() => {
    document.addEventListener('mousedown', outside);
    document.addEventListener('keydown', onEsc);
  });
}
function closePopover() {
  popover?.remove();
  popover = null;
  statusBtn.setAttribute('aria-expanded', 'false');
  document.removeEventListener('mousedown', outside);
  document.removeEventListener('keydown', onEsc);
}
const outside = (e) => { if (popover && !statusWrap.contains(e.target)) closePopover(); };
const onEsc = (e) => { if (e.key === 'Escape') { closePopover(); statusBtn.focus(); } };

// тема
const themeBtn = h('button', { class: 'iconbtn', type: 'button', onClick: () => { toggleTheme(); renderThemeBtn(); } });
function renderThemeBtn() {
  const dark = getTheme() === 'dark';
  themeBtn.title = dark ? 'Включить светлую тему' : 'Включить тёмную тему';
  themeBtn.setAttribute('aria-label', themeBtn.title);
  mount(themeBtn, icon(dark ? 'sun' : 'moon', 18));
}

// активная фоновая задача
const jobChip = h('a', { class: 'jobchip hidden' });
function renderJobChip() {
  const j = jobs.get().job;
  if (!j || j.state !== 'running') { jobChip.classList.add('hidden'); return; }
  jobChip.classList.remove('hidden');
  jobChip.href = JOB_PAGES[j.kind] || '#/archive';
  const p = jobPercent(j);
  const sp = icon('loader-circle', 17);
  sp.classList.add('spin');
  mount(jobChip, sp, h('span', null, JOB_LABELS[j.kind] || 'Задача'), p ? h('span', { class: 'jobchip__pct' }, `${Math.round(p * 100)}%`) : null);
}

const root = document.getElementById('app');
let currentUser = null;
let working = false;
let workingError = null;
let epoch = 0;
let switching = false;
let initialized = false;
const view = h('main', { class: 'view', id: 'view', tabIndex: -1 });
const profileSelect = h('select', {
  class: 'input profile-switcher',
  'aria-label': 'Режим аналитики',
  title: 'Выбрать режим аналитики',
  onChange: (event) => {
    const next = event.target.value;
    try { setProfile(next); } catch (e) { toast(e.message, { type: 'error' }); return; }
    const { path } = parseHash();
    const route = ROUTES.find((r) => r.path === path);
    if (route && !isProfileAllowed(route, next)) location.hash = '#/ask';
    renderNav();
    render();
  },
},
  h('option', { value: 'rms' }, 'Аналитика RMS'),
  h('option', { value: 'general' }, 'Общая аналитика'));
function syncProfileSelect() { profileSelect.value = getProfile(); }

const accountLabel = h('span');
const accountBtn = h('button', { class: 'btn btn--secondary account-btn', type: 'button', onClick: () => {
  if (parseHash().path === '/profile') window.scrollTo({ top: 0, behavior: 'smooth' });
  else location.hash = '#/profile';
}, 'aria-label': 'Открыть личный кабинет' }, icon('user-round', 16), accountLabel);
function renderAccountBtn() {
  accountLabel.textContent = 'Личный кабинет';
  accountBtn.title = currentUser ? `Личный кабинет пользователя ${currentUser.login}` : 'Открыть личный кабинет';
}
const shell = h('div', { class: 'app' },
  h('header', { class: 'topbar' },
    h('a', { class: 'brand', href: '#/archive', 'aria-label': 'DocAnalyzer AMR/RMS — на главную' },
      h('span', { class: 'brand__mark' }, brandMark()),
      h('span', { class: 'brand__text' }, h('span', { class: 'brand__name' }, 'DocAnalyzer'), h('span', { class: 'brand__sub' }, 'AMR / RMS'))),
    nav,
    h('div', { class: 'topbar__right' }, jobChip, profileSelect, statusWrap, accountBtn, themeBtn)),
  view,
  h('footer', { class: 'foot' }, icon('badge-check', 15), 'Документы обрабатываются только на этом компьютере'));

// ───────── роутер ─────────
let current = null;

function parseHash() {
  const raw = location.hash.slice(1) || '/profile';
  const [path, qs] = raw.split('?');
  return { path, query: new URLSearchParams(qs || '') };
}

function render() {
  if (!currentUser || switching) return;
  const { path, query } = parseHash();
  const requestedRoute = ROUTES.find((r) => r.path === path);
  if (requestedRoute && !isProfileAllowed(requestedRoute, getProfile())) {
    location.hash = '#/ask';
    return;
  }
  const route = requestedRoute || ROUTES[0];
  renderNav();
  syncProfileSelect();
  closeOverlay();
  closePopover();
  current?.destroy?.();
  nav.querySelectorAll('.pillnav__item').forEach((a) => {
    const on = a.dataset.path === route.path;
    a.classList.toggle('is-active', on);
    on ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current');
  });
  const accountSectionActive = route.path === '/profile' || route.path === '/history';
  accountBtn.classList.toggle('is-active', accountSectionActive);
  accountSectionActive ? accountBtn.setAttribute('aria-current', 'page') : accountBtn.removeAttribute('aria-current');
  document.title = `${route.label} · DocAnalyzer AMR/RMS`;
  if (!accountSectionActive && !working) {
    current = null;
    mount(view, h('section', { class: 'card' }, emptyState({ icon: 'info', title: 'Рабочий раздел недоступен', text: workingError || 'Проверяем доступность основного сервиса…', action: button({ label: 'В личный кабинет', onClick: () => { location.hash = '#/profile'; } }) })));
    return;
  }
  current = route.create({ query, user: currentUser, onSwitchAccount: logout, onLogout: logout });
  mount(view, current.el);
  view.classList.remove('view'); // перезапуск анимации появления
  void view.offsetWidth;
  view.classList.add('view');
  window.scrollTo({ top: 0 });
}

// ───────── запуск ─────────
function clearSession() {
  epoch++;
  resetApiSession();
  currentUser = null;
  working = false;
  workingError = null;
  current?.destroy?.();
  current = null;
  closeOverlay();
  closePopover();
  view.replaceChildren();
  resetJobs();
  app.set({ meta: null, status: null });
  document.querySelectorAll('.toasts').forEach(el => el.remove());
}

async function logout() {
  if (switching) return;
  switching = true;
  try {
    await api.post('/auth/logout');
    clearSession();
    history.replaceState(null, '', '#/profile');
    showLogin();
  } catch (e) {
    toast(e.message, { type: 'error' });
  } finally { switching = false; }
}

setUnauthorizedHandler(() => {
  if (!currentUser || switching) return;
  clearSession();
  showLogin(false, 'Сессия завершена. Войдите снова.');
});

async function checkWorkspace() {
  const generation = epoch;
  try {
    const [meta, status] = await Promise.all([api.get('/meta'), api.get('/status')]);
    if (generation !== epoch || !currentUser) return;
    app.set({ meta, status });
    working = true;
    workingError = null;
    resume();
  } catch (e) {
    if (generation !== epoch || !currentUser) return;
    working = false;
    workingError = e.status === 403 ? 'Нет доступа к рабочим разделам.' : 'Основной сервис недоступен. Авторизация и личный кабинет работают отдельно.';
  }
  renderStatusChip();
  if (!['/profile', '/history'].includes(parseHash().path)) render();
}

function boot(user) {
  currentUser = user;
  renderAccountBtn();
  root.replaceChildren(shell);
  if (!initialized) {
    initialized = true;
    app.subscribe(() => { renderStatusChip(); if (popover) mount(popover, ...popoverContent()); });
    jobs.subscribe(renderJobChip);
    jobEvents.on('finish', job => {
      if (!currentUser) return;
      const label = JOB_LABELS[job.kind] || 'Задача';
      if (job.state === 'error') { toast(`${label}: ${job.error || 'ошибка'}`, { type: 'error' }); return; }
      const target = (JOB_PAGES[job.kind] || '').split('?')[0];
      if (target && target !== '#' + parseHash().path) toast(`${label}: готово`, { action: { label: 'Открыть', href: JOB_PAGES[job.kind] } });
      if (working) refreshStatus().catch(() => {});
    });
    window.addEventListener('hashchange', render);
    const refresh = () => { if (currentUser && working && !switching) refreshStatus().catch(() => {}); };
    document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
    setInterval(refresh, 60000);
  }
  renderThemeBtn();
  renderNav();
  syncProfileSelect();
  renderStatusChip();
  renderJobChip();
  render();
  checkWorkspace();
}

function showLogin(isSwitch = false, message = '') {
  const loginInput = h('input', { class: 'input login__input', id: 'login-user', name: 'username', type: 'text', placeholder: 'Введите логин', autocomplete: 'username', required: true, maxLength: 255, value: '' });
  const passwordInput = h('input', { class: 'input login__input', id: 'login-password', name: 'password', type: 'password', placeholder: 'Введите пароль', autocomplete: 'current-password', required: true, maxLength: 1024 });
  const submit = h('button', { class: 'btn btn--primary btn--lg btn--block', type: 'submit' }, 'Войти', icon('arrow-right', 17));
  const error = h('p', { class: 'field__hint', role: 'alert' }, message);
  const form = h('form', { class: 'login__form', onSubmit: async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    submit.disabled = true;
    error.textContent = '';
    try {
      const user = await api.post('/auth/login', { login: loginInput.value.trim(), password: passwordInput.value });
      passwordInput.value = '';
      history.replaceState(null, '', '#/profile');
      boot(user);
    } catch (e) { error.textContent = e.message; passwordInput.value = ''; }
    finally { submit.disabled = false; }
  } },
    h('label', { class: 'field' }, h('span', { class: 'field__label' }, 'Логин'), loginInput),
    h('label', { class: 'field' }, h('span', { class: 'field__label' }, 'Пароль'), passwordInput),
    error, submit);
  const themeToggle = h('button', { class: 'iconbtn login__theme', type: 'button', 'aria-label': 'Переключить тему', title: 'Переключить тему', onClick: () => { toggleTheme(); mount(themeToggle, icon(getTheme() === 'dark' ? 'sun' : 'moon', 18)); } });
  mount(themeToggle, icon(getTheme() === 'dark' ? 'sun' : 'moon', 18));
  const login = h('main', { class: 'login' },
    h('div', { class: 'login__top' }, themeToggle),
    h('section', { class: 'login__card card card--accent' },
      h('div', { class: 'login__brand' },
        h('span', { class: 'brand__mark' }, brandMark()),
        h('span', { class: 'brand__text' }, h('span', { class: 'brand__name' }, 'DocAnalyzer'), h('span', { class: 'brand__sub' }, 'AMR / RMS'))),
      h('div', { class: 'login__heading' }, h('h1', null, isSwitch ? 'Сменить аккаунт' : 'Добро пожаловать'), h('p', null, isSwitch ? 'Введите логин другого пользователя, чтобы продолжить' : 'Войдите, чтобы продолжить работу с документацией')),
      form,
      h('div', { class: 'login__notice' }, icon('info', 15), h('span', null, 'Вход с учётной записью сервиса.'))),
    h('p', { class: 'login__footer' }, icon('shield-check', 15), 'DocAnalyzer AMR/RMS · локальный интерфейс'));
  root.replaceChildren(login);
}

async function restoreSession() {
  mount(root, h('p', { class: 'muted', role: 'status' }, 'Проверка сессии…'));
  try { boot(await api.get('/auth/me')); }
  catch (e) { showLogin(false, e.status === 401 ? '' : e.message); }
}
restoreSession();
