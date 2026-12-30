'use strict';
/* SAP Wissens-Chatbot: Oberfläche. Spricht nur mit dem eigenen Server (api/...). */

const $ = (id) => document.getElementById(id);

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'class') el.className = value;
    else if (key.startsWith('on')) el.addEventListener(key.slice(2), value);
    else if (key === 'text') el.textContent = value;
    else el.setAttribute(key, value === true ? '' : value);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

async function api(path, options = {}) {
  const init = { method: options.method || 'GET', credentials: 'same-origin', headers: {} };
  if (options.json !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(options.json);
  }
  if (options.form) init.body = options.form;
  const response = await fetch('api/' + path, init);
  let data = null;
  try { data = await response.json(); } catch (e) { /* leere Antwort */ }
  if (!response.ok) {
    const message = (data && (data.error || (Array.isArray(data.detail) ? 'Die Eingabe ist unvollständig oder zu lang.' : data.detail)))
      || `Der Server meldet Fehler ${response.status}.`;
    const error = new Error(message);
    error.status = response.status;
    throw error;
  }
  return data;
}

const state = { role: null, loginRequired: false, feedback: true, history: [], busy: false, editFaq: null, fromMessage: null,
  session: (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(16).slice(2)) };

const TABS = [
  { id: 'chat', label: 'Chat', admin: false },
  { id: 'docs', label: 'Dokumente', admin: true },
  { id: 'faq', label: 'FAQ-Einträge', admin: true },
  { id: 'gaps', label: 'Offene Fragen', admin: true },
  { id: 'system', label: 'System', admin: true },
];
const EXAMPLES = ['ZQM 012', 'Warum bekomme ich die Meldung „Kein Prüfplan gefunden“?', 'Wozu dient das Programm ZQM_PRUEFLOS_MONITOR?'];

const fmtDate = (seconds) => new Date(seconds * 1000).toLocaleString('de-DE', { dateStyle: 'medium', timeStyle: 'short' });
const fmtNum = (n) => Number(n).toLocaleString('de-DE');
const fmtSize = (bytes) => bytes < 1048576 ? Math.max(1, Math.round(bytes / 1024)) + ' KB' : (bytes / 1048576).toLocaleString('de-DE', { maximumFractionDigits: 1 }) + ' MB';

/* ------------------------------------------------------------------ Antworttext darstellen */

function inline(text, onCite) {
  const out = [];
  for (const part of text.split(/(\*\*[^*\n]+\*\*|`[^`\n]+`|\[\d{1,2}\])/)) {
    if (!part) continue;
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) out.push(h('strong', { text: part.slice(2, -2) }));
    else if (part.startsWith('`') && part.endsWith('`') && part.length > 2) out.push(h('code', { text: part.slice(1, -1) }));
    else if (/^\[\d{1,2}\]$/.test(part)) {
      const n = Number(part.slice(1, -1));
      out.push(h('button', { class: 'cite', type: 'button', title: `Quelle ${n} anzeigen`, onclick: () => onCite(n) }, String(n)));
    } else out.push(part);
  }
  return out;
}

function renderText(target, text, onCite) {
  const nodes = [];
  let list = null, para = [], code = null;
  const flushPara = () => { if (para.length) { nodes.push(h('p', null, ...para.flatMap((l, i) => i ? [h('br'), ...inline(l, onCite)] : inline(l, onCite)))); para = []; } };
  const flushList = () => { if (list) { nodes.push(list); list = null; } };
  for (const raw of text.split('\n')) {
    const line = raw.trimEnd();
    if (line.trim().startsWith('```')) {
      if (code === null) { flushPara(); flushList(); code = []; } else { nodes.push(h('pre', { text: code.join('\n') })); code = null; }
      continue;
    }
    if (code !== null) { code.push(raw); continue; }
    const bullet = line.match(/^\s*[-*•]\s+(.*)$/);
    const numbered = line.match(/^\s*\d{1,2}[.)]\s+(.*)$/);
    const heading = line.match(/^#{1,6}\s+(.*)$/);
    if (bullet || numbered) {
      flushPara();
      const kind = bullet ? 'UL' : 'OL';
      if (!list || list.tagName !== kind) { flushList(); list = h(kind.toLowerCase()); }
      list.append(h('li', null, ...inline((bullet || numbered)[1], onCite)));
    } else if (heading) {
      flushPara(); flushList();
      nodes.push(h('p', null, h('strong', null, ...inline(heading[1].replace(/\*\*/g, ''), onCite))));
    } else if (!line.trim()) {
      flushPara(); flushList();
    } else {
      flushList();
      para.push(line);
    }
  }
  if (code !== null) nodes.push(h('pre', { text: code.join('\n') }));
  flushPara(); flushList();
  target.replaceChildren(...nodes);
}

