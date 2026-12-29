/* 电影数据工作台 */
'use strict';

const $ = selector => document.querySelector(selector);
const $$ = selector => Array.from(document.querySelectorAll(selector));
const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[char]));
const missing = '–';
const fmtInt = value => value == null ? missing : Number(value).toLocaleString('zh-CN');
const fmtMs = value => value == null ? missing : Number(value).toLocaleString('zh-CN', {
  minimumFractionDigits: 2, maximumFractionDigits: 2,
}) + ' ms';

function fmtBytes(bytes) {
  if (bytes == null) return missing;
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let index = 0;
  while (bytes >= 1024 && index < units.length - 1) {
    bytes /= 1024;
    index++;
  }
  return bytes.toFixed(bytes >= 100 || index === 0 ? 0 : 1) + ' ' + units[index];
}

const store = {
  get(key, fallback) {
    try { return JSON.parse(localStorage.getItem(key)) ?? fallback; }
    catch { return fallback; }
  },
  set(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); }
    catch {}
  },
};
const BACKENDS = { sqlite: 'SQLite', spark: 'Spark', neo4j: 'Neo4j' };
const BKEYS = Object.keys(BACKENDS);
const VIEW_TITLES = { overview: '首页', workbench: '查询工作台', bench: '性能对比', gov: '数据质量', prov: '数据溯源' };
const SUBPAGES = {
  'overview/examples': { title: '示例查询', heading: '#example-title' },
  'gov/catalog': { title: '表目录', tab: 'catalog' },
  'gov/lineage': { title: '数据流程', tab: 'lineage' },
  'prov/case': { title: '匹配案例', heading: '#prov-case-title' },
};
const EXAMPLE_DESCRIPTIONS = {
  Q01: '统计项目数据中指定年份上映的电影，结果会显示电影总数。',
  Q02: '按英文片名搜索，看看每部电影对应多少个商品版本。',
  Q06: '按执导电影的数量排列，显示前 10 位导演。',
};
const RESULT_LABELS = {
  movie_id: '电影编号', title: '片名', release_year: '上映年份', versions: '商品版本数',
  movies: '电影数', dated_movies: '日期明确的电影数', scope_movies: '统计范围电影数',
  person_id: '影人编号', name: '姓名', director: '导演', actor: '演员',
  director_id: '导演编号', actor_id: '演员编号', actor_a: '演员 A', actor_b: '演员 B',
  actor_a_id: '演员 A 编号', actor_b_id: '演员 B 编号', actor_c_id: '演员 C 编号', actor_c: '演员 C',
  avg_score: '平均评分', reviews: '评论数',
  year: '年份', quarter: '季度', positive_reviews: '好评数', genre: '类型',
  classification: '商品分类', products: '商品数', score: '评分',
};
const state = {
  queries: [], byId: {},
  sel: null, selectionVersion: 0, cat: '', favOnly: false, pickerOpen: true, running: false,
  result: null, activeTab: null, resSort: { col: null, dir: 1 },
  bench: null, benchCat: '全部', benchSort: 'id', benchLog: true, benchWinner: null, benchSearch: '',
  histOpen: store.get('dw.histOpen', false),
  fav: new Set(store.get('dw.fav', [])),
  prefs: store.get('dw.prefs', {}),
};

function setConnection(ok) {
  $('#conn-dot').className = 'conn-dot ' + (ok ? 'ok' : 'bad');
  $('#conn-state').textContent = ok ? '接口已连接' : '接口无法连接';
}

async function api(url, options) {
  let response;
  try {
    response = await fetch(url, options);
  } catch {
    setConnection(false);
    throw new Error('无法连接工作台接口');
  }
  const data = await response.json().catch(() => null);
  setConnection(true);
  if (!response.ok) throw new Error(data?.error || 'HTTP ' + response.status);
  if (data === null) throw new Error('接口未返回有效数据');
  return data;
}

function statusMessage(selector, message, retry) {
  const target = $(selector);
  target.innerHTML = '<p class="empty" role="status">' + esc(message) + '</p>';
  if (retry) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'ghost-btn';
    button.textContent = '重试';
    button.onclick = retry;
    target.firstElementChild.append(button);
  }
}

function metricMarkup(metrics) {
  return '<dl class="metrics">' + metrics.map(({ label, value, detail }) =>
    `<div class="metric"><dt>${esc(label)}</dt><dd class="${value === missing ? 'missing' : ''}">${esc(value)}</dd>
      ${detail ? '<dd class="metric-detail">' + esc(detail) + '</dd>' : ''}</div>`
  ).join('') + '</dl>';
}

/* 导航、主题 */
const compactNav = matchMedia('(max-width: 900px)');
const compactQueries = matchMedia('(max-width: 700px)');

function closeSidebar(restoreFocus = false) {
  $('#sidebar').classList.remove('open');
  $('#sidebar-mask').hidden = true;
  const toggle = $('#nav-toggle');
  toggle.setAttribute('aria-expanded', 'false');
  toggle.setAttribute('aria-label', '打开导航');
  $('#main-content').inert = false;
  if (restoreFocus && compactNav.matches) toggle.focus();
}

function toggleSidebar() {
  const sidebar = $('#sidebar');
  if (sidebar.classList.contains('open')) {
    closeSidebar(true);
    return;
  }
  sidebar.classList.add('open');
  $('#sidebar-mask').hidden = false;
  $('#nav-toggle').setAttribute('aria-expanded', 'true');
  $('#nav-toggle').setAttribute('aria-label', '关闭导航');
  $('#main-content').inert = true;
  $('.nav-btn.active').focus();
}

function switchView(view, subpage) {
  $$('.view').forEach(section => {
    const active = section.id === 'view-' + view;
    section.classList.toggle('active', active);
    section.hidden = !active;
  });
  const routeHash = '#' + (subpage || view);
  const destination = SUBPAGES[subpage];
  const links = $$('.nav-btn');
  const currentLink = links.find(link => link.hash === routeHash) || links.find(link => link.hash === '#' + view);
  links.forEach(link => {
    const active = link === currentLink;
    link.classList.toggle('active', active);
    if (active) link.setAttribute('aria-current', destination?.heading && link.hash === routeHash ? 'location' : 'page');
    else link.removeAttribute('aria-current');
  });
  const title = destination?.title || VIEW_TITLES[view];
  $('.crumb-current').textContent = title;
  document.title = title + ' | 电影数据工作台';
  store.set('dw.view', view);
  closeSidebar();
}

function selectGovernanceTab(name) {
  $$('#gov-tabs .seg-btn').forEach(tab => {
    const active = tab.dataset.tab === name;
    tab.classList.toggle('active', active);
    if (active) tab.setAttribute('aria-current', 'page');
    else tab.removeAttribute('aria-current');
    $('#gov-' + tab.dataset.tab).hidden = !active;
  });
}

function scrollToSection(selector, focus = false) {
  const heading = $(selector);
  if (!heading) return false;
  if (focus) heading.focus({ preventScroll: true });
  heading.scrollIntoView({ block: 'start' });
  return true;
}

function readRoute() {
  const [view, detail] = location.hash.slice(1).split('/');
  const path = view + '/' + detail;
  return {
    view: Object.hasOwn(VIEW_TITLES, view) ? view : null,
    subpage: Object.hasOwn(SUBPAGES, path) ? path : null,
    example: view === 'workbench' && /^Q\d{2}$/.test(detail) ? detail : null,
  };
}

