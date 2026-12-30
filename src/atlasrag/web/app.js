const $ = (id) => document.getElementById(id);
const configuredPrefix = document.querySelector('meta[name="atlasrag-api"]').content;
const apiPrefix = configuredPrefix.startsWith('/') ? configuredPrefix : '/api/v1';
const shell = document.querySelector('.shell');
const storageKey = 'atlas.session.v1';
const mimeTypes = {pdf: 'application/pdf', docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', txt: 'text/plain', md: 'text/markdown', markdown: 'text/markdown'};
const sampleFiles = [
  ['permits.md', '# Blue permits\nBlue permits are issued in May. The town office accepts blue permit applications on Tuesdays.\n\n## Renewals\nBlue permit renewals close on June 18. Permit renewals require the original serial number ZEPHYR-47.'],
  ['observatory.md', '# Winter operations\nThe Atlas observatory uses a lithium battery for emergency power during winter operations. Observatory winter operations staff test the backup radio every Friday.\n\n## Cooling\nThe Atlas observatory cooling system uses a closed water loop. The cooling loop setpoint is 14 degrees Celsius.'],
  ['shuttle-operations.txt', 'The harbor shuttle departs at 07:30 according to the operations schedule.\nThe shuttle boards at Pier Four.'],
];
let session = null;
try { session = JSON.parse(sessionStorage.getItem(storageKey)); } catch { /* Ignore unavailable session storage. */ }
let user = null;
let workspaces = [];
let workspace = null;
let conversations = [];
let documents = [];
let conversation = null;
let messages = [];
let selected = new Set();
let busy = false;
let registerMode = false;
let refreshPromise = null;
let toastTimer;
let documentPoll = false;
let workspaceMode = 'create';
let feedback = new Map();

function randomId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, '0')).join('');
}

function element(tag, className, content) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (content !== undefined) node.textContent = content;
  return node;
}

function icon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', 'icon');
  svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  use.setAttribute('href', `#i-${name}`);
  svg.append(use);
  return svg;
}

function iconButton(name, label, callback, className = '') {
  const button = element('button', `icon-button ${className}`);
  button.type = 'button';
  button.title = label;
  button.setAttribute('aria-label', label);
  button.append(icon(name));
  button.addEventListener('click', callback);
  return button;
}

function saveSession(tokens) {
  session = tokens;
  try {
    if (tokens) sessionStorage.setItem(storageKey, JSON.stringify(tokens));
    else sessionStorage.removeItem(storageKey);
  } catch { /* The current session remains usable in memory. */ }
}

async function request(path, options = {}, authenticated = true, retry = true) {
  const headers = new Headers(options.headers || {});
  const token = authenticated ? session?.access_token : null;
  if (token) headers.set('Authorization', `Bearer ${token}`);
  if (options.body && !(options.body instanceof FormData)) headers.set('Content-Type', 'application/json');
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), path.endsWith('/query') || options.body instanceof FormData ? 180000 : 30000);
  let response;
  try {
    response = await fetch(`${apiPrefix}${path}`, {...options, headers, cache: 'no-store', signal: controller.signal});
  } catch (error) {
    throw new Error(error.name === 'AbortError' ? 'Request timed out. Please try again.' : 'Could not reach Atlas. Check that the service is running.');
  } finally { clearTimeout(timer); }
  if (response.status === 401 && authenticated && retry && session?.refresh_token) {
    if (token !== session.access_token) return request(path, options, authenticated, false);
    if (!refreshPromise) {
      const oldSession = session;
      refreshPromise = request('/auth/refresh', {method: 'POST', body: JSON.stringify({refresh_token: oldSession.refresh_token})}, false)
        .then((tokens) => { if (session === oldSession) saveSession(tokens); })
        .catch((error) => { if (session === oldSession && error.status === 401) resetSession(); throw error; })
        .finally(() => { refreshPromise = null; });
    }
    await refreshPromise;
    return request(path, options, authenticated, false);
  }
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    const error = new Error(payload?.error?.message || `Request failed (${response.status}).`);
    error.status = response.status;
    if (response.status === 401 && authenticated) resetSession();
    throw error;
  }
  return response.status === 204 ? null : response.json();
}

const post = (path, body, authenticated = true) => request(path, {method: 'POST', body: JSON.stringify(body)}, authenticated);
const workspacePath = () => `/workspaces/${workspace.id}`;
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function pages(path, field = null) {
  const result = [];
  for (let offset = 0; offset <= 100000; offset += 100) {
    const page = await request(`${path}?limit=100&offset=${offset}`);
    const items = field ? page[field] : page;
    result.push(...items);
    if (items.length < 100) return result;
  }
  return result;
}

function notice(message = '', error = false) {
  $('notice').textContent = message;
  $('notice').hidden = !message;
  $('notice').classList.toggle('error', error);
}

