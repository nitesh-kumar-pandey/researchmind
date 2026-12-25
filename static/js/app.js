const CFG = JSON.parse(document.getElementById('researchmind-data').textContent);
const csrfToken = document.querySelector('meta[name="csrf-token"]').content;
const postHeaders = {
  'Content-Type': 'application/json',
  'X-CSRF-Token': csrfToken,
};
let currentState = null;      // last known pipeline state (running or completed)
let currentTopic = null;
let activeHistoryId = null;
let evtSource = null;
let elapsedTimer = null;
let runStartedAt = null;

// ── Toasts ────────────────────────────────────────────────────────────────
function toast(message, icon = 'ℹ️') {
  const stack = document.getElementById('toast-stack');
  const el = document.createElement('div');
  el.className = 'toast';
  el.textContent = `${icon}  ${message}`;
  stack.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

// ── Pipeline rendering ───────────────────────────────────────────────────
// Every update below mutates the *existing* step-card elements by id.
// Nothing is ever appended, so there is no possibility of duplicate
// pipeline blocks stacking up the way the old Streamlit rerun model did.
const STATUS_LABEL = {
  waiting: 'WAITING', running: '● RUNNING', revising: '↺ REVISING',
  done: '✓ DONE', failed: '✕ FAILED',
};
const STATUS_DESC_OVERRIDE = (key, status, revisionCount) =>
  key === 'write' && status === 'revising' ? `Revision ${revisionCount}` : null;

function resetPipeline() {
  CFG.stepMeta.forEach((step) => {
    const card = document.getElementById(`step-${step.key}`);
    card.className = 'step-card';
    const statusEl = document.getElementById(`status-${step.key}`);
    statusEl.className = 'step-status status-waiting';
    statusEl.textContent = 'WAITING';
    document.getElementById(`desc-${step.key}`).textContent = step.desc;
  });
  document.getElementById('progress-fill').style.width = '0%';
  document.getElementById('progress-caption').textContent = `0 / ${CFG.stepMeta.length} steps complete`;
  document.getElementById('run-stage').textContent = 'Ready when you are';
  document.getElementById('run-elapsed').textContent = '00:00';
}

function formatStageTime(seconds) {
  if (seconds < 1) return `${Math.round(seconds * 1000)} ms`;
  if (seconds < 60) return `${seconds.toFixed(1)} s`;
  return `${Math.floor(seconds / 60)}m ${Math.round(seconds % 60)}s`;
}

function applyFrame(frame) {
  document.getElementById('progress-fill').style.width = `${frame.pct}%`;
  document.getElementById('progress-caption').textContent =
    `${frame.done_count} / ${frame.total} steps complete`;
  const activeKey = Object.keys(frame.statuses).find(
    (key) => ['running', 'revising'].includes(frame.statuses[key]),
  );
  const activeStep = CFG.stepMeta.find((step) => step.key === activeKey);
  document.getElementById('run-stage').textContent =
    activeStep
      ? `${activeStep.title} is working`
      : frame.done_count === frame.total
        ? 'Research complete'
        : 'Finishing research';

  CFG.stepMeta.forEach((step) => {
    const status = frame.statuses[step.key] || 'waiting';
    const card = document.getElementById(`step-${step.key}`);
    const cardClassMap = { running: 'active', done: 'done', revising: 'revising', failed: 'failed' };
    card.className = `step-card ${cardClassMap[status] || ''}`.trim();

    const statusEl = document.getElementById(`status-${step.key}`);
    statusEl.className = `step-status status-${status}`;
    statusEl.textContent = STATUS_LABEL[status] || status.toUpperCase();

    const override = STATUS_DESC_OVERRIDE(step.key, status, frame.revision_count);
    const description = override || step.desc;
    const duration = frame.stage_timings && frame.stage_timings[step.key];
    document.getElementById(`desc-${step.key}`).textContent =
      Number.isFinite(duration) ? `${description} · ${formatStageTime(duration)}` : description;
  });
}

function updateRunOverview(state, frame, failed = false) {
  const sources = state.sources || [];
  const pagesRead = sources.filter((source) => source.content).length;
  document.getElementById('overview-topic').textContent =
    state.topic || currentTopic || 'Preparing your research';
  document.getElementById('overview-source-count').textContent = sources.length;
  document.getElementById('overview-read-count').textContent = pagesRead;
  document.getElementById('overview-revision-count').textContent = state.revision_count || 0;
  document.getElementById('overview-format').textContent =
    document.getElementById('report-format').selectedOptions[0].textContent;
  document.getElementById('overview-focus').textContent =
    document.getElementById('source-focus').selectedOptions[0].textContent;

  const status = document.getElementById('overview-status');
  status.dataset.state = failed ? 'failed' : state.final_report ? 'complete' : 'running';
  status.innerHTML = failed
    ? 'NEEDS ATTENTION'
    : state.final_report
      ? 'RESEARCH READY'
      : '<span class="overview-pulse"></span> IN PROGRESS';

  const activeKey = frame && Object.keys(frame.statuses).find(
    (key) => ['running', 'revising', 'failed'].includes(frame.statuses[key]),
  );
  const activeStep = CFG.stepMeta.find((step) => step.key === activeKey);
  const activity = document.getElementById('overview-activity-text');
  const copy = document.getElementById('overview-copy');

  if (failed) {
    activity.textContent = activeStep ? `${activeStep.title} needs attention` : 'The connection was interrupted';
    copy.textContent = 'This run did not finish. Check the pipeline status and try again.';
  } else if (state.final_report) {
    activity.textContent = 'Research report is ready';
    copy.textContent = `${sources.length} sources found and ${pagesRead} pages read. Review the report and source notes below.`;
  } else if (state.fact_check_notes) {
    activity.textContent = 'Checking claims against retrieved sources';
    copy.textContent = 'The draft is written; the fact-checker and critic are reviewing its evidence.';
  } else if (state.draft) {
    activity.textContent = 'Draft prepared — verification in progress';
    copy.textContent = `${sources.length} sources found and ${pagesRead} pages read. The draft is being checked against this material.`;
  } else if (sources.length) {
    activity.textContent = activeStep ? `${activeStep.title} is working` : 'Reading source material';
    copy.textContent = `${sources.length} sources found so far. The strongest available pages are being read for the report.`;
  } else {
    activity.textContent = activeStep ? `${activeStep.title} is working` : 'Searching the web';
    copy.textContent = 'Finding relevant sources for your topic.';
  }
}

// ── Run ──────────────────────────────────────────────────────────────────
function setRunning(isRunning) {
  const btn = document.getElementById('run-btn');
  btn.disabled = isRunning;
  btn.innerHTML = isRunning
    ? '<span class="spinner-inline"></span> Running…'
    : '⚡ Run Research Pipeline';
  document.getElementById('topic-input').disabled = isRunning;
  document.getElementById('report-format').disabled = isRunning;
  document.getElementById('source-focus').disabled = isRunning;
  if (!isRunning && elapsedTimer) {
    clearInterval(elapsedTimer);
    elapsedTimer = null;
  }
}

function updateElapsed() {
  if (!runStartedAt) return;
  const seconds = Math.floor((Date.now() - runStartedAt) / 1000);
  const minutesText = String(Math.floor(seconds / 60)).padStart(2, '0');
  const secondsText = String(seconds % 60).padStart(2, '0');
  document.getElementById('run-elapsed').textContent = `${minutesText}:${secondsText}`;
}

function startRun(topic) {
  if (!topic.trim()) {
    toast('Please enter a research topic first.', '⚠️');
    return;
  }
  if (evtSource) evtSource.close();

  activeHistoryId = null;
  currentState = null;
  currentTopic = topic.trim();
  document.getElementById('hero-full').classList.add('hidden');
  document.getElementById('hero-compact').classList.remove('hidden');
  document.getElementById('feature-row').classList.add('hidden');
  document.getElementById('ideas-section').classList.add('hidden');
  document.getElementById('run-overview').classList.remove('hidden');
  document.getElementById('results-section').classList.add('hidden');
  resetPipeline();
  setRunning(true);
  updateRunOverview({}, null);
  runStartedAt = Date.now();
  updateElapsed();
  elapsedTimer = setInterval(updateElapsed, 1000);
  highlightActiveHistory(null);

  const params = new URLSearchParams({
    topic: currentTopic,
    format: document.getElementById('report-format').value,
    sources: document.getElementById('source-focus').value,
  });
  const url = `/api/run/stream?${params}`;
  evtSource = new EventSource(url);

  evtSource.addEventListener('progress', (e) => {
    const payload = JSON.parse(e.data);
    currentState = payload.state;
    applyFrame(payload.frame);
    updateRunOverview(currentState, payload.frame);
  });

  evtSource.addEventListener('done', (e) => {
    const payload = JSON.parse(e.data);
    currentState = payload.state;
    applyFrame(payload.frame);
    updateRunOverview(currentState, payload.frame);
    setRunning(false);
    evtSource.close();
    showResults(currentState, payload.score_history || []);
    toast('Research report ready.', '✅');
    refreshHistory();
  });

  evtSource.addEventListener('failed', (e) => {
    const payload = JSON.parse(e.data);
    currentState = payload.state;
    applyFrame(payload.frame);
    updateRunOverview(currentState, payload.frame, true);
    setRunning(false);
    evtSource.close();
    toast(payload.message || 'Pipeline failed.', '❌');
  });

  evtSource.addEventListener('error', (e) => {
    setRunning(false);
    if (evtSource.readyState === EventSource.CLOSED) return;
    try {
      const payload = JSON.parse(e.data);
      toast(payload.message, '❌');
    } catch (_) {
      toast('Connection to the pipeline was interrupted.', '❌');
    }
    updateRunOverview(currentState || {}, null, true);
    evtSource.close();
  });
}

document.getElementById('run-btn').addEventListener('click', () => {
  startRun(document.getElementById('topic-input').value);
});
document.getElementById('topic-input').addEventListener('keydown', (e) => {
  if (e.key === 'Enter') startRun(e.target.value);
});
document.getElementById('topic-input').addEventListener('input', (event) => {
  document.getElementById('topic-counter').textContent = `${event.target.value.length} / 500`;
});
document.querySelectorAll('.example-btn').forEach((btn) => {
  btn.addEventListener('click', () => {
    document.getElementById('topic-input').value = btn.dataset.example;
    document.getElementById('topic-counter').textContent = `${btn.dataset.example.length} / 500`;
    startRun(btn.dataset.example);
  });
});

document.getElementById('new-research-btn').addEventListener('click', () => {
  if (evtSource) evtSource.close();
  currentState = null;
  currentTopic = null;
  activeHistoryId = null;
  document.getElementById('topic-input').value = '';
  document.getElementById('topic-counter').textContent = '0 / 500';
  document.getElementById('report-format').value = 'overview';
  document.getElementById('source-focus').value = 'balanced';
  runStartedAt = null;
  document.getElementById('hero-full').classList.remove('hidden');
  document.getElementById('hero-compact').classList.add('hidden');
  document.getElementById('feature-row').classList.remove('hidden');
  document.getElementById('ideas-section').classList.remove('hidden');
  document.getElementById('run-overview').classList.add('hidden');
  document.getElementById('results-section').classList.add('hidden');
  resetPipeline();
  setRunning(false);
  highlightActiveHistory(null);
});

// ── Results rendering ────────────────────────────────────────────────────
function showResults(state, scoreHistory) {
  document.getElementById('results-section').classList.remove('hidden');

  // Score
  const scoreHero = document.getElementById('score-hero');
  if (state.score !== null && state.score !== undefined) {
    scoreHero.classList.remove('hidden');
    const pct = Math.round((state.score / 10) * 100);
    const ring = document.getElementById('score-ring');
    const pass = state.score >= CFG.passScore;
    ring.style.setProperty('--ring-pct', pct);
    ring.style.setProperty('--ring-color', pass ? 'var(--success)' : 'var(--warning)');
    document.getElementById('score-value').textContent = state.score;
    document.getElementById('score-caption').textContent = `Critic score ${state.score}/10`;
    document.getElementById('score-sub').textContent = pass
      ? 'Passed review — no further revision needed.'
      : `Below the ${CFG.passScore}/10 pass threshold.`;
  } else {
    scoreHero.classList.add('hidden');
  }

  // Revision track
  const track = document.getElementById('revision-track');
  track.innerHTML = '';
  (scoreHistory || []).forEach((s, i) => {
    const badge = document.createElement('div');
    badge.className = `revision-badge${s >= CFG.passScore ? ' pass' : ''}`;
    badge.textContent = i === 0 ? `Draft: ${s}/10` : `Revision ${i}: ${s}/10`;
    track.appendChild(badge);
  });

  // Report
  document.getElementById('report-content').innerHTML =
    renderMarkdown(state.final_report || '(No report generated.)');
  const reportContent = document.getElementById('report-content');
  reportContent.querySelectorAll('.report-citation').forEach((citation) => {
    citation.addEventListener('click', (event) => {
      event.preventDefault();
      switchTab('sources');
      const sourceId = citation.getAttribute('href').slice(1);
      requestAnimationFrame(() => document.getElementById(sourceId)?.scrollIntoView({
        behavior: 'smooth',
        block: 'center',
      }));
    });
  });

  // Sources
  const grid = document.getElementById('source-grid');
  grid.innerHTML = '';
  const sources = state.sources || [];
  const successfulSources = sources.filter((source) => source.content).length;
  document.getElementById('source-summary').textContent =
    `${sources.length} sources found · ${successfulSources} pages read successfully`;
  sources.forEach((s, index) => {
    let domain = '';
    try { domain = new URL(s.url).hostname; } catch (_) { domain = s.url || ''; }
    const ok = !!s.content;
    const card = document.createElement('article');
    card.className = 'source-card';
    card.id = `source-card-${index + 1}`;

    const title = document.createElement('div');
    title.className = 'source-title';
    title.textContent = s.title || domain || 'Untitled source';
    card.appendChild(title);

    const domainLabel = document.createElement('div');
    domainLabel.className = 'source-domain';
    domainLabel.textContent = domain;
    card.appendChild(domainLabel);

    let safeUrl = '';
    try {
      const parsedUrl = new URL(s.url);
      if (['http:', 'https:'].includes(parsedUrl.protocol)) safeUrl = parsedUrl.href;
    } catch (_) {
      safeUrl = '';
    }
    if (safeUrl) {
      const link = document.createElement('a');
      link.className = 'source-link';
      link.href = safeUrl;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      link.textContent = 'Open source ↗';
      card.appendChild(link);
    }

    const status = document.createElement('span');
    status.className = `source-status ${ok ? 'ok' : 'fail'}`;
    status.textContent = ok
      ? '✓ Page read'
      : s.error
        ? '! Could not read page'
        : '· Search snippet only';
    card.appendChild(status);

    if (s.scrape_note) {
      const note = document.createElement('p');
      note.className = 'source-error source-note';
      note.textContent = s.scrape_note;
      card.appendChild(note);
    }

    if (s.error) {
      const error = document.createElement('p');
      error.className = 'source-error';
      error.textContent = s.error;
      card.appendChild(error);
    } else if (!ok) {
      const note = document.createElement('p');
      note.className = 'source-error source-note';
      note.textContent = 'The page was not scraped. Its search result snippet may still have informed the draft.';
      card.appendChild(note);
    }

    const previewText = s.content || s.snippet;
    if (previewText) {
      const details = document.createElement('details');
      details.className = 'source-preview';
      const summary = document.createElement('summary');
      summary.textContent = s.content ? 'Preview extracted text' : 'Preview search snippet';
      const preview = document.createElement('p');
      preview.textContent = previewText;
      details.append(summary, preview);
      card.appendChild(details);
    }
    grid.appendChild(card);
  });

  // Fact-check
  document.getElementById('facts-content').textContent =
    state.fact_check_notes || 'No fact-check notes recorded for this run.';

  // Critique
  document.getElementById('critique-content').textContent =
    state.critique || 'No critic feedback recorded for this run.';

  switchTab('report');
}

function escapeHtml(str) {
  const div = document.createElement('div');
  div.textContent = str || '';
  return div.innerHTML;
}

function renderMarkdown(text) {
  const lines = (text || '').split(/\r?\n/);
  const blocks = [];
  let paragraph = [];
  let listItems = [];
  let listType = null;

  const inline = (value) => {
    let rendered = escapeHtml(value);
    rendered = rendered.replace(
      /\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g,
      (match, label, escapedUrl) => {
        const url = escapedUrl.replace(/&amp;/g, '&');
        try {
          const parsed = new URL(url);
          if (!['http:', 'https:'].includes(parsed.protocol)) return match;
          return `<a href="${escapeHtml(parsed.href)}" target="_blank" rel="noopener noreferrer">${label}</a>`;
        } catch (_) {
          return match;
        }
      },
    );
    rendered = rendered.replace(
      /\[(\d+)\]/g,
      '<a class="report-citation" href="#source-card-$1">[$1]</a>',
    );
    rendered = rendered.replace(
      /\bSource\s*(\d+)\b/gi,
      '<a class="report-citation" href="#source-card-$1">Source $1</a>',
    );
    rendered = rendered.replace(/`([^`]+)`/g, '<code>$1</code>');
    rendered = rendered.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
    rendered = rendered.replace(/\*([^*\n]+)\*/g, '<em>$1</em>');
    return rendered;
  };
  const flushParagraph = () => {
    if (paragraph.length) {
      blocks.push(`<p>${inline(paragraph.join(' '))}</p>`);
      paragraph = [];
    }
  };
  const flushList = () => {
    if (listItems.length) {
      blocks.push(`<${listType}>${listItems.map((item) => `<li>${inline(item)}</li>`).join('')}</${listType}>`);
      listItems = [];
      listType = null;
    }
  };
  const tableCells = (line) => line.trim()
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    .split('|')
    .map((cell) => cell.trim());
  const isTableSeparator = (line) => /^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?$/.test(line.trim());

  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index];
    const trimmed = line.trim();
    const heading = /^(#{1,6})\s+(.+)$/.exec(trimmed);
    const unorderedItem = /^[-*]\s+(.+)$/.exec(trimmed);
    const orderedItem = /^\d+[.)]\s+(.+)$/.exec(trimmed);

    if (!trimmed) {
      flushParagraph();
      flushList();
    } else if (heading) {
      flushParagraph();
      flushList();
      const level = heading[1].length;
      blocks.push(`<h${level}>${inline(heading[2])}</h${level}>`);
    } else if (/^(?:-{3,}|_{3,}|\*{3,})$/.test(trimmed)) {
      flushParagraph();
      flushList();
      blocks.push('<hr>');
    } else if (isTableSeparator(trimmed) && index > 0 && lines[index - 1].includes('|')) {
      if (paragraph.length && paragraph[paragraph.length - 1] === lines[index - 1].trim()) {
        paragraph.pop();
      }
      flushParagraph();
      flushList();
      const headers = tableCells(lines[index - 1]);
      const rows = [];
      let nextIndex = index + 1;
      while (nextIndex < lines.length && lines[nextIndex].trim().includes('|')) {
        rows.push(tableCells(lines[nextIndex]));
        nextIndex += 1;
      }
      const head = `<thead><tr>${headers.map((cell) => `<th>${inline(cell)}</th>`).join('')}</tr></thead>`;
      const body = rows.length
        ? `<tbody>${rows.map((row) => `<tr>${headers.map((_, cellIndex) => `<td>${inline(row[cellIndex] || '')}</td>`).join('')}</tr>`).join('')}</tbody>`
        : '';
      blocks.push(`<div class="table-wrap"><table>${head}${body}</table></div>`);
      index = nextIndex - 1;
    } else if (unorderedItem || orderedItem) {
      flushParagraph();
      const itemType = orderedItem ? 'ol' : 'ul';
      if (listType && listType !== itemType) flushList();
      listType = itemType;
      listItems.push((orderedItem || unorderedItem)[1]);
    } else {
      flushList();
      paragraph.push(trimmed);
    }
  }
  flushParagraph();
  flushList();
  return blocks.join('');
}

function switchTab(tab) {
  ['report', 'sources', 'facts', 'critique'].forEach((t) => {
    document.getElementById(`tab-${t}`).classList.toggle('hidden', t !== tab);
  });
  document.querySelectorAll('#result-tabs [data-tab]').forEach((btn) => {
    btn.classList.toggle('btn-primary', btn.dataset.tab === tab);
  });
}
document.querySelectorAll('#result-tabs [data-tab]').forEach((btn) => {
  btn.addEventListener('click', () => switchTab(btn.dataset.tab));
});

// ── Downloads ────────────────────────────────────────────────────────────
async function download(fmt) {
  if (!currentState || !currentState.final_report) {
    toast('Nothing to download yet.', '⚠️');
    return;
  }
  try {
    const res = await fetch(`/api/download/${fmt}`, {
      method: 'POST',
      headers: postHeaders,
      body: JSON.stringify({ topic: currentTopic || 'Research Report', report: currentState.final_report }),
    });
    if (!res.ok) throw new Error('Download failed');
    const blob = await res.blob();
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    const ext = fmt === 'docx' ? 'docx' : fmt;
    a.download = `research_report.${ext}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
  } catch (err) {
    toast('Could not generate that file.', '❌');
  }
}
document.getElementById('dl-md').addEventListener('click', () => download('md'));
document.getElementById('dl-pdf').addEventListener('click', () => download('pdf'));
document.getElementById('dl-docx').addEventListener('click', () => download('docx'));

