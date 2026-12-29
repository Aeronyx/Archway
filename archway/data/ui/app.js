'use strict';
/* Archway launcher page. No framework and no build step: the page asks the local
   Archway process for its state, listens for changes, and redraws the part that changed.
   Names, chat and item text come from other players, so they are only ever put on the
   page as text, never as markup. */

// ---------------------------------------------------------------- window
const query = new URLSearchParams(location.search);

// An app window opens at whatever size the browser picks, and the browser does not remember
// it. So the page does: it puts the window back where the player left it, or gives it a
// fitting size the first time. Archway says in the address when it opened the page as its own
// window; an ordinary browser tab is left alone.
const PLACE_KEY = 'archway-window';
if (query.get('app')) sessionStorage.setItem('archway-app', '1');
const appWindow = sessionStorage.getItem('archway-app') === '1';

let placing = appWindow;              // true until the window is where it should be

function near(a, b) {
  return a && b && ['w', 'h', 'x', 'y'].every((key) => Math.abs(a[key] - b[key]) <= 4);
}

function whereNow() {
  return { w: window.outerWidth, h: window.outerHeight, x: window.screenX, y: window.screenY };
}

function savedPlace() {
  try {
    const saved = JSON.parse(localStorage.getItem(PLACE_KEY));
    const usable = saved && [saved.w, saved.h, saved.x, saved.y].every(Number.isFinite) && saved.w >= 480 && saved.h >= 320;
    return usable ? saved : null;
  } catch (error) {
    return null;
  }
}

function placeWindow() {
  if (!appWindow) return;
  const width = 980;
  const height = 660;
  const target = savedPlace() || { w: width, h: height,
    x: Math.max(0, Math.round((screen.availWidth - width) / 2)), y: Math.max(0, Math.round((screen.availHeight - height) / 2)) };
  // A request made while the browser is still showing the window can be lost, so ask until it took.
  let tries = 0;
  const apply = () => {
    if (near(whereNow(), target) || tries >= 8) { placing = false; return; }
    tries += 1;
    try { window.resizeTo(target.w, target.h); window.moveTo(target.x, target.y); } catch (error) { placing = false; return; }
    setTimeout(apply, 250);
  };
  apply();
}

function rememberPlace() {
  if (!appWindow || placing) return;
  const now = whereNow();
  if (near(now, savedPlace())) return;          // rounding only: keep what is saved, or it would creep
  try { localStorage.setItem(PLACE_KEY, JSON.stringify(now)); } catch (error) { /* the default size is used next time */ }
}
placeWindow();
let placeTimer = 0;
window.addEventListener('resize', () => { clearTimeout(placeTimer); placeTimer = setTimeout(rememberPlace, 400); });
window.addEventListener('pagehide', rememberPlace);

// ---------------------------------------------------------------- plumbing
const token = query.get('t') || sessionStorage.getItem('archway-token') || '';
if (query.get('t')) {
  sessionStorage.setItem('archway-token', token);
  history.replaceState(null, '', '/');
}

const S = {
  state: null, page: 'game', game: '', tabs: { game: 'overview', everyone: 'log' }, limit: 300, entries: [], unread: 0, feedFilter: 'all', showFound: false,
  busy: {}, dirty: {}, players: null, picked: new Set(), playersAsked: false,
  hintSlot: '', saySlot: '', itemNames: {}, rawConfig: null, allHistory: false,
  checks: null, checksShow: 'left', checksFind: '', areas: new Set(),
  log: null, logWho: '', logSide: 'all', logFind: '', logNew: false, menuAnchor: null, roomNote: null, feedState: '',
};
const $ = (id) => document.getElementById(id);

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  let value;
  for (const [key, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (key === 'class') el.className = v;
    else if (key === 'value') value = v;
    else if (key.startsWith('on')) el.addEventListener(key.slice(2), v);
    else if (['checked', 'disabled', 'hidden', 'selected'].includes(key)) el[key] = true;
    else el.setAttribute(key, v === true ? '' : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  if (value !== undefined) el.value = value;
  return el;
}

// Replace an element's content; like h(), it skips empty values and takes nested lists.
function fill(el, ...kids) {
  el.replaceChildren(...kids.flat(Infinity).filter((kid) => kid !== null && kid !== undefined && kid !== false));
  return el;
}

async function api(method, path, body) {
  const options = { method, headers: { 'X-Archway-Token': token } };
  if (method !== 'GET') {
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(body || {});
  }
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(data.error || `Request failed (${response.status})`);
    error.code = data.code || '';
    throw error;
  }
  return data;
}

// One line at the bottom of the window carries every message.
let statusTimer = 0;
function say(text, bad) {
  const bar = $('status');
  bar.textContent = text || '';
  bar.className = bad ? 'bad' : '';
  clearTimeout(statusTimer);
  if (text) statusTimer = setTimeout(() => { bar.textContent = ''; bar.className = ''; }, bad ? 15000 : 6000);
}

async function attempt(work, done) {
  try {
    const result = await work();
    if (done) say(done);
    return result;
  } catch (error) {
    say(error.message, true);
    return null;
  }
}

const typing = (root) => root.contains(document.activeElement) &&
  ['INPUT', 'SELECT', 'TEXTAREA'].includes(document.activeElement.tagName);

// Redraw a page unless the player is in the middle of typing on it; then redraw when they leave the field.
function draw(name, render) {
  const page = $('page-' + name);
  if (typing(page) || (name === 'game' && !$('menu').hidden)) { S.dirty[name] = render; return null; }
  delete S.dirty[name];
  return page;
}
document.addEventListener('focusout', () => setTimeout(() => {
  for (const render of Object.values(S.dirty)) render();
}, 80));

function mySlots() {
  const names = [];
  for (const game of S.state.games) if (!names.includes(game.slot)) names.push(game.slot);
  return names;
}

function closeDialog() { $('dialog').close(); }

// ---------------------------------------------------------------- menu
function closeMenu() {
  $('menu').hidden = true;
  S.menuAnchor = null;
  if (S.dirty.game) S.dirty.game();
}

function openMenu(anchor, items) {
  const menu = $('menu');
  if (S.menuAnchor === anchor) { closeMenu(); return; }
  fill(menu, items.filter(Boolean).map(([label, action]) =>
    h('button', { type: 'button', role: 'menuitem', onclick: () => { closeMenu(); action(); } }, label)));
  menu.hidden = false;
  S.menuAnchor = anchor;
  const box = anchor.getBoundingClientRect();
  const below = box.bottom + 2 + menu.offsetHeight <= innerHeight;
  menu.style.top = `${below ? box.bottom + 2 : box.top - 2 - menu.offsetHeight}px`;
  menu.style.left = `${Math.max(4, box.right - menu.offsetWidth)}px`;
}
document.addEventListener('mousedown', (event) => {
  if (!$('menu').hidden && !$('menu').contains(event.target) && !(S.menuAnchor && S.menuAnchor.contains(event.target))) closeMenu();
});
document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && !$('menu').hidden) closeMenu(); });

// ---------------------------------------------------------------- live updates
let streamFailures = 0;
function listen() {
  const stream = new EventSource('/api/events?t=' + encodeURIComponent(token));
  stream.onmessage = (event) => {
    streamFailures = 0;
    $('stopped').hidden = true;
    handle(JSON.parse(event.data));
  };
  stream.onerror = () => {
    streamFailures += 1;
    if (streamFailures < 3) return;
    window.close();                     // Archway is gone: its window goes with it, where the browser allows
    $('stopped').hidden = false;
  };
}

function handle(message) {
  const st = S.state;
  if (message.type === 'hello') {
    if (S.state && S.state.room.id !== message.state.room.id) {      // another room: nothing carries over
      Object.assign(S, { game: '', players: null, picked: new Set(), playersAsked: false, unread: 0, hintSlot: '', saySlot: '', itemNames: {}, checks: null, log: null, logWho: '', logFind: '', logNew: false });
    }
    S.state = message.state;
    S.entries = message.state.entries || [];
    S.allHistory = false;
    renderRoom();
    show(S.page);
    if (!viewing('log')) loadLog();
    return;
  }
  if (!st) return;
  switch (message.type) {
    case 'room': st.room = message.room; st.rooms = message.rooms; renderRoom(); if (['add', 'game'].includes(S.page)) renderPage(); break;
    case 'games':
      st.games = message.games; st.rooms = message.rooms;
      if (S.page === 'game' && !st.games.length) show('add'); else renderNews();
      break;
    case 'devices': st.devices = message.devices; break;
    case 'launch': {
      const game = st.games.find((g) => g.id === message.game);
      if (game) {
        game.starting = message.text;
        if (message.text) say(`${game.name}: ${message.text}`);
        renderNews();
      }
      break;
    }
    case 'feed': {
      st.feed = message.feed;
      const failed = st.feed.slots.find((slot) => slot.error);
      if (st.feed.state === 'failed' && S.feedState !== 'failed') say(`Feed: ${failed ? failed.error : 'no answer'}`, true);
      S.feedState = st.feed.state;
      if (viewing('chat') || viewing('hints')) renderPage();
      break;
    }
    case 'feed_entry':
      S.entries.push(message.entry);
      if (S.entries.length > 400 && !S.allHistory) S.entries.shift();
      addEntry(message.entry);
      break;
    case 'site': st.site = message.site; loadLog(); break;
    case 'progress':
      st.progress = message.progress;
      renderNews();
      if (S.page === 'game' && viewing('checks') && message.slot === currentGame().slot) loadChecks();
      break;
    case 'hints': st.hints = message.hints; renderNews(); break;
    case 'items': st.items = message.items; if (viewing('chat') && S.feedFilter === 'received') renderPage(); break;
    case 'settings': st.settings = message.settings; if (S.page === 'settings') renderPage(); break;
    case 'toast': say(message.text, message.level !== 'info'); break;
    default: break;
  }
}

// ---------------------------------------------------------------- pages
// A game has a page of its own, with everything about that slot. Everyone is the whole room.
const PAGES = ['game', 'add', 'everyone', 'yamls', 'settings'];

function currentGame() {
  const { games } = S.state;
  return games.find((game) => game.id === S.game) || games[0] || null;
}

