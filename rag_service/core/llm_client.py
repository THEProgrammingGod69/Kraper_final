"""
Cloud LLM Client

Thin wrapper over the OpenAI-compatible chat API. Provider, base URL, key and
model all come from config.settings, so every caller talks to the same endpoint.

Every call has a hard wall-clock deadline (LLM_DEADLINE). The HTTP read timeout
alone is not enough: it restarts on every byte received, and FastRouter keeps a
stalled request alive by trickling bytes while its upstream is stuck, which
left /expand and section generation hanging for good (seen in production).
"""

import logging
import threading
import time
from dataclasses import dataclass
from typing import Optional

import openai
from openai import OpenAI
from tenacity import Retrying, before_sleep_log, retry_if_exception, stop_after_attempt, wait_exponential

from config.settings import settings
from core.throttle import Throttle

logger = logging.getLogger(__name__)

LLM_ATTEMPTS = 3
# openai.Timeout, not httpx.Timeout: the SDK's own HTTP client rejects the latter.
# The read value is per read (between bytes), not per request: see LLM_DEADLINE.
LLM_TIMEOUT = openai.Timeout(60.0, connect=10.0)
# Seconds one attempt may take from send to complete answer, whatever the
# server does meanwhile. Llama 3.1 8B answers a 1-3k token request in 2-15 s.
LLM_DEADLINE = 75.0

# FastRouter rejects requests that START at the same instant with HTTP 400
# "Operation not allowed" (measured: 4 simultaneous starts -> 4/24 rejected;
# the same 4 workers with starts 0.3s apart -> 0/24). Being a 400 it is not
# retried, so instead request starts are spaced out process-wide. Calls still
# overlap; only their start times are staggered.
MIN_START_INTERVAL = 0.3
_start_gate = Throttle(MIN_START_INTERVAL)

# Attempts abandoned at their deadline whose HTTP call is still open. They end
# when the provider closes the connection; counted so a leak shows in the log.
_abandoned = 0
_abandoned_lock = threading.Lock()


class LLMTransientError(Exception):
    """A failure worth retrying that the SDK does not classify itself."""


class LLMDeadlineExceeded(LLMTransientError):
    """An attempt produced no complete answer within its deadline."""


def is_retryable(exc):
    """
    Transient failures only: deadline, timeouts / dropped connections (no
    response at all), 429 and 5xx. Any other 4xx is a bad request and fails
    immediately.
    """
    if isinstance(exc, (LLMTransientError, openai.APIConnectionError)):  # includes APITimeoutError
        return True
    if isinstance(exc, openai.APIStatusError):
        return exc.status_code == 429 or exc.status_code >= 500
    return False


def _with_deadline(fn, deadline):
    """Run fn() on a daemon thread; raise LLMDeadlineExceeded if it is not done in time."""
    global _abandoned
    box = {}
    finished = threading.Event()

    def target():
        try:
            box['value'] = fn()
        except BaseException as e:  # noqa: BLE001 - re-raised in the caller's thread
            box['error'] = e
        finally:
            finished.set()
            if box.get('abandoned'):
                with _abandoned_lock:
                    _abandoned -= 1

    threading.Thread(target=target, name='llm-call', daemon=True).start()
    if not finished.wait(deadline):
        box['abandoned'] = True
        with _abandoned_lock:
            _abandoned += 1
            open_now = _abandoned
        raise LLMDeadlineExceeded(f'no complete answer within {deadline:.0f}s ({open_now} stalled call(s) still open)')
    if 'error' in box:
        raise box['error']
    return box['value']


@dataclass(frozen=True)
class LLMResult:
    text: str
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    model: Optional[str] = None