function applyRoute(focusTitle = false) {
  const { view, subpage, example } = readRoute();
  const saved = store.get('dw.view', 'overview');
  const fallback = !focusTitle && Object.hasOwn(VIEW_TITLES, saved) ? saved : 'overview';
  const destination = view || fallback;
  const details = SUBPAGES[subpage];
  const alreadyInGovernance = !$('#view-gov').hidden;
  switchView(destination, subpage);
  if (destination === 'gov') selectGovernanceTab(details?.tab || 'quality');
  const jumped = details?.heading && scrollToSection(details.heading, focusTitle);
  if (focusTitle && !jumped) {
    window.scrollTo(0, 0);
    const heading = destination === 'gov' && alreadyInGovernance
      ? $('#gov-tabs .seg-btn.active') : $('#title-' + destination);
    heading.focus({ preventScroll: true });
  }
  if (example && state.byId[example]) openExample(example);
}

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  $('#theme-btn').setAttribute('aria-pressed', String(theme === 'dark'));
  store.set('dw.theme', theme);
}

/* 概览 */
async function loadOverview() {
  statusMessage('#ov-stats', '正在加载数据规模…');
  try {
    const { counts, sizes, graph } = await api('/api/overview');
    const total = counts.fact_review;
    const linked = counts.fact_review_with_movie;
    const share = total > 0 && linked != null ? '占全部评论 ' + (linked / total * 100).toFixed(1) + '%' : '';
    $('#ov-stats').innerHTML = metricMarkup([
      { label: '原始评论', value: fmtInt(total), detail: '覆盖不同类别的商品' },
      { label: '已关联电影的评论', value: fmtInt(linked), detail: share },
      { label: '电影作品', value: fmtInt(counts.dim_movie), detail: '对齐到 IMDb' },
      { label: '影人', value: fmtInt(counts.dim_person), detail: '包含导演、演员等' },
    ]) + '<p class="overview-scope muted">商品记录 ' + fmtInt(counts.dim_product) + ' 条，涵盖电影、剧集及其他商品。</p>';
    $('#sz-sqlite').textContent = fmtBytes(sizes?.relational_sqlite);
    $('#sz-spark').textContent = fmtBytes(sizes?.file_parquet);
    const sum = entries => entries ? Object.values(entries).reduce((total, value) => total + value, 0) : null;
    const nodes = sum(graph?.node_counts);
    const relations = sum(graph?.rel_counts);
    $('#sz-neo4j').textContent = nodes == null && relations == null ? missing :
      fmtInt(nodes) + ' 节点 / ' + fmtInt(relations) + ' 关系';
  } catch {
    statusMessage('#ov-stats', '数据规模加载失败。', loadOverview);
    for (const backend of BKEYS) $('#sz-' + backend).textContent = '未获取';
  }
}

/* 查找问题与执行查询 */
async function loadQueries() {
  statusMessage('#q-list', '正在加载查询问题…');
  try {
    state.queries = await api('/api/queries');
    state.byId = Object.fromEntries(state.queries.map(query => [query.id, query]));
    const categories = [...new Set(state.queries.map(query => query.category))];
    $('#q-cats').innerHTML = '<option value="">全部分类</option>' + categories.map(category =>
      '<option value="' + esc(category) + '">' + esc(category) + '</option>').join('');
    $('#q-cats').value = state.cat;
    const example = readRoute().example;
    const first = [state.prefs.lastQuery, ...state.fav, state.queries[0]?.id].find(id => state.byId[id]);
    if (example && state.byId[example]) openExample(example);
    else if (first) selectQuery(first);
    else renderQueryList();
  } catch {
    statusMessage('#q-list', '查询问题加载失败。', loadQueries);
  }
}

function renderQueryList() {
  const keyword = $('#q-search').value.trim().toLowerCase();
  const list = state.queries.filter(query =>
    (!state.cat || query.category === state.cat) &&
    (!state.favOnly || state.fav.has(query.id)) &&
    (!keyword || [query.title, query.id, query.description, query.category].join(' ').toLowerCase().includes(keyword)));
  $('#q-count').textContent = list.length + ' 个问题';
  $('#q-list').innerHTML = list.length ? list.map(query => {
    const selected = state.sel === query.id;
    const saved = state.fav.has(query.id);
    return `<div class="q-item${selected ? ' active' : ''}" data-id="${esc(query.id)}">
      <button type="button" class="q-choice" aria-pressed="${selected}">
        <span class="qid">${esc(query.id)}</span><span class="qtitle">${esc(query.title)}</span>
      </button>
      <button type="button" class="star" aria-pressed="${saved}" aria-label="收藏 ${esc(query.title)}" title="${saved ? '取消收藏' : '收藏'}">
        <span aria-hidden="true">${saved ? '&#9733;' : '&#9734;'}</span>
      </button>
    </div>`;
  }).join('') : '<div class="empty">' + (state.favOnly ? '没有符合条件的收藏问题。' : '没有匹配的问题。') +
    (keyword || state.cat || state.favOnly ? ' <button type="button" id="q-clear" class="text-link">清空筛选</button>' : '') + '</div>';
}

function resetQueryFilters() {
  state.cat = '';
  state.favOnly = false;
  $('#q-search').value = '';
  $('#q-cats').value = '';
  $('#fav-chip').setAttribute('aria-pressed', 'false');
}

function setQueryStep(step) {
  $$('#query-steps li').forEach(item => {
    if (item.dataset.step === step) item.setAttribute('aria-current', 'step');
    else item.removeAttribute('aria-current');
  });
}

function openExample(id) {
  resetQueryFilters();
  selectQuery(id, { example: true });
  state.pickerOpen = false;
  syncPicker();
  const target = state.running ? '#q-title' : '#run-btn';
  $(target).focus({ preventScroll: true });
  if (compactQueries.matches) $('#q-detail-panel').scrollIntoView({ block: 'nearest' });
}

function syncPicker() {
  const toggle = $('#q-list-toggle');
  toggle.setAttribute('aria-expanded', String(state.pickerOpen));
  toggle.firstChild.textContent = state.pickerOpen ? '收起问题列表 ' : '展开问题列表 ';
}

function renderQueryParam(param, index, value) {
  const attrs = `id="q-param-${index}" data-p="${esc(param.name)}" data-t="${esc(param.type)}"`;
  const control = param.choices
    ? `<select ${attrs}>${param.choices.map(option =>
      `<option value="${esc(option.value)}"${String(option.value) === String(value) ? ' selected' : ''}>${esc(option.label)}</option>`
    ).join('')}</select>`
    : `<input ${attrs} type="${param.type === 'str' ? 'text' : 'number'}" step="${param.type === 'float' ? 'any' : '1'}"
      ${param.min == null ? '' : `min="${esc(param.min)}"`} ${param.max == null ? '' : `max="${esc(param.max)}"`} value="${esc(value)}">`;
  return `<div class="param"><label for="q-param-${index}">${esc(param.label)}</label>${control}</div>`;
}

function selectQuery(id, { fromPicker = false, example = false } = {}) {
  const query = state.byId[id];
  if (!query) return;
  if (!example && readRoute().example) history.replaceState(history.state, '', '#workbench');
  if (!fromPicker || state.sel !== id) {
    state.sel = id;
    state.selectionVersion++;
    state.prefs.lastQuery = id;
    store.set('dw.prefs', state.prefs);
    state.result = null;
    state.activeTab = null;
    state.resSort = { col: null, dir: 1 };
    $('#timing-wrap').replaceChildren();
    $('#result-wrap').replaceChildren();
    $('#run-feedback').hidden = true;
    $('#example-note').hidden = !example;
    $('#example-note').textContent = query.params?.length
      ? '已填好示例条件。可以直接执行，也可以换成你想查的内容。'
      : '这个问题可以直接执行，不需要填写条件。';
    setQueryStep('run');
    $('#q-head').innerHTML = `<div class="q-ticket">
      <span class="qid">${esc(query.id)}</span><h2 id="q-title" tabindex="-1">${esc(query.title)}</h2>
      <span class="tag">${esc(query.category)}</span>
    </div><p>${esc((example && EXAMPLE_DESCRIPTIONS[id]) || query.description)}</p>`;
    $('#q-params').innerHTML = (query.params || []).map((param, index) => renderQueryParam(
      param, index, example ? param.default : (state.prefs['p_' + id + '_' + param.name] ?? param.default),
    )).join('');
    const picks = example ? BKEYS : (state.prefs.backends || BKEYS);
    $$('#backend-picks input').forEach(input => { input.checked = picks.includes(input.value); });
    $('#run-btn').disabled = state.running;
    renderQueryList();
  }
  if (fromPicker) {
    if (compactQueries.matches) {
      state.pickerOpen = false;
      syncPicker();
    }
    $('#q-title').focus();
  }
}

