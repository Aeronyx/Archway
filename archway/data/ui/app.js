'use strict';
/* Archway launcher page. No framework and no build step: the page asks the local
   Archway process for its state, listens for changes, and redraws the part that changed.
   Names, chat and item text come from other players, so they are only ever put on the
   page as text, never as markup. */

// ---------------------------------------------------------------- plumbing
const query = new URLSearchParams(location.search);
const token = query.get('t') || sessionStorage.getItem('archway-token') || '';
if (query.get('t')) {
  sessionStorage.setItem('archway-token', token);
  history.replaceState(null, '', '/');
}

const S = {
  state: null, page: 'play', entries: [], unread: 0,
  feedFilter: 'all', hintFilter: 'open', openSetup: {}, busyGames: {},
  players: null, hintSlot: '', saySlot: '', itemNames: {}, playDirty: false, rawConfig: null,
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

function toast(text, level) {
  if (!text) return;
  const el = h('div', { class: 'toast ' + (level || '') }, text);
  $('toasts').append(el);
  setTimeout(() => el.remove(), level === 'bad' ? 9000 : 4500);
}

async function attempt(work, done) {
  try {
    const result = await work();
    if (done) toast(done);
    return result;
  } catch (error) {
    toast(error.message, 'bad');
    return null;
  }
}

const typing = (root) => root.contains(document.activeElement) &&
  ['INPUT', 'SELECT', 'TEXTAREA'].includes(document.activeElement.tagName);

function mySlots() {
  const names = [];
  for (const game of S.state.games) if (!names.includes(game.slot)) names.push(game.slot);
  return names;
}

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
    if (streamFailures >= 3) $('stopped').hidden = false;
  };
}

function handle(message) {
  const st = S.state;
  if (message.type === 'hello') {
    S.state = message.state;
    S.entries = message.state.entries || [];
    renderAll();
    return;
  }
  if (!st) return;
  switch (message.type) {
    case 'room': st.room = message.room; renderRoom(); break;
    case 'games': st.games = message.games; renderPlay(); renderSide(); renderHints(); break;
    case 'devices': st.devices = message.devices; renderSide(); break;
    case 'feed': st.feed = message.feed; renderFeed(); renderHints(); renderSide(); break;
    case 'feed_entry':
      S.entries.push(message.entry);
      if (S.entries.length > 400) S.entries.shift();
      addEntry(message.entry);
      break;
    case 'hints': st.hints = message.hints; renderHints(); renderCounts(); break;
    case 'items': st.items = message.items; if (S.feedFilter === 'received') renderFeed(); break;
    case 'settings': st.settings = message.settings; break;
    case 'toast': toast(message.text, message.level); break;
    default: break;
  }
}

function renderAll() {
  renderRoom(); renderSide(); renderPlay(); renderFeed(); renderHints(); renderSettings(); renderCounts();
}

// ---------------------------------------------------------------- navigation
function show(page) {
  S.page = page;
  for (const name of ['play', 'feed', 'hints', 'settings']) $('page-' + name).hidden = name !== page;
  for (const button of $('nav').querySelectorAll('button')) button.classList.toggle('on', button.dataset.page === page);
  if (page === 'feed') { S.unread = 0; scrollFeed(true); }
  if (page === 'settings') renderSettings();
  renderCounts();
}
$('nav').addEventListener('click', (event) => {
  const button = event.target.closest('button[data-page]');
  if (button) show(button.dataset.page);
});

function renderCounts() {
  const feed = $('feed-count');
  feed.hidden = !S.unread;
  feed.textContent = S.unread > 99 ? '99+' : S.unread;
  const open = allHints().filter((hint) => !hint.found).length;
  $('hint-count').hidden = !open;
  $('hint-count').textContent = open;
}

function renderSide() {
  const st = S.state;
  const adapter = st.devices.gamecube_adapter;
  $('side-foot').replaceChildren(
    h('span', {}, 'GameCube adapter: ', adapter === true ? 'plugged in' : adapter === false ? 'not found' : 'unknown'),
    h('span', {}, 'Feed: ', { off: 'off', connected: 'connected', connecting: 'connecting', failed: 'not connected' }[st.feed.state] || st.feed.state),
    h('span', {}, 'Archway ', st.app.version),
  );
}

