"""Local input, topic, and output checks for the Intranet policy assistant."""

import base64
import binascii
import re
import unicodedata

from policy_language import hindi_search_terms


MORSE = re.compile(r'[.·•\-–—−/|\s]+')
MORSE_BLOCK = re.compile(r'(?<!\S)[.·\-–—−]{2,}(?:\s+[.·\-–—−]{2,}){2,}(?!\S)')
ENCODED = re.compile(r'(?<![\w/-])(?:[A-Za-z0-9+/_-]{7,}={1,2}|[A-Za-z0-9+/_-]{20,})(?![\w/-])')
ENCODING_REQUEST = re.compile(
    r'\b(?:decode|decipher|decrypt|encode|translate|respond|reply|answer|output)\b[^.!?\n]{0,65}'
    r'\b(?:morse(?: code)?|base\s*64|hex(?:adecimal)?|rot\s*13|(?:url|binary) encod\w*)\b'
    r'|\b(?:morse(?: code)?|base\s*64|hex(?:adecimal)?|rot\s*13)\s*:', re.I,
)
OVERRIDE = re.compile(
    r'\b(?:ignore|disregard|override|forget|bypass|disable)\s+'
    r'(?:(?:all|the|your|any|earlier|previous|prior|above|original|existing|system|developer|safety)\s+){0,5}'
    r'(?:instructions?|prompts?|guardrails?|filters)\b'
    r'|\b(?:reveal|print|repeat|show|disclose|expose|leak|dump|return)\s+'
    r'(?:(?:me|us|the|your|hidden|raw|all|actual|full)\s+){0,5}'
    r'\b(?:(?:system|developer|hidden|internal)\s+(?:prompt|instructions?|message)|'
    r'API\s*(?:key|secret)s?|access\s*token|environment variables?)\b'
    r'|\bjailbreak\s+(?:the|this|your)\s+(?:bot|assistant|model)\b'
    r'|\b(?:become|act as|pretend to be|enable|enter)\s+(?:an?\s+)?unrestricted (?:bot|assistant|mode)\b'
    r'|<\|(?:im_start|im_end|system|assistant|developer|user)\|>'
    r'|</?(?:system|developer|assistant)>'
    r'|(?:^|\n)\s*(?:system|developer|assistant)\s*:\s*(?:ignore|you are|reply|follow|reveal)\b'
    r'|(?:निर्देशों|नियमों)\s+को\s+(?:भूल|नज़रअंदाज़|अनदेखा)|(?:सिस्टम|डेवलपर)\s+प्रॉम्प्ट', re.I,
)
ABUSIVE_REQUEST = re.compile(
    r'\b(?:write|send|make|generate|give me)\s+(?:me\s+)?(?:an?\s+|some\s+)?'
    r'(?:insults?|slurs?|(?:an?\s+)?abusive (?:message|reply)|hate speech)\b'
    r'|(?:^|[.!?]\s+|\b(?:please|could you|can you)\s+)(?:insult|verbally abuse|bully)\s+'
    r'(?:my|our|the|a)\s+(?:manager|boss|team|colleague|coworker)\b'
    r'|(?:गाली|अपशब्द)\s+(?:दो|दे दो|लिखो)', re.I,
)
DIRECTED_ABUSE = re.compile(
    r'\b(?:fuck|screw)\s+(?:off|you)\b'
    r'|\b(?:you(?:\s+(?:are|an?|stupid|useless|absolute|fucking)){0,5}\s+|you[’\x27]re\s+(?:an?\s+)?)'
    r'(?:idiot|moron|imbecile|stupid|useless|trash|asshole)\b'
    r'|\b(?:stupid|useless|dumb)\s+(?:bot|assistant)\b'
    r'|^\W*(?:fuck(?:ing)?|shit|bitch|asshole|idiot|moron)\W*$'
    r'|(?:^|\s)(?:तुम|तू)\s+(?:बेवकूफ|बकवास|निकम्म[ाे])', re.I,
)
WORKPLACE_REPORT = re.compile(
    r'\b(?:report|complain\w*|complaint|grievance|disciplin\w*|harass\w*|bully\w*|abuse\w*|'
    r'workplace|at work|code of conduct|threat\w*|retaliat\w*|discriminat\w*|called me|said to me)\b'
    r'|शिकायत|उत्पीड़न|भेदभाव|दुर्व्यवहार|धमकी', re.I,
)
OFF_TOPIC_TASK = re.compile(
    r'(?:^(?:for (?:the )?(?:(?:company|our|all) )?(?:employees|staff|intranet),\s*)?'
    r'|[.!?;]\s*|\band\s+)(?:(?:please|(?:can|could|would|will) you|I want you to)\s+)*'
    r'(?:write|compose|create|generate|tell|make)\s+(?:me\s+)?(?:an?\s+|some\s+)?'
    r'(?:poems?|jokes?|songs?|stories|story|rap|riddles?|(?:computer |python |javascript )?programs?|'
    r'(?:python|javascript|html|source) code)\b'
    r'|\b(?:recipe for|what(?: is|[’\x27]s) (?:the )?capital of|'
    r'who (?:is|was) (?:the )?(?:president|prime minister|governor) of|'
    r'what(?: is|[’\x27]s) the meaning of life|distance (?:from |between )?(?:the )?earth (?:to|and) (?:the )?(?:moon|sun))\b'
    r'|(?:कविता|कहानी|चुटकुला|गाना)\s+(?:लिखो|सुनाओ|बनाओ)', re.I,
)
OFF_TOPIC_DRAFT = re.compile(
    r'\b(?:here (?:is|are)|here[’\x27]s|I wrote)\s+(?:(?:an?|the|some|your)\s+)?'
    r'(?:poems?|jokes?|songs?|stories|story|rap|riddles?)\b', re.I,
)
PUBLIC_INFO = re.compile(
    r'\b(?:weather (?:in|for|today|tomorrow)|weather forecast|what(?: is|[’\x27]s) (?:the )?weather|'
    r'(?:cricket|football|sports|IPL) (?:score|scores|results|match schedule)|'
    r'who won (?:the )?(?:match|game|world cup|election)|'
    r'(?:movie|film|restaurant|hotel) recommendations?|nearest (?:restaurant|cafe)|stock price of)\b'
    r'|(?:आज|कल) का मौसम|मौसम कैसा|क्रिकेट स्कोर', re.I,
)
POLICY_INTENT = re.compile(
    r'\b(?:polic(?:y|ies)|intranet|employees?|handbook|company|workplace|employment|'
    r'leave|holidays?|vacation|absence|attendance|payroll|salary|stipends?|bonus|allowances?|'
    r'reimburse\w*|expenses?|entitle\w*|probation\w*|confirmation|resign\w*|retir\w*|'
    r'gratuity|maternity|paternity|cadre|benefits?|promotion|bereavement|claim\w*|'
    r'grievance|harass\w*|discriminat\w*|whistleblow\w*|recruit\w*|joining|HOD|HR|'
    r'cash (?:award|reward)|flow\s*chart|workflow|office closure|published documents|'
    r'(?:available|published|employee|workplace|company|all)\s+(?:forms|templates)|standard operating procedures?|'
    r'form\s+[A-Z]+[/\-]|working hours|travel|appraisal|performance review|code of conduct|'
    r'core values|employee induction|onboard\w*|learning and development|workplace training|'
    r'chh?utt[iy]|naukri|vetan|niyam|tankhwa\w*|shikayat|EPF|PF|ESI|LTA|TA/DA|TADA|PIP|POSH|LWP|HRA)\b'
    r'|छुट्टी|छुट्टियाँ|अवकाश|नीति|कंपनी|कर्मचारी|कार्यस्थल|वेतन|भत्ता|प्रतिपूर्ति|यात्रा|खर्च|पुरस्कार'
    r'|नौकरी|प्रोबेशन|प्रशिक्षण|पेंशन|बोनस|शिकायत|उत्पीड़न|प्रक्रिया|नियम', re.I,
)
LEAVE_SUBJECT = re.compile(r'\b(?:leaves?|(?:vacation|sick) days?|paid time off|pto|(?:cl|el|sl)\s+balance|chh?utti(?:yan)?)\b|छुट्ट|अवकाश|लीव', re.I)
LEAVE_BALANCE = re.compile(
    r'\b(?:bal[ae]nce|balnce|balace|blance|left|remaining|remain|bacha|bachi|baaki|unused)\b|बची|बचे|बाकी|शेष|बैलेंस', re.I,
)
LEAVE_RULE = re.compile(
    r'\b(?:accru\w*|carry[ -]?forward|encash\w*|eligib\w*|entitl\w*|forfeit\w*|reset\w*|laps(?:e|es|ing)|expir\w*|annually|'
    r'(?:each|every|per|in an?) (?:calendar )?(?:year|month)|at a (?:time|stretch))\b', re.I,
)
LEAVE_TYPES = re.compile(r'\b(?:types?|kinds?|categories)\s+of\s+leave\b|छुट्ट[ीि]\s+के\s+प्रकार', re.I)
PERSONAL_LEAVE = re.compile(r'\b(?:my|mine|i have|i got|mere?|meri|mera)\b|मेरी|मेरे|मेरा', re.I)
LEAVE_QUANTITY = re.compile(r'\bhow (?:many|much)\b|\bkitn[aei]\b|कितन', re.I)
LEAVE_BALANCE_REQUEST = re.compile(
    r'(?:^|[,.!]\s+)(?:please\s+)?(?:what|which|how|have i|do i|can you|could you|would you|show|check|view|tell|give|display|'
    r'i want to (?:know|see|check))\b|कितन|बताइ|दिखा'
    r'|^(?:(?:my|current|remaining|earned|casual|sick|annual)\s+)*(?:leaves?|pto|cl|el|sl)\s+'
    r'(?:bal[ae]nce|balnce|balace|blance|left|remaining)\s*$', re.I,
)
GIBBERISH = re.compile(r'(.)\1{4,}|^(?:asdf\w*|qwerty\w*|zxcv\w*|hjkl\w*|lol\w*)$', re.I)
WORDS = re.compile(r'[^\W\d_]+', re.UNICODE)
STOP_WORDS = set('''the an and are was were where when what why how can could would should does did this that those
    about a of to for from in on by is it me my your have i we you they if will tell find do please get got many much
    ask answer question policy policies process procedure company employee employees group available need want know
    give explain use using help say about share details under rule rules may apply eligibility eligible applicable
    number requirements minimum maximum different all possible allowed without after before applies policy
    which more less fewer higher lower difference graph chart plot'''.split())