const viewing = (tab) => ['game', 'everyone'].includes(S.page) && S.tabs[S.page] === tab;

function show(page, options) {
  if (page === 'game' && !S.state.games.length) page = 'add';
  Object.assign(S, { page, limit: 300 });
  if (options && options.game) S.game = options.game;
  if (options && options.tab) S.tabs[page] = options.tab;
  closeMenu();
  for (const name of PAGES) $('page-' + name).hidden = name !== page;
  if (viewing('chat')) S.unread = 0;
  if (page === 'yamls' && !Y.edit) loadYamls();
  renderNews();
  loadPage();
}

// What a page needs beyond the state Archway pushes.
function loadPage() {
  if (viewing('checks')) openChecks();
  if (viewing('log')) openLog();
}

function renderPage() {
  const render = { game: renderGame, add: renderAdd, everyone: renderEveryone, settings: renderSettings }[S.page];
  if (render) render();
}

function renderNews() { renderSide(); renderPage(); }

// Redraw a page, leaving its list where the player had scrolled it as long as it is still the same list.
function refill(page, key, ...kids) {
  const before = page.querySelector('.scroll');
  const top = before && before.dataset.key === key ? before.scrollTop : 0;
  fill(page, ...kids);
  const after = page.querySelector('.scroll');
  if (after) { after.dataset.key = key; after.scrollTop = top; }
}

function tabBar(page, tabs, ...rest) {
  return h('div', { class: 'tabs' }, h('nav', { 'aria-label': 'Views' }, tabs.map(([id, label, count]) => h('button', { type: 'button', class: S.tabs[page] === id ? 'on' : '',
    'aria-current': S.tabs[page] === id ? 'page' : null, onclick: () => show(page, { tab: id }) }, label, count ? h('span', { class: 'count' }, count) : null))), h('span', { class: 'grow' }), rest);
}

// ---------------------------------------------------------------- pictures
// An <img> is kept and moved, not made anew: a redraw then neither flickers nor asks for it again.
const pictures = new Map();

function picture(game, kind, place) {
  const mark = game.art[kind];
  if (!mark) return null;
  const key = `${place}|${kind}|${game.id}`;
  let img = pictures.get(key);
  if (!img || img.dataset.mark !== mark) {
    img = h('img', { src: `/api/games/${game.id}/art/${kind}?t=${encodeURIComponent(token)}&v=${mark}`, alt: '', 'data-mark': mark, draggable: 'false' });
    pictures.set(key, img);
  }
  return img;
}

function initials(name) {
  const words = name.replace(/^the /i, '').split(/[^\p{L}\p{N}]+/u).filter(Boolean);
  return (words.length > 1 ? words[0][0] + words[1][0] : (words[0] || '?').slice(0, 2)).toUpperCase();
}

function ownColour(name, light) {
  let hue = 0;
  for (const letter of name) hue = (hue * 31 + letter.charCodeAt(0)) % 360;
  return `hsl(${hue} 34% ${light}%)`;
}

function tile(game, place) {
  const img = picture(game, 'cover', place);
  const el = h('span', { class: `tile ${place}`, 'aria-hidden': 'true' }, img || initials(game.name));
  if (!img) el.style.background = ownColour(game.name, 34);
  return el;
}

async function choosePicture(game) {
  const picked = await attempt(() => api('POST', '/api/pick', { kind: 'file', title: `Picture for ${game.name}`, start: '', pattern: '*.png;*.jpg;*.jpeg;*.webp;*.gif' }));
  if (picked && picked.path) attempt(() => api('POST', `/api/games/${game.id}/art`, { path: picked.path }), 'Picture changed');
}

// ---------------------------------------------------------------- side
// Not an obstacle to playing: the game is simply started from somewhere else than here.
function startsElsewhere(game) {
  return game.problems.length > 0 && game.connects_in_game && !!game.setup && game.setup.done === game.setup.total;
}

const AVOID = 20;
const waitingOn = (slot) => allHints().filter((hint) => hint.finding_name === slot && hint.receiving_name !== slot && !hint.found && hint.status !== AVOID);

function sideLine(game) {
  if (S.busy[game.id] || game.starting) return ['Starting\u2026', ''];
  if (game.running) return ['Running', 'good'];
  if (game.fetching) return ['Getting file\u2026', ''];
  if (game.problems.length && !startsElsewhere(game)) return ['Needs setup', 'warn'];
  const waiting = waitingOn(game.slot).length;
  if (waiting) return [`${waiting} wanted from you`, 'accent'];
  const known = S.state.progress[game.slot];
  return known ? [`${known.total - known.found} checks left`, ''] : [game.slot, ''];
}

function renderSide() {
  const st = S.state;
  const game = currentGame();
  const item = (page, on, attrs, ...kids) => h('button', { type: 'button', class: 'item' + (on ? ' on' : ''), 'aria-current': on ? 'page' : null,
    onclick: () => show(page, attrs) }, kids);
  const fresh = st.site.new || S.unread;
  fill($('nav'),
    item('everyone', S.page === 'everyone', null, h('span', { class: 'grow' }, 'Everyone'), fresh ? h('span', { class: 'count' }, fresh > 99 ? '99+' : fresh) : null),
    h('div', { class: 'heading' }, 'My games'),
    st.games.map((other) => {
      const [text, colour] = sideLine(other);
      return item('game', S.page === 'game' && other === game, { game: other.id }, tile(other, 'small'),
        h('span', { class: 'who' }, h('span', { class: 'name' }, other.name), h('span', { class: `line2 ${colour}` }, text)));
    }),
    item('add', S.page === 'add', null, h('span', { class: 'tile small empty', 'aria-hidden': 'true' }, '+'), h('span', { class: 'who' }, 'Add a game')),
    h('span', { class: 'grow' }),
    item('yamls', S.page === 'yamls', null, 'Yamls'),
    item('settings', S.page === 'settings', null, 'Settings'));
}

// ---------------------------------------------------------------- a game
const GAME_VIEWS = { overview: overview, checks: checksView, hints: hintsView, log: logView };

function renderGame() {
  const page = draw('game', renderGame);
  if (!page) return;
  if (S.page !== 'game') return;
  const game = currentGame();
  if (!game) { show('add'); return; }
  const known = S.state.progress[game.slot];
  const hints = allHints().filter((hint) => !hint.found && [hint.receiving_name, hint.finding_name].includes(game.slot)).length;
  const web = S.state.site.slots[game.slot];
  refill(page, `${game.id}|${S.tabs.game}`, gameHead(game),
    tabBar('game', [['overview', 'Overview'], ['checks', 'Checks left', known ? known.total - known.found : 0], ['hints', 'Hints', hints], ['log', 'Log']],
      trackerOption(game), controllerOption(game),
      web ? h('button', { type: 'button', onclick: () => openLink(web) }, 'Web tracker') : null),
    GAME_VIEWS[S.tabs.game](game));
}

function gameHead(game) {
  const starting = S.busy[game.id] || game.starting;
  const known = S.state.progress[game.slot];
  const hero = picture(game, 'hero', 'head');
  const setUp = () => (game.setup ? checklistDialog(game) : setupDialog(game));
  const elsewhere = startsElsewhere(game);
  const main = elsewhere ? h('button', { type: 'button', onclick: setUp }, 'Setup')
    : game.problems.length ? h('button', { class: 'primary big', type: 'button', onclick: setUp }, 'Set up')
      : h('button', { class: 'primary big', type: 'button', disabled: !!starting || game.running, onclick: () => play(game, {}) }, starting ? 'Starting\u2026' : game.running ? 'Running' : 'Play');
  const head = h('header', { class: 'head' }, hero, h('div', { class: 'shade' }),
    !hero || game.art.own ? tile(game, 'large') : null,
    h('div', { class: 'who' }, h('h1', {}, game.name),
      h('div', { class: 'slot' }, h('span', {}, game.slot), known ? h('span', {}, `${known.found} of ${known.total} checks`) : null),
      known ? h('progress', { max: known.total || 1, value: known.found, 'aria-label': 'Checks found' }) : null),
    h('button', { class: 'more', type: 'button', 'aria-label': 'More', onclick: (event) => openMenu(event.currentTarget, [
      game.tracker.kind === 'poptracker' && (!game.setup || game.setup.tracker) ? ['Tracker only', () => play(game, { tracker_only: true })] : null,
      game.running ? ['Start again', () => play(game, { again: true })] : null,
      game.takes_file && S.state.room.url ? ['Get file again', () => attempt(() => api('POST', `/api/games/${game.id}/fetch`), 'File downloaded')] : null,
      game.takes_file && game.settings.patch ? ['Show file', () => attempt(() => api('POST', `/api/games/${game.id}/folder`))] : null,
      ['Launch steps', () => stepsDialog(game)],
      game.setup ? ['Setup checklist', () => checklistDialog(game)] : null,
      ['Slot and paths', () => setupDialog(game)],
      S.state.app.can_browse ? ['Change picture', () => choosePicture(game)] : null,
      game.art.own ? ['Remove my picture', () => attempt(() => api('POST', `/api/games/${game.id}/art`, { path: '' }), 'Picture removed')] : null,
      ['Remove', () => removeGame(game)],
    ]) }, '\u22ef'),
    main);
  if (!hero) head.style.background = ownColour(game.name, 20);
  return head;
}

function trackerOption(game) {
  if (game.tracker.kind !== 'poptracker') return null;
  if (game.setup && !game.setup.tracker) return h('button', { class: 'link', type: 'button', onclick: () => checklistDialog(game) }, 'Set up tracker');
  return h('label', { class: 'check', title: 'Open PopTracker together with the game' },
    h('input', { type: 'checkbox', checked: game.tracker.enabled, onchange: (event) => setOption(game, { tracker: event.target.checked }) }), 'Open tracker');
}

function controllerOption(game) {
  if (game.controller.options.length < 2) return null;
  return h('select', { 'aria-label': 'Controller', value: game.controller.value,
    onchange: (event) => { event.target.blur(); setOption(game, { controller: event.target.value }); } },
  game.controller.options.map((option) => h('option', { value: option.id },
    option.id === 'auto' && game.controller.resolved_label ? `Auto (${game.controller.resolved_label})` : option.label)));
}

