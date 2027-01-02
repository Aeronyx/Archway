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
  state: null, page: 'game', adding: false, inWorld: true, who: null, me: '', looking: '', game: '', setupOpen: '', setups: {}, setupAsk: {}, busy: {}, dirty: {},
  players: null, picked: new Set(), playersAsked: false, rawConfig: null, menuAnchor: null, roomNote: null,
  tab: 'log', slot: '', feedState: '', entries: [], unread: 0, allHistory: false, log: null, limit: 500, newSince: 0, onlyMine: false, older: false,
  hintSort: ['status', true], showFound: false, updating: false,
  checks: null, checkFind: '', checksOpen: {}, items: null, itemFind: '', itemsOpen: {}, spend: '', noSide: localStorage.getItem('archway-side') === 'off',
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
    else if (['checked', 'disabled', 'hidden', 'open', 'selected'].includes(key)) el[key] = true;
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
    if (S.updating) { stream.close(); return; }
    streamFailures += 1;
    if (streamFailures < 3) return;
    window.close();                     // Archway is gone: its window goes with it, where the browser allows
    $('stopped').hidden = false;
  };
}

// The log is often read on a second monitor while a game has the keyboard. Browsers may put a page
// nobody touches to sleep, but not one that holds a lock.
if (navigator.locks) navigator.locks.request('archway-awake', { mode: 'shared' }, () => new Promise(() => {}));

function handle(message) {
  const st = S.state;
  if (message.type === 'hello') {
    if (S.state && S.state.room.id !== message.state.room.id) {      // another room: nothing carries over
      Object.assign(S, { game: '', setups: {}, players: null, who: null, adding: false, picked: new Set(), playersAsked: false, unread: 0, slot: '', checks: null, items: null, itemFind: '', log: null, newSince: 0 });
    }
    S.state = message.state;
    S.entries = message.state.entries || [];
    S.allHistory = false;
    renderRoom();
    show(S.page);
    return;
  }
  if (!st) return;
  switch (message.type) {
    case 'room': st.room = message.room; st.rooms = message.rooms; renderRoom(); renderSide(); if (['add', 'game', 'worlds'].includes(S.page)) renderPage(); break;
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
      const before = st.feed;
      st.feed = message.feed;
      const failed = st.feed.slots.find((slot) => slot.error);
      if (st.feed.state === 'failed' && S.feedState !== 'failed') say(`Archipelago: ${failed ? failed.error : 'no answer'}`, true);
      S.feedState = st.feed.state;
      // Every check changes the counts, which only Hints shows: the log is not drawn again for them.
      const same = before.state === st.feed.state && before.primary === st.feed.primary;
      if (viewing('hints') || viewing('items') || (viewing('log') && !same)) renderPage();
      if (viewing('checks') && !same) { renderPage(); openChecks(); }
      break;
    }
    case 'feed_entry':
      S.entries.push(message.entry);
      if (S.entries.length > 400 && !S.allHistory) S.entries.shift();
      addEntry(message.entry);
      break;
    case 'site': st.site = message.site; renderSide(); if (viewing('log')) loadLog().then(() => seen(false)); if (viewing('items')) loadItems(); break;
    case 'hints': st.hints = message.hints; if (viewing('hints')) renderPage(); if (viewing('items')) loadItems(); break;
    case 'items': st.items = message.items; if (viewing('items')) loadItems(); break;
    case 'host': hostNews(message.host); break;
    case 'checks': if (message.checks.slot === S.slot) { S.checks = message.checks; if (viewing('checks')) fillChecks(); } break;
    case 'update': st.update = message.update; renderSide(); if (S.page === 'settings') renderPage(); break;
    case 'settings': st.settings = message.settings; if (S.page === 'settings') renderPage(); break;
    case 'toast': say(message.text, message.level !== 'info'); break;
    default: break;
  }
}

// ---------------------------------------------------------------- pages
// The side has two levels: the multiworlds, and inside one its games and its Archipelago page.
// A game's page sets it up and starts it. The Archipelago page is the text client: Log, Items and Hints.
const PAGES = ['worlds', 'game', 'add', 'archipelago', 'host', 'library', 'yamls', 'settings'];

function currentGame() {
  const { games } = S.state;
  return games.find((game) => game.id === S.game) || games[0] || null;
}

const viewing = (tab) => S.page === 'archipelago' && S.tab === tab;

function show(page, options) {
  if (page === 'game' && !S.state.games.length) page = 'add';
  if (page === 'worlds' && !S.state.rooms.length) page = 'add';
  S.adding = page === 'add' && (!S.state.rooms.length || S.adding);
  Object.assign(S, { page, setupOpen: '' }, options);
  if (['worlds', 'game', 'add', 'archipelago'].includes(page)) S.inWorld = page !== 'worlds' && !S.adding;
  closeMenu();
  for (const name of PAGES) $('page-' + name).hidden = name !== page;
  if (page === 'yamls' && !Y.edit) loadYamls();
  if (page === 'library') openLibrary();
  if (page === 'host') openHost();
  renderNews();
  if (page === 'game') loadSetup(currentGame());
  if (viewing('log')) { S.limit = LINES; openLog(); }
  if (page === 'archipelago') loadItems();
  if (viewing('checks')) openChecks();
}

// The Archipelago page can have the window to itself, for a log on a second monitor. Only there: every
// other page is reached through the side.
function showSide() { $('side').hidden = S.noSide && S.page === 'archipelago'; }

function toggleSide() {
  S.noSide = !S.noSide;
  try { localStorage.setItem('archway-side', S.noSide ? 'off' : 'on'); } catch (error) { /* it is asked again next time */ }
  renderPage();
}

function renderPage() {
  const render = { worlds: renderWorlds, game: renderGame, add: renderAdd, archipelago: renderArchipelago, settings: renderSettings }[S.page];
  if (render) render();
  showSide();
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

// Installing something, or finding things while away, shows as soon as the player is back in the window.
window.addEventListener('focus', () => {
  if (!S.state) return;
  if (S.page === 'game') loadSetup(currentGame());
  if (viewing('log')) openLog();
  if (viewing('items')) loadItems();
  if (S.page === 'library' && L.key && L.view && !L.busy) showGame(L.key);
});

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
// Whether its setup list still has something to do, or has not been looked through yet. Play waits for it.
const unfinished = (game) => game.checking || !!game.setup && game.setup.done < game.setup.total;

function sideLine(game) {
  if (S.busy[game.id] || game.starting) return ['Starting\u2026', ''];
  if (game.warning) return ['No mods', 'warn'];
  if (game.running) return ['Running', 'good'];
  if (game.fetching) return ['Getting file\u2026', ''];
  if (!game.checking && (game.problems.length || unfinished(game))) return ['Needs setup', 'warn'];
  return [game.slot, ''];
}

function renderSide() {
  const st = S.state;
  const game = currentGame();
  const item = (page, on, options, ...kids) => h('button', { type: 'button', class: 'item' + (on ? ' on' : ''), 'aria-current': on ? 'page' : null,
    onclick: () => show(page, options) }, kids);
  const fresh = st.site.new || S.unread;
  const here = st.rooms.find((room) => room.active);
  $('room').hidden = !S.inWorld;
  fill($('world'), S.inWorld ? [
    h('button', { type: 'button', class: 'back', onclick: () => show('worlds') }, h('span', { 'aria-hidden': 'true' }, '\u2039'), h('span', { class: 'word' }, 'Multiworlds')),
    here ? h('div', { class: 'title' }, h('b', { title: here.label }, here.label), worldMenu(here)) : null] : h('div', { class: 'title' }, h('b', {}, 'Multiworlds')));
  fill($('nav'),
    S.inWorld ? st.games.map((other) => {
      const [text, colour] = sideLine(other);
      return item('game', S.page === 'game' && other === game, { game: other.id }, tile(other, 'small'),
        h('span', { class: 'who' }, h('span', { class: 'name' }, other.name), h('span', { class: `line2 ${colour}` }, text)));
    }) : [
      st.rooms.map((room) => h('button', { type: 'button', class: 'item', onclick: () => openWorld(room) }, stack(room, 'side'),
        h('span', { class: 'who' }, h('span', { class: 'name' }, room.label), worldLine(room)))),
      item('add', S.page === 'add', { adding: true, inWorld: false }, h('span', { class: 'tile small empty', 'aria-hidden': 'true' }, '+'), h('span', { class: 'who' }, 'Add a multiworld'))],
    h('span', { class: 'grow' }),
    st.update.state === 'ready' ? h('button', { type: 'button', class: 'item update', onclick: updateNow }, `Update to ${st.update.version}`) : null,
    S.inWorld ? item('archipelago', S.page === 'archipelago', null, 'Archipelago', fresh ? h('span', { class: 'count' }, fresh > 99 ? '99+' : fresh) : null) : null,
    item('host', S.page === 'host', null, 'Host', H.view && H.view.job.state === 'running' ? h('span', { class: 'count' }, 'generating') : null),
    item('library', S.page === 'library', null, 'Games'),
    item('yamls', S.page === 'yamls', null, 'Yamls'),
    item('settings', S.page === 'settings', null, 'Settings'));
}

// ---------------------------------------------------------------- multiworlds
function worldLine(room) {
  const running = room.games.filter((game) => game.running);
  const count = room.games.length;
  return h('span', { class: 'line2' + (running.length ? ' good' : '') }, running.length ? `${running.map((game) => game.name).join(', ')} running` : count ? `${count} game${count === 1 ? '' : 's'}` : 'Pick your player');
}

const stack = (room, place) => h('span', { class: 'stack' }, room.games.slice(0, 3).map((game) => tile(game, `small ${place}`)),
  room.games.length ? null : h('span', { class: 'tile small empty', 'aria-hidden': 'true' }, '?'));

const worldMenu = (room) => h('button', { class: 'more', type: 'button', 'aria-label': `More for ${room.label}`, onclick: (event) => openMenu(event.currentTarget, [
  ['Rename', () => renameWorld(room)],
  ['Change my games', () => openWorld(room, 'add')],
  room.url ? ['Open room page', () => openLink(room.url)] : null,
  ['Remove', () => removeWorld(room)],
]) }, '\u22ef');

async function openWorld(room, page = 'game') {
  if (S.state.room.id !== room.id) {
    if (!await attempt(() => api('POST', `/api/rooms/${room.id}/open`))) return;
    await freshState();
  }
  S.adding = false;
  show(page);
}

// The page may not have been told yet of what was just done.
async function freshState() {
  const state = await attempt(() => api('GET', '/api/state'));
  if (state) handle({ type: 'hello', state });
}

function renameWorld(room) {
  const dialog = $('dialog');
  const input = h('input', { type: 'text', value: room.name, placeholder: room.label, 'aria-label': 'Name', maxlength: '60', spellcheck: 'false' });
  fill(dialog, h('form', { onsubmit: async (event) => {
    event.preventDefault();
    if (await attempt(() => api('POST', `/api/rooms/${room.id}/name`, { name: input.value }))) dialog.close();
  } },
  h('h1', {}, 'Name this multiworld'), input,
  h('div', { class: 'buttons' }, h('span', { class: 'grow' }), h('button', { type: 'button', onclick: closeDialog }, 'Cancel'), h('button', { class: 'primary', type: 'submit' }, 'Save'))));
  dialog.showModal();
  input.select();
}

async function removeWorld(room) {
  if (!window.confirm(`Remove ${room.label} from Archway? Nothing on disk is deleted.`)) return;
  if (!await attempt(() => api('POST', `/api/rooms/${room.id}/remove`), 'Removed')) return;
  S.page = 'worlds';
  await freshState();
}

function renderWorlds() {
  const page = draw('worlds', renderWorlds);
  if (!page || S.page !== 'worlds') return;
  refill(page, 'worlds', h('header', { class: 'head low' }, h('div', { class: 'who' }, h('h1', {}, 'Multiworlds')),
    h('button', { class: 'primary', type: 'button', onclick: () => show('add', { adding: true, inWorld: false }) }, 'Add a multiworld')),
  h('div', { class: 'scroll' }, h('ul', { class: 'worlds' }, S.state.rooms.map((room) => h('li', {},
    h('button', { type: 'button', class: 'open', onclick: () => openWorld(room) }, stack(room, 'list'),
      h('span', { class: 'who' }, h('b', {}, room.label), h('span', { class: 'muted' }, [...new Set(room.games.map((game) => game.slot))].join(', ')), worldLine(room))),
    worldMenu(room))))));
}

// ---------------------------------------------------------------- updates
// Archway exits and the new version takes over this window: wait for it, then load its page.
async function updateNow() {
  if (!await attempt(() => api('POST', '/api/update/apply'))) return;
  S.updating = true;
  const old = S.state.app.version;
  $('stopped').textContent = `Updating to ${S.state.update.version}\u2026`;
  $('stopped').hidden = false;
  for (let tries = 0; tries < 60; tries += 1) {
    await new Promise((done) => { setTimeout(done, 1000); });
    const state = await api('GET', '/api/state').catch(() => null);
    if (state && (state.app.version !== old || tries > 20)) {
      sessionStorage.setItem('archway-updated', state.app.version === old ? '' : state.app.version);
      location.reload();
      return;
    }
  }
  $('stopped').textContent = 'Archway did not come back. Close this window and start it again.';
}

function updateText() {
  const { state, version, detail, checked } = S.state.update;
  return { idle: 'Not looked yet', checking: 'Looking\u2026', downloading: `Getting ${version}\u2026`, latest: `Up to date${checked ? `, looked ${clock(checked)}` : ''}`,
    ready: `${version} is ready. It is put in place when you close Archway.`, blocked: detail, failed: detail }[state] || '';
}

// ---------------------------------------------------------------- a game
// First what it still needs, and only once that is all there, Play. "Play anyway" in the menu is for a list that is wrong.
function renderGame() {
  const page = draw('game', renderGame);
  if (!page || S.page !== 'game') return;
  const game = currentGame();
  if (!game) { show('add'); return; }
  const waits = unfinished(game);
  refill(page, game.id, gameHead(game), h('div', { class: 'scroll body' },
    game.warning ? h('div', { class: 'note alert', role: 'alert' }, h('b', {}, 'Running without its mods. '), game.warning) : null,
    waits || S.setupOpen === game.id ? setupList(game, !waits) : null,
    game.problems.length && !waits && game.setup ? game.problems.map((problem) => h('div', { class: 'note' }, problem)) : null,
    game.problems.length || waits && !game.running ? null : readyList(game)));
}

function gameHead(game) {
  const starting = S.busy[game.id] || game.starting;
  const hero = picture(game, 'hero', 'head');
  if (hero) hero.style.objectPosition = `center ${game.art.at}%`;
  let main = null;
  if (!game.problems.length && (!unfinished(game) || starting || game.running)) {
    main = h('button', { class: 'primary big', type: 'button', disabled: !!starting || game.running, onclick: () => play(game, {}) }, starting ? 'Starting\u2026' : game.running ? 'Running' : 'Play');
  } else if (!game.setup && !game.checking) {
    main = h('button', { class: 'primary big', type: 'button', onclick: () => setupDialog(game) }, 'Set up');
  }
  const head = h('header', { class: 'head' }, hero, h('div', { class: 'shade' }),
    !hero || game.art.own ? tile(game, 'large') : null,
    h('div', { class: 'who' }, h('h1', {}, game.name), h('div', { class: 'slot' }, game.slot)),
    h('button', { class: 'more', type: 'button', 'aria-label': 'More', onclick: (event) => openMenu(event.currentTarget, [
      game.running ? ['Start again', () => play(game, { again: true })] : null,
      unfinished(game) && !game.problems.length && !game.running && !starting ? ['Play anyway', () => play(game, {})] : null,
      game.takes_file && S.state.room.url ? ['Get file again', () => attempt(() => api('POST', `/api/games/${game.id}/fetch`), 'File downloaded')] : null,
      game.takes_file && game.settings.patch ? ['Show file', () => attempt(() => api('POST', `/api/games/${game.id}/folder`))] : null,
      game.setup ? ['Setup', () => { S.setupOpen = game.id; renderPage(); }] : null,
      ['Slot and paths', () => setupDialog(game)],
      ['Launch steps', () => stepsDialog(game)],
      S.state.app.can_browse ? ['Change picture', () => choosePicture(game)] : null,
      game.art.own ? ['Remove my picture', () => attempt(() => api('POST', `/api/games/${game.id}/art`, { path: '' }), 'Picture removed')] : null,
      ['Remove', () => removeGame(game)],
    ]) }, '\u22ef'),
    main);
  if (!hero) head.style.background = ownColour(game.name, 20);
  return head;
}

// What there is to choose or to type before playing, one line each.
function readyList(game) {
  const { room, site } = S.state;
  const row = (label, ...controls) => h('li', {}, h('div', { class: 'grow' }, label), controls);
  const copied = (label, value) => row([h('span', { class: 'muted' }, label), ' ', h('span', { class: 'mono' }, value)],
    h('button', { type: 'button', 'aria-label': `Copy ${label.toLowerCase()}`, onclick: () => copy(value, label) }, 'Copy'));
  const web = site.slots[game.slot];
  const { options } = game.controller;
  let tracker = null;
  if (game.tracker.kind === 'poptracker' && game.setup && !game.setup.tracker) {
    tracker = row('PopTracker', h('button', { type: 'button', onclick: () => { S.setupOpen = game.id; renderPage(); } }, 'Set up'));
  } else if (game.tracker.kind === 'poptracker') {
    tracker = row(h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: game.tracker.enabled, onchange: (event) => setOption(game, { tracker: event.target.checked }) }), 'Open PopTracker with the game'),
      h('button', { type: 'button', onclick: () => play(game, { tracker_only: true }) }, 'Open now'));
  }
  return [
    game.running && game.after ? h('div', { class: 'note' }, game.after) : null,
    h('ul', { class: 'checklist' },
      game.connects_in_game && room.address ? [copied('Address', room.address), copied('Slot', game.slot)] : null,
      tracker,
      web ? row('Web tracker', h('button', { type: 'button', onclick: () => openLink(web) }, 'Open')) : null,
      options.length > 1 ? row('Controller', h('select', { 'aria-label': 'Controller', value: game.controller.value,
        onchange: (event) => { event.target.blur(); setOption(game, { controller: event.target.value }); } },
      options.map((option) => h('option', { value: option.id },
        option.id === 'auto' && game.controller.resolved_label ? `Auto (${game.controller.resolved_label})` : option.label)))) : null)];
}