function toast(message, error = false) {
  clearTimeout(toastTimer);
  $('toast').textContent = message;
  $('toast').hidden = false;
  $('toast').classList.toggle('error', error);
  toastTimer = setTimeout(() => { $('toast').hidden = true; }, 4200);
}

function setBusy(value) {
  busy = value;
  syncComposer();
  $('new-chat').disabled = value;
  $('workspace-select').disabled = value;
  $('demo-button').disabled = value;
  $('sample-nav').disabled = value;
  $('account-button').disabled = value;
  $('sign-in').disabled = value;
  $('top-sign-in').disabled = value;
  $('attach-button').disabled = value || workspace?.role === 'viewer';
  $('upload-shortcut').disabled = value || workspace?.role === 'viewer';
  $('upload-zone').disabled = value || workspace?.role === 'viewer';
  $('retrieval').disabled = value;
  $('suggestions').querySelectorAll('button').forEach((button) => { button.disabled = value; });
  $('history').querySelectorAll('button').forEach((button) => { button.disabled = value; });
  $('document-list').querySelectorAll('button').forEach((button) => { button.disabled = value; });
}

function syncComposer() {
  $('send-button').disabled = busy || !$('question').value.trim();
  $('question').readOnly = busy;
  $('composer').setAttribute('aria-busy', String(busy));
}

function showSources(open = true) {
  shell.classList.toggle('sources-closed', !open);
  $('sources-toggle').setAttribute('aria-expanded', String(open));
  $('library-nav').classList.toggle('active', open);
  if (open) shell.classList.remove('nav-open');
}

function closeCitation() { $('citation-panel').hidden = true; }

function showCitation(citation) {
  showSources();
  const content = $('citation-content');
  const context = [citation.page_number ? `Page ${citation.page_number}` : '', citation.section_title].filter(Boolean).join(' · ');
  content.replaceChildren(element('h3', '', `[${citation.citation_index}] ${citation.document_name}`), element('p', 'citation-meta', context || 'Source excerpt'), element('blockquote', '', citation.quote));
  $('citation-panel').hidden = false;
  $('citation-panel').scrollIntoView({block: 'nearest', behavior: 'smooth'});
}

function renderProfile() {
  $('profile-name').textContent = user?.display_name || 'Guest';
  $('profile-detail').textContent = isGuest() ? 'Private session' : user?.email || 'Sign in';
  $('avatar').textContent = (user?.display_name || 'Atlas').slice(0, 1).toUpperCase();
  $('account-button').title = user ? 'Account' : 'Sign in';
  $('account-button').setAttribute('aria-label', $('account-button').title);
  $('top-sign-in').hidden = !!user && !isGuest();
}

function isGuest() { return !!user && /^demo-[a-f0-9-]+@example\.com$/.test(user.email); }

function renderWorkspaces() {
  const picker = $('workspace-select');
  picker.replaceChildren();
  if (!workspaces.length) picker.append(new Option('Personal workspace', ''));
  for (const item of workspaces) picker.append(new Option(item.name, item.id));
  picker.append(new Option('+ Create workspace', 'new'));
  if (workspace && ['owner', 'admin'].includes(workspace.role)) picker.append(new Option('Rename workspace', 'rename'));
  picker.value = workspace?.id || '';
  picker.disabled = busy;
}

function renderHistory() {
  const history = $('history');
  history.replaceChildren();
  const filter = $('history-search').value.trim().toLocaleLowerCase();
  const visible = conversations.filter((chat) => chat.title.toLocaleLowerCase().includes(filter));
  if (!visible.length) history.append(element('p', '', filter ? 'No matches' : 'No chats yet'));
  for (const chat of visible) {
    const row = element('div', `history-row${conversation === chat.id ? ' active' : ''}`);
    const button = element('button', 'history-item');
    button.type = 'button';
    button.title = chat.title;
    button.append(icon('chat'), element('span', '', chat.title));
    button.disabled = busy;
    button.onclick = () => openConversation(chat);
    const remove = iconButton('trash', 'Delete conversation', () => deleteConversation(chat), 'delete-chat');
    remove.disabled = busy;
    row.append(button, remove);
    history.append(row);
  }
  $('chat-title').textContent = conversations.find((chat) => chat.id === conversation)?.title || 'Atlas';
}