// ── Sidebar: history ─────────────────────────────────────────────────────
function highlightActiveHistory(id) {
  document.querySelectorAll('.history-item').forEach((el) => {
    el.classList.toggle('active', String(el.dataset.id) === String(id));
  });
}

function renderHistoryList(entries) {
  const list = document.getElementById('history-list');
  const empty = document.getElementById('history-empty');
  const filterInput = document.getElementById('history-filter');
  const clearBtn = document.getElementById('clear-history-btn');

  list.querySelectorAll('.history-item').forEach((el) => el.remove());

  if (!entries.length) {
    empty.classList.remove('hidden');
    filterInput.style.display = 'none';
    clearBtn.style.display = 'none';
    return;
  }
  empty.classList.add('hidden');
  filterInput.style.display = 'block';
  clearBtn.style.display = 'block';

  entries.forEach((e) => {
    const item = document.createElement('div');
    item.className = 'history-item';
    item.dataset.id = e.id;
    item.dataset.topic = (e.topic || '').toLowerCase();
    const scoreLabel = e.score !== null && e.score !== undefined ? `${e.score}/10` : '—';
    item.innerHTML = `
      <div class="history-topic">${escapeHtml(e.topic)}</div>
      <div class="history-meta">
        <span>★ ${scoreLabel} · ${e.revisions || 0} rev</span>
        <button class="history-del" title="Delete">✕</button>
      </div>`;
    item.addEventListener('click', (evt) => {
      if (evt.target.closest('.history-del')) return;
      viewHistoryEntry(e.id);
    });
    item.querySelector('.history-del').addEventListener('click', (evt) => {
      evt.stopPropagation();
      deleteHistoryEntry(e.id);
    });
    list.appendChild(item);
  });
}