function collectParams() {
  const params = {};
  $$('#q-params [data-p]').forEach(input => {
    if (!input.value) return;
    params[input.dataset.p] = input.dataset.t === 'str' ? input.value : Number(input.value);
  });
  return params;
}

function showMsg(kind, message, showResultLink = false) {
  const box = $('#run-feedback');
  box.className = 'run-feedback ' + kind;
  box.hidden = false;
  $('#run-msg').textContent = message;
  $('#result-jump').hidden = !showResultLink;
}

async function runQuery() {
  if (!state.sel || state.running) return;
  const query = state.byId[state.sel];
  const version = state.selectionVersion;
  const backends = $$('#backend-picks input:checked').map(input => input.value);
  if (!backends.length) {
    showMsg('err', '请至少选择一个查询引擎。');
    return;
  }
  const invalid = $$('#q-params [data-p]').find(input => !input.validity.valid);
  if (invalid) {
    invalid.reportValidity();
    return;
  }

  const params = collectParams();
  $$('#q-params [data-p]').forEach(input => {
    state.prefs['p_' + query.id + '_' + input.dataset.p] = input.value;
  });
  state.prefs.backends = backends;
  store.set('dw.prefs', state.prefs);

  const button = $('#run-btn');
  state.running = true;
  button.disabled = true;
  $('#run-btn span').textContent = '执行中…';
  setQueryStep('run');
  showMsg('running', '正在查询 ' + backends.length + ' 个引擎…' +
    (backends.includes('spark') ? '初次启动 Spark 可能需要稍等。' : ''));
  $('#timing-wrap').replaceChildren();
  statusMessage('#result-wrap', '正在等待引擎返回查询结果…');
  try {
    const out = await api('/api/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: query.id, params, backends }),
    });
    loadHistory();
    if (state.selectionVersion !== version) return;
    const successful = backends.filter(backend => out.backends[backend]?.ok)
      .sort((a, b) => out.backends[a].elapsed_ms - out.backends[b].elapsed_ms);
    const fastest = successful[0];
    state.result = out;
    state.activeTab = fastest || backends[0];
    state.resSort = { col: null, dir: 1 };
    renderTimings(out);
    renderResult(out);
    setQueryStep('results');
    if (!fastest) {
      showMsg('err', '本次查询未成功。切换结果中的引擎可查看错误详情。', true);
    } else if (successful.length < backends.length) {
      showMsg('partial', successful.length + ' 个引擎已返回结果，' +
        (backends.length - successful.length) + ' 个出了错。', true);
    } else {
      const summary = out.backends[fastest].row_count === 0 ? '没有找到符合条件的记录。' :
        successful.length === 1 ? '返回 ' + fmtInt(out.backends[fastest].row_count) + ' 行结果。' :
        successful.filter(backend => out.backends[backend].elapsed_ms === out.backends[fastest].elapsed_ms)
          .map(backend => BACKENDS[backend]).join('、') + ' 最快，用时 ' + fmtMs(out.backends[fastest].elapsed_ms) + '。';
      showMsg('success', '查询完成。' + summary, true);
    }
  } catch (error) {
    if (state.selectionVersion === version) {
      $('#result-wrap').replaceChildren();
      showMsg('err', '查询失败：' + error.message);
    }
  } finally {
    state.running = false;
    button.disabled = false;
    $('#run-btn span').textContent = '执行查询';
  }
}

function bar(percent, backend = '') {
  const cssClass = backend ? ' c-' + backend : '';
  return '<span class="track" aria-hidden="true"><span class="fill' + cssClass +
    '" style="width:' + percent.toFixed(2) + '%"></span></span>';
}

function timeSpread(times) {
  const min = Math.min(...times);
  return times.length > 1 && min > 0 ? Math.max(...times) / min : null;
}

function fmtMultiple(value) {
  return value == null ? missing : value.toLocaleString('zh-CN', { maximumFractionDigits: value < 10 ? 2 : 1 }) + ' 倍';
}

function renderTimings(out) {
  const entries = BKEYS.filter(backend => out.backends[backend]).map(backend => [backend, out.backends[backend]]);
  const successful = entries.filter(([, result]) => result.ok).sort((a, b) => a[1].elapsed_ms - b[1].elapsed_ms);
  const times = successful.map(([, result]) => result.elapsed_ms);
  const maxMs = Math.max(...times, 0);
  const minMs = Math.min(...times);
  const fastest = successful.filter(([, result]) => result.elapsed_ms === minMs);
  const spread = timeSpread(times);
  const matched = successful.length > 1 && successful.every(([, result]) => result.row_count === successful[0][1].row_count);
  const headline = fastest.length ? fastest.map(([backend]) => BACKENDS[backend]).join('、') : '暂无可比耗时';
  const note = successful.length < 2 ? '至少两个引擎成功执行后才能对比耗时。' :
    matched ? '成功返回的引擎均给出 ' + fmtInt(successful[0][1].row_count) + ' 行，可切换查看各自结果。' :
      '成功返回的引擎行数不同，可切换查看各自结果。';
  $('#timing-wrap').innerHTML = `<section class="panel timing-panel">
    <header class="panel-head"><div><h2 id="timing-title" tabindex="-1">本次执行对照</h2><p>按耗时从短到长排列，色条使用同一刻度。</p></div>
      <span class="tag">${successful.length} / ${entries.length} 个引擎成功</span></header>
    <div class="race-summary">
      <div><span>${successful.length > 1 ? '最快引擎' : '查询耗时'}</span><strong>${esc(headline)}${fastest.length ? ' · ' + fmtMs(minMs) : ''}</strong></div>
      ${spread != null ? '<div><span>最慢耗时 ÷ 最快耗时</span><strong>' + fmtMultiple(spread) + '</strong></div>' : ''}
    </div>
    <div class="race">${[...successful, ...entries.filter(([, result]) => !result.ok)].map(([backend, result]) => {
      const name = '<span class="engine-key c-' + backend + '"></span>' + BACKENDS[backend];
      if (!result.ok) return `<div class="race-row err"><span class="race-name">${name}</span><span></span><span class="race-ms">执行出错</span></div>`;
      const width = maxMs ? result.elapsed_ms / maxMs * 100 : 0;
      return `<div class="race-row${result.elapsed_ms === minMs ? ' is-fastest' : ''}"><span class="race-name">${name}</span>
        ${bar(width, backend)}<span class="race-ms">${fmtMs(result.elapsed_ms)}</span>
      </div>`;
    }).join('')}</div><p class="muted race-note">${esc(note)}</p>
  </section>`;
}

function renderResult(out) {
  $('#result-wrap').innerHTML = `<section class="panel result-panel">
    <header class="panel-head"><div><h2 id="result-title" tabindex="-1">查询结果</h2>
      <p>点击引擎切换结果，点击列名排序。</p></div>
      <button type="button" class="ghost-btn" id="res-export">导出当前结果 CSV</button>
    </header>
    <div class="tabs" aria-label="结果引擎">${BKEYS.filter(backend => out.backends[backend]).map(backend => {
      const result = out.backends[backend];
      const active = backend === state.activeTab;
      return `<button type="button" class="tab-btn result-tab${active ? ' active' : ''}" data-tab="${esc(backend)}" aria-pressed="${active}">
        <span class="engine-key c-${backend}"></span><span>${esc(BACKENDS[backend])}</span>
        <span class="tag ${result.ok ? '' : 'pass-no'}">${result.ok ? fmtInt(result.row_count) + ' 行' : '出错'}</span>
      </button>`;
    }).join('')}</div>
    <div id="res-body"></div>
  </section>`;
  $$('#result-wrap .tab-btn').forEach(button => {
    button.onclick = () => {
      state.activeTab = button.dataset.tab;
      state.resSort = { col: null, dir: 1 };
      $$('#result-wrap .tab-btn').forEach(tab => {
        tab.classList.toggle('active', tab === button);
        tab.setAttribute('aria-pressed', String(tab === button));
      });
      renderResBody();
    };
  });
  $('#res-export').onclick = () => {
    const result = out.backends[state.activeTab];
    const filename = out.id + '_' + state.activeTab + '.csv';
    downloadCSV(filename, toCSV(result.columns, result.rows));
    toast('已导出 ' + filename);
  };
  renderResBody();
}

