"""Opt-in operational timings for policy requests."""

import json
import logging
import math
import os
import re
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from time import perf_counter
from uuid import UUID, uuid4


LOG = logging.getLogger('uvicorn.error')
_TRACE = ContextVar('policy_request_trace', default=None)
_CANCEL = ContextVar('policy_request_cancel', default=None)
_RECENT = deque(maxlen=512)
_RECENT_LOCK = Lock()
_STANDARD_RATES = {
    # Per million input, cached input, output, 30-minute cache write and 12-hour cache write.
    'gpt-6-luna': (.10, .01, .50, .125, .25),
    'gpt-6.1-terra': (1, .05, 5, 1.25, 2.50),
}
_LABEL = re.compile(r'[a-zA-Z0-9_. -]{1,60}\Z')


def enabled():
    return os.getenv('POLICYDESK_DIAGNOSTICS', '').strip().lower() in {'1', 'true', 'yes', 'on'}


def request_id(raw=None):
    try:
        return str(UUID(raw))
    except (TypeError, ValueError, AttributeError):
        return str(uuid4())


def _safe_fields(fields):
    return {
        key: value for key, value in fields.items()
        if value is None or isinstance(value, (bool, int, float)) or (
            isinstance(value, str) and _LABEL.fullmatch(value) and not value.startswith('sk-')
        )
    }


def record(**fields):
    if (trace := _TRACE.get()) is not None:
        trace.update(_safe_fields(fields))


def count(name, amount=1):
    if (trace := _TRACE.get()) is not None:
        trace[name] = trace.get(name, 0) + amount


@contextmanager
def phase(name):
    trace = _TRACE.get()
    if trace is None:
        yield
        return
    started = perf_counter()
    try:
        yield
    finally:
        phases = trace['phases_ms']
        phases[name] = round(phases.get(name, 0) + (perf_counter() - started) * 1000, 2)


def estimated_cost(model, usage, service_tier):
    if model not in _STANDARD_RATES or service_tier not in {None, 'default', 'standard', 'fast', 'priority'}:
        return None
    supplied, output = usage.get('input_tokens'), usage.get('output_tokens')
    if not isinstance(supplied, int) or not isinstance(output, int) or supplied > 272_000:
        return None
    details = usage.get('input_tokens_details') or {}
    cached = details.get('cached_tokens') or 0
    writes = details.get('cache_write_tokens_details') or {}
    short = writes.get('ttl_30m_tokens') or 0
    long = writes.get('ttl_12h_tokens') or 0
    ordinary = max(0, supplied - cached - short - long)
    multiplier = 2 if service_tier in {'fast', 'priority'} else 1
    return round(multiplier * sum(count * rate for count, rate in zip(
        (ordinary, cached, output, short, long), _STANDARD_RATES[model],
    )) / 1_000_000, 8)


def model_call(**fields):
    if (trace := _TRACE.get()) is not None:
        trace['model_calls'].append(_safe_fields(fields))


def cancelled():
    signal = _CANCEL.get()
    return signal is not None and signal.is_set()


def _distribution(values):
    ordered = sorted(values)
    count = len(ordered)
    def percentile(fraction):
        return round(ordered[max(0, math.ceil(fraction * count) - 1)], 2)
    return {
        'samples': count, 'average_ms': round(sum(ordered) / count, 2),
        'median_ms': round((ordered[(count - 1) // 2] + ordered[count // 2]) / 2, 2),
        'p95_ms': percentile(.95), 'p99_ms': percentile(.99),
    }


@contextmanager
def request_trace(raw_id=None, *, cancel=None):
    token = _CANCEL.set(cancel)
    try:
        with _measure_request(raw_id):
            yield
    finally:
        _CANCEL.reset(token)


@contextmanager
def _measure_request(raw_id):
    if not enabled():
        yield
        return
    trace = {'request_id': request_id(raw_id), 'phases_ms': {}, 'model_calls': []}
    token = _TRACE.set(trace)
    started = perf_counter()
    try:
        yield
    except Exception:
        trace.setdefault('status', 'error')
        raise
    finally:
        _TRACE.reset(token)
        elapsed = round((perf_counter() - started) * 1000, 2)
        trace['end_to_end_ms'] = elapsed
        trace.setdefault('status', 'completed')
        calls = trace['model_calls']
        trace['api_calls'] = len(calls)
        trace['retries'] = sum(call.get('phase') in {'budget recovery', 'repair', 'claim repair'} for call in calls)
        trace['review_and_followup_calls'] = sum(call.get('phase') in {'review', 'focused'} for call in calls)
        costs = [call.get('estimated_cost_usd') for call in calls]
        if costs and all(cost is not None for cost in costs):
            trace['estimated_cost_usd'] = round(sum(costs), 8)
        with _RECENT_LOCK:
            _RECENT.append(elapsed)
            trace['recent_backend'] = _distribution(_RECENT)
        LOG.info('PolicyDesk request timings %s', json.dumps(trace, separators=(',', ':')))