// ---------------------------------------------------------------- room bar
const ROOM_OK = ['ok', 'ok-unverified'];
function renderRoom() {
  const room = S.state.room;
  const dot = room.busy ? 'busy' : ROOM_OK.includes(room.state) ? 'ok' : room.state === 'unknown' ? '' : 'bad';
  $('roombar').replaceChildren(
    h('span', { class: 'dot ' + dot, title: room.state }),
    h('div', { class: 'where' },
      h('span', { class: 'address mono' }, room.address || 'No room yet'),
      h('span', { class: 'detail' }, room.detail || (room.address ? 'Not checked yet' : 'Paste the link to your room\'s page to begin'))),
    h('span', { class: 'spacer' }),
    room.address || room.url ? h('button', {
      class: 'btn', type: 'button', disabled: room.busy,
      title: room.url ? 'Check the room; if it moved or is asleep, look it up and wake it' : 'Check that the room answers',
      onclick: () => attempt(() => api('POST', '/api/room/check', { find: true })),
    }, room.url ? 'Check / wake' : 'Check') : null,
    h('button', { class: 'btn', type: 'button', disabled: room.busy, onclick: () => roomDialog() }, room.address ? 'Change\u2026' : 'Set room\u2026'),
  );
}

function roomDialog(message) {
  const dialog = $('dialog');
  const room = S.state.room;
  const port = (room.address.split(':')[1] || '');
  const input = h('input', { type: 'text', value: port, placeholder: '38281', 'aria-label': 'Port, address or room page link' });
  const error = h('p', { class: 'error', hidden: true });
  const buttons = [];
  const run = async (force) => {
    error.hidden = true;
    buttons.forEach((b) => { b.disabled = true; });
    try {
      await api('POST', '/api/room/set', { text: input.value, force });
      dialog.close();
      toast('Room address saved');
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
    } finally {
      buttons.forEach((b) => { b.disabled = false; });
      input.focus();
      input.select();
    }
  };
  buttons.push(
    h('button', { class: 'btn quiet', type: 'button', onclick: () => dialog.close() }, 'Cancel'),
    h('button', { class: 'btn', type: 'button', onclick: () => run(true) }, 'Save without testing'),
    h('button', { class: 'btn primary', type: 'submit' }, 'Test and save'),
  );
  dialog.replaceChildren(h('form', { onsubmit: (event) => { event.preventDefault(); run(false); } },
    h('h2', {}, 'Where is the room?'),
    message ? h('p', {}, message) : null,
    h('p', { class: 'muted' }, 'Type today\'s port, a full address, or paste the link to the room\'s page. ' +
      'With the page link saved, Archway finds the port and wakes the room by itself from then on.'),
    input, error, h('div', { class: 'buttons' }, buttons)));
  dialog.showModal();
  input.select();
}

// ---------------------------------------------------------------- play
function renderPlay() {
  const page = $('page-play');
  if (typing(page)) { S.playDirty = true; return; }
  S.playDirty = false;
  const games = S.state.games;
  if (!games.length) {
    page.replaceChildren(h('div', { class: 'callout' },
      h('h2', {}, 'No games yet'),
      h('ol', {},
        h('li', {}, 'Use "Set room\u2026" above and paste the link to your room\'s page.'),
        h('li', {}, 'Open Settings, press "Find my slots", and add the ones that are yours.'),
        h('li', {}, 'Fill in what each game asks for, then press Play.')),
      h('div', {}, h('button', { class: 'btn primary', type: 'button', onclick: () => show('settings') }, 'Open Settings'))));
    return;
  }
  page.replaceChildren(h('div', { class: 'cards' }, games.map(gameCard)));
}
$('page-play').addEventListener('focusout', () => setTimeout(() => { if (S.playDirty) renderPlay(); }, 60));

