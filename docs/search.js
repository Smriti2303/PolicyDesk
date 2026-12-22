import {documents} from './corpus.js';

const topics = [
  {category: 'Time off', terms: /\b(leave|time[ -]off|holiday|vacation)\b/i,
    defaultHeadings: ['Annual allowance'],
    details: [[/\b(apply|request|notice|ahead|deadline|planned|before|procedure)\b/i, 'When to apply'],
      [/\b(manager|approv\w*)\b/i, 'Approval']]},
  {category: 'Learning', terms: /\b(learning|training|course\w*|exam\w*|certification\w*|study)\b/i,
    defaultHeadings: ['Annual allowance'],
    details: [[/\b(eligible|eligibility|exam\w*|approv\w*|course\w*)\b/i, 'Eligible expenses', 'Approval'],
      [/\b(deadline|receipt\w*|submit|reimburse\w*)\b/i, 'Receipt deadline']]},
  {category: 'Travel', terms: /\b(travel|trip|overnight|meals?|lodg\w*|hotel\w*|transport|reimbursement|expenses?|claims?)\b/i,
    defaultHeadings: [],
    details: [[/\b(deadline|due|when|submit|return\w*|days? after|how long)\b/i, 'Claim deadline'],
      [/\b(attach\w*|documents?|receipts?|proof|approval number)\b/i, 'Documents to attach']]},
];

const tableTopics = [
  [/\b(meals?|food)\b/i, 'Meals'], [/\b(lodg\w*|hotel\w*)\b/i, 'Lodging'],
  [/\b(transport|taxi|cab)\b/i, 'Ground transport'],
];

export function accountDocuments(account) {
  return documents.filter(doc => doc.audience.includes(account));
}

export function askDocuments(question, account) {
  const allowed = accountDocuments(account);
  const personalBalance = /\b(leave|vacation|time[ -]off)\b.*\b(balance|left|remaining)\b/i.test(question);
  const candidates = personalBalance ? topics.filter(topic => topic.category !== 'Time off') : topics;
  const specific = candidates.filter(topic => topic.category !== 'Travel' && topic.terms.test(question));
  const travelTerms = /\b(travel|trip|overnight|meals?|lodg\w*|hotel\w*|transport)\b/i;
  const matched = !specific.length || travelTerms.test(question)
    ? candidates.filter(topic => topic.terms.test(question)) : specific;
  return matched.flatMap(topic => {
    const doc = allowed.find(item => item.category === topic.category);
    if (!doc) return [];
    const otherTeam = /\b(product|operations)\s+team\b/i.exec(question)?.[1]?.toLowerCase();
    if (topic.category === 'Learning' && otherTeam && otherTeam !== account) return [];
    const headings = topic.details.filter(([pattern]) => pattern.test(question)).flatMap(([, ...names]) => names);
    if (!headings.length || /\b(allowance|how much|how many|limit\w*)\b/i.test(question)) {
      headings.unshift(...topic.defaultHeadings);
    }
    const sections = doc.sections.filter(section => headings.includes(section.heading));
    const amounts = tableTopics.filter(([pattern]) => pattern.test(question)).map(([, category]) => category);
    const table = doc.table && (amounts.length || !sections.length || /\b(limits?|matrix|rates?|how much)\b/i.test(question))
      ? {...doc.table, rows: amounts.length ? doc.table.rows.filter(([category]) => amounts.includes(category)) : doc.table.rows}
      : null;
    return sections.length || table ? [{doc, sections, table}] : [];
  });
}
