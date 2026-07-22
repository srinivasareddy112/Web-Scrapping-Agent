const $ = (selector) => document.querySelector(selector);
const documentsList = $('#documents-list');
const documentCount = $('#document-count');
const healthLabel = $('#health-label');
const answerCard = $('#answer-card');
const answerResult = $('#research-result');
const researchMeta = $('#research-meta');
const ingestResult = $('#ingest-result');

async function api(path, method = 'GET', body) {
  const response = await fetch(path, { method, headers: body ? {'Content-Type': 'application/json'} : {}, body: body ? JSON.stringify(body) : undefined });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || 'Something went wrong.');
  return data;
}

function setBusy(button, busy, text) {
  button.disabled = busy;
  if (busy) { button.dataset.label = button.textContent; button.textContent = text; }
  else if (button.dataset.label) button.textContent = button.dataset.label;
}

function renderDocuments(docs) {
  documentCount.textContent = docs.length;
  $('#stats-copy').textContent = `${docs.length === 1 ? 'source' : 'sources'} ready for research`;
  documentsList.replaceChildren();
  if (!docs.length) { documentsList.append(Object.assign(document.createElement('p'), {className: 'empty-state', textContent: 'Your library is empty. Add a public page to begin.'})); return; }
  docs.forEach((doc) => {
    const item = document.createElement('article'); item.className = 'source-item';
    const title = document.createElement('h3'); title.textContent = doc.title || 'Untitled source';
    const host = document.createElement('p');
    try { host.textContent = new URL(doc.source).hostname.replace(/^www\./, ''); } catch { host.textContent = doc.source; }
    const meta = document.createElement('span'); meta.textContent = `${Math.ceil((doc.character_count || 0) / 1000)}k chars`;
    const remove = document.createElement('button'); remove.className = 'remove-button'; remove.textContent = 'Remove'; remove.setAttribute('aria-label', `Remove ${doc.title}`);
    remove.addEventListener('click', async () => { try { await api(`/documents/${doc.id}`, 'DELETE'); await loadDocuments(); } catch (e) { ingestResult.textContent = e.message; ingestResult.className = 'form-message error'; } });
    item.append(title, host, meta, remove); documentsList.append(item);
  });
}

async function loadDocuments() {
  try { renderDocuments((await api('/documents')).documents || []); } catch (e) { documentsList.textContent = `Could not load sources: ${e.message}`; }
}

async function loadAgents() {
  try {
    const agents = (await api('/agents')).agents || []; const target = $('#agents-list'); target.replaceChildren();
    agents.forEach((agent, index) => { const item = document.createElement('article'); item.className = 'agent-item'; const number = document.createElement('span'); number.textContent = `0${index + 1}`; const name = document.createElement('h3'); name.textContent = agent.name; const role = document.createElement('p'); role.textContent = agent.role; item.append(number, name, role); target.append(item); });
  } catch { $('#agents-list').textContent = 'Workflow details are unavailable.'; }
}

async function checkHealth() { try { healthLabel.textContent = (await api('/health')).message; } catch { healthLabel.textContent = 'Server unavailable'; } }

$('#ingest-form').addEventListener('submit', async (event) => {
  event.preventDefault(); const button = event.submitter; const url = $('#url').value.trim(); setBusy(button, true, 'Adding…'); ingestResult.className = 'form-message'; ingestResult.textContent = 'Fetching and indexing the source…';
  try { const result = await api('/ingest', 'POST', {url}); ingestResult.textContent = `Added “${result.document.title}” to your library.`; $('#url').value = ''; await loadDocuments(); }
  catch (e) { ingestResult.className = 'form-message error'; ingestResult.textContent = e.message; } finally { setBusy(button, false); }
});

$('#research-form').addEventListener('submit', async (event) => {
  event.preventDefault(); const button = event.submitter; answerCard.hidden = false; answerResult.textContent = 'Searching your sources and preparing an evidence-based response…'; setBusy(button, true, 'Researching…');
  try {
    const result = await api('/research', 'POST', {topic: $('#topic').value.trim(), mode: $('#research-mode').value});
    answerResult.textContent = result.answer;
    researchMeta.replaceChildren();
    const verification = document.createElement('p'); verification.className = 'verification'; verification.textContent = `Evidence check: ${result.verification.status} · ${result.verification.source_count} source(s) · quality signal ${result.verification.average_quality_score}/100`;
    researchMeta.append(verification);
    if (result.citations.length) {
      const heading = document.createElement('h3'); heading.textContent = 'Retrieved evidence'; const list = document.createElement('div'); list.className = 'citation-list';
      result.citations.forEach((citation) => { const item = document.createElement('article'); const title = document.createElement('strong'); title.textContent = citation.title; const excerpt = document.createElement('p'); excerpt.textContent = citation.excerpt; const link = document.createElement('a'); link.href = citation.source; link.target = '_blank'; link.rel = 'noopener noreferrer'; link.textContent = 'Open source ↗'; item.append(title, excerpt, link); list.append(item); });
      researchMeta.append(heading, list);
    }
  } catch (e) { answerResult.textContent = `Unable to complete research: ${e.message}`; researchMeta.replaceChildren(); } finally { setBusy(button, false); }
});

const dialog = $('#confirm-dialog');
$('#reset-button').addEventListener('click', () => dialog.showModal());
$('#confirm-reset').addEventListener('click', async (event) => { event.preventDefault(); try { await api('/reset', 'POST'); dialog.close(); answerCard.hidden = true; await loadDocuments(); } catch (e) { dialog.close(); ingestResult.textContent = e.message; } });
$('#refresh-button').addEventListener('click', loadDocuments);
window.addEventListener('load', () => { loadDocuments(); loadAgents(); checkHealth(); });