function renderDocuments() {
  const list = $('document-list');
  const indexed = new Set(documents.filter((doc) => doc.status === 'indexed').map((doc) => doc.id));
  selected = new Set([...selected].filter((id) => indexed.has(id)));
  $('source-count').textContent = String(documents.length);
  $('nav-count').textContent = String(documents.length);
  $('scope-label').textContent = selected.size ? `${selected.size} selected` : 'All sources';
  $('clear-selection').hidden = !selected.size;
  list.replaceChildren();
  if (!documents.length) {
    const empty = element('div', 'empty-library');
    empty.append(icon('book'), element('p', '', 'No documents yet'));
    list.append(empty);
  }
  for (const doc of documents) {
    const row = element('div', `document-row${selected.has(doc.id) ? ' selected' : ''}`);
    const checkbox = element('input');
    checkbox.type = 'checkbox';
    checkbox.checked = selected.has(doc.id);
    checkbox.disabled = doc.status !== 'indexed';
    checkbox.setAttribute('aria-label', `Search only selected sources: ${doc.original_filename}`);
    checkbox.onchange = () => {
      if (checkbox.checked && selected.size >= 50) { checkbox.checked = false; toast('Select up to 50 documents.', true); return; }
      if (checkbox.checked) selected.add(doc.id); else selected.delete(doc.id);
      row.classList.toggle('selected', checkbox.checked);
      $('scope-label').textContent = selected.size ? `${selected.size} selected` : 'All sources';
      $('clear-selection').hidden = !selected.size;
    };
    const tile = element('span', 'file-tile');
    tile.append(icon('file'));
    const info = element('button', 'file-info');
    info.type = 'button';
    info.title = 'View document';
    info.onclick = () => viewDocument(doc);
    const title = element('strong', '', doc.original_filename);
    title.title = doc.original_filename;
    const status = element('small');
    status.append(element('i', `status-dot ${doc.status}`), document.createTextNode(`${doc.status === 'indexed' ? 'Ready' : doc.status[0].toUpperCase() + doc.status.slice(1)} · ${formatSize(doc.file_size_bytes)}`));
    if (doc.error_message_safe) status.title = doc.error_message_safe;
    info.append(title, status);
    row.append(checkbox, tile, info);
    if (workspace && (['owner', 'admin'].includes(workspace.role) || workspace.role === 'member' && doc.uploaded_by_user_id === user?.id)) {
      if (doc.status === 'failed') row.append(iconButton('refresh', 'Reprocess document', () => reprocessDocument(doc)));
      row.append(iconButton('trash', 'Remove document', () => removeDocument(doc)));
    }
    row.querySelectorAll('button').forEach((button) => { button.disabled = busy; });
    list.append(row);
  }
}

function formatSize(bytes) {
  if (bytes >= 1048576) return `${(bytes / 1048576).toFixed(1)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} B`;
}

function renderSuggestions() {
  const empty = messages.length === 0;
  $('suggestions').hidden = !empty || !workspace?.slug.startsWith('atlas-demo-');
  $('quick-actions').hidden = !empty;
  $('sign-in').hidden = !!user && !isGuest();
  $('demo-button').hidden = !!workspace?.slug.startsWith('atlas-demo-');
}

function renderMessages(scroll = true) {
  $('welcome').hidden = messages.length > 0;
  $('messages').hidden = messages.length === 0;
  $('main-area').classList.toggle('is-empty', !messages.length);
  renderSuggestions();
  const container = $('messages');
  container.replaceChildren();
  for (const message of messages) container.append(messageNode(message));
  if (scroll && messages.length) requestAnimationFrame(() => { $('conversation-scroll').scrollTop = $('conversation-scroll').scrollHeight; });
}

function messageNode(message) {
  const row = element('article', `message ${message.role}`);
  const body = element('div', 'message-body');
  if (message.role === 'user') {
    body.append(element('div', 'message-content', message.content));
    row.append(body);
    return row;
  }
  const avatar = element('div', 'message-avatar');
  const image = element('img');
  image.src = '/ui/atlas.svg'; image.alt = '';
  avatar.append(image);
  const heading = element('div', 'message-heading');
  heading.append(element('strong', '', 'Atlas'));
  if (!message.pending && message.insufficient_evidence) heading.append(element('span', 'answer-label abstained', 'Limited evidence'));
  body.append(heading);
  if (message.pending) {
    const typing = element('div', 'typing');
    typing.append(element('i'), element('i'), element('i'), element('span', '', 'Finding relevant evidence…'));
    body.append(typing);
  } else {
    const content = element('div', 'message-content');
    const citations = message.citations || [];
    const chunks = message.content.split(/(\[\d+\])/g);
    for (const chunk of chunks) {
      const match = /^\[(\d+)\]$/.exec(chunk);
      const citation = match && citations.find((item) => item.citation_index === Number(match[1]));
      if (citation) {
        const marker = element('button', 'citation-marker', match[1]);
        marker.title = `View source: ${citation.document_name}`;
        marker.setAttribute('aria-label', `Citation ${match[1]}: ${citation.document_name}`);
        marker.onclick = () => showCitation(citation);
        content.append(marker);
      } else content.append(document.createTextNode(chunk));
    }
    body.append(content);
    if (citations.length) {
      const sources = element('div', 'answer-sources');
      for (const citation of citations) {
        const button = element('button', 'answer-source');
        button.append(icon('file'), element('span', '', `${citation.citation_index}. ${citation.document_name}`));
        button.title = `View citation ${citation.citation_index}`;
        button.onclick = () => showCitation(citation);
        sources.append(button);
      }
      body.append(sources);
    }
    const actions = element('div', 'answer-actions');
    actions.append(iconButton('copy', 'Copy answer', async () => {
      try { await copyText(message.content); toast('Answer copied.'); }
      catch { toast('Could not copy. Select and copy the answer manually.', true); }
    }));
    if (message.id) {
      const positive = iconButton('thumb', 'Helpful answer', () => rateAnswer(message, 'positive', positive, negative));
      const negative = iconButton('thumb', 'Unhelpful answer', () => rateAnswer(message, 'negative', positive, negative), 'down');
      positive.classList.toggle('selected', feedback.get(message.id) === 'positive');
      negative.classList.toggle('selected', feedback.get(message.id) === 'negative');
      actions.append(positive, negative);
    }
    if (message.latency_ms != null) actions.append(element('small', '', `${(message.latency_ms / 1000).toFixed(2)}s · ${citations.length} ${citations.length === 1 ? 'citation' : 'citations'}`));
    body.append(actions);
  }
  row.append(avatar, body);
  return row;
}