const person = (name) => h('span', { class: 'p-player' + (mySlots().includes(name) ? ' me' : '') }, name);
const thing = (name, flags) => h('span', { class: 'p-item ' + itemClass(flags) }, name);

// What matters about a game at a glance: what stops it, what others need from it, what is on its way.
function overview(game) {
  const st = S.state;
  const FEW = 8;
  const block = (title, rows, line, more, empty) => h('section', { class: 'block' + (rows.length ? '' : ' none') }, h('h2', {}, title, rows.length ? h('span', { class: 'count' }, rows.length) : null),
    rows.length ? h('ul', {}, rows.slice(0, FEW).map((row) => h('li', {}, line(row)))) : h('div', { class: 'muted' }, empty),
    rows.length > FEW ? h('button', { class: 'link', type: 'button', onclick: () => show('game', { tab: more }) }, `Show all ${rows.length}`) : null);
  const urgent = (a, b) => b.status - a.status || a.item.localeCompare(b.item);
  const wanted = waitingOn(game.slot).sort(urgent);
  const coming = allHints().filter((hint) => hint.receiving_name === game.slot && !hint.found).sort(urgent);
  const got = (S.log || []).filter((row) => row.receiver === game.slot && row.finder !== game.slot).sort((a, b) => b.order - a.order);

  const notes = [];
  if (game.running && game.after) notes.push(h('div', { class: 'note' }, h('span', { class: 'grow' }, game.after)));
  if (startsElsewhere(game)) notes.push(h('div', { class: 'note' }, h('span', { class: 'grow' }, 'Start this one from your mod manager.')));
  else if (game.problems.length) notes.push(h('div', { class: 'note warn' }, h('span', { class: 'grow' }, game.problems[0])));
  else if (game.setup && game.setup.done < game.setup.total) {
    notes.push(h('div', { class: 'note' }, h('span', { class: 'grow' }, `Setup: ${game.setup.done} of ${game.setup.total} ready`), h('button', { type: 'button', onclick: () => checklistDialog(game) }, 'Show')));
  }
  if (game.connects_in_game && st.room.address) {
    const field = (label, value, what) => h('span', { class: 'copy' }, h('span', { class: 'muted' }, label), h('span', { class: 'mono' }, value),
      h('button', { type: 'button', 'aria-label': `Copy ${what.toLowerCase()}`, onclick: () => copy(value, what) }, 'Copy'));
    notes.push(h('div', { class: 'note' }, h('span', { class: 'grow' }, 'Type these into the game'), field('Address', st.room.address, 'Address'), field('Slot', game.slot, 'Slot name')));
  }
  return h('div', { class: 'scroll overview' }, notes, h('div', { class: 'blocks' },
    block('Wanted from you', wanted, (hint) => [h('div', {}, thing(hint.item, hint.flags), ' for ', person(hint.receiving_name)), h('div', { class: 'muted small' }, hint.location)], 'hints', 'Nobody is waiting for anything here'),
    block('Hinted for you', coming, (hint) => [h('div', {}, thing(hint.item, hint.flags), hint.finding_name === game.slot ? ' in your own game' : [' from ', person(hint.finding_name)]), h('div', { class: 'muted small' }, hint.location)], 'hints', 'No open hints'),
    st.room.url ? block('Latest received', got, (row) => [h('div', {}, row.new ? h('span', { class: 'new' }, 'New') : null, thing(row.item, row.flags), ' from ', person(row.finder)),
      h('div', { class: 'muted small' }, row.location, row.time ? `, ${row.by ? 'by ' : ''}${clock(row.time)}` : '')], 'log', S.log === null ? 'Loading\u2026' : 'Nothing yet') : null));
}

// ---------------------------------------------------------------- everyone
function renderEveryone() {
  const page = draw('everyone', renderEveryone);
  if (!page) return;
  if (S.page !== 'everyone') return;
  const { site } = S.state;
  const tab = S.tabs.everyone;
  const view = { log: logView, hints: hintsView, chat: chatView }[tab]();
  const open = allHints().filter((hint) => !hint.found).length;
  const list = $('feed-log');
  const atEnd = !list || list.scrollHeight - list.scrollTop - list.clientHeight < 120;
  refill(page, `everyone|${tab}`, h('header', { class: 'head low' }, h('div', { class: 'who' }, h('h1', {}, 'Everyone'),
    h('div', { class: 'slot' }, S.log && S.log.length ? `${S.log.length.toLocaleString()} items found in this room` : 'The whole room'))),
  tabBar('everyone', [['log', 'Finds', site.new], ['hints', 'My hints', open], ['chat', 'Chat', S.unread]],
    site.multiworld ? h('button', { type: 'button', onclick: () => openLink(site.multiworld) }, 'Multiworld tracker') : null),
  view);
  if (tab === 'chat' && atEnd && S.feedFilter !== 'received' && !S.allHistory) scrollFeed(true);
}

function setOption(game, change) {
  return attempt(() => api('POST', `/api/games/${game.id}/options`, change));
}

function openLink(url) { window.open(url, '_blank', 'noopener,noreferrer'); }

async function copy(text, what) {
  try {
    await navigator.clipboard.writeText(text);
    say(`${what} copied`);
  } catch (error) {
    say(text);
  }
}

// ---------------------------------------------------------------- room
const ROOM_OK = ['ok', 'ok-unverified'];
function renderRoom() {
  const room = S.state.room;
  const dot = room.busy ? 'busy' : ROOM_OK.includes(room.state) ? 'ok' : room.state === 'asleep' ? 'sleep'
    : room.state === 'unknown' ? '' : 'bad';
  const word = room.busy ? ({ waking: 'waking\u2026', finding: 'looking\u2026' }[room.state] || 'checking\u2026')
    : ({ asleep: 'asleep', unreachable: 'no answer', 'other-room': 'moved' }[room.state] || '');
  fill($('room'), h('span', { class: 'dot ' + dot }),
    h('span', { class: 'mono' }, room.address || 'Set room'), word ? h('span', { class: 'muted' }, word) : null);
  if (S.roomNote && S.roomNote.isConnected && room.busy) {
    S.roomNote.textContent = room.detail;
    S.roomNote.className = 'muted';
  }
}
$('room').addEventListener('click', () => roomDialog());

function roomDialog(message) {
  const dialog = $('dialog');
  const room = S.state.room;
  const input = h('input', { type: 'text', value: (room.address.split(':')[1] || ''), placeholder: 'Room link, port or address',
    'aria-label': 'Room link, port or address', spellcheck: 'false' });
  const note = h('div', { class: message ? 'bad' : 'muted' }, message || room.detail || '');
  S.roomNote = note;
  let buttons = [];
  const lock = (on) => buttons.forEach((button) => { button.disabled = on; });
  const fail = (text) => { note.textContent = text; note.className = 'bad'; };
  const save = async (how) => {
    lock(true);
    try {
      await api('POST', '/api/room/set', { text: input.value, ...how });
      dialog.close();
      say('Room saved');
    } catch (error) {
      fail(error.message);
      anyway.hidden = error.code !== 'room';
      asNew.hidden = error.code !== 'other-room';
    } finally {
      lock(false);
    }
  };
  const check = async () => {
    lock(true);
    try {
      const view = await api('POST', '/api/room/check', { find: true });
      if (ROOM_OK.includes(view.state)) { dialog.close(); say(view.detail); } else fail(view.detail);
    } catch (error) {
      fail(error.message);
    } finally {
      lock(false);
    }
  };
  const anyway = h('button', { type: 'button', hidden: true, onclick: () => save({ force: true }) }, 'Save anyway');
  const asNew = h('button', { type: 'button', hidden: true, onclick: () => save({ as_new: true }) }, 'Add as new room');
  const others = S.state.rooms.filter((other) => other.url || other.address);
  const open = async (other) => {
    if (await attempt(() => api('POST', `/api/rooms/${other.id}/open`))) { dialog.close(); show('game'); }
  };
  const remove = async (other) => {
    if (!window.confirm(`Remove the room of ${other.label} from Archway? Nothing on disk is deleted.`)) return;
    if (await attempt(() => api('POST', `/api/rooms/${other.id}/remove`), 'Removed')) dialog.close();
  };
  const row = h('div', { class: 'buttons' },
    room.address || room.url ? h('button', { type: 'button', onclick: check }, room.state === 'asleep' ? 'Wake' : 'Check') : null,
    h('span', { class: 'grow' }),
    h('button', { type: 'button', onclick: closeDialog }, 'Cancel'), anyway, asNew,
    h('button', { class: 'primary', type: 'submit' }, 'Save'));
  buttons = [...row.querySelectorAll('button')];
  fill(dialog, h('form', { onsubmit: (event) => { event.preventDefault(); save({}); } },
    h('h1', {}, 'Rooms'),
    others.length ? h('table', {}, h('tbody', {}, others.map((other) => h('tr', {},
      h('td', {}, other.label), h('td', { class: 'muted mono' }, other.address),
      h('td', { class: 'tight' }, other.active ? h('span', { class: 'muted' }, 'Open') : h('button', { type: 'button', onclick: () => open(other) }, 'Switch')),
      h('td', { class: 'tight' }, h('button', { type: 'button', onclick: () => remove(other) }, 'Remove')))))) : null,
    input,
    room.url ? h('div', { class: 'muted mono' }, room.url) : null,
    note, row));
  dialog.showModal();
  input.select();
}

// ---------------------------------------------------------------- starting a game
async function play(game, options) {
  if (!options.tracker_only) { S.busy[game.id] = true; renderNews(); }
  try {
    const { plan } = await api('POST', `/api/games/${game.id}/play`, options);
    const warning = (game.tracker.kind !== 'poptracker' || !game.setup || game.setup.tracker) && plan.warnings[0];
    if (warning) { say(warning, true); return; }
    say(options.tracker_only ? 'Tracker opened' : `${game.name} started${game.after ? `. ${game.after}` : ''}`);
  } catch (error) {
    if (error.code === 'room') roomDialog(error.message); else say(error.message, true);
  } finally {
    delete S.busy[game.id];
    renderNews();
  }
}