// ---------------------------------------------------------------- setting a game up
// Archway looks again whenever the player comes back to the window, so installing something ticks it off.
async function loadSetup(game, body) {
  if (!game || !game.setup && !game.checking) return;
  const ask = (S.setupAsk[game.id] || 0) + 1;
  S.setupAsk[game.id] = ask;
  const result = await attempt(() => api('POST', `/api/games/${game.id}/setup`, body));
  if (!result || S.setupAsk[game.id] !== ask) return;
  S.setups[game.id] = result.items;
  renderPage();
}

function setupList(game, closable) {
  const items = S.setups[game.id];
  if (!items) return h('div', { class: 'muted' }, 'Looking\u2026');
  return checklist(items, {
    schema: game.settings_schema,
    set: async (item, path) => {
      await attempt(() => (item.setting ? api('POST', `/api/games/${game.id}/options`, { settings: { [item.setting]: path } }) : api('POST', '/api/settings', { tools: { [item.tool]: path } })));
      loadSetup(game);
    },
    fetch: S.state.room.url ? async () => { await attempt(() => api('POST', `/api/games/${game.id}/fetch`), 'File downloaded'); loadSetup(game); } : null,
    world: async () => { if (await installWorld({ profile: game.profile })) loadSetup(game); },
    which: { game: game.id },
    again: () => loadSetup(game),
    redraw: renderPage,
    program: async (path) => { await attempt(() => api('POST', `/api/games/${game.id}/options`, { settings: { game_exe: path } }), 'Play starts it now'); loadSetup(game); },
    tick: (item, on) => loadSetup(game, { tick: item.id, on }),
    close: closable ? () => { S.setupOpen = ''; renderPage(); } : null,
  });
}

// Downloads and installs by Archway. I.busy is the item being installed, I.choices the files to pick from.
const I = { busy: '', all: false, choices: null };
const installKey = (does, item) => `${does.which.game || does.which.key}/${item.id}`;

async function install(does, item, more) {
  I.busy = installKey(does, item);
  I.choices = null;
  does.redraw();
  let done = null;
  try {
    done = await api('POST', '/api/install', { ...does.which, item: item.id, ...more });
    if (done.choices) { I.choices = { key: I.busy, files: done.choices, text: done.text }; done = null; }
    else if (!I.all) say(done.unfinished ? `${item.label}: downloaded and unzipped. The guide says what to do with it.` : `${item.label} is installed`);
  } catch (error) {
    say(`${item.label}: ${error.message}`, true);
  }
  I.busy = '';
  does.again();
  return done;
}

// One after the other, in the order of the list: the game's loader comes before its mods.
async function installAll(does, items) {
  I.all = true;
  let count = 0;
  let open = false;
  for (const item of items) {
    const done = await install(does, item);
    if (done) count += 1;
    open = open || !!(done && done.unfinished);
    if (I.choices) break;
  }
  I.all = false;
  if (count) say(count === items.length ? (open ? 'Everything is downloaded. What is left for you is in the list.' : 'Everything is installed') : `${count} of ${items.length} installed. The rest needs you.`);
  does.again();
}

async function takeOut(does, item) {
  if (!window.confirm(`Take out ${item.label}? Archway removes the files it installed and puts back what was there before.`)) return;
  const done = await attempt(() => api('POST', '/api/install', { ...does.which, item: item.id, remove: true }));
  if (done) say(done.left ? `Taken out, except ${done.left} file${done.left === 1 ? '' : 's'} that changed since` : 'Taken out');
  does.again();
}

// What a game needs, each with what to do about it. does says what the buttons do: set, fetch, world, tick, close.
function checklist(items, does) {
  const row = (item) => {
    const spec = item.setting ? does.schema[item.setting] : { kind: 'file', label: item.label, pattern: '*.exe' };
    const choose = async () => {
      const picked = await attempt(() => api('POST', '/api/pick', { kind: spec.kind, title: spec.label, start: '', pattern: spec.pattern || '' }));
      if (picked && picked.path) does.set(item, picked.path);
    };
    const why = [item.detail, item.note].filter(Boolean).join('. ');
    const busy = I.busy === installKey(does, item);
    const choices = I.choices && I.choices.key === installKey(does, item) ? I.choices : null;
    const other = item.detail.includes('Archway has');           // a world file of another version
    return h('li', { class: item.done ? 'done' : '' },
      h('span', { class: 'mark', 'aria-label': item.done ? 'Done' : 'Missing' }, item.done ? '\u2713' : ''),
      h('div', { class: 'grow' }, item.label, why && !item.done ? h('div', { class: 'muted small' }, why) : other ? h('div', { class: 'muted small' }, item.detail) : null,
        choices ? h('div', { class: 'row wrap' }, h('span', { class: 'small' }, choices.text), choices.files.map((each) => h('button', { type: 'button', onclick: () => install(does, item, { file: each.file }) }, each.file))) : null,
        item.installed ? h('div', { class: 'small also' }, h('button', { type: 'button', class: 'link', disabled: !!I.busy, onclick: () => takeOut(does, item) }, 'Take out'),
          item.folder ? h('button', { type: 'button', class: 'link', onclick: () => attempt(() => api('POST', '/api/install', { ...does.which, item: item.id, open: true })) }, 'Open folder') : null) : null,
        !item.done && item.links.length ? h('div', { class: 'small also' }, item.links.map(([name, link]) => h('a', { href: link, target: '_blank', rel: 'noreferrer' }, name))) : null),
      item.program ? h('button', { type: 'button', title: item.program, onclick: () => does.program(item.program) }, 'Let Play start it') : null,
      item.done ? null : [
        item.install ? h('button', { type: 'button', class: 'primary', disabled: !!I.busy || I.all, onclick: () => install(does, item) }, busy ? 'Installing\u2026' : 'Install') : null,
        item.link ? h('a', { class: 'button', href: item.link, target: '_blank', rel: 'noreferrer' }, item.install || item.installed ? 'Page' : item.link_text) : null,
        item.setting === 'patch' && does.fetch ? h('button', { type: 'button', onclick: does.fetch }, 'Get file') : null,
        item.use ? h('button', { type: 'button', title: item.use, onclick: () => does.set(item, item.use) }, 'Use the one found') : null,
        (item.setting || item.tool) && !item.use && S.state.app.can_browse ? h('button', { type: 'button', onclick: choose }, 'Choose') : null],
      item.action === 'world' && (!item.done || other) ? h('button', { type: 'button', onclick: does.world }, 'Put in Archipelago') : null,
      item.can_tick ? h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: item.ticked,
        onchange: (event) => { event.target.blur(); does.tick(item, event.target.checked); } }), 'I have this') : null);
  };
  const needed = items.filter((item) => !item.optional);
  const optional = items.filter((item) => item.optional);
  const ready = needed.filter((item) => item.done).length;
  const waiting = [...needed, ...optional].filter((item) => item.install && !item.done);
  return h('section', { class: 'setup' },
    h('h2', {}, 'Setup ', h('span', { class: ready === needed.length ? 'good' : 'muted' }, ready === needed.length ? 'Ready' : `${ready} of ${needed.length} ready`),
      waiting.length > 1 ? h('button', { type: 'button', disabled: !!I.busy || I.all, onclick: () => installAll(does, waiting) }, I.all ? 'Installing\u2026' : `Install all ${waiting.length}`) : null,
      does.close ? h('button', { type: 'button', onclick: does.close }, 'Close') : null),
    h('ul', { class: 'checklist' }, needed.map(row)),
    optional.length ? [h('h2', {}, 'Optional'), h('ul', { class: 'checklist' }, optional.map(row))] : null);
}