const KIND = { faq: ['FAQ-Eintrag', ''], sap: ['SAP offiziell', 'good'], doc: ['Eigenes Dokument', ''] };
const MEDIA_KIND = { bild: 'Screenshot', video: 'Video', datei: 'Datei', link: 'Link', sap: 'SAP-Hilfe' };
const kindTag = (kind) => h('span', { class: 'tag ' + (KIND[kind] || KIND.doc)[1] }, (KIND[kind] || KIND.doc)[0]);
const isWeb = (url) => /^https?:\/\//i.test(url || '');
const outLink = (url, ...kids) => h('a', { class: 'out', href: url, target: '_blank', rel: 'noopener noreferrer' }, ...kids,
  h('span', { class: 'sr' }, ' (öffnet in neuem Fenster)'));

/* Anhänge unter einer Antwort: SAP-Anleitung, Screenshots, Videos, weitere Unterlagen */
function mediaBlock(media) {
  const of = (...kinds) => media.filter((m) => kinds.includes(m.kind) && (m.kind === 'bild' || m.kind === 'video' || m.kind === 'datei' || isWeb(m.href)));
  const section = (title, items, body) => items.length ? h('section', { class: 'media-sec' }, h('h3', null, title), body) : null;
  const sap = of('sap'), shots = of('bild'), videos = of('video'), rest = of('datei', 'link');
  return h('div', { class: 'media' },
    section('Offizielle SAP-Anleitung im SAP Help Portal', sap, h('ul', { class: 'links' }, sap.map((m) => h('li', null, outLink(m.href, m.title))))),
    section('Unsere Screenshots', shots, h('div', { class: 'shots' }, shots.map((m) => h('button', { class: 'shot', type: 'button', title: 'Vergrößern',
      onclick: () => openDialog(h('h2', null, m.title), h('img', { class: 'shot-full', src: m.href, alt: m.title }),
        h('div', { class: 'dialog-actions' }, h('button', { class: 'btn', type: 'button', onclick: closeDialog }, 'Schließen'))) },
      h('img', { src: m.href, alt: m.title, loading: 'lazy' }), h('span', null, m.title))))),
    section('Unsere Videos', videos, h('div', { class: 'videos' }, videos.map((m) => h('figure', null,
      h('video', { controls: true, preload: 'metadata', src: m.href }),
      h('figcaption', null, m.title, ' · ', h('a', { href: m.href, download: true }, 'herunterladen')))))),
    section('Weitere Unterlagen', rest, h('ul', { class: 'links' }, rest.map((m) => h('li', null,
      m.kind === 'link' ? outLink(m.href, m.title) : h('a', { href: m.href, download: true }, m.title),
      h('span', { class: 'tag' }, MEDIA_KIND[m.kind]))))));
}

/* ------------------------------------------------------------------ Fenster */

function openDialog(...content) {
  $('dialog-body').replaceChildren(...content);
  if (!$('dialog').open) $('dialog').showModal();
}
function closeDialog() { if ($('dialog').open) $('dialog').close(); }
$('dialog').addEventListener('click', (event) => { if (event.target === $('dialog')) closeDialog(); });

async function showSource(source) {
  let text = source.excerpt, title = source.title;
  try { const full = await api('source/' + source.id); text = full.text; title = full.heading; } catch (e) { /* Auszug zeigen */ }
  openDialog(
    h('h2', null, title, kindTag(source.kind)),
    h('div', { class: 'source-text', tabindex: '0', text }),
    isWeb(source.url) ? h('p', null, outLink(source.url, 'Original bei der Quelle öffnen')) : null,
    h('div', { class: 'dialog-actions' }, h('button', { class: 'btn', type: 'button', onclick: closeDialog }, 'Schließen')));
}

function loginDialog() {
  const input = h('input', { type: 'password', id: 'pw', autocomplete: 'current-password' });
  const message = h('div', { class: 'msgline err', role: 'alert' });
  const form = h('form', { onsubmit: async (event) => {
    event.preventDefault();
    message.textContent = '';
    try {
      await api('login', { method: 'POST', json: { password: input.value } });
      closeDialog();
      await start();
    } catch (error) { message.textContent = error.message; input.select(); }
  } },
    h('h2', null, 'Anmeldung'),
    h('div', { class: 'field' }, h('label', { for: 'pw' }, 'Kennwort'), input,
      h('small', null, 'Mit dem Kennwort des Fachteams lassen sich Dokumente und FAQ-Einträge pflegen.')),
    message,
    h('div', { class: 'dialog-actions' },
      h('button', { class: 'btn', type: 'button', onclick: closeDialog }, 'Abbrechen'),
      h('button', { class: 'btn primary', type: 'submit' }, 'Anmelden')));
  openDialog(form);
  input.focus();
}