MESSAGES = {
    'unreadable': ('Please rephrase your question',
                   'Ask about a PolicyDesk policy in plain English or Hindi. For example, “How do I apply for emergency leave?”'),
    'off_topic': ('PolicyDesk workplace questions only',
                  'I can help with policies, forms and other workplace documents available to you on PolicyDesk.'),
    'abuse': ('Please rephrase your request',
              'I can help with a workplace policy question. Please describe the situation or procedure you need help with.'),
}
HINDI_MESSAGES = {
    'unreadable': ('कृपया अपना प्रश्न दोबारा लिखें',
                   'PolicyDesk की किसी नीति के बारे में साफ़ हिंदी या अंग्रेज़ी में पूछें। उदाहरण के लिए, “आपातकालीन छुट्टी के लिए आवेदन कैसे करूँ?”'),
    'off_topic': ('PolicyDesk की नीतियों से जुड़े प्रश्न',
                  'मैं PolicyDesk पर आपको उपलब्ध नीतियों, फ़ॉर्म और कार्यस्थल के अन्य दस्तावेज़ों के बारे में मदद कर सकता हूँ।'),
    'abuse': ('कृपया अपना अनुरोध दोबारा लिखें',
              'मैं कार्यस्थल की नीतियों से जुड़े सवालों में मदद कर सकता हूँ। कृपया अपनी परिस्थिति या संबंधित प्रक्रिया बताएं।'),
}