async function refreshHistory() {
  const res = await fetch('/api/history');
  const data = await res.json();
  document.getElementById('stat-runs').textContent = data.runs;
  document.getElementById('stat-avg').textContent = data.avg_score !== null ? data.avg_score : '—';
  document.getElementById('stat-strong').textContent = data.strong_runs;
  renderHistoryList(data.entries);
}

async function viewHistoryEntry(id) {
  if (evtSource) evtSource.close();
  setRunning(false);
  runStartedAt = null;
  document.getElementById('run-elapsed').textContent = '00:00';
  const res = await fetch(`/api/history/${id}`);
  if (!res.ok) { toast('Could not load that run.', '❌'); return; }
  const data = await res.json();
  activeHistoryId = id;
  currentState = data.state;
  currentTopic = data.topic;
  document.getElementById('topic-input').value = data.topic;
  document.getElementById('topic-counter').textContent = `${data.topic.length} / 500`;
  document.getElementById('report-format').value = data.state.report_format || 'overview';
  document.getElementById('source-focus').value = data.state.source_focus || 'balanced';
  document.getElementById('hero-full').classList.add('hidden');
  document.getElementById('hero-compact').classList.remove('hidden');
  document.getElementById('feature-row').classList.add('hidden');
  document.getElementById('ideas-section').classList.add('hidden');
  document.getElementById('run-overview').classList.remove('hidden');
  updateRunOverview(data.state, data.frame);
  applyFrame(data.frame);
  showResults(data.state, data.score_history || []);
  highlightActiveHistory(id);
}