// Puts the world file in Archipelago. One that is there already is only replaced after a yes.
async function installWorld(which) {
  try {
    await api('POST', '/api/library/install', which);
  } catch (error) {
    if (error.code !== 'exists') { say(error.message, true); return false; }
    if (!window.confirm(error.message) || !await attempt(() => api('POST', '/api/library/install', { ...which, replace: true }))) return false;
  }
  say('World file is in Archipelago. Restart Archipelago if it is open.');
  return true;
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
  const asNew = h('button', { type: 'button', hidden: true, onclick: () => save({ as_new: true }) }, 'Add as new multiworld');
  const row = h('div', { class: 'buttons' },
    room.address || room.url ? h('button', { type: 'button', onclick: check }, room.state === 'asleep' ? 'Wake' : 'Check') : null,
    h('span', { class: 'grow' }),
    h('button', { type: 'button', onclick: closeDialog }, 'Cancel'), anyway, asNew,
    h('button', { class: 'primary', type: 'submit' }, 'Save'));
  buttons = [...row.querySelectorAll('button')];
  fill(dialog, h('form', { onsubmit: (event) => { event.preventDefault(); save({}); } },
    h('h1', {}, 'Room'),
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
    const { plan, copied } = await api('POST', `/api/games/${game.id}/play`, options);
    const warning = (game.tracker.kind !== 'poptracker' || !game.setup || game.setup.tracker) && plan.warnings[0];
    const address = copied ? '. Address copied' : '';
    if (warning) { say(warning + address, true); return; }
    say(options.tracker_only ? 'Tracker opened' : `${game.name} started${address}${game.after ? `. ${game.after}` : ''}`);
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

// ---------------------------------------------------------------- adding a multiworld
function profileSelect(chosen) {
  return h('select', { value: chosen || 'ap_component', 'aria-label': 'Profile' },
    S.state.profiles.map((profile) => h('option', { value: profile.id }, profile.name)));
}

async function openAdded(id) {
  const state = await attempt(() => api('GET', '/api/state'));      // the page may not have been told of it yet
  if (state) S.state.games = state.games;
  show('game', { game: id });
}

async function addSlot(profile, slot) {
  const added = await attempt(() => api('POST', '/api/games', { profile, slot }));
  if (added) await openAdded(added.id);
  if (added && !added.setup && added.problems.length) setupDialog(added);
  return added;
}

async function loadPlayers() {
  S.playersAsked = true;
  const result = await attempt(() => api('POST', '/api/room/players'));
  if (result) Object.assign(S, { players: result.players, me: result.me });
  renderPage();
}

// First who the player is, which brings all games of that person; then those slots with a box each.
// A game Archway has no profile for also gets a choice of how it starts.
function choosePlayer() {
  const people = new Map();
  for (const player of S.players) people.set(player.player, [...(people.get(player.player) || []), player]);
  const names = [...people.keys()].sort((a, b) => (b === S.me) - (a === S.me) || a.localeCompare(b));
  const pick = (who) => {
    S.who = who;
    S.picked = new Set((people.get(who) || []).map((player) => player.slot));
    renderPage();
  };
  return [h('div', { class: 'people' }, names.map((name) => h('button', { type: 'button', class: 'person', onclick: () => pick(name) },
    h('b', { class: 'p-player' }, name, name === S.me ? h('span', { class: 'count' }, 'you, last time') : null),
    h('span', { class: 'muted' }, people.get(name).map((player) => player.game).join(', '))))),
  h('div', {}, h('button', { type: 'button', class: 'link', onclick: () => pick('') }, 'Pick single slots instead'))];
}

function playersTable() {
  if (!S.players) return null;
  const mine = mySlots();
  if (S.who === null && !mine.length) return choosePlayer();
  const rows = S.players.filter((player) => !S.who || player.player === S.who).map((player) => {
    const added = mine.includes(player.slot);
    const box = h('input', { type: 'checkbox', checked: added || S.picked.has(player.slot), disabled: added, 'aria-label': player.slot,
      onchange: (event) => { S.picked[event.target.checked ? 'add' : 'delete'](player.slot); count(); } });
    const select = added || player.known ? null : profileSelect(player.profile);
    return { player, added, box, select };
  });
  const add = async () => {
    const slots = rows.filter((row) => !row.added && row.box.checked)
      .map((row) => ({ slot: row.player.slot, game: row.player.game, profile: row.select ? row.select.value : row.player.profile }));
    const result = await attempt(() => api('POST', '/api/games/pick', { slots, player: S.who || '' }));
    if (!result) return;
    S.picked.clear();
    document.activeElement.blur();
    openAdded(result.added[0]);
  };
  const button = h('button', { class: 'primary', type: 'button', onclick: add });
  const count = () => {
    const many = rows.filter((row) => !row.added && row.box.checked).length;
    button.textContent = many ? `Add ${many} game${many === 1 ? '' : 's'}` : 'Tick your games';
    button.disabled = !many;
  };
  count();
  return [h('table', {}, h('tbody', {}, rows.map((row) => h('tr', {},
    h('td', {}, h('label', { class: 'check' }, row.box, h('span', { class: 'p-player' }, row.player.slot))),
    h('td', { class: 'muted' }, row.player.game), h('td', { class: 'tight' }, row.select))))),
  h('div', { class: 'row' }, rows.some((row) => !row.added) ? button : null,
    mine.length ? null : h('button', { type: 'button', onclick: () => { S.who = null; S.picked.clear(); renderPage(); } }, 'Back'))];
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

// Also the first page a new player sees: the room link, then who they are in that room.
function renderAdd() {
  const page = draw('add', renderAdd);
  if (!page) return;
  if (S.page !== 'add') return;
  const { room, rooms } = S.state;
  const known = !S.adding && (room.url || room.address);
  if (known && room.url && !S.players && !S.playersAsked) loadPlayers();
  const [title, line] = !known ? [rooms.length ? 'Add a multiworld' : 'Welcome to Archway', 'Paste the room link your host sent you.']
    : S.state.games.length ? ['Change my games', room.url ? 'Tick the slots that are yours too.' : 'Type the slot name, as it is in your yaml.']
      : !S.players ? ['Your games', room.url ? 'Reading the room page\u2026' : 'Type your slot name, as it is in your yaml.']
        : S.who === null ? ['Which player are you?', 'All of that player\u2019s games are added.'] : [S.who || 'Your games', 'Untick what is not yours.'];
  refill(page, `add ${known} ${S.who}`, h('header', { class: 'head low' }, h('div', { class: 'who' }, h('h1', {}, title), h('div', { class: 'slot' }, line))),
    h('div', { class: 'scroll' }, h('div', { class: 'start' },
      known ? [playersTable(), !S.players || S.who === '' || S.state.games.length ? [S.players ? h('div', { class: 'muted' }, 'Or add one by its name') : null, addByName()] : null]
        : h('form', { onsubmit: async (event) => {
          event.preventDefault();
          const input = event.target.elements.link;
          input.blur();
          S.looking = input.value;
          renderPage();
          const added = await attempt(() => api('POST', '/api/rooms', { text: input.value }));
          const typed = S.looking;
          S.looking = '';
          if (!added) { renderPage(); $('page-add').querySelector('[name=link]').value = typed; return; }
          S.adding = false;
          S.page = 'game';                                  // which is the choice of a player while there are no games
          await freshState();
        } },
        h('input', { type: 'text', name: 'link', class: 'grow', value: S.looking, placeholder: 'https://archipelago.gg/room/\u2026', 'aria-label': 'Room link, or an address with its port', spellcheck: 'false' }),
        h('button', { class: 'primary', type: 'submit', disabled: !!S.looking }, S.looking ? 'Looking\u2026' : 'Find')))));
}

// ---------------------------------------------------------------- Archipelago: the text client
// Words, order and colours are those of Archipelago's own client, so nobody has to learn them again.
const LINES = 500;
const person = (name) => h('span', { class: 'p-player' + (mySlots().includes(name) ? ' me' : '') }, name);
const thing = (name, flags) => h('span', { class: 'p-item ' + itemClass(flags) }, name);
const place = (name) => h('span', { class: 'p-location' }, name);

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

function clock(seconds) {
  return new Date(seconds * 1000).toLocaleString([], { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}

function renderArchipelago() {
  const page = draw('archipelago', renderArchipelago);
  if (!page || S.page !== 'archipelago') return;
  const { feed, site } = S.state;
  const slots = mySlots();
  if (!slots.includes(S.slot)) S.slot = feed.primary || slots[0] || '';
  const tab = (id, label) => h('button', { type: 'button', class: S.tab === id ? 'on' : '', 'aria-current': S.tab === id ? 'page' : null, onclick: () => show('archipelago', { tab: id }) }, label);
  const joined = feed.state !== 'off' && feed.state !== 'failed';
  const top = $('items') ? $('items').scrollTop : 0;
  refill(page, S.tab,
    h('div', { class: 'tabs' },
      h('button', { type: 'button', class: 'side', title: S.noSide ? 'Show games' : 'Hide games', 'aria-label': S.noSide ? 'Show games' : 'Hide games', onclick: toggleSide }, S.noSide ? '\u00bb' : '\u00ab'),
      h('nav', { 'aria-label': 'Views' }, tab('log', 'Log'), tab('items', 'Items'), tab('checks', 'Checks'), tab('hints', 'Hints')), h('span', { class: 'grow' }),
      h('span', { class: 'muted' }, feed.state === 'connected' ? 'Live' : feed.state === 'connecting' ? '' : site.multiworld ? 'Updates once a minute' : ''),
      slots.length > 1 ? h('select', { 'aria-label': 'Slot', value: S.slot, onchange: (event) => { S.slot = event.target.value; event.target.blur(); renderPage(); loadItems(); if (viewing('checks')) openChecks(); } },
        slots.map((slot) => h('option', { value: slot }, slot))) : null,
      h('button', { type: 'button', disabled: !S.slot, onclick: () => attempt(() => api('POST', joined ? '/api/feed/disconnect' : '/api/feed/connect', { slot: S.slot })) },
        feed.state === 'connecting' ? 'Connecting\u2026' : joined ? 'Disconnect' : 'Connect'),
      site.multiworld ? h('button', { type: 'button', onclick: () => openLink(site.multiworld) }, 'Web tracker') : null),
    S.tab === 'log' ? [h('div', { id: 'log' }), commandLine()] : S.tab === 'items' ? itemsView() : S.tab === 'checks' ? checksView() : hintsView());
  if (S.tab === 'log') { S.unread = 0; fillLog(true); }
  if (S.tab === 'items') fillItems(top);
  if (S.tab === 'checks') fillChecks();
}

// ---------------------------------------------------------------- autofill
// As in Archipelago's own client: names appear while typing, the matching letters in bold. Arrow keys
// choose, Enter or Tab or a click fills the name in, and Enter again sends it.
const COMMANDS = ['!hint ', '!hint_location ', '!missing', '!checked', '!remaining', '!players', '!status', '!release', '!collect', '!getitem ', '!alias ', '!countdown ', '!help'];
const SUGGESTED = 40;
const forSlot = () => (S.items && S.items.slot === S.slot ? S.items : { items: [], checks: [] });
const matters = (item) => (item.known && item.max === 0 && !item.got ? -1 : item.flags & 1 ? 2 : item.flags & 2 ? 1 : 0);
const itemChoices = () => forSlot().items.filter((item) => matters(item) >= 0).map((item) => ({ name: item.name, colour: 'p-item ' + itemClass(item.flags), rank: matters(item) }));
const checkChoices = () => forSlot().checks.map((name) => ({ name, colour: 'p-location', rank: 0, note: 'check' }));

function isCheck(text) {
  const { items, checks } = forSlot();
  const same = (name) => name.toLowerCase() === text.toLowerCase();
  return !items.some((item) => same(item.name)) && checks.some(same);
}

function commandChoices(text) {
  const hint = /^!hint(_location)?\s+/i.exec(text);
  if (hint) return { start: hint[0].length, find: text.slice(hint[0].length), from: hint[1] ? checkChoices() : itemChoices() };
  return { start: 0, find: /^![a-z_]*$/i.test(text) ? text : '', from: COMMANDS.map((name) => ({ name, colour: '', rank: 0 })) };
}

function suggestions(find, from) {
  const text = find.trim().toLowerCase();
  if (!text) return [];
  const place = (name) => {
    const at = name.toLowerCase().indexOf(text);
    return at < 0 ? 9 : at === 0 ? 0 : /[^\p{L}\p{N}]/u.test(name[at - 1]) ? 1 : 2;       // the start, the start of a word, anywhere
  };
  return from.map((choice) => ({ ...choice, place: place(choice.name) })).filter((choice) => choice.place < 9)
    .sort((a, b) => a.place - b.place || b.rank - a.rank || a.name.localeCompare(b.name)).slice(0, SUGGESTED);
}

function autofill(input, choicesFor) {
  const list = h('div', { class: 'suggest', role: 'listbox', hidden: true });
  let shown = [];
  let at = -1;
  const close = () => { list.hidden = true; shown = []; at = -1; };
  const choose = (index) => {
    input.value = input.value.slice(0, choicesFor(input.value).start) + shown[index].name;
    close();
    input.focus();
    if (input.value.endsWith(' ')) open();
  };
  const mark = (index) => {
    at = index;
    [...list.children].forEach((row, i) => { row.classList.toggle('on', i === at); row.setAttribute('aria-selected', i === at); if (i === at) row.scrollIntoView({ block: 'nearest' }); });
  };
  function open() {
    const { find, from } = choicesFor(input.value);
    const text = find.trim();
    shown = suggestions(find, from);
    if (!shown.length || shown.some((choice) => choice.name.trim().toLowerCase() === text.toLowerCase())) { close(); return; }
    fill(list, shown.map((choice, i) => {
      const start = choice.name.toLowerCase().indexOf(text.toLowerCase());
      return h('div', { role: 'option', onmousedown: (event) => { event.preventDefault(); choose(i); } },
        h('span', { class: choice.colour }, choice.name.slice(0, start), h('b', {}, choice.name.slice(start, start + text.length)), choice.name.slice(start + text.length)),
        choice.note ? h('span', { class: 'muted' }, choice.note) : null);
    }));
    list.hidden = false;
    mark(0);
  }
  input.setAttribute('autocomplete', 'off');
  input.addEventListener('focus', async () => {
    if (forSlot().items.length) return;
    await loadItems();
    if (document.activeElement === input) open();              // something was typed before the names were there
  });
  input.addEventListener('input', open);
  input.addEventListener('blur', close);
  input.addEventListener('keydown', (event) => {
    if (list.hidden) return;
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (step) mark((at + step + shown.length) % shown.length);
    else if (event.key === 'Enter' || event.key === 'Tab') choose(at);
    else if (event.key === 'Escape') close();
    else return;
    event.preventDefault();
  });
  return h('span', { class: 'autofill grow' }, input, list);
}

function commandLine() {
  return h('form', { class: 'say', onsubmit: async (event) => {
    event.preventDefault();
    const input = event.target.elements.text;
    const text = input.value.trim();
    if (text && await attempt(() => api('POST', '/api/feed/say', { slot: S.slot, text }))) input.value = '';
  } },
  autofill(h('input', { type: 'text', name: 'text', class: 'grow', placeholder: `Message or !command as ${S.slot}`, 'aria-label': 'Message or !command', disabled: !S.slot }), commandChoices),
  h('button', { type: 'submit', disabled: !S.slot }, 'Send'),
  h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: S.onlyMine, onchange: (event) => { S.onlyMine = event.target.checked; event.target.blur(); fillLog(true); } }), 'Only mine'));
}

// The log is what every player found, read from the room's page, together with what was said and
// done while connected. A find heard while connected is not repeated when the room's page has it too.
async function openLog() {
  await loadLog();
  if (S.state.room.url) { await attempt(() => api('POST', '/api/log/refresh')); await loadLog(); }
  seen(true);
}

async function loadLog() {
  const result = await attempt(() => api('GET', '/api/log'));
  if (!result) return;
  S.log = result.rows;
  S.state.site = result.site;
  renderSide();
  fillLog();
}

// Everything on the page counts as seen; the line that says where the news begins stays until the next visit.
async function seen(arrived) {
  const { site } = S.state;
  if (!site.new || !viewing('log') || !document.hasFocus()) return;
  if (arrived) { S.newSince = site.since; fillLog(); }
  await attempt(() => api('POST', '/api/log/read'));
}

const mineToo = (row) => mySlots().some((slot) => slot === row.finder || slot === row.receiver);
const wantedLine = (entry) => !S.onlyMine || entry.mine;

function rowLine(row) {
  return h('div', { class: 'line', title: row.time ? `Found ${row.by ? 'before ' : ''}${clock(row.time)}` : null },
    row.finder === row.receiver ? [person(row.finder), ' found their ', thing(row.item, row.flags)] : [person(row.finder), ' sent ', thing(row.item, row.flags), ' to ', person(row.receiver)],
    ' (', place(row.location), ')');
}

const entryLine = (entry) => h('div', { class: 'line', title: clock(entry.time) }, entry.parts.map(partNode));

function fillLog(toEnd) {
  const box = $('log');
  if (!box) return;
  const heard = new Set(S.entries.filter((entry) => entry.type === 'ItemSend').map((entry) => `${entry.sender_name}|${entry.location}`));
  const lines = [
    ...(S.log || []).filter((row) => !heard.has(`${row.finder}|${row.location}`) && (!S.onlyMine || mineToo(row))).reverse().map((row) => [row.time, rowLine, row]),
    ...S.entries.filter(wantedLine).map((entry) => [entry.time, entryLine, entry]),
  ].sort((a, b) => a[0] - b[0]);
  const shown = lines.slice(-S.limit);
  const fresh = S.newSince ? shown.findIndex(([time]) => time > S.newSince) : -1;
  const nodes = shown.map(([, draws, what]) => draws(what));
  if (fresh > 0) nodes.splice(fresh, 0, h('div', { class: 'line since' }, 'New since you last looked'));
  if (lines.length > shown.length || (!S.allHistory && S.entries.length >= 250)) nodes.unshift(h('div', { class: 'line' }, h('button', { class: 'link', type: 'button', onclick: showOlder }, 'Show older')));
  if (!nodes.length) nodes.push(h('div', { class: 'line muted' }, S.log === null ? 'Loading\u2026' : S.state.room.url ? 'Nothing yet' : 'Connect to see the log'));
  const fromEnd = box.scrollHeight - box.scrollTop;
  const atEnd = toEnd || fromEnd - box.clientHeight < 60;
  const { scrollTop } = box;
  fill(box, nodes);
  box.scrollTop = atEnd ? box.scrollHeight : S.older ? box.scrollHeight - fromEnd : scrollTop;
}

async function showOlder() {
  S.limit += 2000;
  if (!S.allHistory) {
    const result = await attempt(() => api('GET', '/api/history'));
    if (result) { S.entries = result.entries; S.allHistory = true; }
  }
  S.older = true;                      // what is on screen stays where it is; the older lines go above it
  fillLog();
  S.older = false;
}

function addEntry(entry) {
  if (!viewing('log')) { S.unread += 1; renderSide(); }
  if ((viewing('hints') || viewing('items')) && entry.type === 'CommandResult') say(entry.parts.map((part) => part.text).join(''), true);   // why a hint was refused
  const box = $('log');
  if (!box || !viewing('log') || !wantedLine(entry)) return;
  const atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
  if (S.entries.length === 1 && !(S.log || []).length) fill(box);
  box.append(entryLine(entry));
  if (atEnd) box.scrollTop = box.scrollHeight;
}

// ---------------------------------------------------------------- hints
const HINT_STATUS = { 0: ['Unspecified', ''], 10: ['No Priority', 'p-item useful'], 20: ['Avoid', 'p-item trap'], 30: ['Priority', 'p-item progression'] };
const HINT_COLUMNS = [['receiving_name', 'Receiving Player'], ['item', 'Item'], ['finding_name', 'Finding Player'], ['location', 'Location'], ['entrance', 'Entrance'], ['status', 'Status']];

function allHints() {
  const found = new Map();
  for (const hint of Object.values(S.state.hints || {}).flat()) found.set([hint.receiving, hint.finding, hint.location, hint.item].join('|'), hint);
  const [key, down] = S.hintSort;
  const way = down ? -1 : 1;
  const rank = (hint) => (hint.found ? -1 : hint.status);
  return [...found.values()].sort((a, b) => (key === 'status' ? way * (rank(a) - rank(b)) : way * a[key].localeCompare(b[key])) || a.item.localeCompare(b.item));
}

function hintsView() {
  const { feed } = S.state;
  const session = feed.slots.find((slot) => slot.name === S.slot && slot.state === 'connected');
  const points = session && session.hint_points !== null
    ? `${session.hint_points} points` + (session.hint_cost !== null ? `, a hint costs ${session.hint_cost}` : '') : '';
  const hints = allHints().filter((hint) => S.showFound || !hint.found);
  const sort = (key) => { S.hintSort = [key, S.hintSort[0] === key ? !S.hintSort[1] : key === 'status']; renderPage(); };

  return [
    h('div', { class: 'scroll hints' }, h('table', {},
      h('thead', {}, h('tr', {}, HINT_COLUMNS.map(([key, title]) => h('th', { 'aria-sort': S.hintSort[0] === key ? (S.hintSort[1] ? 'descending' : 'ascending') : null },
        h('button', { class: 'link', type: 'button', onclick: () => sort(key) }, title, S.hintSort[0] === key ? (S.hintSort[1] ? ' \u25be' : ' \u25b4') : ''))))),
      h('tbody', {}, hints.length ? hints.map((hint) => {
        const [word, colour] = hint.found ? ['Found', 'p-location'] : (HINT_STATUS[hint.status] || HINT_STATUS[0]);
        return h('tr', {}, h('td', {}, person(hint.receiving_name)), h('td', {}, thing(hint.item, hint.flags)), h('td', {}, person(hint.finding_name)),
          h('td', {}, place(hint.location)), h('td', {}, h('span', { class: 'p-entrance' }, hint.entrance || 'Vanilla')), h('td', { class: 'tight' }, h('span', { class: colour }, word)));
      }) : h('tr', {}, h('td', { class: 'muted', colspan: 6 }, 'No open hints'))))),
    h('form', { class: 'say', onsubmit: async (event) => {
      event.preventDefault();
      const input = event.target.elements.wanted;
      const text = input.value.trim();
      const check = isCheck(text);
      if (text && await attempt(() => api('POST', '/api/hints/request', { slot: S.slot, [check ? 'check' : 'item']: text }), 'Hint requested')) input.value = '';
    } },
    autofill(h('input', { type: 'text', name: 'wanted', class: 'grow', placeholder: `Item or check to hint as ${S.slot}`, 'aria-label': 'Item or check to hint', disabled: !S.slot }),
      (text) => ({ start: 0, find: text, from: [...itemChoices(), ...checkChoices()] })),
    h('button', { type: 'submit', disabled: !S.slot }, 'Hint'),
    points ? h('span', { class: 'muted' }, points) : null,
    h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: S.showFound, onchange: (event) => { S.showFound = event.target.checked; event.target.blur(); renderPage(); } }), 'Show found'))];
}