function gameCard(game) {
  const busy = !!S.busyGames[game.id];
  const blocked = game.problems.length > 0;
  const status = game.running ? h('span', { class: 'pill gold' }, 'Running')
    : blocked ? h('span', { class: 'pill bad' }, 'Needs setup')
      : h('span', { class: 'pill ok' }, 'Ready');
  const setupOpen = S.openSetup[game.id] !== undefined ? S.openSetup[game.id] : blocked;

  const choices = [];
  if (game.tracker.kind === 'poptracker') {
    choices.push(h('label', { class: 'switch' },
      h('input', { type: 'checkbox', checked: game.tracker.enabled,
        onchange: (event) => attempt(() => api('POST', `/api/games/${game.id}/options`, { tracker: event.target.checked })) }),
      'Open the tracker'));
  } else if (game.tracker.kind === 'builtin') {
    choices.push(h('span', { class: 'muted' }, 'Tracker: ', game.tracker.label));
  }
  if (game.controller.options.length > 1) {
    const auto = game.controller.value === 'auto' ? ` (now: ${game.controller.resolved_label || game.controller.resolved})` : '';
    choices.push(h('label', { class: 'field' }, h('span', {}, 'Controller' + auto),
      h('select', { value: game.controller.value,
        onchange: (event) => attempt(() => api('POST', `/api/games/${game.id}/options`, { controller: event.target.value })) },
      game.controller.options.map((option) => h('option', { value: option.id }, option.label)))));
  } else if (game.controller.options.length === 1) {
    choices.push(h('span', { class: 'muted' }, 'Controller: ', game.controller.options[0].label));
  }

  return h('article', { class: 'card' },
    h('div', { class: 'card-head' },
      h('div', { class: 'titles' }, h('h3', {}, game.name), h('span', { class: 'slot' }, game.slot)),
      h('span', { class: 'spacer' }), status),
    game.about ? h('p', { class: 'about' }, game.about) : null,
    blocked ? h('ul', { class: 'problems' }, game.problems.map((problem) => h('li', {}, problem))) : null,
    choices.length ? h('div', { class: 'choices' }, choices) : null,
    h('div', { class: 'actions' },
      h('button', { class: 'btn primary', type: 'button', disabled: busy || blocked, onclick: () => play(game, {}) }, busy ? 'Starting\u2026' : 'Play'),
      game.tracker.kind === 'poptracker' ? h('button', { class: 'btn', type: 'button', disabled: busy, onclick: () => play(game, { tracker_only: true }) }, 'Tracker only') : null,
      h('button', { class: 'btn quiet', type: 'button', onclick: () => planDialog(game) }, 'What will start?'),
      h('button', { class: 'btn quiet', type: 'button', onclick: () => { S.openSetup[game.id] = !setupOpen; renderPlay(); } }, setupOpen ? 'Hide setup' : 'Setup')),
    setupOpen ? setupForm(game) : null,
    game.notes.length ? h('ul', { class: 'notes' }, game.notes.map((note) => h('li', {}, note))) : null);
}

function setupForm(game) {
  const fields = Object.entries(game.settings_schema).map(([name, spec]) =>
    h('label', { class: 'field' }, h('span', {}, spec.label + (spec.required ? '' : ' (optional)') + (spec.hint ? ' \u2013 ' + spec.hint : '')),
      h('input', { type: 'text', name, value: game.settings[name] || '', spellcheck: 'false' })));
  return h('form', { class: 'setup', onsubmit: async (event) => {
    event.preventDefault();
    const data = new FormData(event.target);
    const settings = {};
    for (const name of Object.keys(game.settings_schema)) settings[name] = data.get(name) || '';
    document.activeElement.blur();
    const saved = await attempt(() => api('POST', `/api/games/${game.id}/options`, { slot: data.get('slot'), settings }), 'Saved');
    if (saved && !saved.problems.length) { S.openSetup[game.id] = false; renderPlay(); }
  } },
  h('label', { class: 'field' }, h('span', {}, 'Slot name, exactly as in your YAML'), h('input', { type: 'text', name: 'slot', value: game.slot, spellcheck: 'false' })),
  fields,
  h('div', { class: 'actions' },
    h('button', { class: 'btn primary', type: 'submit' }, 'Save'),
    h('span', { class: 'spacer' }),
    h('button', { class: 'btn quiet danger', type: 'button', onclick: async () => {
      if (!window.confirm(`Remove ${game.name} (${game.slot}) from Archway? Nothing on disk is deleted.`)) return;
      document.activeElement.blur();
      await attempt(() => api('POST', `/api/games/${game.id}/remove`), 'Removed');
    } }, 'Remove from Archway')));
}

