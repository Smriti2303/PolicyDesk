import {accounts} from './corpus.js';
import {accountDocuments, askDocuments} from './search.js';

const account = document.getElementById('account');
const form = document.getElementById('question-form');
const questionInput = document.getElementById('question');
const scope = document.getElementById('scope');
const messages = document.getElementById('messages');
const welcome = document.getElementById('welcome');
const library = document.getElementById('documents');
const libraryCount = document.getElementById('library-count');
const dialog = document.getElementById('source-dialog');
const sourceTitle = document.getElementById('source-title');
const sourceContent = document.getElementById('source-content');

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function tableView(data) {
  const wrapper = node('div', undefined, 'table-wrap');
  const table = node('table');
  const row = table.createTHead().insertRow();
  for (const label of data.headers) {
    const header = node('th', label);
    header.scope = 'col';
    row.append(header);
  }
  const body = table.createTBody();
  for (const values of data.rows) {
    const cells = body.insertRow();
    for (const value of values) cells.append(node('td', value));
  }
  wrapper.append(table);
  return wrapper;
}

function openSource(doc) {
  sourceTitle.textContent = doc.title;
  sourceContent.replaceChildren(node('p', `Page ${doc.page} · ${doc.category}`));
  for (const section of doc.sections) {
    const article = node('article');
    article.append(node('h3', section.heading), node('p', section.text));
    sourceContent.append(article);
  }
  if (doc.table) sourceContent.append(tableView(doc.table));
  dialog.showModal();
}

function changeAccount() {
  const current = accounts.find(item => item.id === account.value);
  const visible = accountDocuments(current.id);
  scope.textContent = `${current.label} · ${visible.length} searchable documents`;
  libraryCount.textContent = `${visible.length} documents available to ${current.name}`;
  library.replaceChildren(...visible.map(doc => {
    const button = node('button', undefined, 'document');
    button.type = 'button';
    button.append(node('strong', doc.title), node('small', `${doc.category} · Page ${doc.page}`));
    button.addEventListener('click', () => openSource(doc));
    return button;
  }));
  messages.replaceChildren(welcome);
  welcome.hidden = false;
  questionInput.value = '';
}

function ask(question) {
  if (!question.trim()) return;
  welcome.hidden = true;
  messages.append(node('p', question, 'bubble user'));
  const hits = askDocuments(question, account.value);
  if (!hits.length) {
    messages.append(node('p', 'I couldn’t find an answer in this account’s sample documents. Try a question about annual leave, learning allowances, or travel claims.', 'bubble assistant'));
  }
  for (const {doc, sections, table} of hits) {
    const reply = node('article', undefined, 'bubble assistant');
    reply.append(node('h3', doc.title));
    if (sections.length === 1) reply.append(node('p', sections[0].text));
    if (sections.length > 1) {
      const list = node('ul');
      for (const section of sections) list.append(node('li', section.text));
      reply.append(list);
    }
    if (table) reply.append(tableView(table));
    const source = node('button', `View source · Page ${doc.page}`, 'source-button');
    source.type = 'button';
    source.addEventListener('click', () => openSource(doc));
    reply.append(source);
    messages.append(reply);
  }
  messages.scrollTop = messages.scrollHeight;
  questionInput.value = '';
  questionInput.focus();
}

for (const item of accounts) {
  const option = node('option', `${item.name} · ${item.label}`);
  option.value = item.id;
  account.append(option);
}

form.addEventListener('submit', event => {
  event.preventDefault();
  ask(questionInput.value.trim());
});
account.addEventListener('change', changeAccount);
for (const button of welcome.querySelectorAll('[data-question]')) {
  button.addEventListener('click', () => ask(button.dataset.question));
}
changeAccount();