async function deleteHistoryEntry(id) {
  await fetch(`/api/history/${id}/delete`, { method: 'POST', headers: postHeaders });
  if (activeHistoryId === id) {
    document.getElementById('new-research-btn').click();
  }
  toast('Run deleted.', '🗑');
  refreshHistory();
}

document.getElementById('clear-history-btn').addEventListener('click', async () => {
  if (!confirm('Clear your entire research history? This cannot be undone.')) return;
  await fetch('/api/history/clear', { method: 'POST', headers: postHeaders });
  document.getElementById('new-research-btn').click();
  toast('History cleared.', '🗑');
  refreshHistory();
});

document.getElementById('history-filter').addEventListener('input', (e) => {
  const q = e.target.value.toLowerCase();
  document.querySelectorAll('.history-item').forEach((el) => {
    el.style.display = el.dataset.topic.includes(q) ? '' : 'none';
  });

  document.querySelectorAll('.sidebar-link').forEach((link) => {
    link.addEventListener('click', () => {
      document.querySelectorAll('.sidebar-link').forEach((item) => item.classList.remove('active'));
      link.classList.add('active');
    });
  });
});

// ── Logout ───────────────────────────────────────────────────────────────
document.getElementById('logout-btn').addEventListener('click', async () => {
  await fetch('/auth/logout', { method: 'POST', headers: postHeaders });
  window.location.href = '/login';
});

// ── Init ─────────────────────────────────────────────────────────────────
refreshHistory();