function renderResBody() {
  const result = state.result.backends[state.activeTab];
  $('#res-export').disabled = !result.ok || !result.rows?.length;
  if (!result.ok) {
    $('#res-body').innerHTML = '<div class="res-error"><strong>' + esc(BACKENDS[state.activeTab]) +
      ' 未能完成查询</strong><p>' + esc(result.error || '暂无详细错误信息。') + '</p></div>';
    return;
  }
  if (!result.rows?.length) {
    statusMessage('#res-body', '查询已完成，没有匹配的记录。');
    return;
  }
  const cols = result.columns.slice().sort((a, b) => Number(a.endsWith('_id')) - Number(b.endsWith('_id')));
  const numeric = new Set(cols.filter(col => result.rows.some(row => typeof row[col] === 'number')));
  const sort = state.resSort;
  const rows = result.rows.slice();
  if (sort.col !== null) rows.sort((a, b) => {
    const x = a[sort.col];
    const y = b[sort.col];
    const cmp = typeof x === 'number' && typeof y === 'number' ? x - y :
      String(x ?? '').localeCompare(String(y ?? ''), 'zh');
    return cmp * sort.dir;
  });
  const aggregate = result.row_count === 1 && cols.length <= 4 &&
    cols.every(col => numeric.has(col) && !col.endsWith('_id') && col !== 'year' && !col.endsWith('_year'));
  const overview = aggregate ? '<div class="answer-strip">' + metricMarkup(cols.map(col => ({
    label: RESULT_LABELS[col] || col, value: fmtNumCell(rows[0][col]),
  }))) + '</div>' : '';
  const { dated_movies: dated, scope_movies: total } = rows[0];
  const dateCoverage = dated == null || total == null ? '' : `<p class="result-meta muted">${total > 0
    ? `上映日期覆盖率 ${(dated * 100 / total).toFixed(1)}%（${fmtInt(dated)} / ${fmtInt(total)} 部）${dated > 0
      ? `，另有 ${fmtInt(total - dated)} 部的月份、季度和星期未知。` : '，这一范围暂无可用于统计的上映日期。'}`
    : '这一年份暂无收录电影。'}</p>`;
  const displayed = result.rows.length < result.row_count
    ? '显示前 ' + fmtInt(result.rows.length) + ' 行，共 ' + fmtInt(result.row_count) + ' 行'
    : '共 ' + fmtInt(result.row_count) + ' 行';
  const table = `<div class="result-meta muted"><span>${displayed}</span>${cols.length > 2 ? '<span class="result-scroll-hint">可左右滚动表格</span>' : ''}</div>
  <div class="tblwrap" tabindex="0" aria-label="可滚动的查询结果表">
    <table class="${cols.length > 2 ? 'result-wide' : ''}"><thead><tr>${cols.map((col, index) => {
      const active = col === sort.col;
      const direction = sort.dir > 0 ? 'ascending' : 'descending';
      const arrow = sort.dir > 0 ? ' ↑' : ' ↓';
      return `<th scope="col" class="sortable${numeric.has(col) ? ' num' : ''}"${active ? ' aria-sort="' + direction + '"' : ''}>
        <button type="button" data-col="${index}" title="${esc(col)}">${esc(RESULT_LABELS[col] || col)}${active ? '<span aria-hidden="true">' + arrow + '</span>' : ''}</button>
      </th>`;
    }).join('')}</tr></thead><tbody>${rows.map(row => '<tr>' + cols.map(col => {
      const value = row[col];
      const isYear = col === 'year' || col.endsWith('_year');
      const text = value == null ? missing : typeof value === 'number' && !isYear ? fmtNumCell(value) : esc(value);
      return '<td class="' + (numeric.has(col) ? 'num' : col.endsWith('_id') ? 'result-id' : '') + '">' + text + '</td>';
    }).join('') + '</tr>').join('')}</tbody></table></div>`;
  const wasOpen = $('#res-body details')?.open;
  $('#res-body').innerHTML = overview + dateCoverage + (aggregate
    ? '<details class="result-details"' + (wasOpen ? ' open' : '') + '><summary>查看原始结果表</summary>' + table + '</details>'
    : table);
  $$('#res-body .sortable button').forEach(button => {
    button.onclick = () => {
      const col = cols[Number(button.dataset.col)];
      state.resSort = { col, dir: sort.col === col ? -sort.dir : 1 };
      renderResBody();
      $('#res-body .sortable button[data-col="' + button.dataset.col + '"]').focus({ preventScroll: true });
    };
  });
}

function fmtNumCell(value) {
  if (Number.isInteger(value)) return fmtInt(value);
  return String(value).length > 12 ? value.toFixed(4) : String(value);
}

function toast(message) {
  const item = document.createElement('div');
  item.className = 'toast';
  item.textContent = message;
  $('#toast-box').replaceChildren(item);
  setTimeout(() => item.remove(), 2800);
}

/* 历史重放 */
async function loadHistory() {
  try {
    const rows = (await api('/api/history')).slice(-10).reverse();
    $('#hist-count').textContent = rows.length ? '（' + rows.length + ' 条）' : '';
    $('#history-list').innerHTML = rows.length ? rows.map((entry, index) => {
      const query = state.byId[entry.id];
      const params = Object.entries(entry.params || {}).filter(([key]) => key !== 'pattern')
        .map(([key, value]) => key + '=' + value).join(' ');
      const timings = Object.entries(entry.timings || {}).map(([backend, value]) =>
        esc(BACKENDS[backend] || backend) + ' ' + fmtMs(value)).join(' · ');
      return `<div class="hist-item">
        <span class="hist-when">${esc((entry.at || '').slice(5, 16).replace('T', ' '))}</span>
        <span class="hist-title">${esc(query?.title || entry.id)}${params ? ' <span class="muted">（' + esc(params) + '）</span>' : ''}</span>
        <span class="hist-ms">${timings}</span>
        <button type="button" class="hist-rerun ghost-btn" data-i="${index}"${query ? '' : ' disabled'}>重跑</button>
      </div>`;
    }).join('') : '<p class="empty">还没有执行过查询。</p>';
    $$('#history-list .hist-rerun').forEach(button => {
      button.onclick = () => {
        if (state.running) {
          toast('查询正在执行，请等待本次结果。');
          return;
        }
        const entry = rows[Number(button.dataset.i)];
        selectQuery(entry.id);
        $$('#q-params [data-p]').forEach(input => {
          if (Object.hasOwn(entry.params || {}, input.dataset.p)) input.value = entry.params[input.dataset.p];
        });
        $('#q-title').focus();
        runQuery();
      };
    });
  } catch {
    statusMessage('#history-list', '执行记录加载失败。', loadHistory);
  }
}

function applyHistFold() {
  $('#hist-toggle').setAttribute('aria-expanded', String(state.histOpen));
  $('#history-list').hidden = !state.histOpen;
  store.set('dw.histOpen', state.histOpen);
}

/* 基准对照 */
function benchTime(row, backend) {
  return row.backends?.[backend]?.median_ms ?? null;
}

function fastOf(row) {
  return fastestBackends(row)[0] || null;
}