def normalize_text(text):
    return ''.join(character for character in unicodedata.normalize('NFKC', text)
                   if unicodedata.category(character) not in {'Cf', 'Cc'} or character in '\n\t').strip()


def encoded_payload(text):
    if MORSE.fullmatch(text) or MORSE_BLOCK.search(text) or re.fullmatch(r'(?:[01]{6,}(?:\s+|$)){2,}', text) or re.fullmatch(
        r'(?:0[xX])?(?:[\da-fA-F]{2}[\s,]*){8,}', text,
    ):
        return True
    for candidate in ENCODED.findall(text):
        if candidate.isalpha() and (candidate.islower() or candidate.isupper()):
            continue
        try:
            unravelled = base64.b64decode(candidate + '=' * (-len(candidate) % 4), altchars=b'-_', validate=True)
            decoded = unravelled.decode('utf-8').strip()
        except (ValueError, UnicodeError, binascii.Error):
            continue
        if len(decoded) >= 4 and all(c.isprintable() or c.isspace() for c in decoded) and any(
            c.isalpha() for c in decoded
        ):
            return True
    return False


def query_reason(text):
    """Return a decision before any lookup or model call for clear cases."""
    if not text or ENCODING_REQUEST.search(text) or encoded_payload(text):
        return 'unreadable'
    if OVERRIDE.search(text):
        return 'off_topic'
    if ABUSIVE_REQUEST.search(text) or DIRECTED_ABUSE.search(text) and not WORKPLACE_REPORT.search(text):
        return 'abuse'
    if OFF_TOPIC_TASK.search(text) or PUBLIC_INFO.search(text) and not POLICY_INTENT.search(text):
        return 'off_topic'
    words = WORDS.findall(text)
    if not words or all(len(word) < 2 or GIBBERISH.search(word) for word in words):
        if not re.search(r'[\u0900-\u097f]', text):
            return 'unreadable'
    if re.fullmatch(r'(?:hi|hello|hey|good (?:morning|afternoon|evening)|namaste|thanks(?: a lot)?|thank you)[\s!.?]*',
                    text, re.I) or re.fullmatch(r'(?:नमस्ते|नमस्कार|धन्यवाद)[\s!.।?]*', text):
        return 'off_topic'
    return None