async function removeGame(game) {
  if (!window.confirm(`Remove ${game.name} (${game.slot}) from Archway? Nothing on disk is deleted.`)) return;
  await attempt(() => api('POST', `/api/games/${game.id}/remove`), 'Removed');
}

// What the game needs, what is there, and a button for each thing that is not. Archway looks
// again whenever the player comes back to the window, so installing something ticks it off.
async function checklistDialog(game) {
  const dialog = $('dialog');
  let asked = 0;
  const show = (result) => {
    const kept = dialog.scrollTop;
    const { items } = result;
    const needed = items.filter((item) => !item.optional);
    const left = needed.filter((item) => !item.done).length;
    const row = (item) => {
      const spec = item.setting ? result.game.settings_schema[item.setting] : { kind: 'file', label: item.label, pattern: '*.exe' };
      const set = (path) => attempt(() => (item.setting ? api('POST', `/api/games/${game.id}/options`, { settings: { [item.setting]: path } })
        : api('POST', '/api/settings', { tools: { [item.tool]: path } }))).then(() => load({}));
      const choose = async () => {
        const picked = await attempt(() => api('POST', '/api/pick', { kind: spec.kind, title: spec.label, start: '', pattern: spec.pattern || '' }));
        if (picked && picked.path) set(picked.path);
      };
      const get = async () => { await attempt(() => api('POST', `/api/games/${game.id}/fetch`), 'File downloaded'); load({}); };
      const sayWhy = item.found ? item.detail : [item.detail, item.note].filter(Boolean).join('. ');
      return h('li', { class: item.done ? 'done' : '' },
        h('span', { class: 'mark', 'aria-label': item.done ? 'Done' : 'Missing' }, item.done ? '\u2713' : ''),
        h('div', { class: 'grow' }, h('div', {}, item.label), sayWhy && !item.ticked ? h('div', { class: 'muted small' }, sayWhy) : null),
        item.done ? null : [
          item.link ? h('a', { class: 'button', href: item.link, target: '_blank', rel: 'noreferrer' }, item.link_text) : null,
          item.setting === 'patch' && S.state.room.url ? h('button', { type: 'button', onclick: get }, 'Get file') : null,
          item.use ? h('button', { type: 'button', title: item.use, onclick: () => set(item.use) }, 'Use the one found') : null,
          (item.setting || item.tool) && !item.use && S.state.app.can_browse ? h('button', { type: 'button', onclick: choose }, 'Choose') : null],
        item.can_tick ? h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: item.ticked,
          onchange: (event) => load({ tick: item.id, on: event.target.checked }) }), 'I have this') : null);
    };
    const optional = items.filter((item) => item.optional);
    fill(dialog, h('form', { onsubmit: (event) => { event.preventDefault(); dialog.close(); } },
      h('h1', {}, game.name),
      h('div', { class: left ? 'muted' : 'good' }, left ? `${needed.length - left} of ${needed.length} ready` : 'Ready'),
      h('ul', { class: 'checklist' }, needed.map(row)),
      optional.length ? [h('div', { class: 'muted' }, 'Optional'), h('ul', { class: 'checklist' }, optional.map(row))] : null,
      h('div', { class: 'buttons' },
        h('button', { type: 'button', onclick: () => { dialog.close(); setupDialog(result.game); } }, 'Slot and paths'),
        h('span', { class: 'grow' }),
        h('button', { type: 'button', onclick: () => load({}) }, 'Check again'),
        h('button', { class: 'primary', type: 'submit' }, 'Close'))));
    if (!dialog.open) dialog.showModal();
    dialog.scrollTop = kept;
  };
  const load = async (body) => {
    asked += 1;
    const mine = asked;
    const result = await attempt(() => api('POST', `/api/games/${game.id}/setup`, body));
    if (result && mine === asked && (dialog.open || mine === 1)) show(result);
  };
  const back = () => load({});
  await load({});
  if (!dialog.open) return;
  window.addEventListener('focus', back);
  dialog.addEventListener('close', () => { asked += 1; window.removeEventListener('focus', back); }, { once: true });
}

function setupDialog(game) {
  const dialog = $('dialog');
  const app = S.state.app;
  const clients = app.clients || [];
  const names = Object.keys(game.settings_schema);
  const fields = Object.entries(game.settings_schema).map(([name, spec]) => {
    if (spec.kind === 'choice') {
      return h('label', { class: 'field' }, h('span', {}, spec.label), h('select', { name, value: game.settings[name] || spec.default },
        Object.entries(spec.choices).map(([id, text]) => h('option', { value: id }, text))));
    }
    const input = h('input', { type: 'text', name, class: 'grow', value: game.settings[name] || '', placeholder: spec.hint || '',
      spellcheck: 'false', list: spec.suggest === 'clients' && clients.length ? 'client-names' : null });
    const browse = ['file', 'folder'].includes(spec.kind) && app.can_browse ? h('button', { type: 'button', onclick: async () => {
      const picked = await attempt(() => api('POST', '/api/pick', { kind: spec.kind, title: spec.label, start: input.value, pattern: spec.pattern || '' }));
      if (picked && picked.path) input.value = picked.path;
    } }, 'Browse') : null;
    return h('label', { class: 'field' }, h('span', {}, spec.label + (spec.required ? '' : ' (optional)')), h('div', { class: 'row' }, input, browse));
  });
  fill(dialog, h('form', { onsubmit: async (event) => {
    event.preventDefault();
    const data = new FormData(event.target);
    const settings = {};
    for (const name of names) settings[name] = data.get(name) || '';
    const saved = await attempt(() => api('POST', `/api/games/${game.id}/options`, { slot: data.get('slot'), settings }));
    if (!saved) return;
    dialog.close();
    say(saved.problems.length ? saved.problems[0] : 'Saved', saved.problems.length > 0);
  } },
  h('h1', {}, game.name),
  h('label', { class: 'field' }, h('span', {}, 'Slot name'), h('input', { type: 'text', name: 'slot', value: game.slot, spellcheck: 'false' })),
  fields,
  clients.length ? h('datalist', { id: 'client-names' }, clients.map((name) => h('option', { value: name }))) : null,
  h('div', { class: 'buttons' },
    h('button', { type: 'button', onclick: () => { dialog.close(); removeGame(game); } }, 'Remove'),
    h('span', { class: 'grow' }),
    h('button', { type: 'button', onclick: closeDialog }, 'Cancel'),
    h('button', { class: 'primary', type: 'submit' }, 'Save'))));
  dialog.showModal();
}

async function stepsDialog(game) {
  const result = await attempt(() => api('POST', `/api/games/${game.id}/play`, { dry_run: true }));
  if (!result) return;
  const plan = result.plan;
  const dialog = $('dialog');
  fill(dialog, h('form', { onsubmit: (event) => { event.preventDefault(); dialog.close(); } },
    h('h1', {}, game.name),
    plan.problems.map((problem) => h('div', { class: 'bad' }, problem)),
    h('ol', { class: 'steps' }, plan.actions.map((action) => h('li', { class: action.skip ? 'skipped' : '' },
      h('div', {}, action.title, action.skip ? ` (${action.skip})` : ''),
      h('div', { class: 'cmd mono' }, action.exe ? [action.exe, ...action.args].join(' ') : action.target)))),
    plan.warnings.map((warning) => h('div', { class: 'muted' }, warning)),
    h('div', { class: 'buttons' }, h('span', { class: 'grow' }), h('button', { class: 'primary', type: 'submit' }, 'Close'))));
  dialog.showModal();
}

// ---------------------------------------------------------------- adding slots
function profileSelect(chosen) {
  return h('select', { value: chosen || 'ap_component', 'aria-label': 'Profile' },
    S.state.profiles.map((profile) => h('option', { value: profile.id }, profile.name)));
}

async function openAdded(id) {
  const state = await attempt(() => api('GET', '/api/state'));      // the page may not have been told of it yet
  if (state) S.state.games = state.games;
  show('game', { game: id, tab: 'overview' });
}

async function addSlot(profile, slot) {
  const added = await attempt(() => api('POST', '/api/games', { profile, slot }));
  if (added) await openAdded(added.id);
  if (added && added.setup) checklistDialog(added); else if (added && added.problems.length) setupDialog(added);
  return added;
}

async function loadPlayers() {
  S.playersAsked = true;
  const result = await attempt(() => api('POST', '/api/room/players'));
  if (result) S.players = result.players;
  renderPage();
}

// The room's slots with a box each: tick your own, add them together. A game Archway has no
// profile for also gets a choice of how it starts.
function playersTable() {
  if (!S.players) return null;
  const mine = mySlots();
  const rows = S.players.map((player) => {
    const added = mine.includes(player.slot);
    const box = h('input', { type: 'checkbox', checked: added || S.picked.has(player.slot), disabled: added, 'aria-label': player.slot,
      onchange: (event) => { S.picked[event.target.checked ? 'add' : 'delete'](player.slot); } });
    const select = added || player.known ? null : profileSelect(player.profile);
    return { player, added, box, select };
  });
  const add = async () => {
    const slots = rows.filter((row) => !row.added && row.box.checked)
      .map((row) => ({ slot: row.player.slot, game: row.player.game, profile: row.select ? row.select.value : row.player.profile }));
    if (!slots.length) { say('Tick your slots first', true); return; }
    const result = await attempt(() => api('POST', '/api/games/pick', { slots }));
    if (!result) return;
    S.picked.clear();
    document.activeElement.blur();
    openAdded(result.added[0]);
  };
  return [h('table', {}, h('tbody', {}, rows.map((row) => h('tr', {},
    h('td', {}, h('label', { class: 'check' }, row.box, h('span', { class: 'p-player' }, row.player.slot))),
    h('td', { class: 'muted' }, row.player.game), h('td', { class: 'tight' }, row.select))))),
  rows.some((row) => !row.added) ? h('div', {}, h('button', { class: 'primary', type: 'button', onclick: add }, 'Add my slots')) : null];
}

function addByName() {
  const profile = profileSelect('');
  return h('form', { class: 'row', onsubmit: async (event) => {
    event.preventDefault();
    const input = event.target.elements.slot;
    const slot = input.value.trim();
    if (!slot) return;
    input.blur();
    if (await addSlot(profile.value, slot)) input.value = '';
  } },
  h('input', { type: 'text', name: 'slot', class: 'grow', placeholder: 'Slot name', 'aria-label': 'Slot name', spellcheck: 'false', autocomplete: 'off' }),
  profile, h('button', { type: 'submit' }, 'Add'));
}