function fastestBackends(row) {
  const times = BKEYS.map(backend => benchTime(row, backend)).filter(time => time != null);
  const fastest = Math.min(...times);
  return BKEYS.filter(backend => benchTime(row, backend) === fastest);
}

function benchSpread(row) {
  return timeSpread(BKEYS.map(backend => benchTime(row, backend)).filter(time => time != null));
}

async function loadBenchmark() {
  statusMessage('#bench-list', '正在加载耗时明细…');
  statusMessage('#bench-wins', '正在加载基准数据…');
  try {
    state.bench = await api('/api/benchmark');
    const results = state.bench.results || [];
    const cats = ['全部', ...new Set(results.map(row => row.category))];
    $('#bench-cat').innerHTML = cats.map(category => '<option value="' + esc(category) + '">' +
      (category === '全部' ? '全部分类' : esc(category)) + '</option>').join('');
    $('#bench-cat').value = state.benchCat;
    ['bench-cat', 'bench-sort', 'bench-scale', 'bench-export', 'bench-search'].forEach(id => {
      $('#' + id).disabled = !results.length;
    });
    const details = [
      state.bench.generated_at ? '基准日期 ' + String(state.bench.generated_at).slice(0, 10) : '',
      state.bench.previous_results ? '沿用上一快照 ' + state.bench.previous_results + ' 题的实测记录' : '',
      state.bench.warmups != null ? '预热 ' + state.bench.warmups + ' 次' : '',
      state.bench.repeats != null ? '每题测量 ' + state.bench.repeats + ' 次' : '',
    ].filter(Boolean);
    const checked = results.filter(row => typeof row.consistent === 'boolean');
    const consistent = checked.filter(row => row.consistent).length;
    const baseline = $('#bench-baseline');
    baseline.innerHTML = (details.length ? '<span>' + esc(details.join(' · ')) + '</span>' : '') +
      (checked.length ? '<span class="status ' + (consistent === checked.length ? 'pass-yes' : 'pass-no') + '">' +
        consistent + ' / ' + checked.length + ' 题结果一致</span>' : '');
    baseline.hidden = !details.length && !checked.length;
    renderBench();
  } catch {
    statusMessage('#bench-wins', '无法读取基准数据。', loadBenchmark);
    statusMessage('#bench-list', '基准明细不可用。', loadBenchmark);
  }
}

function renderBench() {
  const all = state.bench?.results || [];
  const winningSets = new Map(all.map(row => [row, fastestBackends(row)]));
  const wins = Object.fromEntries(BKEYS.map(backend => [
    backend, all.filter(row => winningSets.get(row).includes(backend)).length,
  ]));
  const lead = Math.max(...Object.values(wins));
  const leaders = BKEYS.filter(backend => wins[backend] === lead);
  const hasTies = [...winningSets.values()].some(winners => winners.length > 1);
  $('#bench-context').textContent = lead
    ? '在 ' + all.length + ' 道基准题中，' + leaders.map(backend => BACKENDS[backend]).join('、') +
      ' 最快的次数最多。点引擎筛选明细。' + (hasTies ? '并列最快分别计入。' : '')
    : '等待基准记录，可按最快引擎筛选明细。';
  $('#bench-wins').innerHTML = all.length ? BKEYS.map(backend => `
    <button type="button" class="win-filter${wins[backend] > 0 && wins[backend] === lead ? ' winner-lead' : ''}" data-winner="${backend}" aria-pressed="${backend === state.benchWinner}"
      aria-label="筛选 ${BACKENDS[backend]} 最快的查询，共 ${wins[backend]} 题">
      <span class="win-text"><span class="engine-key c-${backend}"></span>${BACKENDS[backend]}</span>
      <span class="win-count"><strong>${wins[backend]}</strong> 题最快</span>
      ${bar(wins[backend] / all.length * 100, backend)}
    </button>`).join('') : '<p class="empty">暂无基准记录。</p>';

  const keyword = state.benchSearch.trim().toLowerCase();
  const list = all.filter(row =>
    (state.benchCat === '全部' || row.category === state.benchCat) &&
    (!state.benchWinner || winningSets.get(row).includes(state.benchWinner)) &&
    (!keyword || [row.id, row.title, row.category].join(' ').toLowerCase().includes(keyword)));
  if (state.benchSort === 'gap') list.sort((a, b) => (benchSpread(b) ?? 0) - (benchSpread(a) ?? 0));
  else if (BKEYS.includes(state.benchSort)) list.sort((a, b) =>
    (benchTime(a, state.benchSort) ?? Infinity) - (benchTime(b, state.benchSort) ?? Infinity));
  else list.sort((a, b) => a.id.localeCompare(b.id, 'en', { numeric: true }));

  $('#bench-filter-state').textContent = [
    '显示 ' + list.length + ' / ' + all.length + ' 题',
    state.benchWinner ? BACKENDS[state.benchWinner] + ' 最快' : '',
  ].filter(Boolean).join(' · ');
  const filtered = keyword || state.benchWinner || state.benchCat !== '全部';
  $('#bench-clear').hidden = !filtered;
  $('#bench-scale-note').textContent = state.benchLog
    ? '对数刻度便于看清较短的耗时。点击题名可试查。'
    : '线性刻度下，柱长与耗时成比例。点击题名可试查。';
  if (!list.length) {
    statusMessage('#bench-list', all.length ? '没有匹配的查询。可缩短关键词或清除筛选。' : '暂无基准明细。');
    return;
  }

  const maxMs = Math.max(...all.flatMap(row => BKEYS.map(backend => benchTime(row, backend) ?? 0)), 1);
  const asPercent = ms => (state.benchLog ? Math.log1p(ms) / Math.log1p(maxMs) : ms / maxMs) * 100;
  $('#bench-list').innerHTML = `<div class="bench-table" role="table" aria-label="各查询耗时中位数">
    <div class="bench-row bench-row-head" role="row"><span role="columnheader">查询问题</span>
      ${BKEYS.map(backend => '<span role="columnheader"><span class="engine-key c-' + backend + '"></span>' + BACKENDS[backend] + '</span>').join('')}
      <span role="columnheader">最慢 ÷ 最快</span>
    </div>
    ${list.map(row => {
      const fastest = winningSets.get(row);
      const ratio = benchSpread(row);
      const title = /^Q\d{2}$/.test(row.id)
        ? '<a class="bench-query-link" href="#workbench/' + row.id + '" title="用默认条件试查此题">' + esc(row.title) + '</a>'
        : '<strong>' + esc(row.title) + '</strong>';
      return `<div class="bench-row" role="row">
        <div class="bench-question" role="rowheader"><span class="muted"><span class="qid">${esc(row.id)}</span> · ${esc(row.category)}</span>${title}</div>
        ${BKEYS.map(backend => {
          const time = benchTime(row, backend);
          const winner = fastest.includes(backend);
          return `<div class="bench-cell${winner ? ' is-fastest' : ''}" role="cell" aria-label="${BACKENDS[backend]} ${fmtMs(time)}${winner ? '，最快' : ''}">
            <span class="mobile-engine muted" aria-hidden="true">${BACKENDS[backend]}</span><strong>${fmtMs(time)}</strong>
            ${bar(time == null ? 0 : asPercent(time), backend)}${winner ? '<span class="fastest-label">最快</span>' : ''}</div>`;
        }).join('')}
        <span class="bench-ratio" role="cell"><span class="mobile-engine muted">最慢 ÷ 最快</span><strong>${fmtMultiple(ratio)}</strong></span>
      </div>`;
    }).join('')}
  </div>`;
}

function clearBenchmarkFilters() {
  state.benchSearch = '';
  state.benchCat = '全部';
  state.benchWinner = null;
  $('#bench-search').value = '';
  $('#bench-cat').value = state.benchCat;
  renderBench();
  $('#bench-search').focus();
}

