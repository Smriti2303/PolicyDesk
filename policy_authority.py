"""Read and cite the authorship and approval fields on policy covers."""

import os
import re
from bisect import bisect_right
from collections import defaultdict
from functools import lru_cache

import pymupdf

from policy_guardrails import unsafe_draft_text


ROLE_WORDS = {
    'prepared': r'prepar(?:e[sd]?|er)|creat(?:e[sd]?|or)|draft(?:s|ed|er)?|author(?:s|ed)?|writ(?:e[rs]?|ten)|wrote',
    'reviewed': r'review(?:s|ed|er)?',
    'approved': r'approv(?:e[sd]?|al|er)|sign(?:s|ed)?\s+off',
}
ROLE_LABELS = {'prepared': 'Prepared by', 'reviewed': 'Reviewed by', 'approved': 'Approved by'}
DOCUMENT = re.compile(r'\b(?:polic(?:y|ies)|(?:front|cover|title)\s+page|policy documents?)\b|नीति', re.I)
PERSON = re.compile(r'\b(?:who|whose|which\s+(?:role|team|department|person)|show|tell|list)\b|कौन|किसने', re.I)
OPERATIONAL = re.compile(
    r'\b(?:my|your|an?|the)\s+(?:requests?|applications?|claims?|expenses?|form|reimbursement)\b'
    r'|\b(?:under|per|according to)\s+[^?]{0,100}\bpolic(?:y|ies)\b', re.I,
)
REQUIRED_APPROVAL = re.compile(r'\b(?:whose|which|what) approval\s+(?:is\s+)?(?:required|needed|necessary)\b', re.I)
COVER_PAGE = re.compile(r'\b(?:front|cover|title)\s+page\b', re.I)
COVER_LABEL = re.compile(
    r'\b(?P<role>prepared\s*(?:&|and|/)\s*reviewed|reviewed\s*(?:&|and|/)\s*approved|'
    r'prepared|reviewed|approved)\s+by\s*[:;]'
    r'|\b(?:distribution details|(?:effective |approval )?date|version(?: no\.?)?|total pages|document (?:number|no\.?))\s*[:;]',
    re.I,
)


def requested_roles(question, *, contextual=False):
    if OPERATIONAL.search(question) or (REQUIRED_APPROVAL.search(question) and not COVER_PAGE.search(question)):
        return ()
    if not contextual and not DOCUMENT.search(question) and not re.search(r'\b(?:prepared|reviewed|approved)\s+by\b', question, re.I):
        return ()
    if not PERSON.search(question) and not re.search(r'\b(?:prepared|reviewed|approved)\s+by\b', question, re.I):
        return ()
    return tuple(role for role, pattern in ROLE_WORDS.items() if re.search(rf'\b(?:{pattern})\b', question, re.I))


def _cover_rows(page, textpage=None):
    source = page.get_text('words', textpage=textpage, sort=False)
    rows = []
    for word in sorted(source, key=lambda item: (item[1] + item[3]) / 2):
        center = (word[1] + word[3]) / 2
        if not rows or center - rows[-1][0] > min(5, max(2.5, (word[3] - word[1]) * .4)):
            rows.append((center, []))
        rows[-1][1].append(word)
    return [(y, sorted(words, key=lambda word: word[0])) for y, words in rows]


def _clean_value(text):
    value = ' '.join(text.split()).strip(' :;|_-')
    if not 0 < len(value) <= 100 or not any(char.isalpha() for char in value):
        return ''
    if unsafe_draft_text(value) or re.search(r'\b(?:page no|effective date|intranet|policy owner|version no)\b', value, re.I):
        return ''
    if re.match(r'^(?:approval )?date\b', value, re.I) or re.fullmatch(
        r'\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}[,.]?\s+\d{2,4}', value, re.I
    ):
        return ''
    if re.fullmatch(r'(?:n/?a|none|nil|blank|tbd|signature|signed|unsigned|not (?:applicable|available)|'
                    r'(?:the )?approv(?:ing|al) authority)', value, re.I):
        return ''
    return value


def _continues(value):
    return bool(value and (value.count('(') > value.count(')') or re.search(r'(?:[&/,]|\band)\s*$', value, re.I)))


def valid_cover_value(value):
    return bool(_clean_value(value)) and not _continues(value)


def _fields_on_page(page, number, textpage=None):
    rows = _cover_rows(page, textpage)
    values = {}
    empty_roles = set()
    for index, (y, words) in enumerate(rows):
        text = ' '.join(word[4] for word in words)
        labels = list(COVER_LABEL.finditer(text))
        if not any(label['role'] for label in labels):
            continue
        starts = [0]
        for word in words[:-1]:
            starts.append(starts[-1] + len(word[4]) + 1)
        for offset, label in enumerate(labels):
            if not label['role']:
                continue
            following = labels[offset + 1] if offset + 1 < len(labels) else None
            roles = re.findall(r'prepared|reviewed|approved', label['role'].casefold())
            caption = ' and '.join(roles).capitalize() + ' by'
            value = _clean_value(text[label.end(): following.start() if following else len(text)])
            if not value or _continues(value):
                left = words[bisect_right(starts, label.start()) - 1][0] - 5
                right = words[bisect_right(starts, following.start()) - 1][0] - 5 if following else page.rect.x1
                prior_y = y
                for next_y, next_words in rows[index + 1:index + 3]:
                    below = ' '.join(word[4] for word in next_words if left <= word[0] < right)
                    if next_y - prior_y > 27 or not below or COVER_LABEL.search(below) or (
                        re.search(r'\bpolic(?:y|ies)\b', below, re.I) and not
                        re.fullmatch(r'(?:the )?policy review (?:team|committee)', below, re.I)
                    ):
                        break
                    value = _clean_value(f'{value} {below}')
                    prior_y = next_y
                    if not _continues(value):
                        break
            if valid_cover_value(value):
                for role in roles:
                    values.setdefault(role, (value, number, caption))
            else:
                empty_roles.update(roles)
    return values, empty_roles - values.keys()