// Also the first page a new player sees: the room link, then the room's slots to choose from.
function renderAdd() {
  const page = draw('add', renderAdd);
  if (!page) return;
  if (S.page !== 'add') return;
  const { room } = S.state;
  if (room.url && !S.players && !S.playersAsked) loadPlayers();
  const known = room.url || room.address;
  refill(page, 'add', h('header', { class: 'head low' }, h('div', { class: 'who' }, h('h1', {}, known ? 'Add a game' : 'Welcome to Archway'),
    h('div', { class: 'slot' }, !known ? 'Paste the room link your host sent you.' : S.players ? 'Tick the slots that are yours.' : 'Type your slot name, as it is in your yaml.'))),
  h('div', { class: 'scroll' }, h('div', { class: 'start' },
    room.url ? null : h('form', { onsubmit: async (event) => {
      event.preventDefault();
      const input = event.target.elements.link;
      input.blur();
      await attempt(() => api('POST', '/api/room/set', { text: input.value }), 'Room saved');
    } },
    h('input', { type: 'text', name: 'link', class: 'grow', placeholder: 'Room link, port or address', 'aria-label': 'Room link, port or address', spellcheck: 'false' }),
    h('button', { class: 'primary', type: 'submit', disabled: room.busy }, room.busy ? 'Looking\u2026' : 'Find')),
    known ? [playersTable(), S.players ? h('div', { class: 'muted' }, 'Or add one by its name') : null, addByName()] : null)));
}

// ---------------------------------------------------------------- feed
const FILTERS = [['all', 'All'], ['mine', 'Mine'], ['items', 'Items'], ['hints', 'Hints'], ['chat', 'Chat'], ['received', 'Received']];

function passes(entry) {
  switch (S.feedFilter) {
    case 'mine': return entry.mine;
    case 'items': return entry.type === 'ItemSend' || entry.type === 'ItemCheat';
    case 'hints': return entry.type === 'Hint';
    case 'chat': return entry.type === 'Chat' || entry.type === 'ServerChat';
    default: return true;
  }
}

function itemClass(flags) {
  return flags & 1 ? 'progression' : flags & 2 ? 'useful' : flags & 4 ? 'trap' : '';
}

function partNode(part) {
  if (part.k === 'player') return h('span', { class: 'p-player' + (part.me ? ' me' : '') }, part.text);
  if (part.k === 'item') return h('span', { class: 'p-item ' + itemClass(part.flags || 0) }, part.text);
  if (part.k === 'location') return h('span', { class: 'p-location' }, part.text);
  if (part.k === 'entrance') return h('span', { class: 'p-entrance' }, part.text);
  return part.text;
}

// The time, with the day in front if that was not today.
function clock(seconds) {
  const date = new Date(seconds * 1000);
  const time = date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  return date.toDateString() === new Date().toDateString() ? time : `${date.toLocaleDateString([], { month: 'short', day: 'numeric' })} ${time}`;
}

async function showHistory() {
  const result = await attempt(() => api('GET', '/api/history'));
  if (!result) return;
  S.entries = result.entries;
  S.allHistory = true;
  renderPage();
  $('feed-log').scrollTop = 0;
}

function entryLine(entry) {
  const quiet = ['Join', 'Part', 'Tutorial', 'TagsChanged'].includes(entry.type);
  const when = clock(entry.time);
  return h('div', { class: 'line' + (entry.mine ? ' mine' : '') + (quiet ? ' quiet' : '') },
    h('span', { class: 't' }, when), h('span', { class: 'b' }, entry.parts.map(partNode)));
}

function scrollFeed(force) {
  const list = $('feed-log');
  if (list && (force || list.scrollHeight - list.scrollTop - list.clientHeight < 120)) list.scrollTop = list.scrollHeight;
}

function addEntry(entry) {
  if (!viewing('chat')) { S.unread += 1; renderSide(); }
  if (viewing('hints') && entry.type === 'CommandResult') say(entry.parts.map((part) => part.text).join(''), true);   // why a hint was refused
  const list = $('feed-log');
  if (!list || S.feedFilter === 'received' || !passes(entry)) return;
  const near = list.scrollHeight - list.scrollTop - list.clientHeight < 120;
  if (S.entries.length === 1) list.replaceChildren();       // the line that says there is nothing yet
  list.append(entryLine(entry));
  if (near) list.scrollTop = list.scrollHeight;
}

function connectButton(slot) {
  const feed = S.state.feed;
  if (feed.state === 'connected') return h('button', { type: 'button', onclick: () => attempt(() => api('POST', '/api/feed/disconnect')) }, 'Disconnect');
  if (feed.state === 'connecting') return h('button', { type: 'button', onclick: () => attempt(() => api('POST', '/api/feed/disconnect')) }, 'Connecting\u2026');
  return h('button', { class: 'primary', type: 'button', disabled: !slot,
    onclick: () => attempt(() => api('POST', '/api/feed/connect', { slot })) }, slot ? `Connect as ${slot}` : 'Connect');
}

// The room's chat and everything Archipelago says in it, while connected.
function chatView() {
  const st = S.state;
  const slots = mySlots();
  if (!slots.includes(S.saySlot)) S.saySlot = st.feed.primary || slots[0] || '';

  let lines;
  if (S.feedFilter === 'received') {
    lines = Object.entries(st.items || {}).map(([slot, data]) => [
      h('div', { class: 'line quiet' }, h('span', { class: 'b' }, `${slot}: ${data.count} received`)),
      data.recent.slice().reverse().map((item) => h('div', { class: 'line' }, h('span', { class: 'b' },
        thing(item.item, item.flags), ' from ', person(item.sender_name), ' (', h('span', { class: 'p-location' }, item.location), ')'))),
    ]);
  } else {
    lines = S.entries.filter(passes).map(entryLine);
    if (!S.allHistory && S.entries.length >= 250) lines.unshift(h('div', { class: 'line' }, h('button', { class: 'link', type: 'button', onclick: showHistory }, 'Show older')));
  }
  if (!lines.length) lines = [h('div', { class: 'line quiet' }, h('span', { class: 'b' }, st.feed.state === 'connected' ? 'Nothing yet' : 'Connect to see chat and finds as they happen.'))];

  return [
    h('div', { class: 'bar' },
      h('div', { class: 'seg' }, FILTERS.map(([id, label]) => h('button', { type: 'button', class: S.feedFilter === id ? 'on' : '',
        onclick: () => { S.feedFilter = id; renderEveryone(); scrollFeed(true); } }, label))),
      h('span', { class: 'grow' }), connectButton(S.saySlot)),
    h('div', { class: 'log', id: 'feed-log' }, lines),
    h('form', { class: 'say', onsubmit: async (event) => {
      event.preventDefault();
      const input = event.target.elements.text;
      const text = input.value.trim();
      if (!text) return;
      const sent = await attempt(() => api('POST', '/api/feed/say', { slot: S.saySlot, text }));
      if (sent) input.value = '';
    } },
    slots.length > 1 ? h('select', { 'aria-label': 'Send as', value: S.saySlot, onchange: (event) => { S.saySlot = event.target.value; event.target.blur(); renderEveryone(); } },
      slots.map((slot) => h('option', { value: slot }, slot))) : null,
    h('input', { type: 'text', name: 'text', class: 'grow', placeholder: 'Message or !command', 'aria-label': 'Message or !command', autocomplete: 'off', disabled: !slots.length }),
    h('button', { type: 'submit', disabled: !slots.length }, 'Send'))];
}

// ---------------------------------------------------------------- log
// What every player found, from the site's public tracker: the host's log, for everyone.
async function openLog() {
  await loadLog();
  if (S.state.room.url) { await attempt(() => api('POST', '/api/log/refresh')); loadLog(); }
}

async function loadLog() {
  const result = await attempt(() => api('GET', '/api/log'));
  if (!result) return;
  S.log = result.rows;
  S.state.site = result.site;
  renderNews();
}

// For one game: what it received and what was found in it. Without a game: everything.
function logView(game) {
  const { site, room } = S.state;
  if (!room.url) return h('div', { class: 'center muted' }, 'The log comes from the room page. Paste the room link first.');
  const mine = new Set(mySlots());
  const all = S.log || [];
  const rows = game ? all.filter((row) => row.receiver === game.slot || row.finder === game.slot) : all;
  const people = [...new Set(all.map((row) => row.finder))].sort((a, b) => a.localeCompare(b));
  const list = h('div', { class: 'scroll' });
  const wants = (row) => {
    if (game) return S.logSide === 'all' || (S.logSide === 'got' ? row.receiver === game.slot : row.finder === game.slot);
    if (S.logWho === '*mine') return mine.has(row.finder) || mine.has(row.receiver);
    if (S.logWho === '*forme') return mine.has(row.receiver);
    return !S.logWho || row.finder === S.logWho;
  };
  const fillList = () => {
    const wanted = S.logFind.trim().toLowerCase();
    const shown = rows.filter((row) => (!S.logNew || row.new) && wants(row)
      && (!wanted || `${row.finder} ${row.receiver} ${row.item} ${row.location}`.toLowerCase().includes(wanted)));
    const part = shown.slice(0, S.limit);
    const timed = part.some((row) => row.time);         // a column of blanks says nothing
    const body = [];
    let divided = S.logNew || !shown.some((row) => row.new);
    for (const row of part) {
      if (!divided && !row.new) { body.push(h('tr', { class: 'divider' }, h('td', { colspan: 5 }, `Seen before ${clock(site.since)}`))); divided = true; }
      body.push(h('tr', {}, h('td', {}, thing(row.item, row.flags)), h('td', {}, person(row.receiver)),
        h('td', {}, row.finder === row.receiver ? h('span', { class: 'muted' }, 'themselves') : person(row.finder)),
        h('td', { class: 'p-location' }, row.location),
        timed ? h('td', { class: 'tight muted' }, row.time ? `${row.by ? 'by ' : ''}${clock(row.time)}` : '') : null));
    }
    fill(list, shown.length ? h('table', {}, h('thead', {}, h('tr', {}, ['Item', 'For', 'Found by', 'Where', timed ? 'Seen' : null].filter(Boolean).map((title) => h('th', {}, title)))), h('tbody', {}, body))
      : h('div', { class: 'center muted' }, S.log === null ? 'Loading\u2026' : S.logNew ? 'Nothing new' : 'Nothing here'),
    shown.length > S.limit ? h('div', { class: 'more-rows' }, h('button', { type: 'button', onclick: () => { S.limit += 1000; fillList(); } }, `Show more (${shown.length - S.limit} left)`)) : null);
  };
  fillList();
  return [h('div', { class: 'bar' },
    game ? h('div', { class: 'seg' }, [['all', 'All'], ['got', 'Received'], ['found', 'Found here']].map(([id, label]) => h('button', { type: 'button', class: S.logSide === id ? 'on' : '',
      onclick: () => { S.logSide = id; renderPage(); } }, label)))
      : h('select', { 'aria-label': 'Whose finds', value: S.logWho, onchange: (event) => { S.logWho = event.target.value; event.target.blur(); fillList(); } },
        h('option', { value: '' }, 'Everyone'), h('option', { value: '*forme' }, 'Items for me'), h('option', { value: '*mine' }, 'Mine'),
        people.map((who) => h('option', { value: who }, `Found by ${who}`))),
    h('input', { type: 'text', class: 'grow', value: S.logFind, placeholder: 'Find an item, place or player', 'aria-label': 'Find an item, place or player', autocomplete: 'off',
      oninput: (event) => { S.logFind = event.target.value; fillList(); } }),
    site.new ? [h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: S.logNew, onchange: (event) => { S.logNew = event.target.checked; event.target.blur(); fillList(); } }), 'New only'),
      h('button', { type: 'button', onclick: async () => { S.logNew = false; await attempt(() => api('POST', '/api/log/read')); loadLog(); } }, 'Mark as seen')] : null),
  list];
}