// ---------------------------------------------------------------- items
// Every important item of the slot's game in the game's own groups (magic, keyblades, keys): what is
// still missing first, where a hinted one is, and a button to ask for the rest. What the player has comes from the log's sources, so this needs no connection.
let itemsAsked = 0;

async function loadItems() {
  const { slot } = S;
  if (!slot) return;
  itemsAsked += 1;
  const mine = itemsAsked;
  const result = await api('GET', '/api/items/list?slot=' + encodeURIComponent(slot)).catch(() => null);
  if (!result || mine !== itemsAsked || slot !== S.slot) return;      // a later question is already on its way
  S.items = result;
  if (viewing('items')) fillItems();
}

function pointsLine() {
  const { feed } = S.state;
  const live = feed.slots.some((slot) => slot.name === S.slot && slot.state === 'connected');
  const told = feed.points[S.slot];
  if (!told) {
    return h('div', { class: 'points' }, h('span', { class: 'muted' }, feed.state === 'connecting' ? 'Connecting\u2026' : 'Hint points show once you are connected'),
      feed.state === 'connecting' ? null : connectAs());
  }
  const { points, cost } = told;
  const more = cost && points < cost && told.per_check ? Math.ceil((cost - points) / told.per_check) : 0;
  const hints = cost ? Math.floor(points / cost) : 0;
  return h('div', { class: 'points' },
    h('b', {}, points), h('span', {}, `hint point${points === 1 ? '' : 's'}`),
    h('span', { class: 'muted' }, cost === 0 ? 'Hints are free' : cost === null ? '' : `A hint costs ${cost}. ` +
      (hints ? `You can ask for ${hints}.` : more ? `${more} more check${more === 1 ? '' : 's'} until you can ask.` : 'Not enough yet.')),
    live ? null : [h('span', { class: 'muted' }, '(when last connected)'), connectAs()]);
}