/* ------------------------------------------------------------------ Chat */

function scrollDown() { const box = $('chat-scroll'); box.scrollTop = box.scrollHeight; }

function welcome() {
  $('messages').replaceChildren(h('div', { class: 'welcome' },
    h('h1', null, 'Wobei hakt es in SAP?'),
    h('p', null, 'Stell eine Frage oder gib nur die Fehlernummer ein. Ich suche in den Dokumenten und FAQ-Einträgen des Fachteams und nenne zu jeder Antwort die Quelle.'),
    h('div', { class: 'examples' }, EXAMPLES.map((text) => h('button', { class: 'example', type: 'button', onclick: () => ask(text) }, text)))));
}

function ratingBar(messageId) {
  const bar = h('div', { class: 'under' });
  const send = async (rating, note) => {
    try {
      await api('feedback', { method: 'POST', json: { id: messageId, rating, note: note || '' } });
      bar.replaceChildren(h('span', null, rating > 0 ? 'Danke für die Rückmeldung.' : 'Danke. Das Fachteam sieht sich die Frage an.'));
    } catch (error) { bar.replaceChildren(h('span', null, error.message)); }
  };
  const down = () => {
    const note = h('input', { type: 'text', maxlength: '1000', placeholder: 'Was hat gefehlt oder war falsch? (freiwillig)', 'aria-label': 'Anmerkung' });
    bar.replaceChildren(h('form', { class: 'rate-note', onsubmit: (event) => { event.preventDefault(); send(-1, note.value); } },
      note, h('button', { class: 'btn small primary', type: 'submit' }, 'Senden')));
    note.focus();
  };
  bar.append(h('span', { class: 'rate' }, 'War das hilfreich?',
    h('button', { class: 'btn small', type: 'button', onclick: () => send(1) }, 'Ja'),
    h('button', { class: 'btn small', type: 'button', onclick: down }, 'Nein')));
  return bar;
}

async function ask(question) {
  question = question.trim();
  if (!question || state.busy) return;
  state.busy = true;
  $('send').disabled = true;
  if ($('messages').querySelector('.welcome')) $('messages').replaceChildren();
  $('messages').append(h('div', { class: 'msg user' }, h('div', { class: 'bubble', text: question })));
  const notice = h('div', { class: 'notice', hidden: true });
  const body = h('div', null, h('span', { class: 'typing' }, 'Suche in der Wissensbasis'));
  const bubble = h('div', { class: 'bubble' }, notice, body);
  const message = h('div', { class: 'msg bot' }, bubble);
  $('messages').append(message);
  scrollDown();

  let answer = '', sources = [], media = [], done = null;
  const onCite = (n) => { const source = sources.find((s) => s.n === n); if (source) showSource(source); };
  const handle = (event) => {
    if (event.type === 'sources') { sources = event.sources; media = event.media || []; }
    else if (event.type === 'text') { answer += event.t; renderText(body, answer, onCite); }
    else if (event.type === 'replace') { answer = event.t; renderText(body, answer, onCite); }
    else if (event.type === 'notice') { notice.textContent = event.t; notice.hidden = false; }
    else if (event.type === 'done') done = event;
    scrollDown();
  };
  try {
    const response = await fetch('api/chat', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question, session: state.session, history: state.history.slice(-6) }) });
    if (response.status === 401) { loginDialog(); throw new Error('Bitte zuerst anmelden.'); }
    if (!response.ok || !response.body) throw new Error(`Der Server meldet Fehler ${response.status}.`);
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    for (;;) {
      const { value, done: finished } = await reader.read();
      if (finished) break;
      buffer += decoder.decode(value, { stream: true });
      let cut;
      while ((cut = buffer.indexOf('\n')) >= 0) {
        const line = buffer.slice(0, cut).trim();
        buffer = buffer.slice(cut + 1);
        if (line) handle(JSON.parse(line));
      }
    }
    if (!answer) renderText(body, 'Es kam keine Antwort an. Bitte noch einmal versuchen.', onCite);
    state.history.push({ role: 'user', content: question }, { role: 'assistant', content: answer });
    const used = sources.filter((s) => answer.includes(`[${s.n}]`));
    const shown = used.length ? used : sources;
    if (done && done.found && media.length) message.append(mediaBlock(media));
    if (done && done.found && shown.length) {
      message.append(h('details', { class: 'sources' },
        h('summary', null, shown.length === 1 ? '1 Quelle' : `${shown.length} Quellen`),
        shown.map((s) => h('button', { class: 'source', type: 'button', onclick: () => showSource(s) },
          h('span', { class: 'source-n' }, `[${s.n}]`),
          h('span', { class: 'source-title' }, s.title, kindTag(s.kind))))));
    }
    if (done && done.id && done.found && state.feedback) message.append(ratingBar(done.id));
  } catch (error) {
    body.replaceChildren(h('p', null, error.message || 'Die Verbindung zum Server ist abgebrochen.'));
  } finally {
    state.busy = false;
    $('send').disabled = false;
    scrollDown();
    $('question').focus();
  }
}