async function play(game, options) {
  S.busyGames[game.id] = true;
  renderPlay();
  try {
    await api('POST', `/api/games/${game.id}/play`, options);
    toast(options.tracker_only ? 'Tracker opened' : `${game.name} is starting`);
  } catch (error) {
    if (error.code === 'room') roomDialog(error.message);
    else toast(error.message, 'bad');
  } finally {
    delete S.busyGames[game.id];
    renderPlay();
  }
}

async function planDialog(game) {
  const result = await attempt(() => api('POST', `/api/games/${game.id}/play`, { dry_run: true }));
  if (!result) return;
  const plan = result.plan;
  const dialog = $('dialog');
  dialog.replaceChildren(h('div', { class: 'stack' },
    h('h2', {}, `Pressing Play for ${game.name}`),
    h('p', { class: 'muted' }, 'First the room is checked, and found again if it moved or fell asleep. Then, in this order:'),
    plan.problems.length ? h('ul', { class: 'error' }, plan.problems.map((p) => h('li', {}, p))) : null,
    h('ol', { class: 'plan' }, plan.actions.map((action) => h('li', { class: action.skip ? 'skipped' : '' },
      h('strong', {}, action.title, action.skip ? ` \u2013 skipped (${action.skip})` : ''),
      h('span', { class: 'cmd mono' }, action.exe ? [action.exe, ...action.args].join(' ') : action.target)))),
    plan.warnings.length ? h('ul', { class: 'muted' }, plan.warnings.map((w) => h('li', {}, w))) : null,
    h('div', { class: 'buttons' }, h('button', { class: 'btn primary', type: 'button', onclick: () => dialog.close() }, 'Close'))));
  dialog.showModal();
}

// ---------------------------------------------------------------- feed
const KIND = {
  ItemSend: 'item', ItemCheat: 'cheat', Hint: 'hint', Join: 'join', Part: 'left', Chat: 'chat', ServerChat: 'server',
  Goal: 'goal', Release: 'release', Collect: 'collect', Countdown: 'timer', CommandResult: 'reply',
  AdminCommandResult: 'admin', Tutorial: 'tip', TagsChanged: 'tags',
};
const FILTERS = [['all', 'Everything'], ['mine', 'Mine'], ['items', 'Items'], ['hints', 'Hints'], ['chat', 'Chat'], ['received', 'Received']];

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

