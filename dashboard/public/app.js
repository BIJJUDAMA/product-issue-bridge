const list = document.querySelector('#issues');
const count = document.querySelector('#issue-count');
const search = document.querySelector('#search');
let issues = [];
function element(tag, text, className) { const node = document.createElement(tag); node.textContent = text; if (className) node.className = className; return node; }
function render() {
  const term = search.value.trim().toLowerCase();
  const filtered = issues.filter(issue => `${issue.title} ${issue.repository} ${issue.issue_number}`.toLowerCase().includes(term));
  list.replaceChildren(); count.textContent = String(filtered.length);
  if (!filtered.length) { list.append(element('div', term ? 'No issues match your search.' : 'No public issues have been shared yet.', 'state')); return; }
  for (const issue of filtered) {
    const row = element('div', '', 'issue'); const details = document.createElement('div');
    details.append(element('div', `#${issue.issue_number}`, 'issue-num'));
    const link = element('a', issue.title); try { const url = new URL(issue.url); if (url.protocol !== 'https:' || url.hostname !== 'github.com') continue; link.href = url.href; } catch { continue; }
    link.target = '_blank'; link.rel = 'noopener noreferrer'; details.append(link); row.append(details, element('div', issue.repository, 'repo'), element('div', issue.created_at ? new Date(issue.created_at).toLocaleDateString(undefined, { year:'numeric', month:'short', day:'numeric' }) : '—', 'date')); list.append(row);
  }
}
search.addEventListener('input', render);
try { const response = await fetch('/api/issues'); if (!response.ok) throw Error('Unavailable'); const data = await response.json(); issues = data.issues; render(); } catch { list.replaceChildren(element('div', 'Issues are temporarily unavailable. Please try again later.', 'state')); }