$('composer').addEventListener('submit', (event) => {
  event.preventDefault();
  const box = $('question');
  const text = box.value;
  box.value = '';
  box.style.height = 'auto';
  ask(text);
});
$('question').addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); $('composer').requestSubmit(); }
});
$('question').addEventListener('input', (event) => {
  event.target.style.height = 'auto';
  event.target.style.height = Math.min(event.target.scrollHeight + 2, 180) + 'px';
});

/* ------------------------------------------------------------------ Fachteam-Seiten */

function page(id, title, lead, ...content) {
  $('view-' + id).replaceChildren(h('div', { class: 'page-inner' }, h('h1', null, title), h('p', { class: 'lead' }, lead), ...content));
}

/* Löschen mit zweitem Klick statt Rückfragefenster */
function confirmButton(label, action) {
  const button = h('button', { class: 'btn small danger', type: 'button' }, label);
  let armed = false, timer = null;
  button.addEventListener('click', async () => {
    if (!armed) {
      armed = true; button.textContent = 'Wirklich? Noch einmal klicken';
      timer = setTimeout(() => { armed = false; button.textContent = label; }, 4000);
      return;
    }
    clearTimeout(timer);
    button.disabled = true;
    try { await action(); } catch (error) { button.disabled = false; button.textContent = error.message; }
  });
  return button;
}

async function viewDocs() {
  const [docs, status] = await Promise.all([api('admin/docs'), api('admin/status')]);
  const result = h('div', { 'aria-live': 'polite' });
  const category = h('input', { type: 'text', id: 'cat', maxlength: '80', placeholder: 'z. B. Z-Programme, Fehlermeldungen, SAP Standard' });
  const picker = h('input', { type: 'file', id: 'files', multiple: true, accept: status.file_types.join(',') });
  const origin = h('select', { id: 'origin' }, h('option', { value: 'eigen' }, 'Eigene Dokumentation'), h('option', { value: 'sap' }, 'Offizielle SAP-Dokumentation'));
  const link = h('input', { type: 'text', id: 'doclink', maxlength: '1000', placeholder: 'https://help.sap.com/…' });
  const upload = async (files) => {
    if (!files.length) return;
    const form = new FormData();
    for (const file of files) form.append('files', file);
    form.append('category', category.value);
    form.append('origin', origin.value);
    form.append('url', link.value);
    result.replaceChildren(h('div', { class: 'msgline' }, `${files.length} Datei(en) werden eingelesen …`));
    try {
      const rows = await api('admin/docs', { method: 'POST', form });
      await viewDocs();
      $('view-docs').querySelector('[data-result]').replaceChildren(...rows.map((row) => h('div', { class: 'msgline ' + (row.status === 'fehler' ? 'err' : 'ok') },
        row.status === 'fehler' ? `${row.filename}: ${row.error}`
          : row.status === 'unverändert' ? `${row.filename}: unverändert, schon in der Wissensbasis.`
            : `${row.filename}: ${row.status === 'ersetzt' ? 'ältere Fassung ersetzt' : 'aufgenommen'}, ${row.chunks} Abschnitte.`)));
    } catch (error) { result.replaceChildren(h('div', { class: 'msgline err' }, error.message)); }
  };
  const drop = h('div', { class: 'drop' }, 'Dateien hierher ziehen oder unten auswählen. ',
    h('small', null, `Möglich: ${status.file_types.join(' ')} · höchstens ${status.max_upload_mb} MB je Datei`));
  drop.addEventListener('dragover', (event) => { event.preventDefault(); drop.classList.add('over'); });
  drop.addEventListener('dragleave', () => drop.classList.remove('over'));
  drop.addEventListener('drop', (event) => { event.preventDefault(); drop.classList.remove('over'); upload([...event.dataTransfer.files]); });
  result.setAttribute('data-result', '');
  page('docs', 'Dokumente',
    'Hier lernt der Chatbot dazu: Jede hochgeladene Datei wird in Abschnitte zerlegt und ist sofort durchsuchbar. Eine Datei mit gleichem Namen ersetzt die ältere Fassung.',
    h('div', { class: 'card' }, h('h2', null, 'Dokumente hochladen'), drop,
      h('div', { class: 'row' },
        h('div', { class: 'field' }, h('label', { for: 'files' }, 'Dateien'), picker),
        h('div', { class: 'field' }, h('label', { for: 'cat' }, 'Kategorie (freiwillig)'), category)),
      h('div', { class: 'row' },
        h('div', { class: 'field' }, h('label', { for: 'origin' }, 'Art der Quelle'), origin,
          h('small', null, 'Offizielle SAP-Dokumentation erscheint in der Antwort als eigener Abschnitt. Nur hochladen, wenn euer SAP-Vertrag das erlaubt.')),
        h('div', { class: 'field' }, h('label', { for: 'doclink' }, 'Link zum Original (freiwillig)'), link,
          h('small', null, 'Wird bei der Quelle als „Original öffnen“ angeboten.')),
        h('div', { class: 'field' }, h('button', { class: 'btn primary', type: 'button', onclick: () => upload([...picker.files]) }, 'Hochladen'))),
      result),
    h('div', { class: 'card' }, h('h2', null, `In der Wissensbasis (${docs.length})`),
      docs.length ? h('div', { class: 'table-wrap' }, h('table', null,
        h('thead', null, h('tr', null, ['Datei', 'Art', 'Kategorie', 'Abschnitte', 'Zeichen', 'Hochgeladen', ''].map((t) => h('th', { scope: 'col' }, t)))),
        h('tbody', null, docs.map((doc) => h('tr', null,
          h('td', null, isWeb(doc.url) ? outLink(doc.url, doc.filename) : doc.filename),
          h('td', null, kindTag(doc.origin === 'sap' ? 'sap' : 'doc')), h('td', null, doc.category || '–'),
          h('td', { class: 'num' }, fmtNum(doc.chunks)), h('td', { class: 'num' }, fmtNum(doc.chars)),
          h('td', null, fmtDate(doc.uploaded_at)),
          h('td', { class: 'actions' }, confirmButton('Löschen', async () => { await api('admin/docs/' + doc.id, { method: 'DELETE' }); await viewDocs(); })))))))
        : h('div', { class: 'empty' }, 'Noch keine Dokumente. Lade oben die ersten Dateien hoch.')));
}