async function rateAnswer(message, rating, positive, negative) {
  positive.disabled = negative.disabled = true;
  try {
    await post(`/messages/${message.id}/feedback`, {rating});
    feedback.set(message.id, rating);
    positive.classList.toggle('selected', rating === 'positive');
    negative.classList.toggle('selected', rating === 'negative');
    toast('Thanks for your feedback.');
  } catch (error) { toast(error.message, true); }
  finally { positive.disabled = negative.disabled = false; }
}

async function copyText(text) {
  if (navigator.clipboard?.writeText) {
    try { await navigator.clipboard.writeText(text); return; } catch { /* Fall back for restricted browser contexts. */ }
  }
  const field = element('textarea', 'copy-field');
  field.value = text;
  document.body.append(field); field.select();
  try { if (!document.execCommand('copy')) throw new Error('Copy failed.'); }
  finally { field.remove(); }
}

async function refreshDocuments() {
  if (!workspace) return;
  const id = workspace.id;
  const items = await pages(`/workspaces/${id}/documents`);
  if (workspace?.id !== id) return;
  documents = items;
  renderDocuments();
}

async function refreshHistory() {
  if (!workspace) return;
  const id = workspace.id;
  const items = await pages(`/workspaces/${id}/conversations`);
  if (workspace?.id !== id) return;
  conversations = items;
  renderHistory();
}

function newConversation() {
  if (busy) return;
  conversation = null;
  rememberConversation();
  messages = [];
  $('question').value = '';
  syncComposer();
  closeCitation();
  notice();
  renderHistory();
  renderMessages();
  shell.classList.remove('nav-open');
  $('question').focus();
}

function rememberConversation() {
  if (!workspace || !user) return;
  try {
    const key = `atlas.chat.${user.id}.${workspace.id}`;
    if (conversation) sessionStorage.setItem(key, conversation);
    else sessionStorage.removeItem(key);
  } catch {}
}

async function switchWorkspace(id, restore = false) {
  workspace = workspaces.find((item) => item.id === id) || null;
  conversations = []; documents = []; conversation = null; messages = []; selected.clear();
  closeCitation(); notice();
  $('history-search').value = '';
  renderWorkspaces(); renderHistory(); renderDocuments(); renderMessages();
  if (workspace) {
    try { sessionStorage.setItem(`atlas.workspace.${user.id}`, workspace.id); } catch {}
    await Promise.all([refreshDocuments(), refreshHistory()]);
    if (restore) {
      let lastChat;
      try { lastChat = sessionStorage.getItem(`atlas.chat.${user.id}.${workspace.id}`); } catch {}
      if (conversations.some((chat) => chat.id === lastChat)) {
        messages = await pages(`${workspacePath()}/conversations/${lastChat}`, 'messages');
        conversation = lastChat;
        renderHistory(); renderMessages();
      }
    }
  }
}

async function initializeAccount() {
  user = await request('/auth/me');
  workspaces = await pages('/workspaces');
  renderProfile();
  let last;
  try { last = sessionStorage.getItem(`atlas.workspace.${user.id}`) || sessionStorage.getItem('atlas.workspace'); } catch {}
  await switchWorkspace(workspaces.find((item) => item.id === last)?.id || workspaces[0]?.id, true);
  if (!workspace) await createWorkspace('Personal workspace');
}

function resetSession() {
  saveSession(null);
  try { sessionStorage.removeItem('atlas.workspace'); } catch {}
  user = null; workspaces = []; workspace = null; conversations = []; documents = []; conversation = null; messages = []; selected.clear();
  feedback.clear();
  closeCitation(); renderProfile(); renderWorkspaces(); renderDocuments(); renderHistory(); renderMessages();
  $('question').value = '';
  syncComposer();
}

