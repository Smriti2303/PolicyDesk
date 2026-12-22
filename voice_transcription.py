"""Translate a short Hindi or English recording into an editable policy question."""

import logging
import os
import re
from functools import lru_cache
from io import BytesIO
from threading import Lock
from time import monotonic

_voice_lock = Lock()
LOG = logging.getLogger('uvicorn.error')
HINDI_MODEL = 'OpenVoiceOS/ai4bharat-indicconformer-hi-onnx'
HINDI_MODEL_REVISION = '8960b8611af5b8c375d442d52907360176410c8b'
HINDI_MODEL_FILES = ['config.json', 'model.int8.onnx', 'vocab.txt']
PREVIEW_MODEL = 'tiny'
HINDI_CARDINALS = dict(zip('''
    शून्य एक दो तीन चार पाँच छह सात आठ नौ
    दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस
    बीस इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस
    तीस इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस
    चालीस इकतालीस बयालीस तैंतालीस चवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास
    पचास इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ
    साठ इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर
    सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उन्नासी
    अस्सी इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी
    नब्बे इक्यानवे बानवे तिरानवे चौरानवे पंचानवे छियानवे सत्तानवे अट्ठानवे निन्यानवे सौ
'''.split(), range(101), strict=True))
HINDI_CARDINALS.update({'पांच': 5, 'छः': 6, 'चौंतिस': 34, 'बानबे': 92, 'पचानवे': 95})
SPOKEN_POLICY_TERMS = (
    (r'कै(?:श़?|ज|ज़|ज़)ुअल(?=\s+लीव)', 'कैज़ुअल'),
    (r'र[ीि][इएिी]+म?बर्समेंट', 'रिइम्बर्समेंट'),
    (r'डॉक्यूु+मेंट', 'डॉक्यूमेंट'),
)


@lru_cache(maxsize=1)
def _model():
    return _load_whisper(os.getenv('POLICYDESK_WHISPER_MODEL', 'small'))


def _load_whisper(name):
    from faster_whisper import WhisperModel

    return WhisperModel(name, device='cpu', compute_type='int8',
                        cpu_threads=min(4, os.cpu_count() or 1), local_files_only=True)


@lru_cache(maxsize=1)
def _preview_model():
    if os.getenv('POLICYDESK_WHISPER_MODEL', 'small') != PREVIEW_MODEL:
        try:
            return _load_whisper(PREVIEW_MODEL)
        except (OSError, RuntimeError):
            LOG.info('PolicyDesk is using the configured recognizer for interim speech')
    return _model()


def prepare_voice_models():
    from faster_whisper.utils import download_model
    from huggingface_hub import snapshot_download

    download_model(os.getenv('POLICYDESK_WHISPER_MODEL', 'small'))
    if os.getenv('POLICYDESK_WHISPER_MODEL', 'small') != PREVIEW_MODEL:
        try:
            download_model(PREVIEW_MODEL)
        except Exception as error:
            LOG.info('PolicyDesk could not cache the optional interim speech recognizer (%s)', type(error).__name__)
    snapshot_download(HINDI_MODEL, revision=HINDI_MODEL_REVISION, allow_patterns=HINDI_MODEL_FILES)


@lru_cache(maxsize=1)
def _hindi_model():
    import onnxruntime
    import onnx_asr
    from huggingface_hub import snapshot_download

    directory = snapshot_download(HINDI_MODEL, revision=HINDI_MODEL_REVISION,
                                  allow_patterns=HINDI_MODEL_FILES, local_files_only=True)
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 4
    return onnx_asr.load_model(HINDI_MODEL, path=directory, quantization='int8',
                               providers=['CPUExecutionProvider'], sess_options=options)


def _hindi_percentages(transcript):
    """Protect plain spoken percentages from translation errors."""
    def replace(match):
        value = match['value']
        previous = transcript[:match.start()].split()[-1:]
        if previous and (previous[0] in HINDI_CARDINALS or previous[0].isdecimal() or
                         previous[0] in {'साढ़े', 'सवा', 'पौने', 'दशमलव', 'हजार', 'हज़ार', 'लाख', 'करोड़'}):
            return match[0]
        if value in HINDI_CARDINALS:
            return f'{HINDI_CARDINALS[value]}%'
        return f'{value}%' if value.replace('.', '', 1).isdecimal() else match[0]

    return re.sub(r'(?<!\S)(?P<value>[^\s!?।,]+)\s+(?:प्रतिशत|फीसदी|फ़ीसदी|परसेंट)(?=\s|[।?!.,]|$)',
                  replace, transcript)


def warm_voice(language):
    """Load the recognizer while the employee is recording."""
    with _voice_lock:
        if language in (None, 'auto', 'en'):
            _preview_model()
        if language is None:
            _model()
        if language in (None, 'hi'):
            _hindi_model()


def transcribe_question(recording, *, language=None, partial=False):
    from faster_whisper.audio import decode_audio
    from faster_whisper.vad import get_speech_timestamps

    # Chrome sends a short recording. Cap decoded duration before running inference.
    started = monotonic()
    audio = decode_audio(BytesIO(recording))
    decoded = monotonic()
    if audio.size > 32 * 16000:
        raise ValueError('Record a question of 30 seconds or less.')
    if not audio.size:
        raise ValueError('No speech was captured. Record your question again.')
    spans = get_speech_timestamps(audio, min_silence_duration_ms=500, min_speech_duration_ms=170, speech_pad_ms=250)
    if not spans:
        raise ValueError('No speech was captured. Record your question again.')
    audio = audio[spans[0]['start']:spans[-1]['end']]
    question = ''
    with _voice_lock:
        if language is None:
            _, _, probabilities = _preview_model().detect_language(audio)
            language = next((code for code, _ in probabilities if code in {'hi', 'en'}), None)
        if language == 'hi':
            try:
                question = _hindi_model().recognize(audio, sample_rate=16000).strip()
            except (ImportError, OSError, RuntimeError):
                LOG.info('PolicyDesk Hindi recognizer unavailable, using multilingual Whisper')
        if not question:
            recognizer = _preview_model() if partial else _model()
            segments, _ = recognizer.transcribe(audio, task='transcribe', language=language, beam_size=1,
                                               vad_filter=False, without_timestamps=True,
                                               condition_on_previous_text=False)
            question = ' '.join(segment.text.strip() for segment in segments).strip()
    if question and re.search(r'[\u0900-\u097f]', question):
        for spelling, canonical in SPOKEN_POLICY_TERMS:
            question = re.sub(spelling, canonical, question)
        question = _hindi_percentages(question)
    if not question:
        raise ValueError('No speech was captured. Record your question again.')
    if len(question) > 1000:
        raise ValueError('Try asking a shorter question.')
    LOG.info('PolicyDesk voice timing in seconds: decode %.2f, recognition %.2f', decoded - started, monotonic() - decoded)
    return question