async function viewFaq() {
  const entries = await api('admin/faq');
  const editing = state.editFaq ? entries.find((e) => e.id === state.editFaq) : null;
  const preset = state.fromMessage;
  const question = h('input', { type: 'text', id: 'fq', maxlength: '500', value: editing ? editing.question : preset ? preset.question : '' });
  const answer = h('textarea', { id: 'fa', rows: '6', maxlength: '8000' });
  answer.value = editing ? editing.answer : '';
  const codes = h('input', { type: 'text', id: 'fc', maxlength: '300', placeholder: 'z. B. ZQM 012, M7 021', value: editing ? editing.codes : '' });
  const category = h('input', { type: 'text', id: 'fk', maxlength: '80', value: editing ? editing.category : '' });
  const message = h('div', { class: 'msgline err', role: 'alert' });
  const reset = () => { state.editFaq = null; state.fromMessage = null; };
  const form = h('form', { class: 'card', onsubmit: async (event) => {
    event.preventDefault();
    const json = { question: question.value, answer: answer.value, codes: codes.value, category: category.value,
      from_message: preset ? preset.id : null };
    try {
      if (editing) { await api('admin/faq/' + editing.id, { method: 'PUT', json }); reset(); }
      else {            // neuer Eintrag: gleich zum Anhängen von Screenshots und Videos öffnen
        const created = await api('admin/faq', { method: 'POST', json });
        reset();
        state.editFaq = created.id;
        state.justCreated = true;
      }
      await Promise.all([viewFaq(), refreshTabs()]);
    } catch (error) { message.textContent = error.message; }
  } },
    h('h2', null, editing ? 'Eintrag ändern' : preset ? 'Offene Frage beantworten' : 'Neuer Eintrag'),
    h('div', { class: 'field' }, h('label', { for: 'fq' }, 'Frage'), question),
    h('div', { class: 'field' }, h('label', { for: 'fa' }, 'Antwort'), answer,
      h('small', null, 'Ursache und Lösung in eigenen Worten. FAQ-Einträge haben bei der Suche Vorrang vor Dokumenten.')),
    h('div', { class: 'row' },
      h('div', { class: 'field' }, h('label', { for: 'fc' }, 'Fehlernummern (freiwillig)'), codes),
      h('div', { class: 'field' }, h('label', { for: 'fk' }, 'Kategorie (freiwillig)'), category)),
    message,
    editing && state.justCreated ? h('div', { class: 'msgline ok' }, 'Gespeichert. Jetzt lassen sich unten Screenshots, Videos und Links anhängen.') : null,
    h('div', { class: 'row' },
      h('button', { class: 'btn primary', type: 'submit' }, editing ? 'Speichern und schließen' : 'Speichern'),
      (editing || preset) && h('button', { class: 'btn', type: 'button', onclick: () => { reset(); viewFaq(); } }, 'Abbrechen')));
  state.justCreated = false;
  page('faq', 'FAQ-Einträge',
    'Vom Fachteam geprüfte Antworten mit Screenshots, Videos und Links. Der Chatbot nutzt sie bevorzugt und zeigt die Anhänge unter der Antwort.',
    form,
    editing ? await attachCard(editing) : null,
    h('div', { class: 'card' }, h('h2', null, `Einträge (${entries.length})`),
      entries.length ? entries.map((entry) => h('div', { class: 'item' },
        h('div', { class: 'item-q' }, entry.question,
          entry.codes && h('span', { class: 'tag' }, entry.codes), entry.category && h('span', { class: 'tag' }, entry.category),
          entry.media.length ? h('span', { class: 'tag good' }, entry.media.length === 1 ? '1 Anhang' : `${entry.media.length} Anhänge`) : null),
        h('div', { class: 'item-a', text: entry.answer }),
        h('div', { class: 'item-meta' }, 'Zuletzt geändert: ' + fmtDate(entry.updated_at)),
        h('div', { class: 'row' },
          h('button', { class: 'btn small', type: 'button', onclick: () => { state.editFaq = entry.id; state.fromMessage = null; viewFaq().then(() => $('fq').focus()); } }, 'Ändern'),
          confirmButton('Löschen', async () => { await api('admin/faq/' + entry.id, { method: 'DELETE' }); await viewFaq(); }))))
        : h('div', { class: 'empty' }, 'Noch keine Einträge.')));
  if (editing || preset) (preset ? answer : question).focus();
}

