"""Local BGE-M3 inference for PolicyDesk."""

import os
from functools import lru_cache
from threading import Lock

import numpy as np


REPOSITORY = 'onnx-community/bge-m3-ONNX'
REVISION = '25b9af8e87a38eb120cfe87125383677b9cd309e'
PROFILE = 'bge-m3-onnx-int8-' + REVISION[:7]
MODEL_FILE = 'onnx/model_int8.onnx'
TOKENIZER_FILE = 'tokenizer.json'
_LOAD_LOCK = Lock()


def embedding_profile():
    provider = os.getenv('POLICYDESK_EMBED_PROVIDER', 'offline').strip().lower()
    if provider == 'onnx':
        return PROFILE
    if provider == 'ollama':
        return 'ollama:' + os.getenv('EMBED_MODEL', 'bge-m3')
    return 'offline'


def prepare_assets():
    from huggingface_hub import hf_hub_download

    for name in (MODEL_FILE, TOKENIZER_FILE):
        hf_hub_download(REPOSITORY, name, revision=REVISION, token=False)


@lru_cache(maxsize=1)
def _load():
    import onnxruntime as ort
    from huggingface_hub import hf_hub_download
    from tokenizers import Tokenizer

    def cached(name):
        return hf_hub_download(REPOSITORY, name, revision=REVISION, local_files_only=True, token=False)

    tokenizer = Tokenizer.from_file(cached(TOKENIZER_FILE))
    tokenizer.enable_truncation(max_length=1024)
    tokenizer.enable_padding(pad_id=tokenizer.token_to_id('<pad>'), pad_token='<pad>')
    options = ort.SessionOptions()
    options.intra_op_num_threads = min(os.cpu_count() or 1, 4)
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(cached(MODEL_FILE), sess_options=options, providers=['CPUExecutionProvider'])
    return tokenizer, session


def preload_local_embeddings():
    # Run one short input so the first real question does not have to initialize inference.
    local_embeddings(['Employee policy and procedures'])


def local_embeddings(texts):
    with _LOAD_LOCK:
        tokenizer, session = _load()
    encoded = tokenizer.encode_batch(texts)
    inputs = {
        'input_ids': np.asarray([item.ids for item in encoded], dtype=np.int64),
        'attention_mask': np.asarray([item.attention_mask for item in encoded], dtype=np.int64),
        'token_type_ids': np.asarray([item.type_ids for item in encoded], dtype=np.int64),
    }
    output = session.run(None, {item.name: inputs[item.name] for item in session.get_inputs()})[0]
    if output.ndim == 3:
        output = output[:, 0]
    vectors = np.asarray(output, dtype=np.float32)
    if vectors.shape != (len(texts), 1024) or not np.isfinite(vectors).all():
        raise RuntimeError('Local BGE-M3 returned invalid embeddings.')
    return [row.tobytes() for row in vectors]