function exportBench() {
  const cols = ['id', 'title', 'category', 'sqlite_ms', 'spark_ms', 'neo4j_ms', 'fastest', 'rows', 'consistent'];
  const rows = state.bench.results.map(row => ({
    id: row.id, title: row.title, category: row.category,
    sqlite_ms: benchTime(row, 'sqlite'), spark_ms: benchTime(row, 'spark'), neo4j_ms: benchTime(row, 'neo4j'),
    fastest: fastOf(row), rows: row.backends?.sqlite?.rows,
    consistent: row.consistent == null ? '' : row.consistent ? 'yes' : 'no',
  }));
  downloadCSV('benchmark_medians.csv', toCSV(cols, rows));
  toast('已导出基准明细 CSV');
}

/* 数据质量与溯源 */
async function loadGovernance() {
  const targets = {
    '#gov-quality': '质量报告',
    '#gov-catalog': '表目录',
    '#gov-lineage': '数据流程',
    '#prov-content': '溯源数据',
  };
  Object.entries(targets).forEach(([target, label]) => statusMessage(target, '正在加载' + label + '…'));
  let data;
  try {
    data = await api('/api/governance');
  } catch {
    Object.entries(targets).forEach(([target, label]) => statusMessage(target, label + '加载失败。', loadGovernance));
    return;
  }
  renderQuality(data.quality_report);
  renderCatalog(data.metadata_catalog);
  renderLineage(data.lineage);
  renderProvenance(data.provenance);
  const { subpage } = readRoute();
  if (subpage === 'prov/case') scrollToSection(SUBPAGES[subpage].heading, true);
}

function renderQuality(report) {
  if (!report) {
    statusMessage('#gov-quality', '暂无质量检查报告。');
    return;
  }
  const passed = report.checks_passed;
  const total = report.checks_total;
  const failed = report.checks_failed;
  const checks = report.checks || [];
  const rate = total > 0 && passed != null ? passed / total * 100 : null;
  const tone = failed > 0 ? 'attention' : rate === 100 ? 'affirmed' : 'neutral';
  const summary = failed > 0 ? fmtInt(failed) + ' 项检查未通过' : rate === 100
    ? '质量检查全部通过' : '质量检查概况';
  const dimensions = [...new Set(checks.map(check => check.dimension).filter(Boolean))];
  $('#gov-quality').innerHTML = `<div class="gov-report">
    <section class="finding finding-${tone}" aria-labelledby="quality-summary-title">
      <div class="finding-copy"><h2 id="quality-summary-title">${summary}</h2>
        <p>${report.generated_at ? '检查日期 ' + esc(report.generated_at.slice(0, 10)) + ' · ' : ''}
          核对评论、电影和影人的完整性、唯一性及关联。</p></div>
      <div class="finding-value"><strong>${fmtInt(passed)} <span>/ ${fmtInt(total)}</span></strong><span>通过 / 检查总数</span>
        ${rate == null ? '' : bar(rate)}</div>
    </section>
    <section class="panel quality-table">
      <header class="panel-head table-heading"><div><h2>检查明细</h2><p id="quality-count" aria-live="polite"></p></div>
        <div class="table-tools">
          <select class="sel" id="quality-dimension" aria-label="检查维度"><option value="">全部维度</option>
            ${dimensions.map(dimension => '<option>' + esc(dimension) + '</option>').join('')}
          </select>
          <button type="button" id="quality-failed" class="ghost-btn" aria-pressed="false">仅看未通过</button>
        </div>
      </header>
      <div id="quality-details"></div>
    </section>
  </div>`;
  const failureFilter = $('#quality-failed');
  const dimensionFilter = $('#quality-dimension');
  function filterChecks() {
    const onlyFailed = failureFilter.getAttribute('aria-pressed') === 'true';
    const shown = checks.filter(check => (!onlyFailed || check.passed === false) &&
      (!dimensionFilter.value || check.dimension === dimensionFilter.value));
    $('#quality-count').textContent = '显示 ' + shown.length + ' / ' + checks.length + ' 项';
    if (!shown.length) {
      statusMessage('#quality-details', !checks.length ? '暂无检查明细。' :
        onlyFailed ? '这个范围内没有未通过的检查。' : '这个维度暂无检查记录。');
      return;
    }
    $('#quality-details').innerHTML = `<div class="tblwrap" tabindex="0" aria-label="可滚动的质量检查明细">
      <table role="table" aria-label="质量检查明细"><thead role="rowgroup"><tr role="row">
        <th scope="col">编号</th><th scope="col">检查项</th><th scope="col">维度</th><th scope="col">检查规则</th>
        <th scope="col" class="num">实际结果</th><th scope="col">状态</th></tr></thead>
      <tbody role="rowgroup">${shown.map(check => `<tr role="row">
        <td role="cell" class="quality-id"><code>${esc(check.id)}</code></td>
        <th scope="row" role="rowheader" class="quality-name">${esc(check.name)}</th>
        <td role="cell" class="quality-dimension">${esc(check.dimension)}</td>
        <td role="cell" class="quality-rule"><span class="mobile-label">规则</span>${esc(check.rule)}</td>
        <td role="cell" class="num quality-value"><span class="mobile-label">实际结果</span>${typeof check.actual === 'number' ? fmtNumCell(check.actual) : esc(check.actual ?? missing)}</td>
        <td role="cell" class="quality-status"><span class="status ${check.passed == null ? '' : check.passed ? 'pass-yes' : 'pass-no'}">${check.passed == null ? missing : check.passed ? '通过' : '未通过'}</span></td>
      </tr>`).join('')}</tbody></table>
    </div>`;
  }
  dimensionFilter.onchange = filterChecks;
  failureFilter.onclick = () => {
    failureFilter.setAttribute('aria-pressed', String(failureFilter.getAttribute('aria-pressed') !== 'true'));
    filterChecks();
  };
  filterChecks();
}

const TABLE_GRAIN = {
  dim_movie: '一部电影作品', dim_person: '一位影人', dim_genre: '一种电影类型',
  dim_product: '一个亚马逊商品', dim_date: '一个自然日', bridge_movie_genre: '一组电影与类型',
  bridge_movie_person: '一组电影、影人与角色', bridge_product_movie: '一组商品与电影', fact_review: '一条评论',
};

function renderCatalog(catalog) {
  if (!catalog?.length) {
    statusMessage('#gov-catalog', '暂无数据表记录。');
    return;
  }
  $('#gov-catalog').innerHTML = `<section class="panel catalog-table">
    <header class="panel-head table-heading"><div><h2>仓库表目录</h2><p id="catalog-count" aria-live="polite"></p></div>
      <label class="q-search-box"><svg class="icon" aria-hidden="true"><use href="#icon-search"></use></svg>
        <input id="catalog-search" type="search" aria-label="搜索数据表" placeholder="按表名或内容找表">
      </label>
    </header><div id="catalog-list"></div>
  </section>`;
  const search = $('#catalog-search');
  function filterCatalog() {
    const keyword = search.value.trim().toLowerCase();
    const shown = catalog.filter(table => !keyword ||
      [table.table, table.layer, table.description, table.grain, TABLE_GRAIN[table.table]].join(' ').toLowerCase().includes(keyword));
    $('#catalog-count').textContent = '显示 ' + shown.length + ' / ' + catalog.length + ' 张表';
    if (!shown.length) {
      statusMessage('#catalog-list', '没有匹配的数据表。试试搜索「评论」「电影」或表名。');
      return;
    }
    $('#catalog-list').innerHTML = `<div class="tblwrap" tabindex="0" aria-label="可滚动的表目录">
      <table role="table"><thead role="rowgroup"><tr role="row"><th scope="col">表名</th><th scope="col">每行代表什么</th>
      <th scope="col">主要内容</th><th scope="col" class="num">数据行数</th></tr></thead>
      <tbody role="rowgroup">${shown.map(table => `<tr role="row">
        <th scope="row" role="rowheader" class="catalog-name"><code>${esc(table.table)}</code><span class="tag">${esc(table.layer)}</span></th>
        <td role="cell" class="catalog-grain"><span class="mobile-label">每行代表</span>${esc(TABLE_GRAIN[table.table] || table.grain || missing)}</td>
        <td role="cell" class="catalog-desc">${esc(table.description)}</td>
        <td role="cell" class="num catalog-rows">${fmtInt(table.rows)}<span class="mobile-label"> 行</span></td>
      </tr>`).join('')}</tbody></table>
    </div>`;
  }
  search.oninput = filterCatalog;
  filterCatalog();
}