def cover_profile():
    enabled = os.getenv('ENABLE_OCR', 'true').lower() in {'1', 'true', 'on', 'yes'}
    return f"1:{enabled}:{os.getenv('OCR_LANGUAGE', 'eng')}:{os.getenv('OCR_DPI', '200')}"


@lru_cache(maxsize=512)
def cover_fields(path, size, modified, profile):
    """Use the stored PDF revision and OCR any cover fields that need it."""
    from core import locate_tessdata

    values = {}
    complete = True
    try:
        with pymupdf.open(path) as document:
            for number in range(min(2, len(document))):
                page = document[number]
                native, empty_roles = _fields_on_page(page, number + 1)
                if number and not ('approved' in native and {'prepared', 'reviewed'}.intersection(native)):
                    continue
                values = {**native, **values}
                if (number == 0 and (not native or empty_roles)
                        and os.getenv('ENABLE_OCR', 'true').lower() in {'1', 'true', 'on', 'yes'}):
                    for info in page.get_image_info(xrefs=False):
                        image = pymupdf.Rect(info['bbox']) & page.rect
                        if image.width >= 75 and image.height >= 14:
                            try:
                                ocr = page.get_textpage_ocr(
                                    language=os.getenv('OCR_LANGUAGE', 'eng'),
                                    dpi=max(200, int(os.getenv('OCR_DPI', '200'))),
                                    full=not bool(page.get_text('words')), tessdata=locate_tessdata(),
                                )
                                scanned, _ = _fields_on_page(page, number + 1, ocr)
                                values = {**scanned, **values}
                            except (OSError, ValueError, RuntimeError):
                                # Keep the selectable text if OCR cannot recover the remaining fields.
                                complete = False
                            break
                if all(role in values for role in ROLE_LABELS):
                    break
    except (OSError, ValueError, RuntimeError):
        complete = False
    return values, complete


def format_authority(roles, policies):
    """Summarize the fields explicitly recorded on the accessible covers."""
    sources = []
    markers = {}
    fully_verified = True

    def cite(policy, record):
        value, page, caption = record
        identifier = (policy['revision'], page)
        excerpt = f'{caption}: {value}'
        if identifier not in markers and len(sources) < 30:
            label = f'S{len(sources) + 1}'
            markers[identifier] = len(sources)
            sources.append({'label': label, 'source': policy['source'], 'document': policy['document'],
                            'revision': policy['revision'], 'page': page, 'excerpt': excerpt})
        if identifier not in markers:
            return ''
        source = sources[markers[identifier]]
        if excerpt not in source['excerpt'].splitlines():
            source['excerpt'] += '\n' + excerpt
        return f" [{source['label']}]"

    single = len(policies) == 1
    blocks = [f"## {policies[0]['name']}" if single else '## Policy cover approvals' if roles == ('approved',)
              else '## Policy cover details']
    if not single:
        blocks.append(f'I checked the covers of **{len(policies)}** policies available to you.')
    for role in roles:
        groups = defaultdict(list)
        for policy in policies:
            if record := policy['fields'].get(role):
                groups[record[0].casefold()].append((policy, record))
        found = sum(map(len, groups.values()))
        blocks.append(f'### {ROLE_LABELS[role]}')
        if not groups:
            fully_verified = False
            blocks.append('I could not verify a readable entry for this field on the available cover pages.')
            if role == 'prepared':
                reviewed = [(policy, policy['fields']['reviewed']) for policy in policies if 'reviewed' in policy['fields']]
                if reviewed:
                    policy, record = reviewed[0]
                    blocks.append(f"The cover of {policy['name']} lists **{record[0]}** as the reviewer."
                                  + cite(policy, record))
            continue
        if single:
            policy, record = next(iter(groups.values()))[0]
            blocks.append(f'**{record[0]}** is listed on page **{record[1]}**.' + cite(policy, record))
        else:
            items = []
            for entries in sorted(groups.values(), key=lambda group: (-len(group), group[0][1][0].casefold()))[:12]:
                policy, record = entries[0]
                detail = (f"is listed for {policy['name']}." if len(entries) == 1 else
                          f"is listed on {len(entries)} policies, including {policy['name']}.")
                items.append(f'- **{record[0]}** {detail}' + cite(policy, record))
            blocks.append('\n'.join(items))
            if found < len(policies):
                fully_verified = False
                blocks.append(f'I verified this field on **{found} of {len(policies)}** covers.')
            if len(groups) > 12:
                blocks.append('Ask about a specific policy to see its individual cover entry.')
    return {'answer': '\n\n'.join(blocks), 'answer_mode': 'summary' if fully_verified else 'partial', 'sources': sources}