const connectAs = () => h('button', { type: 'button', class: 'link', disabled: !S.slot, onclick: () => attempt(() => api('POST', '/api/feed/connect', { slot: S.slot })) }, `Connect as ${S.slot}`);

function itemsView() {
  return [
    h('div', { class: 'bar' }, pointsLine(), h('span', { class: 'grow' }),
      h('input', { type: 'text', class: 'find', value: S.itemFind, placeholder: 'Find any item', 'aria-label': 'Find any item', autocomplete: 'off',
        oninput: (event) => { S.itemFind = event.target.value; fillItems(); } })),
    h('div', { class: 'scroll items', id: 'items' })];
}

// Spending points cannot be undone, so the button asks once more, in place.
let spendTimer = 0;
function hintButton(item) {
  const told = S.state.feed.points[S.slot];
  const live = S.state.feed.slots.some((slot) => slot.name === S.slot && slot.state === 'connected');
  const poor = live && told && told.cost && told.points < told.cost;
  const asking = S.spend === item.name;
  return h('button', { type: 'button', class: asking ? 'primary' : '', disabled: poor, title: poor ? 'Not enough hint points' : null, 'aria-label': `Hint ${item.name}`,
    onclick: async () => {
      clearTimeout(spendTimer);
      if (!asking) {
        S.spend = item.name;
        spendTimer = setTimeout(() => { S.spend = ''; if (viewing('items')) fillItems(); }, 5000);
        fillItems();
        return;
      }
      S.spend = '';
      fillItems();
      await attempt(() => api('POST', '/api/hints/request', { slot: S.slot, item: item.name }), `Asked for ${item.name}`);
    } }, asking ? (told && told.cost ? `Spend ${told.cost}?` : 'Ask?') : 'Hint');
}

const gone = (item) => item.known && item.max === 0 && !item.got && !item.hints.length;      // the player's yaml leaves it out
const KEY_SHARE = 2;                   // an item with this percentage of the checks behind it is a big one

const TOP = 8;                         // so many of the most important missing items are named at the top
const LONG = 30;                       // a group with more items than this starts closed
const surely = (item) => (item.known && item.min > 0) || item.got > 0;
const lacking = (item) => (surely(item) ? item.got < item.min : !gone(item));

function itemCell(item, hinted) {
  // How many there are is only said where every world has the same number.
  const count = item.known && item.min === item.max && item.max > 0 ? (item.max > 1 ? `${item.got}/${item.max}` : '') : item.got ? `have ${item.got}` : '';
  const all = item.known && item.got + item.hints.length >= Math.max(1, item.max);
  const weight = [item.share ? `About ${item.share}% of the checks need it` : '', item.goal ? 'The goal usually needs it' : ''].filter(Boolean).join('. ');
  const note = hinted || !item.known ? '' : gone(item) ? 'not in your world' : surely(item) ? (item.hints.length ? 'hinted' : '') : 'maybe absent';
  return h('div', { class: 'cell' + (hinted || lacking(item) ? '' : ' had'), title: weight || null },
    h('div', { class: 'grow' }, thing(item.name, item.flags), count ? h('span', { class: 'count' }, count) : null, note ? h('span', { class: 'note-line', title: note === 'maybe absent' ? 'Not every world has it, and the room does not tell' : null }, note) : null,
      (hinted ? item.hints : []).map((hint) => h('div', { class: 'where' }, place(hint.location), ' in ', person(hint.finding_name), '\u2019s world', hint.entrance ? [' at ', h('span', { class: 'p-entrance' }, hint.entrance)] : null))),
    all || hinted || gone(item) ? null : hintButton(item));
}

function fillItems(top) {
  const box = $('items');
  if (!box) return;
  const list = S.items && S.items.slot === S.slot ? S.items : null;
  if (!list) { fill(box, h('p', { class: 'muted' }, 'Loading\u2026')); return; }
  const find = S.itemFind.trim().toLowerCase();
  const wanted = list.items.filter((item) => (find ? item.name.toLowerCase().includes(find) || item.group.toLowerCase().includes(find) : !gone(item) && (item.flags & 3 || item.hints.length)));
  const key = (item) => item.goal || item.share >= KEY_SHARE;
  const open = (item) => lacking(item) && !(item.known && item.got + item.hints.length >= Math.max(1, item.max));
  // Within a group: what is surely missing, then what may be, then what the player has. The weightiest first.
  const rank = (item) => (!lacking(item) ? 3 : !surely(item) ? 2 : item.flags & 1 ? 0 : 1);
  wanted.sort((a, b) => rank(a) - rank(b) || b.goal - a.goal || b.share - a.share || a.name.localeCompare(b.name, undefined, { numeric: true }));
  const hinted = wanted.filter((item) => item.hints.length);
  const urgent = wanted.filter((item) => key(item) && surely(item) && open(item)).slice(0, TOP);
  const titles = [...list.groups, ''].filter((title) => wanted.some((item) => item.group === title));
  const id = (title) => `${S.slot}|${title}`;

  const section = (title, name, items, count, shown, where) => h('details', { 'data-group': title, open: find ? true : S.itemsOpen[id(title)] === undefined ? shown : S.itemsOpen[id(title)],
    ontoggle: (event) => { if (!S.itemFind.trim()) S.itemsOpen[id(title)] = event.target.open; } },
  h('summary', {}, name, h('span', { class: 'count' }, count)), h('div', { class: 'cells' }, items.map((item) => itemCell(item, where))));
  const group = (title) => {
    const items = wanted.filter((item) => item.group === title);
    const total = items.reduce((sum, item) => sum + Math.max(item.min, item.got), 0);
    const have = items.reduce((sum, item) => sum + item.got, 0);
    const count = !total ? '' : have >= total && !items.some((item) => surely(item) && lacking(item)) ? `all ${total}` : `${have} of ${total}`;
    return section(title, title || (list.groups.length ? 'Other' : 'Items'), items, count, titles.length === 1 || (items.length <= LONG && items.some((item) => key(item) && open(item))));
  };
  const go = (item) => {
    const target = [...box.querySelectorAll('details')].find((each) => each.dataset.group === item.group);
    target.open = true;
    target.scrollIntoView({ block: 'start' });
  };
  const scrollTop = top === undefined ? box.scrollTop : top;
  fill(box,
    list.known || find ? null : h('p', { class: 'muted' }, 'Archway does not know which items matter in this game. Find one by name to ask for it.'),
    hinted.length ? section('hinted', 'Hinted, go and get', hinted, hinted.length, true, true) : null,
    urgent.length && titles.length > 1 && !find ? h('div', { class: 'urgent' }, h('b', {}, 'Most important missing'),
      urgent.map((item) => h('button', { type: 'button', class: 'link', title: `Show ${item.group || 'Other'}`, onclick: () => go(item) }, thing(item.name, item.flags)))) : null,
    titles.map(group),
    !wanted.length ? h('p', { class: 'muted' }, !find ? '' : list.items.length ? 'No item with that name' : 'Connect to see the items of this game') : null);
  box.scrollTop = scrollTop;
}

// ---------------------------------------------------------------- checks
// What the slot can reach now, from Universal Tracker, which runs hidden inside Archipelago.
let checksAsked = 0;

async function openChecks(again) {
  const { slot } = S;
  if (!slot) return;
  checksAsked += 1;
  const mine = checksAsked;
  const result = await attempt(() => api('POST', '/api/checks', { slot, again: !!again }));
  if (!result || mine !== checksAsked || slot !== S.slot) return;
  S.checks = result;
  if (viewing('checks')) fillChecks();
}

function checksView() {
  return [h('div', { class: 'bar' }, h('span', { id: 'checks-count' }), h('span', { class: 'grow' }),
    h('input', { type: 'text', class: 'find', value: S.checkFind, placeholder: 'Find a check', 'aria-label': 'Find a check', autocomplete: 'off', oninput: (event) => { S.checkFind = event.target.value; fillChecks(); } }),
    h('button', { class: 'more', type: 'button', 'aria-label': 'More', onclick: (event) => openMenu(event.currentTarget, [
      ['Choose the yaml', chooseTrackerYaml], ['Start the tracker again', () => { S.checks = null; fillChecks(); openChecks(true); }],
      ['About Universal Tracker', () => openLink('https://github.com/FarisTheAncient/Archipelago/releases?q=Tracker')]]) }, '\u22ef')),
  h('div', { class: 'scroll items', id: 'checks' })];
}

async function chooseTrackerYaml() {
  const picked = await attempt(() => api('POST', '/api/pick', { kind: 'file', title: `The yaml ${S.slot} was generated with`, start: '', pattern: '*.yaml' }));
  if (!picked || !picked.path) return;
  const result = await attempt(() => api('POST', '/api/checks/yaml', { slot: S.slot, path: picked.path }));
  if (result) { S.checks = result; fillChecks(); }
}

async function setUpTracker(event) {
  event.target.disabled = true;
  event.target.textContent = 'Getting it\u2026';
  if (await attempt(() => api('POST', '/api/checks/setup'), 'Universal Tracker is in Archipelago')) S.checks = null;
  fillChecks();
  openChecks(true);
}

// What is in the way, and the button that helps.
function trackerProblem(view) {
  const button = (label, onclick, main) => h('button', { type: 'button', class: main ? 'primary' : '', onclick }, label);
  const again = button('Try again', () => { S.checks = null; fillChecks(); openChecks(true); });
  const details = view.detail ? h('details', { class: 'muted small' }, h('summary', {}, 'Details'), h('pre', {}, view.detail)) : null;
  const say_ = (text, ...buttons) => h('div', { class: 'start' }, h('p', {}, text), h('div', { class: 'row wrap' }, buttons), details);
  switch (view.problem) {
    case 'setup': return say_('This page shows which checks you can reach right now, for nearly every game. It uses Universal Tracker, a free add-on for Archipelago. Archway gets it from its page on GitHub and puts it in your Archipelago; you never have to open it.',
      button('Set it up', setUpTracker, true));
    case 'world': return say_(`Your Archipelago does not have the world of ${view.game}. The tracker needs the version your multiworld was generated with.`,
      view.own_world ? button('Put it in Archipelago', async () => { if (await installWorld({ profile: view.own_world })) { await api('POST', '/api/checks/restart').catch(() => null); openChecks(true); } }, true)
        : button('Find it under Games', () => { L.key = ''; L.find = view.game; show('library'); }, true), again);
    case 'yaml': return say_(`${view.game} does not tell the tracker how it was generated, so it needs your yaml. Archway found none for ${view.slot}.`, button('Choose the yaml', chooseTrackerYaml, true), again);
    case 'refused': return say_(`The author of ${view.game} has switched the tracker off for this game, or for the options you chose.`);
    case 'generate': return say_(`The tracker could not rebuild ${view.slot}. Usually the yaml is not the one it was generated with, or the world is another version.`, button('Choose the yaml', chooseTrackerYaml, true), again);
    default: return say_('The tracker stopped.', again);
  }
}

