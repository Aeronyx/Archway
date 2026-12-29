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
  state: null, page: 'play', entries: [], unread: 0, feedFilter: 'all', showFound: false,
  busy: {}, dirty: {}, players: null, picked: new Set(), playersAsked: false, picking: false,
  hintSlot: '', saySlot: '', itemNames: {}, rawConfig: null, allHistory: false,
  checkSlot: '', checks: null, checksShow: 'left', checksFind: '',
  log: null, logWho: '', logFind: '', logNew: false, menuAnchor: null, roomNote: null, feedState: '',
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
  if (typing(page) || (name === 'play' && !$('menu').hidden)) { S.dirty[name] = render; return null; }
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
  if (S.dirty.play) S.dirty.play();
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
      Object.assign(S, { players: null, picked: new Set(), playersAsked: false, picking: false, unread: 0, hintSlot: '', saySlot: '', itemNames: {}, allHistory: false, checkSlot: '', checks: null, log: null, logWho: '', logFind: '', logNew: false });
    }
    S.state = message.state;
    S.entries = message.state.entries || [];
    S.allHistory = false;
    renderAll();
    if (S.page === 'checks') openChecks();
    if (S.page === 'log') openLog();
    return;
  }
  if (!st) return;
  switch (message.type) {
    case 'room': st.room = message.room; st.rooms = message.rooms; renderRoom(); if (!st.games.length) renderPlay(); break;
    case 'games': st.games = message.games; st.rooms = message.rooms; renderPlay(); renderFeed(); renderHints(); renderSettings(); break;
    case 'devices': st.devices = message.devices; break;
    case 'launch': {
      const game = st.games.find((g) => g.id === message.game);
      if (game) {
        game.starting = message.text;
        if (message.text) say(`${game.name}: ${message.text}`);
        renderPlay();
      }
      break;
    }
    case 'feed': {
      st.feed = message.feed;
      const failed = st.feed.slots.find((slot) => slot.error);
      if (st.feed.state === 'failed' && S.feedState !== 'failed') say(`Feed: ${failed ? failed.error : 'no answer'}`, true);
      S.feedState = st.feed.state;
      renderFeed(); renderHints();
      break;
    }
    case 'feed_entry':
      S.entries.push(message.entry);
      if (S.entries.length > 400 && !S.allHistory) S.entries.shift();
      addEntry(message.entry);
      break;
    case 'site':
      st.site = message.site;
      renderCounts(); renderChecks();
      if (S.page === 'log') loadLog();
      break;
    case 'progress':
      st.progress = message.progress;
      renderPlay();
      if (S.page === 'checks') { if (message.slot === S.checkSlot) loadChecks(); else renderChecks(); }
      break;
    case 'hints': st.hints = message.hints; if (S.page === 'checks') renderChecks(); renderHints(); renderCounts(); break;
    case 'items': st.items = message.items; if (S.feedFilter === 'received') renderFeed(); break;
    case 'settings': st.settings = message.settings; renderSettings(); break;
    case 'toast': say(message.text, message.level !== 'info'); break;
    default: break;
  }
}

function renderAll() {
  renderRoom(); renderPlay(); renderFeed(); renderChecks(); renderHints(); renderSettings(); renderCounts();
}

// ---------------------------------------------------------------- tabs
function show(page) {
  S.page = page;
  closeMenu();
  for (const name of ['play', 'feed', 'log', 'checks', 'hints', 'yamls', 'settings']) $('page-' + name).hidden = name !== page;
  for (const button of $('tabs').querySelectorAll('button')) button.classList.toggle('on', button.dataset.page === page);
  if (page === 'feed') { S.unread = 0; scrollFeed(true); }
  if (page !== 'play') S.picking = false;
  if (page === 'yamls' && !Y.edit) loadYamls();
  if (page === 'checks') openChecks();
  if (page === 'log') openLog();
  renderCounts();
}
$('tabs').addEventListener('click', (event) => {
  const button = event.target.closest('button[data-page]');
  if (button) show(button.dataset.page);
});