// ---------------------------------------------------------------- checks
// A room with a page on the site gives the list without logging anyone in, so just get it.
async function openChecks() {
  const game = currentGame();
  if (!game) return;
  await loadChecks();
  if (S.state.room.url && !S.state.progress[game.slot]) await attempt(() => api('POST', '/api/checks/load', { slot: game.slot }));
}

async function loadChecks() {
  const { slot } = currentGame() || {};
  if (!slot) return;
  const result = await attempt(() => api('GET', '/api/checks?slot=' + encodeURIComponent(slot)));
  if (!result || !viewing('checks') || currentGame().slot !== slot) return;
  S.checks = { slot, ...result };
  renderPage();
}

// Which part of the game a location is in, as far as its name tells. Games write that in a few ways:
// "(TT) The Woods Potion", "Blue Cave - Entrance - Chest", "Shrine 17", "Grand Hall Room 7 Cleared".
function areaOf(name) {
  const code = name.match(/^\((?:Post )?([^):]+)[^)]*\)/);
  if (code) return code[1].trim().replace(/(\D)\d+$/, '$1');
  const part = name.match(/^(.+?)(?: - |: )/) || name.match(/^(.+?)(?: Room)? \d+\b/);
  return part ? part[1] : '';
}

function byArea(names) {
  const areas = new Map();
  for (const name of names) {
    const area = areaOf(name);
    areas.set(area, [...(areas.get(area) || []), name]);
  }
  const other = areas.get('') || [];
  areas.delete('');
  for (const [area, list] of [...areas]) if (list.length === 1) { other.push(list[0]); areas.delete(area); }
  const sorted = [...areas].sort((a, b) => a[0].localeCompare(b[0], undefined, { numeric: true }));
  if (other.length) sorted.push(['Other', other]);
  return sorted;
}

function checksView(game) {
  const st = S.state;
  const known = st.progress[game.slot];
  const live = st.feed.slots.some((slot) => slot.name === game.slot && slot.state === 'connected');
  const refresh = async (event) => {
    event.target.disabled = true;
    await attempt(() => api('POST', '/api/checks/load', { slot: game.slot }));
    loadChecks();
  };
  const hinted = new Map(allHints().filter((hint) => hint.finding_name === game.slot && !hint.found).map((hint) => [hint.location, hint]));
  const names = known && S.checks && S.checks.slot === game.slot ? S.checks[S.checksShow] : null;
  const list = h('div', { class: 'scroll areas' });
  const fillList = () => {
    const wanted = S.checksFind.trim().toLowerCase();
    const shown = (names || []).filter((name) => !wanted || name.toLowerCase().includes(wanted) || (hinted.has(name) && hinted.get(name).item.toLowerCase().includes(wanted)));
    const first = shown.filter((name) => hinted.has(name));
    const areas = byArea(shown.filter((name) => !hinted.has(name)));
    const plain = areas.length === 1 && !first.length;
    fill(list,
      first.length ? h('div', { class: 'area' }, h('h2', {}, 'Hinted here', h('span', { class: 'count' }, first.length)),
        h('ul', { class: 'wide' }, first.map((name) => h('li', {}, name, h('span', { class: 'muted' }, ' has '), thing(hinted.get(name).item, hinted.get(name).flags), h('span', { class: 'muted' }, ' for '), person(hinted.get(name).receiving_name))))) : null,
      areas.map(([area, places]) => {
        const key = `${game.slot}|${area}`;
        const box = h('details', { class: 'area', open: plain || !!wanted || S.areas.has(key) },
          h('summary', {}, area, h('span', { class: 'count' }, places.length)), h('ul', {}, places.map((name) => h('li', {}, name))));
        box.addEventListener('toggle', () => { if (!plain && !S.checksFind.trim()) S.areas[box.open ? 'add' : 'delete'](key); });
        return box;
      }),
      shown.length ? null : h('div', { class: 'center muted' }, !names ? known ? 'Loading\u2026' : 'Not loaded yet' : wanted ? 'No match' : S.checksShow === 'left' ? 'Everything found' : 'Nothing found yet'));
  };
  fillList();
  return [h('div', { class: 'bar' },
    h('div', { class: 'seg' }, [['left', 'Left'], ['found', 'Found']].map(([id, label]) => h('button', { type: 'button', class: S.checksShow === id ? 'on' : '',
      onclick: () => { S.checksShow = id; renderPage(); } }, known ? `${label} (${id === 'found' ? known.found : known.total - known.found})` : label))),
    h('input', { type: 'text', class: 'grow', value: S.checksFind, placeholder: 'Find a location', 'aria-label': 'Find a location', autocomplete: 'off',
      oninput: (event) => { S.checksFind = event.target.value; fillList(); } }),
    live ? h('span', { class: 'muted' }, 'Live') : [known ? h('span', { class: 'muted' }, `As of ${clock(known.time)}`) : null,
      h('button', { type: 'button', class: known ? '' : 'primary', title: st.room.url ? 'From the room page' : `Joins the room as ${game.slot} for a moment`, onclick: refresh }, known ? 'Refresh' : 'Load')]),
  list];
}

// ---------------------------------------------------------------- hints
// Status colours as in Archipelago's own hint tab. No word where the player who asked gave no priority.
const HINT_STATUS = { 0: ['', ''], 10: ['No priority', 'p-item useful'], 20: ['Avoid', 'p-item trap'], 30: ['Priority', 'p-item progression'] };

function allHints() {
  const seen = new Set();
  const out = [];
  for (const list of Object.values((S.state && S.state.hints) || {})) {
    for (const hint of list) {
      const key = [hint.receiving, hint.finding, hint.location, hint.item].join('|');
      if (!seen.has(key)) { seen.add(key); out.push(hint); }
    }
  }
  return out.sort((a, b) => (a.found - b.found) || a.item.localeCompare(b.item));
}

async function loadItemNames(slot) {
  if (!slot || S.itemNames[slot]) return;
  try {
    const result = await api('GET', '/api/items?slot=' + encodeURIComponent(slot));
    if (result.items.length) {
      S.itemNames[slot] = result.items;
      const list = $('item-names');
      if (list && S.hintSlot === slot) fill(list, result.items.map((name) => h('option', { value: name })));
    }
  } catch (error) { /* the box still works as free text */ }
}

// For one game: the hints it is part of, and asking for one of its items. Without a game: all of mine.
function hintsView(game) {
  const st = S.state;
  const slots = mySlots();
  if (game) S.hintSlot = game.slot;
  if (!slots.includes(S.hintSlot)) S.hintSlot = slots[0] || '';
  const session = st.feed.slots.find((slot) => slot.name === S.hintSlot && slot.state === 'connected');
  const points = session && session.hint_points !== null
    ? `${session.hint_points} points` + (session.hint_cost !== null ? `, a hint costs ${session.hint_cost}` : '') : '';
  const hints = allHints().filter((hint) => (S.showFound || !hint.found) && (!game || [hint.receiving_name, hint.finding_name].includes(game.slot)));
  if (st.feed.state === 'connected') loadItemNames(S.hintSlot);

  return [
    h('form', { class: 'bar', onsubmit: async (event) => {
      event.preventDefault();
      const input = event.target.elements.item;
      if (!input.value.trim()) return;
      const sent = await attempt(() => api('POST', '/api/hints/request', { slot: S.hintSlot, item: input.value }), 'Hint requested');
      if (sent) input.value = '';
    } },
    !game && slots.length > 1 ? h('select', { 'aria-label': 'Slot', value: S.hintSlot, onchange: (event) => { S.hintSlot = event.target.value; event.target.blur(); renderPage(); } },
      slots.map((slot) => h('option', { value: slot }, slot))) : null,
    h('input', { type: 'text', name: 'item', class: 'grow', list: 'item-names', placeholder: `Item ${S.hintSlot || 'you'} is looking for`, 'aria-label': 'Item to hint', autocomplete: 'off', disabled: !slots.length }),
    h('datalist', { id: 'item-names' }, (S.itemNames[S.hintSlot] || []).map((name) => h('option', { value: name }))),
    h('button', { type: 'submit', disabled: !slots.length }, 'Ask for a hint'),
    points ? h('span', { class: 'muted' }, points) : null,
    h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: S.showFound, onchange: (event) => { S.showFound = event.target.checked; event.target.blur(); renderPage(); } }), 'Show found'),
    st.feed.state === 'connected' ? null : h('button', { type: 'button', disabled: !S.hintSlot, title: 'Shows your hint points and suggests item names',
      onclick: () => attempt(() => api('POST', '/api/feed/connect', { slot: S.hintSlot })) }, st.feed.state === 'connecting' ? 'Connecting\u2026' : 'Connect')),
    h('div', { class: 'scroll' }, hints.length ? h('table', {},
      h('thead', {}, h('tr', {}, ['Item', 'For', 'Found by', 'Where', 'Status'].map((title) => h('th', {}, title)))),
      h('tbody', {}, hints.map((hint) => {
        const [word, colour] = hint.found ? ['Found', 'good'] : (HINT_STATUS[hint.status] || HINT_STATUS[0]);
        return h('tr', { class: hint.found ? 'found' : '' },
          h('td', {}, thing(hint.item, hint.flags)), h('td', {}, person(hint.receiving_name)), h('td', {}, person(hint.finding_name)),
          h('td', { class: 'p-location' }, hint.location, hint.entrance ? h('div', { class: 'muted small' }, hint.entrance) : null),
          h('td', { class: 'tight' }, h('span', { class: colour }, word)));
      }))) : h('div', { class: 'center muted' }, 'No open hints'))];
}

