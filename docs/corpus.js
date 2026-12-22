// Fictional examples adapted from the PolicyDesk portfolio's local demo.
export const accounts = [
  { id: 'product', name: 'Maya Chen', label: 'Product' },
  { id: 'operations', name: 'Jordan Patel', label: 'Operations' },
];

export const documents = [
  {
    id: 'time-off',
    title: 'Time-Off Handbook',
    category: 'Time off',
    audience: ['product', 'operations'],
    page: 1,
    sections: [
      { heading: 'Annual allowance', text: 'Annual leave allowance is 15 working days per calendar year for every demo employee.' },
      { heading: 'When to apply', text: 'Request planned annual leave at least five working days before the first day away.' },
      { heading: 'Approval', text: 'Your manager approves the request before you book travel.' },
    ],
  },
  {
    id: 'learning-product',
    title: 'Learning Allowance - Product',
    category: 'Learning',
    audience: ['product'],
    page: 1,
    sections: [
      { heading: 'Annual allowance', text: 'The annual learning allowance is $650 for the fictional Product team.' },
      { heading: 'Eligible expenses', text: 'Courses and professional exams are eligible with manager approval before purchase.' },
      { heading: 'Receipt deadline', text: 'Submit your receipt within 30 calendar days after completing the course.' },
    ],
  },
  {
    id: 'learning-operations',
    title: 'Learning Allowance - Operations',
    category: 'Learning',
    audience: ['operations'],
    page: 1,
    sections: [
      { heading: 'Annual allowance', text: 'The annual learning allowance is $850 for the fictional Operations team.' },
      { heading: 'Approval', text: 'Request approval before purchase.' },
      { heading: 'Receipt deadline', text: 'Submit receipts within 21 calendar days.' },
    ],
  },
  {
    id: 'travel-claims',
    title: 'Travel Claims Guide',
    category: 'Travel',
    audience: ['product', 'operations'],
    page: 1,
    sections: [
      { heading: 'Claim deadline', text: 'For overnight work travel, submit an expense claim within 14 calendar days of returning.' },
      { heading: 'Documents to attach', text: 'Attach itemized receipts and the travel approval number to the claim.' },
      { heading: 'Reimbursement matrix', text: 'The travel reimbursement limit depends on the category listed in the matrix below.' },
    ],
    table: {
      headers: ['Category', 'Travel reimbursement limit'],
      rows: [
        ['Meals', '$48 per day'],
        ['Lodging', '$130 per night'],
        ['Ground transport', '$35 per day'],
      ],
    },
  },
];