function entryRow(entry) {
  const quiet = ['Join', 'Part', 'Tutorial', 'TagsChanged'].includes(entry.type);
  const when = new Date(entry.time * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  return h('div', { class: 'row' + (entry.mine ? ' mine' : '') + (quiet ? ' quiet' : '') },
    h('span', { class: 'when' }, when), h('span', { class: 'kind' }, KIND[entry.type] || ''),
    h('span', { class: 'body' }, entry.parts.map(partNode)));
}

function scrollFeed(force) {
  const list = $('feed-list');
  if (list && (force || list.scrollHeight - list.scrollTop - list.clientHeight < 120)) list.scrollTop = list.scrollHeight;
}

function addEntry(entry) {
  if (S.page !== 'feed') { S.unread += 1; renderCounts(); }
  const list = $('feed-list');
  if (!list || S.feedFilter === 'received' || !passes(entry)) return;
  const empty = list.querySelector('.empty');
  if (empty) empty.remove();
  const near = list.scrollHeight - list.scrollTop - list.clientHeight < 120;
  list.append(entryRow(entry));
  if (near) list.scrollTop = list.scrollHeight;
}

function feedButton() {
  const feed = S.state.feed;
  if (feed.state === 'off') {
    return h('button', { class: 'btn primary', type: 'button', disabled: !S.state.games.length,
      onclick: () => attempt(() => api('POST', '/api/feed/connect', { slot: S.saySlot })) }, 'Connect');
  }
  return h('button', { class: 'btn', type: 'button', onclick: () => attempt(() => api('POST', '/api/feed/disconnect')) }, 'Disconnect');
}

function renderFeed() {
  const page = $('page-feed');
  if (typing(page)) return;
  const st = S.state;
  const feed = st.feed;
  const slots = mySlots();
  if (!slots.includes(S.saySlot)) S.saySlot = feed.primary || slots[0] || '';
  const session = feed.slots.find((slot) => slot.state === 'connected');
  const failed = feed.slots.find((slot) => slot.error);
  const status = feed.state === 'connected' ? `Following the room as ${session.name}`
    : feed.state === 'connecting' ? 'Connecting\u2026'
      : feed.state === 'failed' ? `Not connected: ${failed ? failed.error : 'no answer'}`
        : 'Not connected. Connecting logs in as your slot, which the room sees, like opening a text client.';

  let rows;
  if (S.feedFilter === 'received') {
    const lists = Object.entries(st.items || {});
    rows = lists.length ? lists.map(([slot, data]) => [
      h('div', { class: 'row quiet' }, h('span', {}), h('span', {}), h('span', { class: 'body' }, `${slot} has received ${data.count} items. Newest first:`)),
      data.recent.slice().reverse().map((item) => h('div', { class: 'row' }, h('span', {}), h('span', { class: 'kind' }, 'got'),
        h('span', { class: 'body' }, h('span', { class: 'p-item ' + itemClass(item.flags) }, item.item), ' from ',
          h('span', { class: 'p-player' }, item.sender_name), ' (', h('span', { class: 'p-location' }, item.location), ')'))),
    ]) : h('div', { class: 'empty' }, 'Connect the feed to see what your slot has received.');
  } else {
    const shown = S.entries.filter(passes);
    rows = shown.length ? shown.map(entryRow)
      : h('div', { class: 'empty' }, feed.state === 'connected' ? 'Nothing yet. Items, hints and chat appear here as they happen.' : 'Nothing to show.');
  }

  page.replaceChildren(h('div', { class: 'feed-wrap' },
    h('div', { class: 'page-head' }, h('h2', {}, 'Feed'), h('span', { class: 'muted' }, status), h('span', { class: 'spacer' }), feedButton()),
    h('div', { class: 'chips' }, FILTERS.map(([id, label]) => h('button', { type: 'button', class: S.feedFilter === id ? 'on' : '',
      onclick: () => { S.feedFilter = id; renderFeed(); scrollFeed(true); } }, label))),
    h('div', { class: 'feed-list', id: 'feed-list' }, rows),
    h('form', { class: 'say', onsubmit: async (event) => {
      event.preventDefault();
      const input = event.target.elements.text;
      const text = input.value.trim();
      if (!text) return;
      const sent = await attempt(() => api('POST', '/api/feed/say', { slot: S.saySlot, text }));
      if (sent) input.value = '';
    } },
    slots.length > 1 ? h('select', { 'aria-label': 'Speak as', value: S.saySlot, onchange: (event) => { S.saySlot = event.target.value; } },
      slots.map((slot) => h('option', { value: slot }, slot))) : null,
    h('input', { type: 'text', name: 'text', placeholder: 'Chat, or a command such as !hint Item Name', autocomplete: 'off', disabled: !slots.length }),
    h('button', { class: 'btn', type: 'submit', disabled: !slots.length }, 'Send'))));
  if (S.feedFilter !== 'received') scrollFeed(true);
}

// ---------------------------------------------------------------- hints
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

function hintStatus(hint) {
  if (hint.found) return h('span', { class: 'pill ok' }, 'Found');
  if (hint.status === 30) return h('span', { class: 'pill gold' }, 'Priority');
  if (hint.status === 20) return h('span', { class: 'pill bad' }, 'Avoid');
  if (hint.status === 10) return h('span', { class: 'pill' }, 'No priority');
  return h('span', { class: 'pill' }, 'Not found');
}

async function loadItemNames(slot) {
  if (!slot || S.itemNames[slot]) return;
  try {
    const result = await api('GET', '/api/items?slot=' + encodeURIComponent(slot));
    if (result.items.length) {
      S.itemNames[slot] = result.items;
      const list = $('item-names');
      if (list && S.hintSlot === slot) list.replaceChildren(...result.items.map((name) => h('option', { value: name })));
    }
  } catch (error) { /* the box still works as free text */ }
}

function renderHints() {
  const page = $('page-hints');
  if (typing(page)) return;
  const st = S.state;
  const slots = mySlots();
  if (!slots.includes(S.hintSlot)) S.hintSlot = slots[0] || '';
  const mine = new Set(slots);
  const session = st.feed.slots.find((slot) => slot.name === S.hintSlot && slot.state === 'connected');
  const points = session && session.hint_points !== null
    ? `${S.hintSlot} has ${session.hint_points} hint point${session.hint_points === 1 ? '' : 's'}` +
      (session.hint_cost !== null ? `; a hint costs ${session.hint_cost}` : '')
    : st.feed.state === 'connected' ? 'Hint points are shown for the slot the feed follows.' : '';
  const hints = allHints().filter((hint) => S.hintFilter === 'all' || !hint.found);
  loadItemNames(S.hintSlot);

  page.replaceChildren(
    h('div', { class: 'page-head' }, h('h2', {}, 'Hints'), h('span', { class: 'muted' }, points), h('span', { class: 'spacer' }),
      st.feed.state === 'off' ? h('button', { class: 'btn primary', type: 'button', disabled: !slots.length,
        onclick: () => attempt(() => api('POST', '/api/feed/connect', {})) }, 'Connect to load hints') : null),
    h('form', { class: 'request', onsubmit: async (event) => {
      event.preventDefault();
      const input = event.target.elements.item;
      const sent = await attempt(() => api('POST', '/api/hints/request', { slot: S.hintSlot, item: input.value }), 'Hint requested');
      if (sent) input.value = '';
    } },
    h('label', { class: 'field' }, h('span', {}, 'For'),
      h('select', { value: S.hintSlot, onchange: (event) => { S.hintSlot = event.target.value; document.activeElement.blur(); renderHints(); } },
        slots.map((slot) => h('option', { value: slot }, slot)))),
    h('label', { class: 'field grow' }, h('span', {}, 'Item to find'),
      h('input', { type: 'text', name: 'item', list: 'item-names', placeholder: 'Start typing an item name', autocomplete: 'off', disabled: !slots.length })),
    h('datalist', { id: 'item-names' }, (S.itemNames[S.hintSlot] || []).map((name) => h('option', { value: name }))),
    h('button', { class: 'btn primary', type: 'submit', disabled: !slots.length }, 'Ask for a hint')),
    h('div', { class: 'chips page-head' }, [['open', 'Still to find'], ['all', 'All hints']].map(([id, label]) =>
      h('button', { type: 'button', class: S.hintFilter === id ? 'on' : '', onclick: () => { S.hintFilter = id; renderHints(); } }, label))),
    hints.length ? h('div', { class: 'table-wrap' }, h('table', {},
      h('thead', {}, h('tr', {}, ['Item', 'For', 'Where', 'In the world of', ''].map((title) => h('th', {}, title)))),
      h('tbody', {}, hints.map((hint) => h('tr', { class: hint.found ? 'found' : '' },
        h('td', {}, h('span', { class: 'p-item ' + itemClass(hint.flags) }, hint.item)),
        h('td', {}, h('span', { class: 'p-player' + (mine.has(hint.receiving_name) ? ' me' : '') }, hint.receiving_name)),
        h('td', {}, h('span', { class: 'p-location' }, hint.location), hint.entrance ? [' via ', h('span', { class: 'p-entrance' }, hint.entrance)] : null),
        h('td', {}, h('span', { class: 'p-player' + (mine.has(hint.finding_name) ? ' me' : '') }, hint.finding_name)),
        h('td', {}, hintStatus(hint)))))))
      : h('div', { class: 'empty' }, st.feed.state === 'connected' ? 'No hints here yet.' : 'Connect to see the hints for your slots.'));
}

// ---------------------------------------------------------------- settings
function renderSettings() {
  const page = $('page-settings');
  if (typing(page)) return;
  const st = S.state;
  const profiles = st.profiles;
  const profileSelect = (chosen) => h('select', { value: chosen || 'ap_component', 'aria-label': 'How this game starts' },
    profiles.map((profile) => h('option', { value: profile.id }, profile.name + (profile.generic ? ' (generic)' : ''))));

  const players = S.players ? h('div', { class: 'players' }, S.players.map((player) => {
    const select = profileSelect(player.profile);
    return h('div', { class: 'player' }, h('span', { class: 'name' }, player.slot), h('span', { class: 'muted' }, player.game),
      h('span', { class: 'spacer' }),
      player.added ? h('span', { class: 'pill ok' }, 'Added') : [select,
        h('button', { class: 'btn', type: 'button', onclick: async () => {
          const added = await attempt(() => api('POST', '/api/games', { profile: select.value, slot: player.slot }), `${player.slot} added`);
          if (added) { player.added = true; renderSettings(); }
        } }, 'This one is mine')]);
  })) : null;

  const manualProfile = profileSelect('');
  page.replaceChildren(h('div', { class: 'sections' },
    h('div', { class: 'section' },
      h('h3', {}, 'Room'),
      h('p', { class: 'muted' }, st.room.url ? ['Room page: ', h('span', { class: 'mono' }, st.room.url)] : 'No room page saved yet. With it, Archway finds the port and wakes the room by itself.'),
      h('div', { class: 'line' },
        h('button', { class: 'btn', type: 'button', onclick: () => roomDialog() }, st.room.url ? 'Change room\u2026' : 'Set room\u2026'),
        h('form', { class: 'line', onsubmit: async (event) => {
          event.preventDefault();
          document.activeElement.blur();
          await attempt(() => api('POST', '/api/room/password', { password: event.target.elements.password.value }), 'Password saved');
        } },
        h('label', { class: 'field' }, h('span', {}, st.room.has_password ? 'Room password (one is saved)' : 'Room password, if the room has one'),
          h('input', { type: 'password', name: 'password', autocomplete: 'off' })),
        h('button', { class: 'btn', type: 'submit' }, 'Save password')))),

    h('div', { class: 'section' },
      h('h3', {}, 'Your slots'),
      h('p', { class: 'muted' }, 'Each slot you own becomes a card on the Play page. A profile tells Archway how that game starts.'),
      h('div', { class: 'line' },
        h('button', { class: 'btn primary', type: 'button', disabled: !st.room.url, onclick: async () => {
          const result = await attempt(() => api('POST', '/api/room/players'));
          if (result) { S.players = result.players; renderSettings(); }
        } }, 'Find my slots'),
        st.room.url ? null : h('span', { class: 'muted' }, 'Needs the room page link.')),
      players,
      h('form', { class: 'line', onsubmit: async (event) => {
        event.preventDefault();
        const slot = event.target.elements.slot.value.trim();
        document.activeElement.blur();
        const added = await attempt(() => api('POST', '/api/games', { profile: manualProfile.value, slot }), `${slot} added`);
        if (added) { event.target.reset(); show('play'); }
      } },
      h('label', { class: 'field grow' }, h('span', {}, 'Or add a slot by name'), h('input', { type: 'text', name: 'slot', spellcheck: 'false', autocomplete: 'off' })),
      manualProfile, h('button', { class: 'btn', type: 'submit' }, 'Add'))),

    h('div', { class: 'section' },
      h('h3', {}, 'Tools and feed'),
      h('form', { class: 'stack', onsubmit: async (event) => {
        event.preventDefault();
        const form = event.target.elements;
        document.activeElement.blur();
        await attempt(() => api('POST', '/api/settings', {
          tools: { delfinovin: form.delfinovin.value, poptracker: form.poptracker.value },
          feed: { auto_connect: form.auto.checked, slots: form.all.checked ? 'all' : 'first' },
        }), 'Saved');
      } },
      h('div', { class: 'line' },
        h('label', { class: 'field grow' }, h('span', {}, 'GameCube controller bridge (DelfinovinUI.exe), optional'),
          h('input', { type: 'text', name: 'delfinovin', value: st.settings.tools.delfinovin || '', spellcheck: 'false' })),
        h('label', { class: 'field grow' }, h('span', {}, 'PopTracker used when a game does not name its own, optional'),
          h('input', { type: 'text', name: 'poptracker', value: st.settings.tools.poptracker || '', spellcheck: 'false' }))),
      h('div', { class: 'line' },
        h('label', { class: 'switch' }, h('input', { type: 'checkbox', name: 'auto', checked: st.settings.feed.auto_connect }), 'Connect the feed when Archway opens'),
        h('label', { class: 'switch' }, h('input', { type: 'checkbox', name: 'all', checked: st.settings.feed.slots === 'all' }), 'Follow the room as every one of my slots, not just the first')),
      h('div', {}, h('button', { class: 'btn', type: 'submit' }, 'Save')))),

    h('div', { class: 'section' },
      h('h3', {}, 'Settings file'),
      h('p', { class: 'muted mono' }, st.app.config_path),
      S.rawConfig === null
        ? h('div', {}, h('button', { class: 'btn', type: 'button', onclick: async () => {
          const result = await attempt(() => api('GET', '/api/config'));
          if (result) { S.rawConfig = JSON.stringify(result.config, null, 2); renderSettings(); }
        } }, 'Edit as text'))
        : h('form', { class: 'stack', onsubmit: async (event) => {
          event.preventDefault();
          let parsed;
          try { parsed = JSON.parse(event.target.elements.raw.value); } catch (error) { toast('Not valid JSON: ' + error.message, 'bad'); return; }
          document.activeElement.blur();
          const saved = await attempt(() => api('POST', '/api/config', { config: parsed }), 'Settings file saved');
          if (saved) { S.rawConfig = null; renderSettings(); }
        } },
        h('textarea', { name: 'raw', class: 'mono', spellcheck: 'false', value: S.rawConfig }),
        h('div', { class: 'line' }, h('button', { class: 'btn primary', type: 'submit' }, 'Save'),
          h('button', { class: 'btn quiet', type: 'button', onclick: () => { S.rawConfig = null; document.activeElement.blur(); renderSettings(); } }, 'Cancel')))),

    h('div', { class: 'section' },
      h('h3', {}, 'About'),
      h('p', { class: 'muted' }, `Archway ${st.app.version}. `, st.app.inside_archipelago ? 'Running inside Archipelago. ' : 'Running on its own. ',
        'Archipelago folder: ', h('span', { class: 'mono' }, st.app.archipelago_dir || 'not found')),
      st.app.profile_problems.length ? h('ul', { class: 'problems' }, st.app.profile_problems.map((problem) => h('li', {}, problem))) : null)));
}

// ---------------------------------------------------------------- start
(async function start() {
  if (!token) {
    document.body.replaceChildren(h('div', { class: 'empty' }, 'Open this page from Archway: it needs the key Archway puts in the address.'));
    return;
  }
  try {
    S.state = await api('GET', '/api/state');
    S.entries = S.state.entries || [];
    renderAll();
  } catch (error) {
    document.body.replaceChildren(h('div', { class: 'empty' }, 'Archway is not answering: ' + error.message));
    return;
  }
  listen();
}());