async function attachCard(entry) {
  const status = await api('admin/status');
  const note = h('div', { 'aria-live': 'polite' });
  const files = h('input', { type: 'file', id: 'mfiles', multiple: true, accept: status.media_types.join(',') });
  const title = h('input', { type: 'text', id: 'mtitle', maxlength: '200', placeholder: 'z. B. Prüfplan anlegen, Schritt 1' });
  const linkTitle = h('input', { type: 'text', id: 'ltitle', maxlength: '200', placeholder: 'z. B. SAP Help: Prüfplan anlegen' });
  const linkUrl = h('input', { type: 'text', id: 'lurl', maxlength: '1000', placeholder: 'https://…' });
  const official = h('input', { type: 'checkbox', id: 'lofficial' });
  const fail = (error) => note.replaceChildren(h('div', { class: 'msgline err' }, error.message));
  const again = async (rows) => {
    state.editFaq = entry.id;
    await viewFaq();
    const bad = (rows || []).filter((row) => row.status === 'fehler');
    if (bad.length) $('view-faq').querySelector('[data-mnote]').replaceChildren(...bad.map((row) => h('div', { class: 'msgline err' }, `${row.filename}: ${row.error}`)));
  };
  note.setAttribute('data-mnote', '');
  return h('div', { class: 'card' }, h('h2', null, `Anhänge zu „${entry.question}“`),
    entry.media.length ? h('div', { class: 'table-wrap' }, h('table', null, h('tbody', null, entry.media.map((m) => h('tr', null,
      h('td', null, h('span', { class: 'tag' + (m.kind === 'sap' ? ' good' : '') }, MEDIA_KIND[m.kind])),
      h('td', null, m.kind === 'link' || m.kind === 'sap' ? (isWeb(m.url) ? outLink(m.url, m.title) : m.title) : h('a', { href: 'api/media/' + m.id, target: '_blank', rel: 'noopener' }, m.title)),
      h('td', { class: 'num' }, m.size ? fmtSize(m.size) : ''),
      h('td', { class: 'actions' }, confirmButton('Entfernen', async () => { await api('admin/medien/' + m.id, { method: 'DELETE' }); await again(); })))))))
      : h('div', { class: 'empty' }, 'Noch keine Anhänge.'),
    h('div', { class: 'row' },
      h('div', { class: 'field' }, h('label', { for: 'mfiles' }, 'Screenshots, Videos, Dateien'), files,
        h('small', null, `Bilder (.png .jpg .gif .webp), Videos (.mp4 .webm .mov), Dokumente · höchstens ${status.max_media_mb} MB je Datei`)),
      h('div', { class: 'field' }, h('label', { for: 'mtitle' }, 'Titel (freiwillig, bei einer Datei)'), title),
      h('div', { class: 'field' }, h('button', { class: 'btn primary', type: 'button', onclick: async (event) => {
        if (!files.files.length) return;
        const form = new FormData();
        for (const file of files.files) form.append('files', file);
        form.append('title', title.value);
        event.target.disabled = true;
        note.replaceChildren(h('div', { class: 'msgline' }, 'Wird hochgeladen …'));
        try { await again(await api(`admin/faq/${entry.id}/medien`, { method: 'POST', form })); } catch (error) { fail(error); event.target.disabled = false; }
      } }, 'Anhängen'))),
    h('div', { class: 'row' },
      h('div', { class: 'field' }, h('label', { for: 'ltitle' }, 'Link: Titel'), linkTitle),
      h('div', { class: 'field' }, h('label', { for: 'lurl' }, 'Link: Adresse'), linkUrl),
      h('div', { class: 'field check' }, h('label', { for: 'lofficial' }, official, ' Offizielle SAP-Anleitung (SAP Help)')),
      h('div', { class: 'field' }, h('button', { class: 'btn', type: 'button', onclick: async () => {
        try {
          await api(`admin/faq/${entry.id}/links`, { method: 'POST', json: { title: linkTitle.value, url: linkUrl.value, official: official.checked } });
          await again();
        } catch (error) { fail(error); }
      } }, 'Link hinzufügen'))),
    note);
}