class CloudLLMClient:
    """
    Abstraction layer for one OpenAI-compatible LLM endpoint. Model I (the
    generator), Model II (the de-plagiarizer's rewriter) and Model III (the
    figure and table designer) are three instances.
    """

    def __init__(self, provider=None, model_name=None, api_key=None, base_url=None, role='generator',
                 fallback_model=None):
        self.provider = provider or settings.LLM_PROVIDER
        self.model_name = model_name or settings.MODEL_NAME
        self.base_url = base_url or settings.llm_base_url
        self.role = role
        # Tried once, after every attempt on the main model failed transiently.
        self.fallback_model = fallback_model if fallback_model and fallback_model != self.model_name else None
        # The SDK's own retries are off: the loop in complete() is the single
        # retry policy, otherwise the two would multiply (3 x 3 attempts).
        self.client = OpenAI(
            api_key=api_key or settings.llm_api_key,
            base_url=self.base_url,
            max_retries=0,
            timeout=LLM_TIMEOUT,
        )

        logger.info("LLM client (%s) initialized: %s (%s) at %s%s", role, self.provider, self.model_name,
                    self.base_url, f", fallback {self.fallback_model}" if self.fallback_model else '')

    def generate(self, system_prompt, user_prompt, max_tokens=1000, temperature=0.3, **limits):
        """Generate text using the configured LLM. Returns just the text; see complete()."""
        return self.complete(system_prompt, user_prompt, max_tokens, temperature, **limits).text

    def complete(self, system_prompt, user_prompt, max_tokens=1000, temperature=0.3,
                 deadline=LLM_DEADLINE, attempts=LLM_ATTEMPTS):
        """
        Generate text using the configured LLM, with token usage.

        Each attempt is cut off after `deadline` seconds; transient failures are
        retried up to `attempts` times with backoff, then the fallback model (if
        configured) gets one try.

        Returns:
            LLMResult: generated text plus prompt/completion token counts
                (None when the provider does not report usage)
        """
        try:
            return self._retrying(self.model_name, system_prompt, user_prompt, max_tokens, temperature,
                                  deadline, attempts)
        except Exception as e:
            if self.fallback_model and is_retryable(e):
                logger.warning("%s failed on %s (%s); trying fallback model %s",
                               self.role, self.model_name, e, self.fallback_model)
                try:
                    return self._retrying(self.fallback_model, system_prompt, user_prompt, max_tokens,
                                          temperature, deadline, 1)
                except Exception as e2:
                    e = e2
            logger.error("LLM API error from %s: %s", self.provider, e)
            raise Exception(f"Failed to generate text from {self.provider}: {str(e)}") from e

    def _retrying(self, model, system_prompt, user_prompt, max_tokens, temperature, deadline, attempts):
        for attempt in Retrying(
            stop=stop_after_attempt(attempts),
            wait=wait_exponential(multiplier=1, min=1, max=8),
            retry=retry_if_exception(is_retryable),
            before_sleep=before_sleep_log(logger, logging.WARNING),
            reraise=True,
        ):
            with attempt:
                return self._once(model, system_prompt, user_prompt, max_tokens, temperature, deadline)

    def _once(self, model, system_prompt, user_prompt, max_tokens, temperature, deadline):
        _start_gate.wait()
        logger.info("Calling %s: model=%s max_tokens=%s temperature=%s", self.provider, model, max_tokens, temperature)

        response = _with_deadline(lambda: self.client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            max_tokens=max_tokens,
            temperature=temperature,
            top_p=0.9,
            frequency_penalty=0.0,
            presence_penalty=0.0
        ), deadline)

        if not response.choices:
            raise LLMTransientError('empty response (no choices)')
        generated_text = response.choices[0].message.content or ''

        usage = getattr(response, 'usage', None)
        if usage:
            logger.info(
                "Tokens used: total=%s prompt=%s completion=%s",
                usage.total_tokens,
                usage.prompt_tokens,
                usage.completion_tokens,
            )

        return LLMResult(
            text=generated_text,
            prompt_tokens=getattr(usage, 'prompt_tokens', None),
            completion_tokens=getattr(usage, 'completion_tokens', None),
            model=model,
        )

    def probe(self, model=None):
        """
        Prove the endpoint, key and model work with one single-token request.
        No retries, never raises. Returns {provider, model, ok, error, ms}.
        """
        model = model or self.model_name
        started = time.monotonic()
        out = {'provider': self.provider, 'model': model}
        try:
            _start_gate.wait()
            _with_deadline(lambda: self.client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": "Reply with OK."}],
                max_tokens=1,
                temperature=0,
            ), 30.0)
            out.update(ok=True, error=None)
        except openai.APIStatusError as e:
            out.update(ok=False, error=f'HTTP {e.status_code}: {e.message}')
        except Exception as e:
            out.update(ok=False, error=f'{type(e).__name__}: {e}')
        if out['error']:
            # Provider error bodies sometimes echo the key back; never log it.
            key = self.client.api_key or ''
            out['error'] = (out['error'].replace(key, '***') if key else out['error'])[:300]
        out['ms'] = int((time.monotonic() - started) * 1000)
        return out

    def get_provider_info(self):
        """
        Returns information about the current configuration
        """
        return {
            'provider': self.provider,
            'model': self.model_name,
            'base_url': self.base_url,
            'role': self.role,
            'fallback_model': self.fallback_model,
        }


_llm_client_instance = None
_rewriter_instance = None
_figure_instance = None
_instances_lock = threading.Lock()


def get_llm_client():
    """Model I: the generator (singleton)."""
    global _llm_client_instance
    with _instances_lock:
        if _llm_client_instance is None:
            if settings.LLM_PROVIDER == 'mock':
                from core.mock_llm import MockLLMClient
                _llm_client_instance = MockLLMClient(role='generator')
            else:
                _llm_client_instance = CloudLLMClient(role='generator', fallback_model=settings.LLM_FALLBACK_MODEL)
        return _llm_client_instance


def get_rewriter_client():
    """
    Model II's rewriter (singleton). A separate client object; it shares the
    process-wide start gate, so one provider's rate limit is respected.
    """
    global _rewriter_instance
    with _instances_lock:
        if _rewriter_instance is None:
            provider, model = settings.deplag_provider, settings.deplag_model
            if provider == 'mock':
                from core.mock_llm import MockLLMClient
                _rewriter_instance = MockLLMClient(role='rewriter')
            else:
                fallback = settings.LLM_FALLBACK_MODEL if provider == settings.LLM_PROVIDER else None
                _rewriter_instance = CloudLLMClient(
                    provider=provider, model_name=model, api_key=settings.deplag_api_key,
                    base_url=settings.deplag_base_url, role='rewriter', fallback_model=fallback,
                )
        return _rewriter_instance


def get_figure_client():
    """Model III: the figure and table designer (singleton)."""
    global _figure_instance
    with _instances_lock:
        if _figure_instance is None:
            provider = settings.figure_provider
            if provider == 'mock':
                from core.mock_llm import MockLLMClient
                _figure_instance = MockLLMClient(role='figures')
            else:
                fallback = settings.LLM_FALLBACK_MODEL if provider == settings.LLM_PROVIDER else None
                _figure_instance = CloudLLMClient(
                    provider=provider, model_name=settings.figure_model, api_key=settings.figure_api_key,
                    base_url=settings.figure_base_url, role='figures', fallback_model=fallback,
                )
        return _figure_instance