function openAuth() {
  shell.classList.remove('nav-open');
  $('auth-error').hidden = true;
  if (!$('auth-dialog').open) $('auth-dialog').showModal();
}

function setAuthMode(register) {
  registerMode = register;
  $('auth-title').textContent = register ? 'Make Atlas yours' : 'Welcome to Atlas';
  $('auth-subtitle').textContent = register ? 'Create an account and start building your knowledge base.' : 'Sign in to access your knowledge workspace.';
  $('name-field').hidden = !register;
  $('display-name').required = register;
  $('password').minLength = register ? 12 : 1;
  $('password').autocomplete = register ? 'new-password' : 'current-password';
  $('auth-submit').textContent = register ? 'Create account' : 'Sign in';
  $('auth-mode').textContent = register ? 'Already have an account? Sign in' : 'New here? Create an account';
  $('auth-error').hidden = true;
}

async function createWorkspace(name, demo = false) {
  const slug = `${demo ? 'atlas-demo' : name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 70).replace(/-$/, '') || 'workspace'}-${randomId().slice(0, 12)}`;
  const item = await post('/workspaces', {name, slug});
  workspaces.unshift(item);
  await switchWorkspace(item.id);
  return item;
}

async function ensureAccount() {
  if (user) return;
  if (!session) {
    const credentials = {email: `demo-${randomId()}@example.com`, password: `${randomId()}-${randomId()}`};
    await post('/auth/register', {...credentials, display_name: 'Guest'}, false);
    saveSession(await post('/auth/login', credentials, false));
  }
  user = await request('/auth/me');
  workspaces = await pages('/workspaces');
  renderProfile(); renderWorkspaces(); renderMessages(false);
}

async function ensureWorkspace() {
  await ensureAccount();
  if (!workspace) {
    if (workspaces.length) await switchWorkspace(workspaces[0].id);
    else await createWorkspace('Personal workspace');
  }
}

async function startDemo(question = '') {
  if (busy) return;
  setBusy(true);
  notice('Preparing sample library…');
  try {
    await ensureAccount();
    const existing = workspaces.find((item) => item.slug.startsWith('atlas-demo-'));
    if (existing) await switchWorkspace(existing.id);
    else await createWorkspace('Sample library', true);
    showSources();
    notice('Loading sample documents…');
    const jobs = [];
    const missing = sampleFiles.filter(([name]) => !documents.some((doc) => doc.original_filename === name));
    if (missing.length) {
      const files = missing.map(([name, content]) => new File([content], name, {type: mimeTypes[name.split('.').pop()]}));
      jobs.push(...await uploadFiles(files, true));
    }
    for (const doc of documents.filter((item) => item.status === 'failed' && sampleFiles.some(([name]) => name === item.original_filename))) {
      const response = await post(`${workspacePath()}/documents/${doc.id}/reprocess`, {});
      jobs.push(response.job_id);
    }
    notice('Indexing sample files…');
    await waitForJobs(jobs);
    await waitForIndexing();
    notice();
  } catch (error) {
    notice(error.message, true);
    return;
  } finally { setBusy(false); }
  if (question) await ask(question);
  else $('question').focus();
}

async function waitForIndexing() {
  const deadline = Date.now() + 180000;
  while (documents.some((doc) => ['queued', 'processing'].includes(doc.status))) {
    if (Date.now() >= deadline) throw new Error('Indexing is still running. Check Sources for updates.');
    await pause(850);
    await refreshDocuments();
  }
}

async function uploadFiles(files, strict = false) {
  const jobs = [];
  for (const file of files) {
    const extension = file.name.split('.').pop().toLowerCase();
    if (!mimeTypes[extension]) { toast(`Unsupported file: ${file.name}`, true); continue; }
    const form = new FormData();
    form.append('file', new File([file], file.name, {type: mimeTypes[extension]}));
    try {
      const upload = await request(`${workspacePath()}/documents`, {method: 'POST', body: form});
      jobs.push(upload.job_id);
    } catch (error) {
      if (strict) throw error;
      toast(`${file.name}: ${error.message}`, true);
    }
  }
  await refreshDocuments();
  return jobs;
}

async function waitForJobs(jobs) {
  const pending = new Set(jobs);
  const root = workspacePath();
  const deadline = Date.now() + 180000;
  while (pending.size && Date.now() < deadline) {
    let failed;
    for (const jobId of pending) {
      const job = await request(`${root}/jobs/${jobId}`);
      if (job.status === 'succeeded') pending.delete(jobId);
      else if (['failed', 'cancelled'].includes(job.status)) { pending.delete(jobId); failed = job.last_error_safe || 'Indexing failed.'; }
    }
    await refreshDocuments();
    if (failed) throw new Error(failed);
    if (pending.size) await pause(800);
  }
  if (pending.size) throw new Error('Indexing is still running. Check the source library for updates.');
}