function fillChecks() {
  const box = $('checks');
  if (!box) return;
  const view = S.checks && S.checks.slot === S.slot ? S.checks : null;
  const count = $('checks-count');
  fill(count);
  if (!view) { fill(box, h('p', { class: 'muted' }, 'Loading\u2026')); return; }
  if (view.state === 'problem') { fill(box, trackerProblem(view)); return; }
  if (view.state === 'offline') { fill(box, h('p', {}, 'The tracker follows your slot while it is connected. ', connectAs())); return; }
  if (view.state !== 'ready') { fill(box, h('p', { class: 'muted' }, 'Starting the tracker. The first time takes a moment, because Archipelago loads all its games.')); return; }
  fill(count, h('b', {}, view.reach.length), ' to do now', h('span', { class: 'muted' }, `, ${view.done} of ${view.total} done`));
  const find = S.checkFind.trim().toLowerCase();
  const fits = (check) => !find || check.name.toLowerCase().includes(find) || check.region.toLowerCase().includes(find);
  const reach = view.reach.filter(fits);
  const cell = (check, region) => h('div', { class: 'cell' }, h('div', { class: 'grow' }, place(check.name), region && readable && check.region && check.region !== check.name ? h('span', { class: 'note-line' }, check.region) : null,
    check.hint ? h('div', { class: 'where' }, 'has ', thing(check.hint.item, check.hint.flags), ' for ', person(check.hint.for)) : null));
  const section = (id, title, checks, shown, region) => (checks.length ? h('details', { open: find ? true : S.checksOpen[id] === undefined ? shown : S.checksOpen[id],
    ontoggle: (event) => { if (!S.checkFind.trim()) S.checksOpen[id] = event.target.open; } },
  h('summary', {}, title, h('span', { class: 'count' }, checks.length)), h('div', { class: 'cells' }, checks.map((check) => cell(check, region)))) : null);
  const byName = (a, b) => a.name.localeCompare(b.name, undefined, { numeric: true });
  const wanted = reach.filter((check) => check.hint && check.hint.flags & 1);
  // By the game's own regions, or by how the names begin where it has a region for nearly every check.
  const by = (key) => {
    const found = new Map();
    for (const check of [...reach].sort(byName)) found.set(key(check), [...(found.get(key(check)) || []), check]);
    return found;
  };
  const useful = (groups) => groups.size > 1 && groups.size <= Math.max(3, reach.length * 0.6);
  const readable = reach.filter((check) => /_|[a-z][A-Z]/.test(check.region)).length < reach.length / 2;
  const regions = [by((check) => check.region), by((check) => (/^(.+?)(?: - |: )/.exec(check.name) || ['', ''])[1])].find((groups, at) => useful(groups) && (at || readable)) || new Map();
  const grouped = regions.size > 0;
  const top = box.scrollTop;
  const notes = [
    view.goal ? h('p', { class: 'good' }, 'You have everything you need to finish your goal.') : null,
    view.unsure.length ? h('p', { class: 'warn' }, `Your yaml left these to chance, and the game does not tell what came out: ${view.unsure.join(', ')}. The list may be off.`) : null,
    view.unknown ? h('p', { class: 'warn' }, `The tracker does not know ${view.unknown} of your open checks. `, view.same_world ? 'Your yaml may not be the one you were generated with. ' : 'Your Archipelago has another version of this world. ',
      h('button', { type: 'button', class: 'link', onclick: chooseTrackerYaml }, 'Choose the yaml')) : view.same_world ? null : h('p', { class: 'warn' }, 'Your Archipelago has another version of this world than the room, so the list may be off.')];
  fill(box, notes,
    section('wanted', 'Somebody needs these', wanted.sort(byName), true, true),
    grouped ? [...regions].sort((a, b) => a[0].localeCompare(b[0], undefined, { numeric: true })).map(([region, checks]) => section(`r|${region}`, region || 'Elsewhere', checks, true, false))
      : section('reach', 'You can do these now', [...reach].sort(byName), true, true),
    reach.length || find ? null : h('p', {}, 'Nothing to do right now. You are waiting for items from others.'),
    section('tricks', 'Only with tricks the logic does not count on', view.tricks.filter(fits).sort(byName), false, true),
    section('later', 'Not yet', view.later.filter(fits), false, false),
    h('p', { class: 'muted small' }, `Worked out by Universal Tracker ${view.tracker}`));
  box.scrollTop = top;
}

// ---------------------------------------------------------------- host
// Everybody's yamls, what is wrong with them, and the file for the website.
const H = { view: null, spoiler: true, details: false };
const HOST_RULES = {
  hint_cost: ['Hint cost', 'How much of their own checks somebody must do for one hint.'],
  release_mode: ['Release', 'Sends everybody the items still left in a player\u2019s world.'],
  collect_mode: ['Collect', 'Brings a player their own items still left in other worlds.'],
  remaining_mode: ['Remaining', 'The !remaining command: lists the items still left in a player\u2019s own world.'],
};
const RULE_WORDS = { auto: 'By itself at the goal', 'auto-enabled': 'By itself at the goal, or any time by hand', goal: 'By hand, after the goal', enabled: 'By hand, any time', disabled: 'Never' };
const HINT_COSTS = [0, 5, 10, 15, 20, 25, 30, 40, 50, 75, 100, 105];
const hintWords = (cost) => cost === 0 ? 'Free' : cost > 100 ? 'No hints' : `${cost}% of their checks`;

async function openHost() {
  renderHost();
  const view = await attempt(() => api('GET', '/api/host'));
  if (view) hostNews(view);
}

function hostNews(view) {
  const before = H.view && H.view.job.state;
  H.view = view;
  if (before === 'running' && view.job.state !== 'running') {
    if (view.job.state === 'done') say('The multiworld is generated');
    if (view.job.state === 'failed') say('The multiworld could not be generated', true);
  }
  renderSide();
  if (S.page === 'host') renderHost();
}

const host = async (what, body, done) => {
  const view = await attempt(() => api('POST', `/api/host/${what}`, body), done);
  if (view) hostNews(view);
};

async function takeYamls(list) {
  const files = [];
  for (const file of list) {
    if (!/\.ya?ml$/i.test(file.name)) { say(`${file.name} is not a yaml`, true); return; }
    files.push({ name: file.name, text: await file.text() });
  }
  if (files.length) host('add', { files });
}
window.addEventListener('dragover', (event) => { if (S.page === 'host') { event.preventDefault(); $('page-host').classList.add('over'); } });
window.addEventListener('dragleave', (event) => { if (!event.relatedTarget) $('page-host').classList.remove('over'); });
window.addEventListener('drop', (event) => {
  if (S.page !== 'host') return;
  event.preventDefault();
  $('page-host').classList.remove('over');
  takeYamls([...event.dataTransfer.files]);
});

function hostSlots(view) {
  const row = (slot) => h('tr', {},
    h('td', { class: 'tight' }, h('span', { class: 'mark' }, slot.problem ? h('span', { class: 'bad' }, '!') : slot.checked ? h('span', { class: 'good' }, '\u2713') : h('span', { class: 'muted' }, '\u2026'))),
    h('td', {}, h('b', { class: 'p-player' }, slot.name || slot.file), h('div', { class: 'small ' + (slot.problem ? 'bad' : 'muted') }, slot.problem || `${slot.game}${slot.version && slot.version !== '0.0.0' ? ` ${slot.version}` : ''}`)),
    h('td', { class: 'tight' }, slot.missing ? slot.own_world
      ? h('button', { type: 'button', onclick: async () => { if (await installWorld({ profile: slot.own_world })) host('check'); } }, 'Put it in Archipelago')
      : h('button', { type: 'button', onclick: () => { L.key = ''; L.find = slot.game; show('library'); } }, 'Find it under Games') : null),
    h('td', { class: 'tight' }, h('button', { type: 'button', class: 'link', 'aria-label': `Remove ${slot.file}`, title: slot.file, onclick: () => host('remove', { file: slot.file }) }, 'Remove')));
  return h('table', {}, h('tbody', {}, view.slots.map(row)));
}

// What friends need to know, ready to paste in a chat.
function groupMessage(job) {
  const games = [...new Map(job.slots.map((slot) => [slot.game, slot])).values()].sort((a, b) => a.game.localeCompare(b.game));
  return [`New multiworld with ${job.slots.length} slots.`, `Room: ${job.room || '(paste the room link here)'}`, '', 'Worlds it was generated with:',
    ...games.map((slot) => `- ${slot.game}${slot.version && slot.version !== '0.0.0' ? ` ${slot.version}` : ''}`), '',
    ...(job.rules ? [`Hints: ${hintWords(job.rules.hint_cost)}. Release: ${RULE_WORDS[job.rules.release_mode]}. Collect: ${RULE_WORDS[job.rules.collect_mode]}.`, ''] : []), `In Archway: Multiworlds, "Add a multiworld", paste the room link, pick your player.`].join('\n');
}

function hostRules(view, running) {
  const pick = (name, values, words) => {
    const [label, hint] = HOST_RULES[name];
    const box = h('select', { 'aria-label': label, disabled: running, onchange: (event) => { event.target.blur(); host('rules', { rules: { [name]: name === 'hint_cost' ? Number(event.target.value) : event.target.value } }); } },
      values.map((value) => h('option', { value: String(value) }, words(value))));
    box.value = String(view.rules[name]);
    return h('div', { class: 'row rule' }, h('div', { class: 'grow' }, h('b', {}, label), h('div', { class: 'muted small' }, hint)), box);
  };
  const costs = [...new Set([...HINT_COSTS, view.rules.hint_cost])].sort((a, b) => a - b);
  const { job } = view;
  return [h('h2', {}, 'Room rules'), h('div', { class: 'rules' }, pick('hint_cost', costs, hintWords),
    Object.entries(view.choices).map(([name, values]) => pick(name, values, (value) => RULE_WORDS[value]))),
  h('p', { class: 'muted small' }, job.room ? 'These are for the next multiworld. The room you have keeps its rules; you can change them on its page with a command like /option hint_cost 15. '
    : job.state === 'done' && job.rules ? 'These are in the finished file too. ' : 'These go in the file when you generate. ',
  view.own_rules ? h('button', { type: 'button', class: 'link', disabled: running, onclick: () => host('rules', { rules: null }) }, 'Use Archipelago\u2019s own settings') : null)];
}

const plainly = (said) => said.split('\n')[0].replace(/^[\w.]+(Error|Exception): /, '');

