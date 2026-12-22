"""Keep the original Hindi question and add English anchors for the PDF search."""

import re


DEVANAGARI = re.compile(r'[\u0900-\u097f]')
HINDI_SEARCH = (
    (r'आपातकालीन|आपात स्थिति|इमरजेंसी|पारिवारिक आपात', ('emergency', 'unplanned')),
    (r'छुट्ट[ीि]|छुट्टियाँ|अवकाश|लीव', ('leave',)),
    (r'अर्जित (?:छुट्टी|अवकाश)|अर्न्ड लीव', ('earned', 'leave')),
    (r'कै(?:ज़|ज|ज़)ुअल लीव|आकस्मिक छुट्टी|आकस्मिक अवकाश', ('casual', 'leave')),
    (r'शोक|मृत्यु|निधन', ('bereavement', 'leave')),
    (r'मातृत्व|प्रसूति|मैटरनिटी', ('maternity', 'leave')),
    (r'पितृत्व|पैटरनिटी', ('paternity', 'leave')),
    (r'यात्रा|ट्रैवल|बिजनेस ट्रिप|दौरा', ('travel', 'tour')),
    (r'प्रतिपूर्ति|र[ीि]इ[एि]?म?बर्स|रीइम्बर्स|रिइम्बर्स|पैसे वापस|खर्च', ('reimbursement', 'expenses')),
    (r'प्रोबेशन|परिवीक्षा|पुष्टिकरण|कन्फर्मेशन|स्थायी नियुक्ति', ('probation', 'confirmation')),
    (r'वेतन|तनख्वाह|सैलरी', ('salary', 'payroll')),
    (r'अग्रिम|एडवांस', ('advance',)),
    (r'बच्च[ेोंा]|वार्ड|संतान', ('children', 'child')),
    (r'पुरस्कार|इनाम|नकद पुरस्कार|रिवॉर्ड|नगद', ('cash', 'reward')),
    (r'अंक|अंकों|मार्क्स|प्रतिशत|स्कोर', ('marks', 'score')),
    (r'बोर्ड परीक्षा|कक्षा|क्लास|इम्तिहान', ('class', 'grade', 'exam')),
    (r'दूरस्थ शिक्षा|डिस्टेंस लर्निंग|पत्राचार|पत्राचार पाठ्यक्रम',
     ('distance', 'learning', 'course', 'education')),
    (r'कोर्स|पाठ्यक्रम|पढ़ाई', ('course', 'learning')),
    (r'मेडिकल|चिकित्सा|स्वास्थ्य बीमा|हेल्थ इंश्योरेंस', ('medical', 'health', 'insurance')),
    (r'शिकायत|उत्पीड़न|दुर्व्यवहार', ('harassment', 'complaint', 'report')),
    (r'इस्तीफा|इस्तीफ़ा|रेज़िग्नेशन|त्यागपत्र', ('resignation', 'separation')),
    (r'फोन|मोबाइल|हैंडसेट', ('mobile', 'handset')),
    (r'शटल|कंपनी बस|स्टाफ बस|ऑफिस बस', ('shuttle', 'bus', 'transport')),
    (r'पार्किंग|पार्क करने', ('parking', 'permit')),
    (r'बैज|पहचान पत्र|आईडी कार्ड', ('badge', 'identity', 'card')),
    (r'मंज़ूरी|मंजूरी|अनुमोदन|स्वीकृति|अप्रूवल', ('approval',)),
    (r'आवेदन|अप्लाई|भरना', ('application', 'apply')),
    (r'फ्लोचार्ट|फ़्लोचार्ट|प्रवाह चित्र', ('flowchart', 'steps')),
)
HINDI_ACTIONS = (
    (r'बुक(?:िंग)?|आरक्षण', ('book', 'booking', 'reserve', 'reservation', 'reservations')),
    (r'रद्द|कैंसल|निरस्त', ('cancel', 'cancelled', 'cancellation')),
    (r'कितने समय पहले|कितनी देर पहले|कब तक|समय सीमा|डेडलाइन',
     ('before', 'hours', 'days', 'deadline', 'notice')),
    (r'कैसे जमा|कैसे भेज|कहाँ जमा|सबमिट', ('submit', 'send', 'forward')),
    (r'दस्तावेज़|दस्तावेज|कागज़ात|प्रमाण पत्र|डॉक्यूमेंट', ('documents', 'form', 'certificate', 'proof')),
    (r'कितना मिलेगा|कितनी राशि|कितने पैसे', ('amount', 'limit', 'entitlement')),
)


def hindi_search_terms(question):
    if not DEVANAGARI.search(question):
        return []
    return [term for pattern, terms in HINDI_SEARCH if re.search(pattern, question) for term in terms]


def hindi_action_terms(question):
    if not DEVANAGARI.search(question):
        return []
    return [term for pattern, terms in HINDI_ACTIONS if re.search(pattern, question) for term in terms]