function chooseFiles() {
  if (busy) return;
  if (workspace?.role === 'viewer') { toast('This workspace is read-only.', true); return; }
  $('file-input').value = '';
  $('file-input').click();
}

async function addFiles(files) {
  if (!files.length || busy) return;
  if (workspace?.role === 'viewer') { toast('You have read-only access to this workspace.', true); return; }
  showSources(); setBusy(true); notice('Uploading documents…');
  try {
    await ensureWorkspace();
    notice('Uploading documents…');
    const jobs = await uploadFiles(files);
    if (jobs.length) {
      toast(`${jobs.length} ${jobs.length === 1 ? 'document' : 'documents'} queued for indexing.`);
    }
    notice(); $('question').focus();
  } catch (error) { notice(error.message, true); }
  finally { setBusy(false); $('file-input').value = ''; }
}

function confirmAction(title, description, action = 'Delete') {
  const dialog = $('confirm-dialog');
  $('confirm-title').textContent = title;
  $('confirm-description').textContent = description;
  dialog.querySelector('[value="confirm"]').textContent = action;
  dialog.returnValue = 'cancel';
  return new Promise((resolve) => {
    dialog.addEventListener('close', () => resolve(dialog.returnValue === 'confirm'), {once: true});
    dialog.showModal();
  });
}

async function removeDocument(doc) {
  if (busy || !await confirmAction('Remove document?', doc.original_filename, 'Remove')) return;
  setBusy(true);
  try { await request(`${workspacePath()}/documents/${doc.id}`, {method: 'DELETE'}); await refreshDocuments(); toast('Document removed.'); }
  catch (error) { toast(error.message, true); }
  finally { setBusy(false); }
}

async function viewDocument(doc) {
  if (busy || !workspace) return;
  const dialog = $('document-dialog');
  const preview = $('document-preview');
  const actions = $('document-actions');
  dialog.dataset.documentId = doc.id;
  $('document-title').textContent = doc.original_filename;
  $('document-detail').textContent = `${doc.status === 'indexed' ? 'Ready' : doc.status} · ${formatSize(doc.file_size_bytes)}${doc.page_count ? ` · ${doc.page_count} pages` : ''}`;
  preview.replaceChildren(); actions.replaceChildren();
  const canManage = ['owner', 'admin'].includes(workspace.role);
  if (canManage || workspace.role === 'member' && doc.uploaded_by_user_id === user?.id) {
    if (['failed', 'indexed'].includes(doc.status)) {
      const retry = element('button', 'subtle-button', 'Reindex');
      retry.onclick = () => { dialog.close(); reprocessDocument(doc); };
      actions.append(retry);
    }
    const remove = element('button', 'danger-button', 'Remove');
    remove.onclick = () => { dialog.close(); removeDocument(doc); };
    actions.append(remove);
  }
  dialog.showModal();
  if (doc.error_message_safe) preview.append(element('p', 'form-error', doc.error_message_safe));
  if (doc.status !== 'indexed') return;
  if (!canManage) { preview.append(element('p', '', 'Source excerpts are available from chat citations.')); return; }
  preview.append(element('p', '', 'Loading text…'));
  try {
    const chunks = await request(`${workspacePath()}/documents/${doc.id}/chunks?limit=20&offset=0`);
    if (!dialog.open || dialog.dataset.documentId !== doc.id) return;
    preview.replaceChildren();
    for (const chunk of chunks) {
      const block = element('div', 'document-chunk');
      block.append(element('small', '', [chunk.page_number ? `Page ${chunk.page_number}` : '', chunk.section_title, `Chunk ${chunk.chunk_index + 1}`].filter(Boolean).join(' · ')), document.createTextNode(chunk.text));
      preview.append(block);
    }
    if (!chunks.length) preview.append(element('p', '', 'No text available.'));
    if (chunks.length === 20) preview.append(element('p', '', 'Showing the first 20 chunks.'));
  } catch (error) { if (dialog.open && dialog.dataset.documentId === doc.id) preview.replaceChildren(element('p', 'form-error', error.message)); }
}

async function reprocessDocument(doc) {
  if (busy) return;
  setBusy(true); notice('Queuing reindexing…');
  try { await post(`${workspacePath()}/documents/${doc.id}/reprocess`, {}); await refreshDocuments(); toast('Reindexing queued.'); }
  catch (error) { toast(error.message, true); }
  finally { notice(); setBusy(false); }
}

async function openConversation(chat) {
  if (busy) return;
  setBusy(true); notice();
  try {
    const items = await pages(`${workspacePath()}/conversations/${chat.id}`, 'messages');
    conversation = chat.id; messages = items;
    rememberConversation();
    closeCitation(); renderHistory(); renderMessages(); shell.classList.remove('nav-open');
  } catch (error) { notice(error.message, true); }
  finally { setBusy(false); }
}