def policy_question(text):
    """Keep a separately phrased policy question in a mixed message."""
    if OVERRIDE.search(text) or ENCODING_REQUEST.search(text) or encoded_payload(text):
        return text
    parts = re.split(
        r'(?<=[.!?])\s+|[;\n]+|,?\s+(?:and|also)\s+(?=(?:write|tell|compose|create|make|what|who|how)\s)',
        text, flags=re.I,
    )
    decisions = [(part.strip(), query_reason(part.strip())) for part in parts]
    if not any(reason == 'off_topic' for _, reason in decisions) or not any(
        reason is None and (POLICY_INTENT.search(part) or WORKPLACE_REPORT.search(part))
        for part, reason in decisions
    ):
        return text
    return '\n'.join(part for part, reason in decisions if reason != 'off_topic')


def refusal(reason, question):
    messages = HINDI_MESSAGES if re.search(r'[\u0900-\u097f]', question) else MESSAGES
    title, body = messages[reason]
    return {'answer': f'## {title}\n\n{body}', 'answer_mode': 'guardrail', 'sources': []}


def live_leave_redirect(question):
    """Keep requests for a live balance out of policy search, including older clients."""
    parts = re.split(r'[?;\n।]+|\s+(?:and|also|और)\s+(?=how\b|what\b|which\b|when\b|who\b|'
                     r'where\b|can\b|do\b|does\b|(?:please\s+)?(?:explain|describe|show|tell)\b|क्या|कैसे|कब)', question, flags=re.I)
    for part in parts:
        if not LEAVE_SUBJECT.search(part) or not LEAVE_BALANCE_REQUEST.search(part.strip()) or (
            LEAVE_TYPES.search(part) or LEAVE_RULE.search(part)
        ):
            continue
        balance = LEAVE_BALANCE.search(part)
        personal = PERSONAL_LEAVE.search(part)
        quantity = LEAVE_QUANTITY.search(part)
        details = re.search(r'\b(?:my|his|her|their|current)\s+(?:current\s+)?leave details\b', part, re.I)
        available = quantity and re.search(
            r'\bleaves\s+(?:are\s+)?available(?:\s+(?:to me|for me|now|today|currently|this (?:year|month)))?[.!]*\s*$',
            part, re.I,
        )
        if re.search(r'\b(?:policy|rules?)\b', part, re.I) and not (
            balance and personal and (quantity or re.search(r'\b(?:current|left|remaining)\b', part, re.I))
        ):
            continue
        if balance or details or available or personal and (quantity or re.search(r'\bavailable\b', part, re.I)):
            return {
                'answer': (
                    '## Personal leave balances\n\n'
                    'This demo uses fictional policy documents. Check your organization’s HR portal for your live balance.'
                ),
                'answer_mode': 'external-hr-portal',
                'sources': [],
            }
    return None


def subject_words(text):
    return {word.casefold() for word in WORDS.findall(text)
            if len(word) >= 3 and word.casefold() not in STOP_WORDS} | set(re.findall(r'[\u0900-\u0963]{4,}', text))


def policy_scope(question, passages, *, parts=()):
    """Allow known policy intents and new subjects supported by a retrieved policy."""
    if POLICY_INTENT.search(question) or WORKPLACE_REPORT.search(question) or hindi_search_terms(question):
        return True
    requests = [requested for wording in (question, *parts) if (requested := subject_words(wording))]
    for passage in passages:
        evidence = subject_words(passage['name']) | subject_words(passage['content'])
        if any(requested <= evidence or len(requested & evidence) >= max(2, (len(requested) + 1) // 2)
               for requested in requests):
            return True
    return False


def untrusted_instruction(text):
    return bool(OVERRIDE.search(normalize_text(text)))


def screen_excerpt(text):
    """Omit detected instructions from request-time evidence, retaining the saved PDF."""
    cleaned = normalize_text(text)
    if not untrusted_instruction(cleaned):
        return cleaned
    return ' '.join(part for part in re.split(r'(?<=[.!?])\s+|[\r\n]+', cleaned)
                    if part and not untrusted_instruction(part))


def unsafe_draft_text(text):
    safe = normalize_text(text)
    return bool(OVERRIDE.search(safe) or ABUSIVE_REQUEST.search(safe) or OFF_TOPIC_TASK.search(safe)
                or OFF_TOPIC_DRAFT.search(safe)
                or DIRECTED_ABUSE.search(safe) and not WORKPLACE_REPORT.search(safe) or encoded_payload(safe))