// ---------------------------------------------------------------- yamls
// The yaml maker. Its page is redrawn only by what is done on it, never by news from the room,
// so nothing typed is lost.
const Y = { list: null, edit: null, saved: null };
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

async function loadYamls() {
  const result = await attempt(() => api('GET', '/api/yaml'));
  if (!result) return;
  Y.list = result;
  if (!Y.edit) renderYamlList();
}

async function startYaml(id, opened) {
  const data = await attempt(() => api('GET', `/api/yaml/options/${id}`));
  if (!data) return;
  const values = {};
  for (const [key, spec] of Object.entries(data.options)) {
    if (opened && key in opened.kept) continue;
    values[key] = opened && key in opened.values ? opened.values[key] : structuredClone(spec.default);
  }
  Y.edit = { id, data, values, name: opened ? opened.name : '', description: opened ? opened.description : '',
    source: opened ? opened.source : '', kept: opened ? { ...opened.kept } : {}, extra: opened ? opened.extra : [], search: '', changed: false };
  Y.saved = null;
  renderYamlEdit();
  $('page-yamls').scrollTop = 0;
}

async function openYaml(path) {
  const opened = await attempt(() => api('POST', '/api/yaml/open', { path }));
  if (opened) startYaml(opened.id, opened);
}

const showYamlFolder = () => attempt(() => api('POST', '/api/yaml/folder'));

function renderYamlList() {
  const { games, files } = Y.list;
  const select = h('select', { 'aria-label': 'Game', class: 'grow' }, games.map((game) => h('option', { value: game.id }, game.game)));
  fill($('page-yamls'), h('div', { class: 'settings' },
    Y.saved ? h('div', { class: 'row saved' }, h('span', { class: 'good grow' }, `Saved ${Y.saved}. Send it to whoever hosts.`),
      h('button', { class: 'primary', type: 'button', onclick: showYamlFolder }, 'Show in folder')) : null,
    h('h2', {}, 'New yaml'),
    h('div', { class: 'row' }, select, h('button', { class: 'primary', type: 'button', onclick: () => startYaml(select.value) }, 'Create')),
    h('h2', {}, 'Your yamls'),
    files.length ? h('table', {}, h('tbody', {}, files.map((file) => h('tr', {}, h('td', {}, file.name),
      h('td', { class: 'tight' }, h('button', { type: 'button', onclick: () => openYaml(file.path) }, 'Edit')))))) : h('div', { class: 'row muted' }, 'None yet'),
    h('div', { class: 'row' },
      S.state.app.can_browse ? h('button', { type: 'button', onclick: async () => {
        const picked = await attempt(() => api('POST', '/api/pick', { kind: 'file', title: 'Open a yaml', start: '', pattern: '*.yaml' }));
        if (picked && picked.path) openYaml(picked.path);
      } }, 'Open another yaml') : null,
      files.length ? h('button', { type: 'button', onclick: showYamlFolder }, 'Show in folder') : null)));
}

function leaveYaml() {
  if (Y.edit.changed && !window.confirm('Leave without saving?')) return;
  Y.edit = null;
  loadYamls();
}

async function saveYaml(replace) {
  const { id, name, description, values, source } = Y.edit;
  try {
    const result = await api('POST', '/api/yaml/save', { id, name, description, values, source, replace });
    Y.edit = null;
    Y.saved = result.file;
    say('Saved');
    loadYamls();
    $('page-yamls').scrollTop = 0;
  } catch (error) {
    if (error.code === 'exists' && window.confirm(`${error.message} Replace it?`)) { saveYaml(true); return; }
    say(error.message, true);
  }
}

// One control per kind of option. change(value) stores it and redraws the row's mark.
function optionControl(key, spec, value, change) {
  const label = spec.label;
  if (spec.kind === 'Toggle') {
    return h('select', { 'aria-label': label, value: String(value), onchange: (event) => change({ true: true, false: false }[event.target.value] ?? 'random') },
      [['true', 'On'], ['false', 'Off'], ['random', 'Random']].map(([id, text]) => h('option', { value: id }, text)));
  }
  if (spec.kind === 'Choice' || spec.kind === 'TextChoice') {
    return h('select', { 'aria-label': label, value, onchange: (event) => change(event.target.value) },
      spec.choices.map(([id, text]) => h('option', { value: id }, text)), h('option', { value: 'random' }, 'Random'));
  }
  if (spec.kind === 'Range' || spec.kind === 'NamedRange') {
    const words = Object.keys(spec.special);
    if (typeof value === 'string' && value !== 'random' && !words.includes(value)) words.push(value);
    const numeric = typeof value === 'number';
    const number = h('input', { type: 'number', 'aria-label': label, min: spec.min, max: spec.max, step: 1, hidden: !numeric,
      value: numeric ? value : typeof spec.default === 'number' ? spec.default : spec.min,
      onchange: () => { const n = Math.round(Number(number.value)); if (number.value !== '' && Number.isFinite(n)) change(n); } });
    const mode = h('select', { 'aria-label': `${label}: number or word`, value: numeric ? '#' : value, onchange: () => {
      number.hidden = mode.value !== '#';
      change(mode.value === '#' ? Number(number.value) : mode.value);
    } }, h('option', { value: '#' }, `${spec.min} to ${spec.max}`),
    words.map((word) => h('option', { value: word }, word.replaceAll('_', ' '))), h('option', { value: 'random' }, 'Random'));
    return h('span', { class: 'row' }, number, mode);
  }
  if (spec.kind === 'FreeText') return h('input', { type: 'text', 'aria-label': label, value, onchange: (event) => change(event.target.value) });
  if (spec.kind === 'OptionSet' && spec.keys.length && spec.keys.length <= 60) {
    return h('div', { class: 'ticks' }, spec.keys.map((entry) => h('label', { class: 'check' },
      h('input', { type: 'checkbox', checked: value.includes(entry), onchange: (event) => {
        const next = new Set(Y.edit.values[key]);
        next[event.target.checked ? 'add' : 'delete'](entry);
        change([...next]);
      } }), entry)));
  }
  return namesControl(key, spec, change);
}

// Names picked from a long list, with a number each where the option counts them.
function namesControl(key, spec, change) {
  const box = h('div', { class: 'names' });
  const counts = spec.kind === 'OptionCounter';
  const known = spec.keys.length ? spec.keys : spec.names ? Y.edit.data[spec.names] : [];
  const list = spec.keys.length ? `names-${key}` : `names-${spec.names}`;
  const redraw = () => {
    const value = Y.edit.values[key];
    const drop = (entry) => {
      const next = counts ? { ...value } : value.filter((other) => other !== entry);
      if (counts) delete next[entry];
      change(next); redraw();
    };
    const input = h('input', { type: 'text', list, placeholder: 'Type a name', 'aria-label': `Add to ${spec.label}`, autocomplete: 'off', class: 'grow' });
    const add = () => {
      const entry = known.find((name) => name.toLowerCase() === input.value.trim().toLowerCase());
      if (!input.value.trim()) return;
      if (!entry) { say(`No such name: ${input.value}`, true); return; }
      const next = counts ? { ...value, [entry]: value[entry] || Math.max(1, spec.min || 0) } : [...new Set([...value, entry])];
      change(next); redraw();
      box.querySelector('input[list]').focus();
    };
    input.addEventListener('keydown', (event) => { if (event.key === 'Enter') { event.preventDefault(); add(); } });
    fill(box, spec.keys.length ? h('datalist', { id: list }, known.map((name) => h('option', { value: name }))) : null,
      (counts ? Object.keys(value) : value).map((entry) => h('span', { class: 'chip' }, entry,
        counts ? h('input', { type: 'number', 'aria-label': `How many ${entry}`, value: value[entry], min: spec.min ?? 0, max: spec.max ?? null, onchange: (event) => {
          change({ ...Y.edit.values[key], [entry]: Math.round(Number(event.target.value)) || 0 });
        } }) : null,
        h('button', { class: 'link', type: 'button', 'aria-label': `Remove ${entry}`, onclick: () => drop(entry) }, '\u00d7'))),
      h('span', { class: 'row' }, input, h('button', { type: 'button', onclick: add }, 'Add')));
  };
  redraw();
  return box;
}