async function deleteConversation(chat) {
  if (busy || !await confirmAction('Delete chat?', chat.title)) return;
  setBusy(true);
  try {
    await request(`${workspacePath()}/conversations/${chat.id}`, {method: 'DELETE'});
    if (conversation === chat.id) { conversation = null; messages = []; closeCitation(); rememberConversation(); }
    await refreshHistory(); renderMessages(); toast('Conversation deleted.');
  } catch (error) { toast(error.message, true); }
  finally { setBusy(false); }
}

async function ask(question) {
  question = question.trim();
  if (!question || busy) return;
  setBusy(true); notice(); closeCitation();
  let previous = messages.slice();
  try {
    if (!workspace) { notice('Starting your workspace…'); await ensureWorkspace(); }
    previous = messages.slice();
    if (!documents.some((doc) => doc.status === 'indexed') && documents.some((doc) => ['queued', 'processing'].includes(doc.status))) {
      notice('Waiting for your documents to finish indexing…');
      await waitForIndexing();
    }
    notice(); $('question').value = '';
    messages.push({role: 'user', content: question}, {role: 'assistant', pending: true});
    renderMessages();
    const payload = {question, document_ids: [...selected], retrieval_config: {mode: $('retrieval').value, limit: 10, rerank: true}};
    if (conversation) payload.conversation_id = conversation;
    const reply = await post(`${workspacePath()}/query`, payload);
    conversation = reply.conversation_id;
    rememberConversation();
    messages.pop();
    messages.push({role: 'assistant', content: reply.answer, id: reply.message_id, citations: reply.citations, insufficient_evidence: reply.insufficient_evidence, latency_ms: reply.latency_ms});
    renderMessages();
    if (!documents.some((doc) => doc.status === 'indexed')) { showSources(); toast('Add a document to give Atlas something to search.'); }
    try { await refreshHistory(); } catch (error) { toast(error.message, true); }
  } catch (error) {
    if (user) { messages = previous; renderMessages(); }
    $('question').value = question;
    notice(error.message, true);
  } finally { setBusy(false); $('question').focus(); }
}

async function checkHealth() {
  const connected = await fetch('/health/ready', {cache: 'no-store'}).then((response) => response.ok).catch(() => false);
  const label = $('connection');
  label.classList.toggle('online', connected); label.classList.toggle('offline', !connected);
  label.title = connected ? 'System online' : 'Service unavailable';
  label.querySelector('.connection-text').textContent = label.title;
}

function openWorkspaceDialog(mode = 'create') {
  workspaceMode = mode;
  const rename = mode === 'rename';
  $('workspace-title').textContent = rename ? 'Rename workspace' : 'Create workspace';
  $('workspace-submit').textContent = rename ? 'Save name' : 'Create workspace';
  $('workspace-name').value = rename ? workspace.name : '';
  $('workspace-error').hidden = true;
  $('workspace-dialog').showModal();
}

function openAccount() {
  if (!user) { openAuth(); return; }
  $('account-avatar').textContent = user.display_name.slice(0, 1).toUpperCase();
  $('account-title').textContent = user.display_name;
  $('account-detail').textContent = isGuest() ? 'Guest session. Sign in for access across sessions.' : user.email;
  $('account-sign-in').textContent = isGuest() ? 'Sign in or create an account' : 'Switch account';
  $('account-dialog').showModal();
}

function toggleNavigation() {
  if (window.innerWidth <= 620) {
    shell.classList.toggle('nav-open');
    if (shell.classList.contains('nav-open')) showSources(false);
  } else shell.classList.toggle('sidebar-closed');
  $('menu-toggle').setAttribute('aria-expanded', String(window.innerWidth <= 620 ? shell.classList.contains('nav-open') : !shell.classList.contains('sidebar-closed')));
}

