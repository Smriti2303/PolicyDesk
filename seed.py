"""Create entirely fictional documents for the local lab."""
from contextlib import closing

import pymupdf

import core


ALL_EMPLOYEES = [employee for employee in core.DEMO_USERS if employee != 'ADMIN']
DOCUMENTS = (
    ('Time-Off Handbook', ALL_EMPLOYEES, (
        'Annual leave allowance is 15 working days per calendar year for every demo employee.',
        'Request planned annual leave at least five working days before the first day away.',
        'Your manager approves the request before you book travel.',
    )),
    ('Learning Allowance - Product', ['EMP001'], (
        'The annual learning allowance is $650 for the fictional Product team.',
        'Courses and professional exams are eligible with manager approval before purchase.',
        'Submit your receipt within 30 calendar days after completing the course.',
    )),
    ('Learning Allowance - Operations', ['EMP002'], (
        'The annual learning allowance is $850 for the fictional Operations team.',
        'Request approval before purchase and submit receipts within 21 calendar days.',
    )),
    ('Travel Claims Guide', ALL_EMPLOYEES, (
        'For overnight work travel, submit an expense claim within 14 calendar days of returning.',
        'Attach itemized receipts and the travel approval number to the claim.',
        'The travel reimbursement limit depends on the category listed in the matrix below.',
    )),
)


def write_sample(path, title, lines):
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((54, 72), title, fontsize=20)
        page.insert_text((54, 100), 'Fictional reference document for the PolicyDesk demo', fontsize=11)
        for index, line in enumerate(lines):
            page.insert_text((54, 146 + 29 * index), line, fontsize=10)
        if title == 'Travel Claims Guide':
            for index, row in enumerate((('Category', 'Travel reimbursement limit'),
                                         ('Meals', '$48 per day'), ('Lodging', '$130 per night'),
                                         ('Ground transport', '$35 per day'))):
                top = 255 + 31 * index
                for col, value in enumerate(row):
                    left = 54 + 235 * col
                    page.draw_rect(pymupdf.Rect(left, top, left + 235, top + 31), color=(.38, .44, .52))
                    page.insert_text((left + 12, top + 20), value, fontsize=11)
        pdf.save(path)


def seed_demo():
    with closing(core.conn()) as database:
        if database.execute('SELECT 1 FROM documents LIMIT 1').fetchone():
            return
    for title, employees, lines in DOCUMENTS:
        path = core.UPLOADS / (title + '.pdf')
        write_sample(path, title, lines)
        with core.LOCK, closing(core.conn()) as database, database:
            document_id = core.insert_document(database, path, path.name, employees)
        core.index_document(document_id)