function optionRow(key, spec) {
  const edit = Y.edit;
  const row = h('div', { class: 'option', 'data-find': `${spec.label} ${key}`.toLowerCase() });
  const draw = () => {
    if (key in edit.kept) {
      fill(row, h('div', { class: 'grow' }, spec.label, h('div', { class: 'muted small' }, `Set by hand in the file (${edit.kept[key]}). Kept as it is.`)),
        h('button', { type: 'button', onclick: () => { delete edit.kept[key]; edit.values[key] = structuredClone(spec.default); edit.changed = true; draw(); } }, 'Use the form instead'));
      return;
    }
    const reset = h('button', { class: 'link small', type: 'button', onclick: () => { edit.values[key] = structuredClone(spec.default); edit.changed = true; draw(); } }, 'Reset');
    const mark = () => { reset.hidden = same(edit.values[key], spec.default); };
    const [first, ...rest] = spec.help.split('\n').filter((line) => line.trim());
    const wide = spec.kind === 'OptionSet' || spec.kind === 'OptionCounter';
    row.className = 'option' + (wide ? ' wide' : '');
    fill(row, h('div', { class: 'grow' }, h('div', {}, spec.label, ' ', reset),
      rest.length ? h('details', { class: 'muted small' }, h('summary', {}, first), h('div', { class: 'help' }, rest.join('\n')))
        : first ? h('div', { class: 'muted small' }, first) : null),
    optionControl(key, spec, edit.values[key], (value) => { edit.values[key] = value; edit.changed = true; mark(); }));
    mark();
  };
  draw();
  return row;
}

function renderYamlEdit() {
  const edit = Y.edit;
  const { data } = edit;
  const presets = Object.keys(data.presets);
  const groups = data.groups.map((group) => [group, Object.entries(data.options).filter(([, spec]) => spec.group === group)])
    .filter(([, options]) => options.length)
    .map(([group, options]) => h('details', { class: 'group', open: group !== 'Item & Location Options', 'data-open': group !== 'Item & Location Options' ? '1' : '' },
      h('summary', {}, group), options.map(([key, spec]) => optionRow(key, spec))));
  const none = h('div', { class: 'muted', hidden: true }, 'No option with that name');
  const search = (text) => {
    const wanted = text.trim().toLowerCase();
    let hits = 0;
    for (const group of groups) {
      let any = 0;
      for (const row of group.querySelectorAll('.option')) { row.hidden = !!wanted && !row.dataset.find.includes(wanted); any += row.hidden ? 0 : 1; }
      group.hidden = !any;
      group.open = wanted ? any > 0 : group.dataset.open === '1';
      hits += any;
    }
    none.hidden = hits > 0;
  };
  fill($('page-yamls'),
    h('div', { class: 'bar sticky' }, h('button', { type: 'button', onclick: leaveYaml }, 'Back'), h('strong', { class: 'grow' }, data.game),
      h('input', { type: 'text', placeholder: 'Find an option', 'aria-label': 'Find an option', oninput: (event) => search(event.target.value) }),
      h('button', { class: 'primary', type: 'button', onclick: () => saveYaml(false) }, 'Save yaml')),
    h('div', { class: 'yaml' },
      h('datalist', { id: 'names-items' }, data.items.map((name) => h('option', { value: name }))),
      h('datalist', { id: 'names-locations' }, data.locations.map((name) => h('option', { value: name }))),
      h('label', { class: 'option' }, h('span', { class: 'grow' }, 'Slot name'), h('input', { type: 'text', value: edit.name, maxlength: edit.name.includes('{') ? null : 16, spellcheck: 'false', autocomplete: 'off',
        oninput: (event) => { edit.name = event.target.value; edit.changed = true; } })),
      h('label', { class: 'option' }, h('span', { class: 'grow' }, 'Description (optional)'), h('input', { type: 'text', value: edit.description, autocomplete: 'off',
        oninput: (event) => { edit.description = event.target.value; edit.changed = true; } })),
      presets.length ? h('label', { class: 'option' }, h('span', { class: 'grow' }, 'Start from a preset'),
        h('select', { onchange: (event) => {
          if (!event.target.value) return;
          for (const [key, spec] of Object.entries(data.options)) {
            if (key in edit.kept) continue;
            if (key in data.presets[event.target.value]) edit.values[key] = structuredClone(data.presets[event.target.value][key]);
            else if (spec.group !== 'Item & Location Options') edit.values[key] = structuredClone(spec.default);
          }
          edit.changed = true;
          say(`${event.target.value} filled in`);
          renderYamlEdit();
        } }, h('option', { value: '' }, 'Choose'), presets.map((title) => h('option', { value: title }, title)))) : null,
      edit.extra.length || Object.keys(edit.kept).some((key) => !(key in data.options))
        ? h('div', { class: 'muted small' }, `Also kept from the file: ${[...edit.extra, ...Object.keys(edit.kept).filter((key) => !(key in data.options))].join(', ')}`) : null,
      groups, none,
      h('div', { class: 'muted small' }, data.version === '0.0.0' ? `These options are the ones in Archipelago ${data.archipelago}.` : `These options are for version ${data.version} of the game's world. Your host needs the same one.`)));
}

// ---------------------------------------------------------------- settings
function pathRow(label, name, value, save, kind) {
  const input = h('input', { type: 'text', name, class: 'grow', value: value || '', spellcheck: 'false', 'aria-label': label, onchange: save });
  return h('div', { class: 'row' }, h('span', { class: 'label' }, label), input,
    S.state.app.can_browse ? h('button', { type: 'button', onclick: async () => {
      const picked = await attempt(() => api('POST', '/api/pick', { kind: kind || 'file', title: label, start: input.value, pattern: kind ? '' : '*.exe' }));
      if (picked && picked.path) { input.value = picked.path; save(); }
    } }, 'Browse') : null);
}

function renderSettings() {
  const page = draw('settings', renderSettings);
  if (!page) return;
  if (S.page !== 'settings') return;
  const st = S.state;
  const field = (name) => page.querySelector(`[name=${name}]`);
  const saveSettings = () => attempt(() => api('POST', '/api/settings', {
    tools: { delfinovin: field('delfinovin').value, poptracker: field('poptracker').value },
    feed: { auto_connect: field('auto').checked, slots: field('all').checked ? 'all' : 'first' },
  }), 'Saved');

  const top = page.scrollTop;
  fill(page, h('div', { class: 'settings' },
    h('h2', {}, 'Room'),
    h('form', { class: 'row', onsubmit: async (event) => {
      event.preventDefault();
      const input = event.target.elements.link;
      input.blur();
      await attempt(() => api('POST', '/api/room/set', { text: input.value }), 'Room saved');
    } }, h('span', { class: 'label' }, 'Link'),
    h('input', { type: 'text', name: 'link', class: 'grow', value: st.room.url || '', placeholder: 'https://archipelago.gg/room/\u2026', 'aria-label': 'Room link', spellcheck: 'false' }),
    h('button', { type: 'submit' }, 'Save')),
    h('form', { class: 'row', onsubmit: async (event) => {
      event.preventDefault();
      const input = event.target.elements.password;
      input.blur();
      await attempt(() => api('POST', '/api/room/password', { password: input.value }), 'Password saved');
    } }, h('span', { class: 'label' }, 'Password'),
    h('input', { type: 'password', name: 'password', class: 'grow', placeholder: st.room.has_password ? 'Saved' : 'None', 'aria-label': 'Room password', autocomplete: 'off' }),
    h('button', { type: 'submit' }, 'Save')),

    h('h2', {}, 'Tools'),
    st.app.inside_archipelago ? null : pathRow('Archipelago', 'archipelago', st.app.archipelago_dir,
      () => attempt(() => api('POST', '/api/settings', { archipelago_dir: field('archipelago').value }), 'Saved'), 'folder'),
    pathRow('Delfinovin', 'delfinovin', st.settings.tools.delfinovin, saveSettings),
    pathRow('PopTracker', 'poptracker', st.settings.tools.poptracker, saveSettings),

    h('h2', {}, 'Chat'),
    h('div', { class: 'row' }, h('label', { class: 'check' }, h('input', { type: 'checkbox', name: 'auto', checked: st.settings.feed.auto_connect, onchange: saveSettings }), 'Connect when Archway opens')),
    h('div', { class: 'row' }, h('label', { class: 'check' }, h('input', { type: 'checkbox', name: 'all', checked: st.settings.feed.slots === 'all', onchange: saveSettings }), 'One connection per slot')),

    st.app.can_shortcut ? [h('h2', {}, 'Shortcut'),
      h('div', { class: 'row' }, h('button', { type: 'button', onclick: async () => {
        const made = await attempt(() => api('POST', '/api/app/shortcut'));
        if (made) say(`Created ${made.path}`);
      } }, 'Create desktop shortcut'))] : null,

    h('h2', {}, 'Settings file'),
    S.rawConfig === null
      ? h('div', { class: 'row' }, h('span', { class: 'mono grow' }, st.app.config_path), h('button', { type: 'button', onclick: async () => {
        const result = await attempt(() => api('GET', '/api/config'));
        if (result) { S.rawConfig = JSON.stringify(result.config, null, 2); renderSettings(); }
      } }, 'Edit'))
      : h('form', { onsubmit: async (event) => {
        event.preventDefault();
        let parsed;
        try { parsed = JSON.parse(event.target.elements.raw.value); } catch (error) { say('Not valid JSON: ' + error.message, true); return; }
        document.activeElement.blur();
        const saved = await attempt(() => api('POST', '/api/config', { config: parsed }), 'Saved');
        if (saved) { S.rawConfig = null; renderSettings(); }
      } },
      h('textarea', { name: 'raw', class: 'mono', spellcheck: 'false', 'aria-label': 'Settings file', value: S.rawConfig }),
      h('div', { class: 'row' }, h('button', { class: 'primary', type: 'submit' }, 'Save'),
        h('button', { type: 'button', onclick: () => { S.rawConfig = null; document.activeElement.blur(); renderSettings(); } }, 'Cancel'))),

    st.app.profile_problems.map((problem) => h('div', { class: 'bad' }, problem)),
    h('div', { class: 'muted version' }, `Archway ${st.app.version}`)));
  page.scrollTop = top;
}

// ---------------------------------------------------------------- start
(async function start() {
  if (!token) {
    fill(document.body, h('div', { class: 'center' }, 'Start Archway to open this page.'));
    return;
  }
  try {
    S.state = await api('GET', '/api/state');
  } catch (error) {
    fill(document.body, h('div', { class: 'center' }, 'Archway is not answering.'));
    return;
  }
  S.entries = S.state.entries || [];
  S.feedState = S.state.feed.state;
  renderRoom();
  show('game');
  listen();                            // its first message brings the state again, and the log with it
}());