function renderLineage(lineage) {
  if (!lineage?.nodes?.length) {
    statusMessage('#gov-lineage', '暂无上下游数据记录。');
    return;
  }
  const stages = [
    ['采集原始资料', ['ODS', 'EXT'], '原始评论、商品记录和补充数据。'],
    ['整理电影与影人', ['DWD'], '将作品、影人、商品整理成可相互关联的表。'],
    ['写入三种存储', ['DWS', 'DWD/DWS'], '关系表承载评论，文件和图结构供不同引擎查询。'],
    ['提供查询与展示', ['ADS'], '使用整理后的数据执行查询并在工作台展示。'],
  ];
  const otherTypes = [...new Set(lineage.nodes.map(node => node.type))].filter(type =>
    !stages.some(([, types]) => types.includes(type)));
  if (otherTypes.length) stages.push(['其他层级', otherTypes, '其他数据处理环节。']);
  $('#gov-lineage').innerHTML = `<section class="panel lineage-panel">
    <header class="panel-head"><div><h2>数据如何走到工作台</h2><p>展开某个环节，查看相关对象和它们的直接来源。</p></div></header>
    <div class="lin-grid">${stages.map(([label, types, detail], index) => {
      const nodes = lineage.nodes.filter(node => types.includes(node.type));
      return `<details class="lin-stage"${index === 0 ? ' open' : ''}>
        <summary><span class="lin-step" aria-hidden="true">${index + 1}</span><span><strong>${label}</strong><small>${detail}</small></span>
          <span class="tag">${nodes.length} 个对象</span></summary>
        <div class="lin-items">${nodes.map(node => `<div class="lin-card">
        <span class="lin-card-title"><b><code>${esc(node.id)}</code></b><span class="tag">${esc(node.type)}</span></span><div>${esc(node.desc)}</div>
        ${(lineage.edges || []).filter(edge => edge[1] === node.id)
          .map(edge => '<div class="lin-src">来自 ' + esc(edge[0]) + '（' + esc(edge[2]) + '）</div>').join('')}
      </div>`).join('') || '<p class="muted">暂无数据对象</p>'}</div></details>`;
    }).join('')}</div>
  </section>`;
}

const PROV_NAMES = {
  uncertain: '待确认', movie: '电影', series: '剧集',
  non_movie: '其他非电影', collection: '合集', concert_other: '演唱会及其他',
};

function renderProvenance(provenance) {
  if (!provenance) {
    statusMessage('#prov-content', '暂无可用的溯源数据。');
    return;
  }
  const nonMovie = provenance.non_movie;
  const counts = nonMovie?.classification_counts || {};
  const parts = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  const total = parts.reduce((sum, [, count]) => sum + count, 0);
  const pending = counts.uncertain;
  const percent = count => total ? (count / total * 100).toFixed(2) + '%' : missing;
  const summary = total && pending != null ? `<section class="finding finding-evidence" aria-labelledby="prov-key-title">
      <div class="finding-copy"><h2 id="prov-key-title">${pending > 0 ? '待确认的商品暂不计入电影' : '当前没有待确认商品'}</h2>
        <p>商品分类要有足够证据。剧集、合集等明确的非电影商品也单独统计。</p></div>
      <div class="finding-value"><strong>${percent(pending)}</strong><span>待确认商品占比 · 共 ${fmtInt(total)} 件</span></div>
    </section>` : '';
  const classification = parts.length ? `
    <section class="panel prov-panel">
      <header class="panel-head"><div><h2>商品分类分布</h2><p>占比分母包含所有已分类和待确认商品。</p></div></header>
      <div class="prov-bars">${parts.map(([key, count]) => {
        const width = total ? count / total * 100 : 0;
        const emphasis = key === 'uncertain' ? ' pending' : key === 'movie' ? ' film' : '';
        return `<div class="prov-bar${emphasis}"><span>${esc(PROV_NAMES[key] || key)}</span>${bar(width)}
          <strong class="num">${fmtInt(count)}</strong><span class="muted num">${percent(count)}</span>
        </div>`;
      }).join('')}</div>
    </section>` : '<div class="panel"><p class="empty">暂无商品分类明细。</p></div>';
  const highlights = `<section class="panel prov-panel prov-scope" aria-labelledby="prov-scope-title">
    <h2 id="prov-scope-title">明确为非电影的商品</h2>
    <p>汇总剧集、合集、演唱会及其他明确非电影的类别，不含待确认项。</p>
    ${metricMarkup([
      { label: '非电影商品', value: fmtInt(nonMovie?.explicit_non_movie_products) },
      { label: '相关评论', value: fmtInt(nonMovie?.explicit_non_movie_reviews) },
    ])}
  </section>`;
  const hp = provenance.harry_potter;
  const example = hp ? `<section class="panel prov-panel">
    <header class="panel-head"><div><h2 id="prov-case-title" tabindex="-1">看一个真实的匹配案例</h2><p>哈利·波特系列。下方以本项目确认的商品与电影关联记录为准。</p></div>
      <a class="text-link" href="#workbench/Q02">试查这些电影 <svg class="icon" aria-hidden="true"><use href="#icon-arrow"></use></svg></a>
    </header>
    <div class="hp-path" aria-label="关联链路">
      <span><b>${fmtInt(hp.product_count)}</b> 个已匹配商品</span>
      <span><b>${fmtInt(hp.movie_count)}</b> 部关联电影</span>
      <span><b>${fmtInt(hp.reviews)}</b> 条 SNAP 原始评论行</span>
      ${hp.exact_review_grain ? `<span><b>${fmtInt(hp.exact_review_grain.distinct_film_reviewer_time_score_summary_text)}</b> 组完全相同评论归并后</span>` : ''}
    </div>
    <div class="hp-flex">
      <ol class="timeline">${(hp.movies || []).map(movie => `<li class="tl-item">
        <span class="tl-year">${esc(movie.release_year ?? missing)}</span><strong>${esc(movie.title)}</strong><span class="tl-id">${esc(movie.movie_id)}</span>
      </li>`).join('') || '<li class="empty">暂无影片映射明细。</li>'}</ol>
      <div class="hp-note"><h3>映射证据</h3>
        <p>商品和电影的对应关系可用原始网页、IMDb 编号和匹配证据核对。</p>
        <dl class="evidence-values">
          <div><dt>商品元数据</dt><dd>${fmtInt(hp.metadata_product_rows)} 行</dd></div>
          <div><dt>标题含「哈利波特」的网页快照</dt><dd>${fmtInt(hp.page_snapshots_with_hp_title?.length)} 条</dd></div>
          <div><dt>可关联到已匹配商品的网页快照</dt><dd>${fmtInt(hp.page_snapshots_for_mapped_products)} 条</dd></div>
          ${hp.first_film_page_evidence ? `
            <div><dt>《魔法石》候选网页</dt><dd>${fmtInt(hp.first_film_page_evidence.candidate_page_count)} 个</dd></div>
            <div><dt>《魔法石》已确认归并网页</dt><dd>${fmtInt(hp.first_film_page_evidence.confirmed_merged_page_count)} 个</dd></div>
          ` : ''}
        </dl>
        ${hp.products?.length ? `<details class="evidence-products">
          <summary>核对商品编号（ASIN）</summary>
          <ul>${hp.products.map(product => '<li><code>' + esc(product) + '</code></li>').join('')}</ul>
        </details>` : ''}
      </div>
    </div>
  </section>` : '<section class="panel prov-panel"><h2 id="prov-case-title" tabindex="-1">匹配案例</h2><p class="empty">暂无商品与电影映射示例。</p></section>';
  $('#prov-content').innerHTML = summary + '<div class="prov-summary">' + classification + highlights + '</div>' + example;
}