function hostJob(view) {
  const { job } = view;
  if (job.state === 'running') {
    return h('div', { class: 'note' }, h('b', {}, job.stage), job.try > 1 ? h('span', { class: 'muted' }, ` Try ${job.try} of ${job.of}`) : null,
      job.failures.length ? h('div', { class: 'muted small' }, `Last time: ${plainly(job.failures[job.failures.length - 1])}`) : h('div', { class: 'muted small' }, 'This can take some minutes. If Archipelago asks for a ROM in a window, choose it there.'),
      h('div', { class: 'row' }, h('button', { type: 'button', onclick: () => host('stop') }, 'Stop')));
  }
  if (job.state === 'failed') {
    const { alone } = job;
    return h('div', { class: 'note alert' }, h('b', {}, `Could not be generated${job.tries > 1 ? ` in ${job.tries} tries` : ''}. `),
      alone.length ? [h('p', {}, alone.length === 1 ? 'This slot fails even by itself, so its yaml or world is the cause:' : 'These slots fail even by themselves, so their yamls or worlds are the cause:'),
        alone.map((slot) => h('p', {}, h('b', { class: 'p-player' }, slot.name), `, ${slot.game}`, h('div', { class: 'small bad' }, plainly(slot.said))))]
        : [h('p', { class: 'bad' }, /FillError/.test(job.said) ? plainly(job.said) : job.said.split('\n').slice(0, 6).join('\n')),
          /FillError/.test(job.said) || job.luck ? h('p', {}, 'Each game works by itself, but together there was no room to place every item. It helps if somebody loosens a yaml: fewer excluded or local items, "minimal" accessibility, or more checks.') : null],
      h('details', { class: 'muted small' }, h('summary', {}, 'What Archipelago said'), h('pre', {}, job.tail)));
  }
  if (job.state === 'done') {
    const step = (number, ...kids) => h('li', {}, h('span', { class: 'mark' }, number), h('div', { class: 'grow' }, kids[0]), kids.slice(1));
    const link = h('input', { type: 'text', class: 'grow', placeholder: 'https://archipelago.gg/room/\u2026', 'aria-label': 'Room link', spellcheck: 'false' });
    return h('div', { class: 'note' }, h('b', { class: 'good' }, 'The multiworld is ready. '), h('span', { class: 'muted' }, `${job.slots.length} slots, ${clock(job.time)}${job.tries > 1 ? `, after ${job.tries} tries` : ''}`),
      job.rules === null ? h('p', { class: 'warn' }, 'The room rules could not be put in this file. It has those of Archipelago\u2019s own settings.') : null,
      job.changed && !job.room ? h('p', { class: 'warn' }, 'The room rules in this file were changed. If you had uploaded it before, upload it again.') : null,
      h('ul', { class: 'checklist' },
        step('1', ['Upload ', h('span', { class: 'mono' }, job.file), ' on the website, then press "Create New Room" there.'], h('button', { type: 'button', onclick: () => host_folder() }, 'Show the file'), h('button', { type: 'button', class: 'primary', onclick: () => openLink('https://archipelago.gg/uploads') }, 'Open the upload page')),
        job.room ? step('\u2713', 'The room is in Archway') : step('2', ['Add the room to Archway', h('form', { class: 'row', onsubmit: async (event) => {
          event.preventDefault();
          link.blur();
          if (!link.value.trim() || !await attempt(() => api('POST', '/api/rooms', { text: link.value }))) return;
          S.adding = false;
          S.page = 'game';
          await freshState();
        } }, link, h('button', { type: 'submit' }, 'Add'))]),
        step('3', 'Tell your group: the room link, and which version of each world was used.', h('button', { type: 'button', onclick: () => copy(groupMessage(job), 'Message') }, 'Copy a message'))));
  }
  if (job.state === 'stopped') return h('div', { class: 'note muted' }, 'Stopped.');
  return null;
}

const host_folder = () => attempt(() => api('POST', '/api/host/folder'));

function renderHost() {
  const page = draw('host', renderHost);
  if (!page || S.page !== 'host') return;
  const { view } = H;
  if (!view) { fill(page, h('div', { class: 'settings library' }, h('h1', {}, 'Host a multiworld'), h('p', { class: 'muted' }, 'Loading\u2026'))); return; }
  const running = view.job.state === 'running';
  const bad = view.slots.filter((slot) => slot.problem).length;
  const checked = view.slots.length && view.slots.every((slot) => slot.checked);
  const input = h('input', { type: 'file', multiple: true, accept: '.yaml,.yml', hidden: true, onchange: () => takeYamls([...input.files]) });
  const top = page.scrollTop;
  fill(page, h('div', { class: 'settings library' }, h('h1', {}, 'Host a multiworld'),
    h('p', { class: 'muted' }, 'Collect everybody\u2019s yamls, and Archway has your Archipelago make the multiworld from them.'),
    view.ready ? null : h('div', { class: 'note' }, 'Generating needs Archipelago on this computer. Install it, then choose its folder under Settings if Archway does not find it. ', h('a', { href: 'https://github.com/ArchipelagoMW/Archipelago/releases/latest', target: '_blank', rel: 'noreferrer' }, 'Download')),
    hostJob(view),
    h('h2', {}, 'Yamls', view.slots.length ? h('span', { class: 'count' }, `${view.slots.length} slot${view.slots.length === 1 ? '' : 's'}`) : null),
    h('div', { class: 'row wrap' }, input, h('button', { type: 'button', class: view.slots.length ? '' : 'primary', disabled: running, onclick: () => input.click() }, 'Add yamls'),
      h('button', { type: 'button', disabled: running, onclick: () => host('add', { place: 'mine' }) }, 'Add those I made here'),
      view.ready ? h('button', { type: 'button', disabled: running, onclick: () => host('add', { place: 'players' }) }, 'Add those in Archipelago\u2019s Players folder') : null,
      h('span', { class: 'muted small' }, 'or drop files on this page')),
    view.slots.length ? hostSlots(view) : h('p', { class: 'muted' }, 'None yet. A corrected yaml with the same file name replaces the old one.'),
    view.problem ? h('p', { class: 'warn' }, `Archipelago could not check them: ${view.problem}`) : null,
    hostRules(view, running),
    view.slots.length ? h('div', { class: 'row wrap' },
      h('button', { type: 'button', class: 'primary', disabled: running || bad > 0 || view.checking || !view.ready, onclick: () => host('generate', { spoiler: H.spoiler }) }, running ? 'Generating\u2026' : 'Generate'),
      h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: H.spoiler, onchange: (event) => { H.spoiler = event.target.checked; event.target.blur(); } }), 'With a spoiler log'),
      h('span', { class: 'grow muted' }, view.checking ? 'Archipelago is reading them\u2026' : bad ? `${bad} need${bad === 1 ? 's' : ''} attention` : checked ? 'All good' : ''),
      h('button', { type: 'button', class: 'link', disabled: running || view.checking, onclick: () => host('check') }, 'Check again'),
      h('button', { type: 'button', class: 'link', disabled: running, onclick: () => { if (window.confirm('Take all yamls off this page? The files they came from stay.')) host('remove'); } }, 'Start over')) : null));
  page.scrollTop = top;
}

// ---------------------------------------------------------------- games
// Every game Archway can help with: how it is played and what it needs, before it is in a multiworld.
const L = { list: null, find: '', key: '', view: null, busy: '', choices: null, asked: 0, all: false };
const GAME_STATES = { ready: 'Set up by Archway', added: 'Added', core: 'In Archipelago', listed: '' };

async function openLibrary() {
  if (L.key) { showGame(L.key); return; }
  renderLibrary();
  const result = await attempt(() => api('GET', '/api/library'));
  if (!result) return;
  L.list = result.games;
  if (!L.key) renderLibrary();
}

async function showGame(key, change) {
  if (L.key !== key) Object.assign(L, { view: null, choices: null });
  L.key = key;
  L.asked += 1;
  const mine = L.asked;
  if (!L.view) { renderLibrary(); $('page-library').scrollTop = 0; }
  const view = await attempt(() => api('POST', '/api/library/open', { key, ...change }));
  if (mine !== L.asked) return;
  if (!view) { L.key = ''; openLibrary(); return; }
  L.view = view;
  if (S.page === 'library') renderLibrary();
  if (view.world && view.world.page && !change) {           // looked up now and then, without a word if nobody answers
    const found = await api('POST', '/api/library/newer', { key, every: 21600 }).catch(() => null);
    if (found && found.newer && L.view === view) { view.world.newer = found.newer; renderLibrary(); }
  }
}

function leaveGame() { L.key = ''; L.view = null; L.choices = null; openLibrary(); }

// Getting a game: from the list, from a link, or from a file. Each ends on the game's own page.
async function getGame(path, body, doing) {
  L.busy = doing;
  renderLibrary();
  const result = await attempt(() => api('POST', path, body));
  L.busy = '';
  if (result && result.choices) { L.choices = { ...result, path, body }; renderLibrary(); return; }
  L.choices = null;
  if (!result) { renderLibrary(); return; }
  say(`${result.game} is ready to set up`);
  L.view = null;
  L.list = null;
  L.find = '';
  showGame(result.key);
}

async function openWorldFile() {
  const picked = await attempt(() => api('POST', '/api/pick', { kind: 'file', title: 'Choose a world file', start: '', pattern: '*.apworld' }));
  if (picked && picked.path) getGame('/api/library/file', { path: picked.path }, 'Reading the world file\u2026');
}

function choiceList() {
  const { text, choices, path, body } = L.choices;
  return h('div', { class: 'note' }, h('p', {}, text), h('div', { class: 'row wrap' }, choices.map((choice) =>
    h('button', { type: 'button', title: choice.release, onclick: () => getGame(path, { ...body, file: choice.file }, 'Getting it from GitHub\u2026') }, choice.file.replace(/\.apworld$/, '')))),
  h('button', { type: 'button', class: 'link', onclick: () => { L.choices = null; renderLibrary(); } }, 'Cancel'));
}

function renderLibrary() {
  const page = draw('library', renderLibrary);
  if (!page) return;
  if (L.key) { renderLibraryGame(page); return; }
  const line = (game) => h('button', { type: 'button', class: 'line', onclick: () => showGame(game.key) }, h('span', { class: 'grow' }, game.name),
    game.stable ? null : h('span', { class: 'warn small' }, 'Unstable'), h('span', { class: 'muted small' }, GAME_STATES[game.state]));
  const body = h('div', {});
  const list = () => {
    const wanted = L.find.trim().toLowerCase();
    const games = L.list || [];
    if (/^https:\/\/github\.com\//.test(wanted)) {
      fill(body, h('div', { class: 'row' }, h('span', { class: 'grow muted' }, 'A game from its page on GitHub'),
        h('button', { type: 'button', class: 'primary', onclick: () => getGame('/api/library/get', { link: L.find.trim() }, 'Getting it from GitHub\u2026') }, 'Get this game')));
      return;
    }
    const part = (title, some) => (some.length ? [h('h2', {}, title, h('span', { class: 'count' }, some.length)), h('div', { class: 'lines' }, some.map(line))] : null);
    if (wanted) {
      const hits = games.filter((game) => game.name.toLowerCase().includes(wanted));
      fill(body, hits.length ? h('div', { class: 'lines' }, hits.map(line)) : h('p', { class: 'muted' }, 'Not in the list. Open its .apworld, or paste the link to its page on GitHub above.'));
      return;
    }
    const mine = games.filter((game) => ['ready', 'added'].includes(game.state));
    fill(body, L.list ? null : h('p', { class: 'muted' }, 'Loading\u2026'), part('Set up in Archway', mine), part('Picked by our group', games.filter((game) => game.pick && !mine.includes(game))),
      games.length ? h('details', { open: L.all, ontoggle: (event) => { L.all = event.target.open; } }, h('summary', {}, 'Every other game', h('span', { class: 'count' }, games.filter((game) => !game.pick && !mine.includes(game)).length)),
        h('div', { class: 'lines' }, games.filter((game) => !game.pick && !mine.includes(game)).map(line))) : null);
  };
  const find = h('input', { type: 'text', class: 'grow', value: L.find, placeholder: 'Find a game, or paste a GitHub link', 'aria-label': 'Find a game', autocomplete: 'off', spellcheck: 'false',
    oninput: (event) => { L.find = event.target.value; list(); } });
  list();
  fill(page, h('div', { class: 'settings library' }, h('h1', {}, 'Games'),
    h('p', { class: 'muted' }, 'Pick a game to see what it needs and set it up, before you play it in a multiworld.'),
    h('div', { class: 'row' }, find, S.state.app.can_browse ? h('button', { type: 'button', onclick: openWorldFile }, 'Open a world file') : null),
    L.busy ? h('p', { class: 'muted' }, L.busy) : null, L.choices ? choiceList() : null, body));
}