async function viewGaps() {
  const gaps = await api('admin/gaps');
  page('gaps', 'Offene Fragen',
    'Fragen, zu denen nichts gefunden wurde oder deren Antwort als nicht hilfreich bewertet wurde. Beantworte sie als FAQ-Eintrag oder lade das passende Dokument hoch.',
    h('div', { class: 'card' },
      gaps.length ? gaps.map((gap) => h('div', { class: 'item' },
        h('div', { class: 'item-q' }, gap.question,
          gap.found ? h('span', { class: 'tag warn' }, 'Antwort nicht hilfreich') : h('span', { class: 'tag bad' }, 'Nichts gefunden')),
        gap.note && h('div', { class: 'item-a' }, 'Anmerkung: ' + gap.note),
        gap.found ? h('details', null, h('summary', null, 'Gegebene Antwort'), h('div', { class: 'item-a', text: gap.answer })) : null,
        h('div', { class: 'item-meta' }, fmtDate(gap.created_at)),
        h('div', { class: 'row' },
          h('button', { class: 'btn small primary', type: 'button', onclick: () => { state.fromMessage = { id: gap.id, question: gap.question }; state.editFaq = null; show('faq'); } }, 'Als FAQ beantworten'),
          h('button', { class: 'btn small', type: 'button', onclick: async () => { await api(`admin/gaps/${gap.id}/erledigt`, { method: 'POST' }); await Promise.all([viewGaps(), refreshTabs()]); } }, 'Erledigt'))))
        : h('div', { class: 'empty' }, 'Keine offenen Fragen.')));
}