/* 导出 */
function toCSV(cols, rows) {
  const escapeCell = value => {
    const text = String(value ?? '');
    return /[",\n\r]/.test(text) ? '"' + text.replace(/"/g, '""') + '"' : text;
  };
  return '\ufeff' + [cols, ...rows.map(row => cols.map(col => row[col]))]
    .map(row => row.map(escapeCell).join(',')).join('\r\n');
}

function downloadCSV(name, text) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([text], { type: 'text/csv;charset=utf-8' }));
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 2000);
}

async function loadEvidence(event) {
  event.preventDefault();
  const kind = $('#evidence-type').value;
  const value = $('#evidence-id').value.trim();
  const target = $('#evidence-result');
  if (!value) return;
  statusMessage('#evidence-result', '正在查找证据…');
  try {
    const result = await api('/api/evidence/' + kind + '/' + encodeURIComponent(value));
    if (kind === 'product') {
      const { product, decision } = result;
      const category = PROV_NAMES[product.classification] || product.classification;
      target.innerHTML = '<p><strong>' + esc(product.product_id) + ' · ' + esc(category) + '</strong>' +
        (product.title ? '<br>' + esc(product.title) : '') + '</p>';
      if (decision) {
        target.insertAdjacentHTML('beforeend', '<p>SNAP 评论 ' + fmtInt(decision.reviews) +
          ' 条，关联电影 ' + fmtInt(decision.film_reviews) + ' 条。</p>' +
          '<details><summary>查看规则、来源和匹配依据</summary><pre class="evidence-text">' +
          esc(JSON.stringify(decision, null, 2)) + '</pre></details>');
      }
      const buttons = result.sample_reviews.map(id =>
        '<button type="button" class="ghost-btn" data-evidence-review="' + esc(id) + '">' + esc(id) + '</button>');
      target.insertAdjacentHTML('beforeend', '<p>评论示例</p><div class="params">' + buttons.join('') + '</div>');
    } else {
      target.innerHTML = '<p><strong>' + esc(result.summary || '原始评论') + '</strong></p>' +
        '<p>用户 ' + esc(result.profile_name || result.reviewer_id || '未提供') + ' · 评分 ' + esc(result.score) +
        ' · 有用票 ' + esc(result.helpfulness_raw || '未提供') + ' · ' + esc(result.review_time_utc) + '</p>' +
        '<p class="evidence-text">' + esc(result.review_text || '') + '</p>' +
        '<p>SNAP 记录序号 ' + fmtInt(result.record_number) + '，第 ' +
        fmtInt(result.raw_start_line) + '–' + fmtInt(result.raw_end_line) + ' 行。</p>' +
        '<details><summary>查看源文件校验值和位置</summary><p class="evidence-text">' +
        esc(result.source_url) + '<br>' + esc(result.source_sha256) + '<br>字节范围 ' +
        fmtInt(result.raw_start_offset) + '–' + fmtInt(result.raw_end_offset) + '</p></details>';
    }
  } catch (error) {
    statusMessage('#evidence-result', error.message);
  }
}

function init() {
  const urlTheme = new URLSearchParams(location.search).get('theme');
  applyTheme(['dark', 'light'].includes(urlTheme) ? urlTheme : store.get('dw.theme', 'light'));
  $('#theme-btn').onclick = () => applyTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
  $('#nav-toggle').onclick = toggleSidebar;
  $('#sidebar-close').onclick = () => closeSidebar(true);
  $('#sidebar-mask').onclick = () => closeSidebar(true);
  compactNav.addEventListener('change', () => closeSidebar());
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && $('#sidebar').classList.contains('open')) closeSidebar(true);
  });
  $$('#sidebar a').forEach(link => {
    link.addEventListener('click', event => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      if (location.hash === link.hash) {
        event.preventDefault();
        applyRoute(true);
      }
    });
  });

  $('#q-list-toggle').onclick = () => {
    state.pickerOpen = !state.pickerOpen;
    syncPicker();
    if (state.pickerOpen) $('#q-search').focus();
  };
  $('#q-search').oninput = () => { if (state.queries.length) renderQueryList(); };
  $('#q-search').onkeydown = event => {
    if (event.key === 'Enter' && !event.isComposing) $('.q-choice')?.click();
  };
  $('#q-cats').onchange = event => {
    state.cat = event.target.value;
    renderQueryList();
  };
  $('#fav-chip').onclick = event => {
    state.favOnly = !state.favOnly;
    event.currentTarget.setAttribute('aria-pressed', String(state.favOnly));
    if (state.queries.length) renderQueryList();
  };
  $('#q-list').onclick = event => {
    if (event.target.closest('#q-clear')) {
      resetQueryFilters();
      renderQueryList();
      $('#q-search').focus();
      return;
    }
    const row = event.target.closest('.q-item');
    if (!row) return;
    const id = row.dataset.id;
    if (event.target.closest('.star')) {
      if (state.fav.has(id)) state.fav.delete(id);
      else state.fav.add(id);
      store.set('dw.fav', [...state.fav]);
      renderQueryList();
      const updated = $$('.q-item').find(item => item.dataset.id === id);
      (updated?.querySelector('.star') || $('#fav-chip')).focus();
    } else if (event.target.closest('.q-choice')) {
      selectQuery(id, { fromPicker: true });
    }
  };
  $('#q-params').onkeydown = event => {
    if (event.key === 'Enter' && !event.isComposing) runQuery();
  };
  $('#run-btn').onclick = runQuery;
  $('#evidence-form').onsubmit = loadEvidence;
  $('#evidence-result').onclick = event => {
    const button = event.target.closest('[data-evidence-review]');
    if (!button) return;
    $('#evidence-type').value = 'review';
    $('#evidence-id').value = button.dataset.evidenceReview;
    $('#evidence-form').requestSubmit();
  };
  $('#result-jump').onclick = () => {
    const title = state.result && Object.values(state.result.backends).some(result => result.ok)
      ? $('#timing-title') : $('#result-title');
    title?.focus({ preventScroll: true });
    title?.scrollIntoView({ block: 'start' });
  };
  $('#reset-backends').onclick = () => {
    $$('#backend-picks input').forEach(input => { input.checked = true; });
  };
  $('#hist-toggle').onclick = () => {
    state.histOpen = !state.histOpen;
    applyHistFold();
  };
  applyHistFold();

  $('#bench-search').oninput = event => { state.benchSearch = event.target.value; renderBench(); };
  $('#bench-clear').onclick = clearBenchmarkFilters;
  $('#bench-cat').onchange = event => { state.benchCat = event.target.value; renderBench(); };
  $('#bench-sort').onchange = event => { state.benchSort = event.target.value; renderBench(); };
  $('#bench-scale').onclick = event => {
    state.benchLog = !state.benchLog;
    event.currentTarget.textContent = state.benchLog ? '对数刻度' : '线性刻度';
    event.currentTarget.setAttribute('aria-pressed', String(state.benchLog));
    renderBench();
  };
  $('#bench-export').onclick = exportBench;
  $('#bench-wins').onclick = event => {
    const button = event.target.closest('.win-filter');
    if (!button) return;
    const winner = button.dataset.winner;
    state.benchWinner = state.benchWinner === winner ? null : winner;
    renderBench();
    $('#bench-wins [data-winner="' + winner + '"]').focus();
  };
  applyRoute();
  window.addEventListener('hashchange', () => applyRoute(true));
  loadOverview();
  loadQueries().then(loadHistory);
  loadBenchmark();
  loadGovernance();
}

init();