function renderLibraryGame(page) {
  const view = L.view;
  const head = (...kids) => h('div', { class: 'bar sticky' }, h('button', { type: 'button', onclick: leaveGame }, 'Back'), kids);
  if (!view) { fill(page, head(), h('div', { class: 'settings library' }, h('p', { class: 'muted' }, 'Loading\u2026'))); return; }
  const { world, state } = view;
  const get = () => getGame('/api/library/get', { key: view.key }, 'Getting it from GitHub\u2026');
  const top = page.scrollTop;
  fill(page, head(h('strong', { class: 'grow' }, view.name),
    state === 'listed' && view.can_get ? h('button', { type: 'button', class: 'primary', disabled: !!L.busy, onclick: get }, 'Get this game') : null,
    view.yaml ? h('button', { type: 'button', class: state === 'listed' ? '' : 'primary', onclick: () => { show('yamls'); startYaml(view.yaml); } }, 'Create yaml') : null,
    world ? h('button', { class: 'more', type: 'button', 'aria-label': 'More', onclick: (event) => openMenu(event.currentTarget, [
      world.page ? ['Look for a newer version', async () => {
        const found = await attempt(() => api('POST', '/api/library/newer', { key: view.key }));
        if (!found) return;
        world.newer = found.newer;
        if (!found.newer) say('This is the newest version');
        renderLibrary();
      }] : null,
      ['Remove', async () => {
        if (window.confirm(`Remove ${view.name} from Archway? What is installed on this computer stays.`) && await attempt(() => api('POST', '/api/library/remove', { key: view.key }), 'Removed')) { L.list = null; leaveGame(); }
      }]]) }, '\u22ef') : null),
  h('div', { class: 'settings library' },
    L.busy ? h('p', { class: 'muted' }, L.busy) : null, L.choices ? choiceList() : null,
    view.stable ? null : h('p', { class: 'warn' }, 'The community list calls this game unstable.'),
    view.how ? h('p', {}, view.how) : null,
    state === 'listed' ? h('p', {}, view.can_get ? 'Archway gets the world file from the game\u2019s page on GitHub, reads its setup guide, and makes the setup list from them. Nothing is installed.'
      : 'The list has no download that Archway can use. If you have the game\u2019s .apworld, open it from the Games page.') : null,
    state === 'core' && view.can_get ? h('p', { class: 'muted small' }, 'This game comes with Archipelago. There is also a version on GitHub, usually newer and still being tested. ', h('button', { type: 'button', class: 'link', disabled: !!L.busy, onclick: get }, 'Get that one')) : null,
    world && world.newer ? h('div', { class: 'note' }, `${world.newer} is out. Everyone in a multiworld needs the version it was generated with. `, h('button', { type: 'button', disabled: !!L.busy, onclick: get }, 'Get it')) : null,
    view.note ? h('p', { class: 'muted small' }, `Note in the community list: ${view.note}`) : null,
    view.items.length ? checklist(view.items, {
      schema: view.settings_schema,
      set: async (item, path) => {
        if (item.setting) { showGame(view.key, { settings: { [item.setting]: path } }); return; }
        if (await attempt(() => api('POST', '/api/settings', { tools: { [item.tool]: path } }))) showGame(view.key);
      },
      world: async () => { if (await installWorld({ key: view.key })) showGame(view.key); },
      which: { key: view.key },
      again: () => showGame(view.key),
      redraw: renderLibrary,
      program: (path) => showGame(view.key, { settings: { game_exe: path } }),
      tick: (item, on) => showGame(view.key, { tick: item.id, on }),
    }) : null,
    world && !view.yaml ? h('p', { class: 'muted small' }, 'Archway cannot read this game\u2019s yaml options. Make its yaml with the Options Creator in the Archipelago Launcher.') : null,
    view.links.length || view.guide_page || world ? [h('h2', {}, 'Links'), h('div', { class: 'also' }, view.guide_page ? h('a', { href: view.guide_page, target: '_blank', rel: 'noreferrer' }, 'Setup guide') : null,
      view.links.map(([name, link]) => h('a', { href: link, target: '_blank', rel: 'noreferrer' }, name)))] : null,
    world ? h('p', { class: 'muted small' }, `World file: ${world.file}${world.version ? ` ${world.version}` : ''}${world.release ? `, from ${world.release}` : ''}`) : null,
    view.guide.length ? h('details', { class: 'guide' }, h('summary', {}, 'The official setup guide'), guideBlocks(view.guide)) : null));
  page.scrollTop = top;
}

// The guide comes as plain blocks of text and links, so nothing in it can act on this page.
function guideBlocks(blocks) {
  const inline = (parts) => parts.map((part) => {
    const text = part.c ? h('code', {}, part.t) : part.b ? h('b', {}, part.t) : part.t;
    return part.u ? h('a', { href: part.u, target: '_blank', rel: 'noreferrer' }, text) : text;
  });
  return blocks.map((block) => {
    if (block.k === 'code') return h('pre', {}, block.text);
    if (block.k === 'h') return h(block.level < 3 ? 'h2' : 'h3', {}, inline(block.parts));
    if (block.k === 'li') {
      const line = h('div', { class: 'li' }, h('span', { class: 'muted' }, block.n ? `${block.n}.` : '\u2022'), h('div', {}, inline(block.parts)));
      line.style.marginLeft = `${block.depth * 20}px`;
      return line;
    }
    return h('p', {}, inline(block.parts));
  });
}

// ---------------------------------------------------------------- yamls
// The yaml maker. Its page is redrawn only by what is done on it, never by news from the room,
// so nothing typed is lost.
const Y = { list: null, edit: null, saved: null, find: '' };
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
  const table = h('table', {}, h('tbody', {}, games.map((game) => h('tr', { 'data-find': game.game.toLowerCase() },
    h('td', {}, game.game, game.own ? h('span', { class: 'muted small' }, ` from your world file${game.version === '0.0.0' ? '' : `, ${game.version}`}`) : null),
    h('td', { class: 'tight' }, game.own ? h('button', { class: 'link', type: 'button', 'aria-label': `Remove ${game.game}`, onclick: async () => {
      if (await attempt(() => api('POST', '/api/yaml/world', { remove: game.id }), 'Removed')) loadYamls();
    } }, 'Remove') : null),
    h('td', { class: 'tight' }, h('button', { type: 'button', 'aria-label': `New yaml for ${game.game}`, onclick: () => startYaml(game.id) }, 'Create'))))));
  const none = h('div', { class: 'row muted', hidden: true }, 'Not in the list. Find it under Games and get it there, or open its .apworld.');
  const filter = () => {
    const wanted = Y.find.trim().toLowerCase();
    let hits = 0;
    for (const row of table.querySelectorAll('tr')) { row.hidden = !row.dataset.find.includes(wanted); hits += row.hidden ? 0 : 1; }
    none.hidden = hits > 0;
  };
  fill($('page-yamls'), h('div', { class: 'settings' },
    Y.saved ? h('div', { class: 'row saved' }, h('span', { class: 'good grow' }, `Saved ${Y.saved}. Send it to whoever hosts.`),
      h('button', { class: 'primary', type: 'button', onclick: showYamlFolder }, 'Show in folder')) : null,
    h('h2', {}, 'New yaml'),
    h('div', { class: 'row' }, h('input', { type: 'text', class: 'grow', value: Y.find, placeholder: `Find one of ${games.length} games`, 'aria-label': 'Find a game', autocomplete: 'off', spellcheck: 'false',
      oninput: (event) => { Y.find = event.target.value; filter(); },
      onkeydown: (event) => { const rows = [...table.querySelectorAll('tr:not([hidden])')]; if (event.key === 'Enter' && rows.length === 1) rows[0].querySelector('td:last-child button').click(); } }),
    S.state.app.can_browse ? h('button', { type: 'button', onclick: () => { show('library'); openWorldFile(); } }, 'Open a world file') : null),
    h('div', { class: 'games' }, table, none),
    h('h2', {}, 'Your yamls'),
    files.length ? h('table', {}, h('tbody', {}, files.map((file) => h('tr', {}, h('td', {}, file.name),
      h('td', { class: 'tight' }, h('button', { type: 'button', onclick: () => openYaml(file.path) }, 'Edit')))))) : h('div', { class: 'row muted' }, 'None yet'),
    h('div', { class: 'row' },
      S.state.app.can_browse ? h('button', { type: 'button', onclick: async () => {
        const picked = await attempt(() => api('POST', '/api/pick', { kind: 'file', title: 'Open a yaml', start: '', pattern: '*.yaml' }));
        if (picked && picked.path) openYaml(picked.path);
      } }, 'Open another yaml') : null,
      files.length ? h('button', { type: 'button', onclick: showYamlFolder }, 'Show in folder') : null)));
  filter();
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
  const known = spec.keys.length ? spec.keys : spec.names ? Y.edit.data[spec.names].filter((name) => !counts || !(Y.edit.data.item_groups || []).includes(name)) : [];
  const free = !spec.keys.length && (Y.edit.data.loose || !spec.names);      // the names are not known for certain: take any
  const own = spec.keys.length || (counts && spec.names === 'items');
  const list = own ? `names-${key}` : `names-${spec.names}`;
  const redraw = () => {
    const value = Y.edit.values[key];
    const drop = (entry) => {
      const next = counts ? { ...value } : value.filter((other) => other !== entry);
      if (counts) delete next[entry];
      change(next); redraw();
    };
    const input = h('input', { type: 'text', list, placeholder: 'Type a name', 'aria-label': `Add to ${spec.label}`, autocomplete: 'off', class: 'grow' });
    const add = () => {
      const typed = input.value.trim();
      if (!typed) return;
      const entry = known.find((name) => name.toLowerCase() === typed.toLowerCase()) || (free ? typed : '');
      if (!entry) { say(`No such name: ${typed}`, true); return; }
      const next = counts ? { ...value, [entry]: value[entry] || Math.max(1, spec.min || 0) } : [...new Set([...value, entry])];
      change(next); redraw();
      box.querySelector('input[list]').focus();
    };
    input.addEventListener('keydown', (event) => { if (event.key === 'Enter') { event.preventDefault(); add(); } });
    fill(box, own ? h('datalist', { id: list }, known.map((name) => h('option', { value: name }))) : null,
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
    const wide = ['OptionSet', 'OptionCounter', 'OptionList'].includes(spec.kind);
    row.className = 'option' + (wide ? ' wide' : '');
    fill(row, h('div', { class: 'grow' }, h('div', {}, spec.label, ' ', reset),
      rest.length ? h('details', { class: 'muted small' }, h('summary', {}, first), h('div', { class: 'help' }, rest.join('\n')))
        : first ? h('div', { class: 'muted small' }, first) : null,
      spec.open ? h('div', { class: 'muted small' }, 'Archway could not read which names are allowed here, so it cannot check them. The game\u2019s page has them.') : null),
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
      data.by_hand.length ? h('div', { class: 'muted small' }, `Not on this form, only in the file by hand: ${data.by_hand.join(', ')}`) : null,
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
    h('h2', {}, 'Room of the open multiworld'),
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

    h('h2', {}, 'Connection'),
    h('div', { class: 'row' }, h('label', { class: 'check' }, h('input', { type: 'checkbox', name: 'auto', checked: st.settings.feed.auto_connect, onchange: saveSettings }), 'Connect when Archway opens')),
    h('div', { class: 'row' }, h('label', { class: 'check' }, h('input', { type: 'checkbox', name: 'all', checked: st.settings.feed.slots === 'all', onchange: saveSettings }), 'One connection per slot')),

    st.update.state === 'off' ? null : [h('h2', {}, 'Updates'),
      h('div', { class: 'row' }, h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: st.settings.update.auto,
        onchange: (event) => { event.target.blur(); attempt(() => api('POST', '/api/settings', { update: { auto: event.target.checked } }), 'Saved'); } }), 'Update automatically')),
      h('div', { class: 'row' }, h('span', { class: 'grow ' + (['blocked', 'failed'].includes(st.update.state) ? 'bad' : 'muted') }, updateText()),
        st.update.state === 'ready' ? h('button', { class: 'primary', type: 'button', onclick: updateNow }, 'Update now')
          : st.update.state === 'blocked' ? h('button', { type: 'button', onclick: () => openLink(st.update.page) }, 'Open the download page')
            : h('button', { type: 'button', disabled: ['checking', 'downloading'].includes(st.update.state), onclick: () => attempt(() => api('POST', '/api/update/check')) }, 'Check now'))],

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
    h('div', { class: 'muted version' }, `Archway ${st.app.version}`),
    h('div', { class: 'muted small' }, 'Pictures from Steam and IGDB.com')));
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
  const updated = sessionStorage.getItem('archway-updated');
  if (updated) say(`Updated to ${updated}`);
  sessionStorage.removeItem('archway-updated');
  listen();
}());
