import { api } from '../api.js';
import { button, emptyState, pill } from '../components.js';
import { h } from '../dom.js';
import { icon } from '../icons.js';

function formatEvent(item) {
  const date = new Date(item.at);
  const category = { files: 'Файлы', analysis: 'Анализ', report: 'Отчёт' }[item.type] || item.type;
  const iconName = { files: 'folder-archive', analysis: 'scan-line', report: 'file-text' }[item.type] || 'activity';
  return { ...item, date: date.toLocaleDateString('ru-RU'), time: date.toLocaleTimeString('ru-RU'), category,
    details: category, target: item.target || '—', icon: iconName,
    status: { done: 'Завершено', error: 'Ошибка', unknown: 'Неизвестно' }[item.status] || 'Неизвестно',
    tone: { done: 'success', error: 'warning' }[item.status] || 'neutral' };
}

const FILTERS = [
  { value: 'all', label: 'Все события' },
  { value: 'analysis', label: 'Анализ' },
  { value: 'files', label: 'Файлы' },
  { value: 'report', label: 'Отчёты' },
];

function eventRow(event) {
  return h('article', { class: 'history-row' },
    h('div', { class: `history-row__icon history-row__icon--${event.tone}` }, icon(event.icon, 18)),
    h('div', { class: 'history-row__body' },
      h('div', { class: 'history-row__heading' },
        h('strong', null, event.title),
        pill(event.status, event.tone, { dot: true, sm: true })),
      h('p', { class: 'history-row__details' }, event.details),
      h('div', { class: 'history-row__target' }, icon('file-text', 14), event.target)),
    h('div', { class: 'history-row__time' }, h('strong', null, event.time), h('span', null, event.date)));
}

export function createHistoryPage() {
  let selected = 'all';
  let search = '';
  let offset = 0;
  const limit = 50;
  let revision = 0;
  let alive = true;
  let timer;
  const total = h('strong', null, '—');
  const analysis = h('strong', null, '—');
  const reports = h('strong', null, '—');
  const statsError = h('p', { class: 'field__hint', role: 'status' });
  api.get('/profile/stats').then(data => { if (alive) { total.textContent = data.total; analysis.textContent = data.analysis; reports.textContent = data.reports_generated; } }).catch(e => { if (alive) statsError.textContent = e.message; });

  const searchInput = h('input', { class: 'input history-search__input', type: 'search', maxLength: 200, placeholder: 'Поиск по событиям…', 'aria-label': 'Поиск по журналу', onInput: (event) => { search = event.target.value; offset = 0; revision++; clearTimeout(timer); timer = setTimeout(renderRows, 300); } });
  const searchBox = h('label', { class: 'history-search' }, icon('search', 17), searchInput);
  const filterButtons = new Map();
  const filters = h('div', { class: 'history-filters', role: 'group', 'aria-label': 'Фильтр журнала' },
    FILTERS.map((filter) => {
      const btn = h('button', { class: `history-filter${filter.value === selected ? ' is-active' : ''}`, type: 'button', 'aria-pressed': String(filter.value === selected), onClick: () => { selected = filter.value; offset = 0; renderRows(); updateFilters(); } }, filter.label);
      filterButtons.set(filter.value, btn);
      return btn;
    }));
  const rows = h('div', { class: 'history-list' });

  const prev = button({ label: 'Назад', variant: 'secondary', onClick: () => { offset = Math.max(0, offset - limit); renderRows(); } });
  const next = button({ label: 'Далее', variant: 'secondary', onClick: () => { offset += limit; renderRows(); } });
  const pageInfo = h('span', { class: 'muted', role: 'status' });
  const pagination = h('div', { class: 'row', style: { gap: '12px', justifyContent: 'center' } }, prev, pageInfo, next);
  function updateFilters() {
    filterButtons.forEach((btn, value) => {
      const active = value === selected;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-pressed', String(active));
    });
  }

  async function renderRows() {
    clearTimeout(timer);
    const request = ++revision;
    prev.disabled = next.disabled = true;
    pageInfo.textContent = '';
    rows.replaceChildren(h('p', { class: 'muted', role: 'status' }, 'Загрузка…'));
    try {
      const data = await api.get('/profile/history', { type: selected, q: search.trim(), limit, offset });
      if (!alive || request !== revision) return;
      if (offset > 0 && !data.items.length && data.total > 0) { offset = Math.floor((data.total - 1) / limit) * limit; renderRows(); return; }
      rows.replaceChildren(...(data.items.length ? data.items.map(item => eventRow(formatEvent(item))) : [emptyState({ icon: 'search', title: 'Нет событий', text: 'В журнале пока нет записей по выбранным условиям.' })]));
      pageInfo.textContent = data.total ? `${offset + 1}–${offset + data.items.length} из ${data.total}` : '0 событий';
      prev.disabled = offset === 0;
      next.disabled = offset + data.items.length >= data.total;
    } catch (e) {
      if (!alive || request !== revision) return;
      rows.replaceChildren(emptyState({ icon: 'triangle-alert', title: 'Не удалось загрузить журнал', text: e.message, action: button({ label: 'Повторить', onClick: renderRows }) }));
    }
  }

  renderRows();

  const el = h('div', { class: 'stack history-page', style: { gap: '22px' } },
    h('div', { class: 'page-head' },
      h('div', null,
        h('div', { class: 'eyebrow' }, 'АКТИВНОСТЬ'),
        h('h1', { class: 'page-title' }, 'Журнал действий'),
        h('p', { class: 'page-sub' }, 'История загрузок, анализа документов и сформированных отчётов.')),
      h('div', { class: 'page-head__aside' },
        button({ label: 'В личный кабинет', icon: 'user-round', variant: 'secondary', onClick: () => { location.hash = '#/profile'; } }))),
    h('div', { class: 'history-summary' },
      h('div', { class: 'history-summary__item' }, icon('activity', 17), h('div', null, total, h('span', null, 'события'))),
      h('div', { class: 'history-summary__item' }, icon('scan-line', 17), h('div', null, analysis, h('span', null, 'операции анализа'))),
      h('div', { class: 'history-summary__item' }, icon('file-text', 17), h('div', null, reports, h('span', null, 'сформированный отчёт')))),
    h('section', { class: 'card history-card' },
      h('div', { class: 'history-card__head' },
        h('div', null, h('div', { class: 'card__title' }, 'Последние действия'), h('div', { class: 'card__sub' }, 'Личные события из PostgreSQL')),
        pill('Личная история', 'info', { dot: true, sm: true })),
      h('div', { class: 'history-toolbar' }, searchBox, filters),
      rows, pagination, statsError),
    h('div', { class: 'history-disclaimer' }, icon('info', 16),
      h('span', null, 'Отображаются ваши рабочие события. Вход и выход из аккаунта в эту историю не включаются.')));

  return { el, destroy() { alive = false; revision++; clearTimeout(timer); } };
}