function renderCounts() {
  $('feed-count').hidden = !S.unread;
  $('feed-count').textContent = S.unread > 99 ? '99+' : S.unread;
  const open = allHints().filter((hint) => !hint.found).length;
  $('log-count').hidden = !S.state.site.new;
  $('log-count').textContent = S.state.site.new > 99 ? '99+' : S.state.site.new;
  $('hint-count').hidden = !open;
  $('hint-count').textContent = open;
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
    if (await attempt(() => api('POST', `/api/rooms/${other.id}/open`))) { dialog.close(); show('play'); }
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

// ---------------------------------------------------------------- play
function renderPlay() {
  const page = draw('play', renderPlay);
  if (!page) return;
  const games = S.state.games;
  if (!games.length) S.picking = true;
  fill(page, games.map(gameRow), S.picking ? slotPicker(games.length > 0) : null);
}

function setOption(game, change) {
  return attempt(() => api('POST', `/api/games/${game.id}/options`, change));
}

function gameRow(game) {
  const starting = S.busy[game.id] || game.starting;
  const blocked = game.problems.length > 0;
  const controls = [];
  if (game.connects_in_game) {
    controls.push(h('button', { type: 'button', onclick: () => copy(S.state.room.address, 'Address') }, 'Copy address'),
      h('button', { type: 'button', onclick: () => copy(game.slot, 'Slot name') }, 'Copy slot'));
  }
  if (game.fetching) {
    controls.push(h('span', { class: 'muted' }, 'Getting file\u2026'));
  } else if (blocked) {
    const elsewhere = game.connects_in_game && game.setup && game.setup.done === game.setup.total;
    controls.push(elsewhere ? h('span', { class: 'muted' }, 'Start it from your mod manager') : h('span', { class: 'bad' }, game.problems[0]));
  } else {
    if (game.setup && game.setup.done < game.setup.total) {
      controls.push(h('button', { class: 'link', type: 'button', onclick: () => checklistDialog(game) }, `Setup: ${game.setup.done} of ${game.setup.total}`));
    }
    if (game.tracker.kind === 'poptracker' && game.setup && !game.setup.tracker) {
      controls.push(h('button', { class: 'link', type: 'button', onclick: () => checklistDialog(game) }, 'Set up tracker'));
    } else if (game.tracker.kind === 'poptracker') {
      controls.push(h('label', { class: 'check' },
        h('input', { type: 'checkbox', checked: game.tracker.enabled, onchange: (event) => setOption(game, { tracker: event.target.checked }) }),
        'Tracker'));
    }
    if (game.controller.options.length > 1) {
      controls.push(h('select', { 'aria-label': 'Controller', value: game.controller.value,
        onchange: (event) => { event.target.blur(); setOption(game, { controller: event.target.value }); } },
      game.controller.options.map((option) => h('option', { value: option.id },
        option.id === 'auto' && game.controller.resolved_label ? `Auto (${game.controller.resolved_label})` : option.label))));
    }
  }
  const main = blocked
    ? h('button', { class: 'primary', type: 'button', onclick: () => (game.setup ? checklistDialog(game) : setupDialog(game)) }, 'Set up')
    : h('button', { class: 'primary', type: 'button', disabled: !!starting || game.running, onclick: () => play(game, {}) },
      starting ? 'Starting\u2026' : game.running ? 'Running' : 'Play');
  return h('div', { class: 'game' },
    h('div', { class: 'who' }, h('div', { class: 'name' }, game.name), h('div', { class: 'slot' }, game.slot, progressText(game.slot)),
      game.running && game.after ? h('div', { class: 'next' }, game.after) : null),
    controls,
    h('button', { class: 'more', type: 'button', 'aria-label': 'More', onclick: (event) => openMenu(event.currentTarget, [
      S.state.site.slots[game.slot] ? ['Web tracker', () => openLink(S.state.site.slots[game.slot])] : null,
      S.state.site.multiworld ? ['Multiworld tracker', () => openLink(S.state.site.multiworld)] : null,
      game.tracker.kind === 'poptracker' && (!game.setup || game.setup.tracker) ? ['Tracker only', () => play(game, { tracker_only: true })] : null,
      game.running ? ['Start again', () => play(game, { again: true })] : null,
      game.takes_file && S.state.room.url ? ['Get file again', () => attempt(() => api('POST', `/api/games/${game.id}/fetch`), 'File downloaded')] : null,
      game.takes_file && game.settings.patch ? ['Show file', () => attempt(() => api('POST', `/api/games/${game.id}/folder`))] : null,
      ['Launch steps', () => stepsDialog(game)],
      game.setup ? ['Setup checklist', () => checklistDialog(game)] : null,
      ['Slot and paths', () => setupDialog(game)],
      ['Remove', () => removeGame(game)],
    ]) }, '\u22ef'),
    main);
}

function openLink(url) { window.open(url, '_blank', 'noopener,noreferrer'); }

function progressText(slot) {
  const known = S.state.progress[slot];
  return known ? `, ${known.found} of ${known.total} checks` : '';
}

async function copy(text, what) {
  try {
    await navigator.clipboard.writeText(text);
    say(`${what} copied`);
  } catch (error) {
    say(text);
  }
}

async function play(game, options) {
  if (!options.tracker_only) { S.busy[game.id] = true; renderPlay(); }
  try {
    const { plan } = await api('POST', `/api/games/${game.id}/play`, options);
    const warning = (game.tracker.kind !== 'poptracker' || !game.setup || game.setup.tracker) && plan.warnings[0];
    if (warning) { say(warning, true); return; }
    say(options.tracker_only ? 'Tracker opened' : `${game.name} started${game.after ? `. ${game.after}` : ''}`);
  } catch (error) {
    if (error.code === 'room') roomDialog(error.message); else say(error.message, true);
  } finally {
    delete S.busy[game.id];
    renderPlay();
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

async function addSlot(profile, slot) {
  const added = await attempt(() => api('POST', '/api/games', { profile, slot }));
  if (added && added.setup) checklistDialog(added); else if (added && added.problems.length) setupDialog(added);
  return added;
}

async function loadPlayers() {
  S.playersAsked = true;
  const result = await attempt(() => api('POST', '/api/room/players'));
  if (result) S.players = result.players;
  renderPlay(); renderSettings();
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
    if (!await attempt(() => api('POST', '/api/games/pick', { slots }))) return;
    S.picking = false;
    S.picked.clear();
    document.activeElement.blur();
    renderPlay(); renderSettings();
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

// First run, and while slots are being picked: the room link, then the room's slots to choose from.
function slotPicker(hasGames) {
  const room = S.state.room;
  if (room.url && !S.players && !S.playersAsked) loadPlayers();
  return h('div', { class: 'start' },
    room.url ? null : h('form', { onsubmit: async (event) => {
      event.preventDefault();
      const input = event.target.elements.link;
      input.blur();
      await attempt(() => api('POST', '/api/room/set', { text: input.value }), 'Room saved');
    } },
    h('input', { type: 'text', name: 'link', class: 'grow', placeholder: 'Room link, port or address', 'aria-label': 'Room link, port or address', spellcheck: 'false' }),
    h('button', { class: 'primary', type: 'submit', disabled: room.busy }, room.busy ? 'Looking\u2026' : 'Find')),
    room.url || room.address ? S.players ? playersTable() : addByName() : null,
    hasGames ? h('div', {}, h('button', { type: 'button', onclick: () => { S.picking = false; renderPlay(); } }, 'Done')) : null);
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
  renderFeed();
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
  if (S.page !== 'feed') { S.unread += 1; renderCounts(); }
  if (S.page === 'hints' && entry.type === 'CommandResult') say(entry.parts.map((part) => part.text).join(''), true);   // why a hint was refused
  const list = $('feed-log');
  if (!list || S.feedFilter === 'received' || !passes(entry)) return;
  const near = list.scrollHeight - list.scrollTop - list.clientHeight < 120;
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

function renderFeed() {
  const page = draw('feed', renderFeed);
  if (!page) return;
  const st = S.state;
  const slots = mySlots();
  if (!slots.includes(S.saySlot)) S.saySlot = st.feed.primary || slots[0] || '';

  let lines;
  if (S.feedFilter === 'received') {
    lines = Object.entries(st.items || {}).map(([slot, data]) => [
      h('div', { class: 'line quiet' }, h('span', { class: 'b' }, `${slot}: ${data.count} received`)),
      data.recent.slice().reverse().map((item) => h('div', { class: 'line' }, h('span', { class: 'b' },
        h('span', { class: 'p-item ' + itemClass(item.flags) }, item.item), ' from ',
        h('span', { class: 'p-player' }, item.sender_name), ' (', h('span', { class: 'p-location' }, item.location), ')'))),
    ]);
  } else {
    lines = S.entries.filter(passes).map(entryLine);
    if (!S.allHistory && S.entries.length >= 250) lines.unshift(h('div', { class: 'line' }, h('button', { class: 'link', type: 'button', onclick: showHistory }, 'Show older')));
  }

  fill(page,
    h('div', { class: 'bar' },
      h('div', { class: 'seg' }, FILTERS.map(([id, label]) => h('button', { type: 'button', class: S.feedFilter === id ? 'on' : '',
        onclick: () => { S.feedFilter = id; renderFeed(); scrollFeed(true); } }, label))),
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
    slots.length > 1 ? h('select', { 'aria-label': 'Send as', value: S.saySlot, onchange: (event) => { S.saySlot = event.target.value; event.target.blur(); renderFeed(); } },
      slots.map((slot) => h('option', { value: slot }, slot))) : null,
    h('input', { type: 'text', name: 'text', class: 'grow', placeholder: 'Message or !command', 'aria-label': 'Message or !command', autocomplete: 'off', disabled: !slots.length }),
    h('button', { type: 'submit', disabled: !slots.length }, 'Send')));
  if (S.feedFilter !== 'received' && !S.allHistory) scrollFeed(true);
}

// ---------------------------------------------------------------- log
// What every player found, from the site's public tracker: the host's log, for everyone.
async function openLog() {
  renderLog();
  await loadLog();
  if (S.state.room.url) { await attempt(() => api('POST', '/api/log/refresh')); loadLog(); }
}

async function loadLog() {
  const result = await attempt(() => api('GET', '/api/log'));
  if (!result) return;
  S.log = result.rows;
  S.state.site = result.site;
  renderCounts(); renderLog();
}

function renderLog() {
  const page = draw('log', renderLog);
  if (!page) return;
  const { site, room } = S.state;
  if (!room.url) { fill(page, h('div', { class: 'center muted' }, 'The log comes from the room page. Paste the room link first.')); return; }
  const mine = new Set(mySlots());
  const rows = S.log || [];
  const people = [...new Set(rows.flatMap((row) => [row.finder, row.receiver]))].sort((a, b) => a.localeCompare(b));
  const name = (who) => h('span', { class: 'p-player' + (mine.has(who) ? ' me' : '') }, who);
  const list = h('div', { class: 'scroll' });
  let limit = 300;
  const fillList = () => {
    const wanted = S.logFind.trim().toLowerCase();
    const shown = rows.filter((row) => (!S.logNew || row.new)
      && (!S.logWho || (S.logWho === '*mine' ? mine.has(row.finder) || mine.has(row.receiver) : S.logWho === '*forme' ? mine.has(row.receiver) : row.finder === S.logWho))
      && (!wanted || `${row.finder} ${row.receiver} ${row.item} ${row.location}`.toLowerCase().includes(wanted)));
    const body = [];
    let divided = !site.new || S.logNew;
    for (const row of shown.slice(0, limit)) {
      if (!divided && !row.new) { body.push(h('tr', { class: 'divider' }, h('td', { colspan: 5 }, `Seen before ${clock(site.since)}`))); divided = true; }
      body.push(h('tr', {}, h('td', { class: 'tight muted' }, row.time ? `${row.by ? 'by ' : ''}${clock(row.time)}` : ''),
        h('td', {}, name(row.finder)), h('td', {}, h('span', { class: 'p-item ' + itemClass(row.flags) }, row.item)),
        h('td', {}, row.finder === row.receiver ? h('span', { class: 'muted' }, 'themselves') : name(row.receiver)), h('td', {}, h('span', { class: 'p-location' }, row.location))));
    }
    fill(list, shown.length ? h('table', {}, h('thead', {}, h('tr', {}, ['Seen', 'Found by', 'Item', 'For', 'Where'].map((title) => h('th', {}, title)))), h('tbody', {}, body))
      : h('div', { class: 'center muted' }, S.log === null ? 'Loading\u2026' : S.logNew ? 'Nothing new' : 'Nothing here'),
    shown.length > limit ? h('div', { class: 'more-rows' }, h('button', { type: 'button', onclick: () => { limit += 1000; fillList(); } }, `Show more (${shown.length - limit} left)`)) : null);
  };
  fill(page, h('div', { class: 'bar' },
    h('select', { 'aria-label': 'Whose finds', value: S.logWho, onchange: (event) => { S.logWho = event.target.value; event.target.blur(); fillList(); } },
      h('option', { value: '' }, 'Everyone'), h('option', { value: '*forme' }, 'Items for me'), h('option', { value: '*mine' }, 'Mine'),
      people.map((who) => h('option', { value: who }, `Found by ${who}`))),
    h('input', { type: 'text', class: 'grow', value: S.logFind, placeholder: 'Find an item, place or player', 'aria-label': 'Find an item, place or player', autocomplete: 'off',
      oninput: (event) => { S.logFind = event.target.value; fillList(); } }),
    site.new ? [h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: S.logNew, onchange: (event) => { S.logNew = event.target.checked; event.target.blur(); fillList(); } }), `New only (${site.new})`),
      h('button', { type: 'button', onclick: async () => { S.logNew = false; await attempt(() => api('POST', '/api/log/read')); loadLog(); } }, 'Mark as seen')] : null,
    site.multiworld ? h('button', { type: 'button', onclick: () => openLink(site.multiworld) }, 'Multiworld tracker') : null),
  list);
  fillList();
}

// ---------------------------------------------------------------- checks
// A room with a page on the site gives the list without logging anyone in, so just get it.
async function openChecks() {
  await loadChecks();
  if (!S.state.room.url) return;
  for (const slot of [S.checkSlot, ...mySlots()]) {
    if (S.page !== 'checks') return;
    if (slot && !S.state.progress[slot] && !await attempt(() => api('POST', '/api/checks/load', { slot }))) return;
  }
}

async function loadChecks() {
  const slots = mySlots();
  if (!slots.includes(S.checkSlot)) S.checkSlot = slots[0] || '';
  const slot = S.checkSlot;
  if (slot) {
    const result = await attempt(() => api('GET', '/api/checks?slot=' + encodeURIComponent(slot)));
    if (!result || slot !== S.checkSlot) return;
    S.checks = result;
  }
  renderChecks();
}

// Every slot with how far it is; for the chosen one, the locations still to find.
function renderChecks() {
  const page = draw('checks', renderChecks);
  if (!page) return;
  const st = S.state;
  const slots = mySlots();
  if (!slots.length) { fill(page, h('div', { class: 'center muted' }, 'Add your slots on the Play page first.')); return; }
  const known = st.progress[S.checkSlot];
  const live = st.feed.slots.some((slot) => slot.name === S.checkSlot && slot.state === 'connected');
  const refresh = async (event) => {
    event.target.disabled = true;
    await attempt(() => api('POST', '/api/checks/load', { slot: S.checkSlot }));
    loadChecks();
  };
  const hinted = {};
  for (const hint of allHints()) if (hint.finding_name === S.checkSlot && !hint.found) hinted[hint.location] = hint;
  const names = known && S.checks ? S.checks[S.checksShow] : [];
  const list = h('div', { class: 'scroll' });
  const fillList = () => {
    const wanted = S.checksFind.trim().toLowerCase();
    const rows = names.filter((name) => !wanted || name.toLowerCase().includes(wanted) || (hinted[name] && hinted[name].item.toLowerCase().includes(wanted)))
      .sort((a, b) => (b in hinted) - (a in hinted));
    fill(list, rows.length ? h('table', {}, h('tbody', {}, rows.map((name) => h('tr', {}, h('td', {}, h('span', { class: 'p-location' }, name)),
      h('td', {}, hinted[name] ? [h('span', { class: 'p-item ' + itemClass(hinted[name].flags) }, hinted[name].item), ' for ', h('span', { class: 'p-player' }, hinted[name].receiving_name)] : '')))))
      : h('div', { class: 'center muted' }, !known ? 'Not loaded yet' : wanted ? 'No match' : S.checksShow === 'left' ? 'Everything found' : 'Nothing found yet'));
  };
  fill(page,
    h('div', { class: 'slots' }, slots.map((slot) => {
      const p = st.progress[slot];
      return h('button', { type: 'button', class: slot === S.checkSlot ? 'on' : '', onclick: () => { S.checkSlot = slot; S.checks = null; openChecks(); } },
        h('div', {}, slot), h('div', { class: 'muted small' }, p ? `${p.total - p.found} left of ${p.total}` : 'Not loaded'),
        h('progress', { max: p ? p.total || 1 : 1, value: p ? p.found : 0, 'aria-label': `${slot} progress` }));
    })),
    h('div', { class: 'bar' },
      h('div', { class: 'seg' }, [['left', 'Left'], ['found', 'Found']].map(([id, label]) => h('button', { type: 'button', class: S.checksShow === id ? 'on' : '',
        onclick: () => { S.checksShow = id; renderChecks(); } }, known ? `${label} (${id === 'found' ? known.found : known.total - known.found})` : label))),
      h('input', { type: 'text', class: 'grow', value: S.checksFind, placeholder: 'Find a location', 'aria-label': 'Find a location', autocomplete: 'off',
        oninput: (event) => { S.checksFind = event.target.value; fillList(); } }),
      live ? h('span', { class: 'muted' }, 'Live') : [known ? h('span', { class: 'muted' }, `As of ${clock(known.time)}`) : null,
        h('button', { type: 'button', class: known ? '' : 'primary', title: st.room.url ? 'From the room page' : `Joins the room as ${S.checkSlot} for a moment`, onclick: refresh }, known ? 'Refresh' : 'Load')],
      st.site.slots[S.checkSlot] ? h('button', { type: 'button', onclick: () => openLink(st.site.slots[S.checkSlot]) }, 'Web tracker') : null),
    list);
  fillList();
}

// ---------------------------------------------------------------- hints
// Status words and colours as in Archipelago's own hint tab.
const HINT_STATUS = { 0: ['Unspecified', ''], 10: ['No Priority', 'p-item useful'], 20: ['Avoid', 'p-item trap'], 30: ['Priority', 'p-item progression'] };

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

function renderHints() {
  const page = draw('hints', renderHints);
  if (!page) return;
  const st = S.state;
  const slots = mySlots();
  if (!slots.includes(S.hintSlot)) S.hintSlot = slots[0] || '';
  const mine = new Set(slots);
  const session = st.feed.slots.find((slot) => slot.name === S.hintSlot && slot.state === 'connected');
  const points = session && session.hint_points !== null
    ? `${session.hint_points} points` + (session.hint_cost !== null ? `, a hint costs ${session.hint_cost}` : '') : '';
  const hints = allHints().filter((hint) => S.showFound || !hint.found);
  if (st.feed.state === 'connected') loadItemNames(S.hintSlot);
  const player = (name) => h('span', { class: 'p-player' + (mine.has(name) ? ' me' : '') }, name);

  fill(page,
    h('form', { class: 'bar', onsubmit: async (event) => {
      event.preventDefault();
      const input = event.target.elements.item;
      if (!input.value.trim()) return;
      const sent = await attempt(() => api('POST', '/api/hints/request', { slot: S.hintSlot, item: input.value }), 'Hint requested');
      if (sent) input.value = '';
    } },
    slots.length > 1 ? h('select', { 'aria-label': 'Slot', value: S.hintSlot, onchange: (event) => { S.hintSlot = event.target.value; event.target.blur(); renderHints(); } },
      slots.map((slot) => h('option', { value: slot }, slot))) : null,
    h('input', { type: 'text', name: 'item', class: 'grow', list: 'item-names', placeholder: 'Item name', 'aria-label': 'Item name', autocomplete: 'off', disabled: !slots.length }),
    h('datalist', { id: 'item-names' }, (S.itemNames[S.hintSlot] || []).map((name) => h('option', { value: name }))),
    h('button', { type: 'submit', disabled: !slots.length }, 'Hint'),
    points ? h('span', { class: 'muted' }, points) : null,
    h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: S.showFound, onchange: (event) => { S.showFound = event.target.checked; event.target.blur(); renderHints(); } }), 'Show found'),
    st.feed.state === 'connected' ? null : connectButton(S.hintSlot)),
    h('div', { class: 'scroll' }, hints.length ? h('table', {},
      h('thead', {}, h('tr', {}, ['Receiving', 'Item', 'Finding', 'Location', 'Entrance', 'Status'].map((title) => h('th', {}, title)))),
      h('tbody', {}, hints.map((hint) => {
        const [word, colour] = hint.found ? ['Found', 'p-location'] : (HINT_STATUS[hint.status] || HINT_STATUS[0]);
        return h('tr', { class: hint.found ? 'found' : '' },
          h('td', {}, player(hint.receiving_name)),
          h('td', {}, h('span', { class: 'p-item ' + itemClass(hint.flags) }, hint.item)),
          h('td', {}, player(hint.finding_name)),
          h('td', {}, h('span', { class: 'p-location' }, hint.location)),
          h('td', {}, hint.entrance ? h('span', { class: 'p-entrance' }, hint.entrance) : ''),
          h('td', { class: 'tight' }, h('span', { class: colour }, word)));
      }))) : null));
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
  const st = S.state;
  const field = (name) => page.querySelector(`[name=${name}]`);
  const saveSettings = () => attempt(() => api('POST', '/api/settings', {
    tools: { delfinovin: field('delfinovin').value, poptracker: field('poptracker').value },
    feed: { auto_connect: field('auto').checked, slots: field('all').checked ? 'all' : 'first' },
  }), 'Saved');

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

    h('h2', {}, 'Slots'),
    st.games.length ? h('table', {}, h('tbody', {}, st.games.map((game) => h('tr', {},
      h('td', {}, h('span', { class: 'p-player' }, game.slot)), h('td', { class: 'muted' }, game.name),
      h('td', { class: 'tight' }, h('button', { type: 'button', onclick: () => (game.setup ? checklistDialog(game) : setupDialog(game)) }, 'Set up')),
      h('td', { class: 'tight' }, h('button', { type: 'button', onclick: () => removeGame(game) }, 'Remove')))))) : null,
    S.players ? playersTable() : st.room.url ? h('div', { class: 'row' }, h('button', { type: 'button', onclick: loadPlayers }, 'Find slots in the room')) : null,
    addByName(),

    h('h2', {}, 'Tools'),
    st.app.inside_archipelago ? null : pathRow('Archipelago', 'archipelago', st.app.archipelago_dir,
      () => attempt(() => api('POST', '/api/settings', { archipelago_dir: field('archipelago').value }), 'Saved'), 'folder'),
    pathRow('Delfinovin', 'delfinovin', st.settings.tools.delfinovin, saveSettings),
    pathRow('PopTracker', 'poptracker', st.settings.tools.poptracker, saveSettings),

    h('h2', {}, 'Feed'),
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
}

// ---------------------------------------------------------------- start
(async function start() {
  if (!token) {
    fill(document.body, h('div', { class: 'center' }, 'Start Archway to open this page.'));
    return;
  }
  try {
    S.state = await api('GET', '/api/state');
    S.entries = S.state.entries || [];
    S.feedState = S.state.feed.state;
    renderAll();
  } catch (error) {
    fill(document.body, h('div', { class: 'center' }, 'Archway is not answering.'));
    return;
  }
  listen();
}());