async function viewSystem() {
  const status = await api('admin/status');
  const model = status.model;
  const test = h('div', { class: 'msgline', 'aria-live': 'polite' });
  const cleared = h('div', { class: 'msgline', 'aria-live': 'polite' });
  page('system', 'System', 'Welches Sprachmodell antwortet und wohin Daten fließen. Die Einstellungen stehen in der Datei .env auf dem Server.',
    h('div', { class: 'stats' },
      [['Dokumente', status.counts.docs], ['FAQ-Einträge', status.counts.faq], ['Abschnitte', status.counts.chunks],
        ['Gespeicherte Fragen', status.counts.questions], ['Offene Fragen', status.counts.open_gaps]]
        .map(([label, value]) => h('div', { class: 'stat' }, h('b', null, fmtNum(value)), h('span', null, label)))),
    h('div', { class: 'card' }, h('h2', null, 'Sprachmodell und Datenfluss'),
      h('dl', { class: 'flow' },
        h('dt', null, 'Betriebsart'), h('dd', null, model.label,
          h('span', { class: 'tag ' + (model.leaves_server ? 'warn' : 'good') }, model.leaves_server ? 'Daten verlassen den Server' : 'Nichts verlässt das eigene Netz')),
        h('dt', null, 'Modell'), h('dd', null, model.model),
        h('dt', null, 'Gegenstelle'), h('dd', null, model.endpoint),
        h('dt', null, 'Datenfluss'), h('dd', null, model.flow),
        h('dt', null, 'Dokumente'), h('dd', null, 'Liegen nur in der Datenbank auf diesem Server. An das Modell gehen je Frage höchstens sechs gefundene Abschnitte.'),
        h('dt', null, 'Fragen speichern'), h('dd', null, status.chat_log ? 'An: Fragen und Antworten werden hier gespeichert, damit das Fachteam Lücken sieht.' : 'Aus: es wird nichts gespeichert, Rückmeldungen sind abgeschaltet.'),
        h('dt', null, 'Zugang'), h('dd', null, status.login_required ? 'Anwender brauchen ein Kennwort.' : 'Der Chat ist ohne Kennwort offen. Für vertrauliche Inhalte USER_PASSWORD setzen.')),
      status.problems.length ? h('div', { class: 'msgline err' }, 'Es fehlt noch: ' + status.problems.join(' ')) : null,
      h('div', { class: 'row' }, h('button', { class: 'btn', type: 'button', onclick: async (event) => {
        event.target.disabled = true; test.className = 'msgline'; test.textContent = 'Modell wird angesprochen …';
        try {
          const result = await api('admin/modelltest', { method: 'POST' });
          test.className = 'msgline ' + (result.ok ? 'ok' : 'err');
          test.textContent = result.ok ? `Das Modell antwortet: „${result.text}“` + (result.seconds !== undefined ? ` (${String(result.seconds).replace('.', ',')} s)` : '') : result.text;
        } catch (error) { test.className = 'msgline err'; test.textContent = error.message; }
        event.target.disabled = false;
      } }, 'Verbindung zum Modell testen')), test),
    h('div', { class: 'card' }, h('h2', null, 'Gespeicherte Fragen'),
      h('p', { class: 'lead' }, 'Löscht alle gespeicherten Fragen, Antworten und Rückmeldungen. Dokumente und FAQ-Einträge bleiben erhalten.'),
      confirmButton('Alle gespeicherten Fragen löschen', async () => {
        const result = await api('admin/fragen', { method: 'DELETE' });
        await Promise.all([viewSystem(), refreshTabs()]);
        cleared.textContent = `${fmtNum(result.deleted)} Einträge gelöscht.`;
      }), cleared));
}

const VIEWS = { docs: viewDocs, faq: viewFaq, gaps: viewGaps, system: viewSystem };
let current = 'chat', openGaps = 0;

function drawTabs() {
  const visible = TABS.filter((tab) => !tab.admin || state.role === 'admin');
  $('tabs').hidden = visible.length < 2;
  $('tabs').replaceChildren(...visible.map((tab) => h('button', { class: 'tab', type: 'button', 'aria-current': tab.id === current ? 'page' : null, onclick: () => show(tab.id) },
    tab.label, tab.id === 'gaps' && openGaps > 0 && h('span', { class: 'count' }, String(openGaps)))));
}

async function refreshTabs() {
  if (state.role === 'admin') {
    try { openGaps = (await api('admin/status')).counts.open_gaps; } catch (e) { openGaps = 0; }
  }
  drawTabs();
}

async function show(id) {
  current = id;
  for (const tab of TABS) $('view-' + tab.id).hidden = tab.id !== id;
  drawTabs();
  if (VIEWS[id]) {
    try { await VIEWS[id](); } catch (error) {
      if (error.status === 403 || error.status === 401) { await start(); return; }
      page(id, 'Das hat nicht geklappt', error.message);
    }
  } else $('question').focus();
}

async function start() {
  const me = await api('me');
  Object.assign(state, { role: me.role, loginRequired: me.login_required, feedback: me.feedback });
  $('org').textContent = me.org || 'Antworten aus der eigenen Wissensbasis';
  $('model-pill').textContent = me.model;
  $('model-pill').hidden = false;
  const button = $('login-btn');
  button.textContent = me.role === 'admin' ? 'Abmelden' : me.role ? 'Fachteam-Anmeldung' : 'Anmelden';
  button.onclick = me.role === 'admin'
    ? async () => { await api('logout', { method: 'POST' }); await start(); }
    : loginDialog;
  if (state.role !== 'admin' && current !== 'chat') current = 'chat';
  await refreshTabs();
  await show(current);
  if (!me.role) loginDialog();
}

welcome();
start().catch((error) => { $('messages').replaceChildren(h('div', { class: 'welcome' }, h('h1', null, 'Der Server ist nicht erreichbar'), h('p', null, error.message))); });