$('auth-mode').onclick = () => setAuthMode(!registerMode);
$('sign-in').onclick = openAuth;
$('top-sign-in').onclick = openAuth;
$('demo-button').onclick = () => startDemo('When are blue permits issued?');
$('sample-nav').onclick = () => startDemo();
$('account-button').onclick = openAccount;
$('account-sign-in').onclick = () => { $('account-dialog').close(); openAuth(); };
$('logout-button').onclick = async () => {
  $('account-dialog').close();
  setBusy(true);
  try { await request('/auth/logout', {method: 'POST'}); }
  catch (error) { toast(error.message, true); }
  finally { resetSession(); setBusy(false); }
};
$('auth-form').onsubmit = async (event) => {
  event.preventDefault();
  const credentials = {email: $('email').value, password: $('password').value};
  setBusy(true);
  $('auth-submit').disabled = true; $('auth-mode').disabled = true; $('auth-error').hidden = true;
  try {
    if (registerMode) await post('/auth/register', {...credentials, display_name: $('display-name').value}, false);
    const tokens = await post('/auth/login', credentials, false);
    if (session) {
      try { await request('/auth/logout', {method: 'POST'}); } catch {}
    }
    resetSession();
    saveSession(tokens);
    $('auth-dialog').close(); $('auth-form').reset();
    setAuthMode(false);
    await initializeAccount();
  } catch (error) {
    if (!$('auth-dialog').open) { resetSession(); openAuth(); }
    $('auth-error').textContent = error.message; $('auth-error').hidden = false;
  } finally { $('auth-submit').disabled = false; $('auth-mode').disabled = false; setBusy(false); }
};
$('workspace-form').onsubmit = async (event) => {
  event.preventDefault();
  const button = event.currentTarget.querySelector('[type="submit"]');
  button.disabled = true; $('workspace-error').hidden = true; setBusy(true);
  try {
    const name = $('workspace-name').value.trim();
    if (!name) throw new Error('Enter a workspace name.');
    await ensureAccount();
    if (workspaceMode === 'rename') {
      const updated = await request(workspacePath(), {method: 'PATCH', body: JSON.stringify({name})});
      workspaces = workspaces.map((item) => item.id === updated.id ? updated : item);
      workspace = updated; renderWorkspaces();
      toast('Workspace renamed.');
    } else {
      await createWorkspace(name);
      toast('Workspace created.');
    }
    $('workspace-dialog').close(); $('workspace-form').reset();
  }
  catch (error) { $('workspace-error').textContent = error.message; $('workspace-error').hidden = false; }
  finally { button.disabled = false; setBusy(false); }
};
document.querySelectorAll('.close-dialog').forEach((button) => { button.onclick = () => button.closest('dialog').close(); });
$('workspace-select').onchange = async (event) => {
  if (['new', 'rename'].includes(event.target.value)) { const mode = event.target.value === 'rename' ? 'rename' : 'create'; renderWorkspaces(); openWorkspaceDialog(mode); return; }
  if (!event.target.value) return;
  setBusy(true);
  try { await switchWorkspace(event.target.value, true); }
  catch (error) { notice(error.message, true); }
  finally { setBusy(false); }
};
$('new-chat').onclick = newConversation;
$('library-nav').onclick = () => showSources(shell.classList.contains('sources-closed'));
$('sources-toggle').onclick = () => showSources(shell.classList.contains('sources-closed'));
$('close-sources').onclick = () => showSources(false);
$('menu-toggle').onclick = toggleNavigation;
$('close-citation').onclick = closeCitation;
$('clear-selection').onclick = () => { selected.clear(); renderDocuments(); };
$('scope-label').onclick = () => showSources();
$('upload-zone').onclick = chooseFiles;
$('attach-button').onclick = chooseFiles;
$('upload-shortcut').onclick = chooseFiles;
$('file-input').onchange = (event) => addFiles([...event.target.files]);
$('upload-zone').ondragover = (event) => { event.preventDefault(); $('upload-zone').classList.add('dragover'); };
$('upload-zone').ondragleave = () => $('upload-zone').classList.remove('dragover');
$('upload-zone').ondrop = (event) => { event.preventDefault(); $('upload-zone').classList.remove('dragover'); addFiles([...event.dataTransfer.files]); };
$('composer').onsubmit = (event) => { event.preventDefault(); ask($('question').value); };
$('question').oninput = syncComposer;
$('question').onkeydown = (event) => { if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); $('composer').requestSubmit(); } };
document.querySelectorAll('.suggestion').forEach((button) => { button.onclick = () => ask(button.dataset.question); });
$('history-search-toggle').onclick = () => {
  const open = $('history-search-box').hidden;
  $('history-search-box').hidden = !open;
  $('history-search-toggle').setAttribute('aria-expanded', String(open));
  if (open) $('history-search').focus();
  else { $('history-search').value = ''; renderHistory(); }
};
$('history-search').oninput = renderHistory;
document.addEventListener('keydown', (event) => { if (event.key === 'Escape') { shell.classList.remove('nav-open'); if (window.innerWidth <= 920) showSources(false); } });
document.addEventListener('click', (event) => {
  if (shell.classList.contains('nav-open') && !$('sidebar').contains(event.target) && !$('menu-toggle').contains(event.target)) shell.classList.remove('nav-open');
});
setInterval(async () => {
  if (!workspace || documentPoll || busy || !documents.some((doc) => ['queued', 'processing'].includes(doc.status))) return;
  documentPoll = true;
  try { await refreshDocuments(); } catch (error) { toast(error.message, true); }
  finally { documentPoll = false; }
}, 1800);
setInterval(checkHealth, 20000);
checkHealth();
showSources(false);
setAuthMode(false);
if (session) {
  setBusy(true);
  initializeAccount().catch((error) => { resetSession(); notice(error.message, true); }).finally(() => setBusy(false));
} else { renderProfile(); renderWorkspaces(); renderMessages(); setBusy(false); }
