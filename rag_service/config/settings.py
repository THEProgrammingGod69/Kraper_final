"""
Service configuration.

Every environment variable the service reads is declared here, validated once
at import time, and exposed as `settings`. If anything required is missing or
malformed the process logs a readable list of problems and exits, so a bad
deploy fails at boot instead of on the first request.
"""

import logging
import sys
from pathlib import Path
from typing import Annotated, Literal, Optional

from pydantic import Field, ValidationError, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

logger = logging.getLogger(__name__)

SERVICE_DIR = Path(__file__).resolve().parent.parent

# Base URLs for the OpenAI-compatible providers we support. FastRouter is the
# production provider; go.fastrouter.ai/api/v1 is the host that actually
# responds (api.fastrouter.io does not resolve, fastrouter.302.ai returns 404).
PROVIDER_BASE_URLS = {
    'fastrouter': 'https://go.fastrouter.ai/api/v1',
    'groq': 'https://api.groq.com/openai/v1',
    'openai': 'https://api.openai.com/v1',
    'openrouter': 'https://openrouter.ai/api/v1',
    'together': 'https://api.together.xyz/v1',
    'mock': 'mock://local',
}
DEFAULT_MODELS = {
    'fastrouter': 'meta-llama/llama-3.1-8b-instant',
    'groq': 'llama-3.1-8b-instant',
    'openai': 'gpt-4o-mini',
    'openrouter': 'meta-llama/llama-3.1-8b-instruct',
    'together': 'meta-llama/Meta-Llama-3.1-8B-Instruct-Turbo',
    'mock': 'kraper-mock-1',
}
Provider = Literal['fastrouter', 'groq', 'openai', 'openrouter', 'together', 'mock']


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=SERVICE_DIR / '.env',
        env_file_encoding='utf-8',
        extra='ignore',
        case_sensitive=True,
        # Render leaves optional dashboard variables as "": treat them as unset.
        env_ignore_empty=True,
    )

    # --- LLM ---
    # Model I: the generator. "mock" runs the whole app offline with templated
    # text (demo / tests); every other provider is an OpenAI-compatible API.
    LLM_PROVIDER: Provider = 'fastrouter'
    MODEL_NAME: Optional[str] = None
    FASTROUTER_API_KEY: Optional[str] = Field(default=None, validate_default=True)
    GROQ_API_KEY: Optional[str] = Field(default=None, validate_default=True)
    # Generic key for openai / openrouter / together (or any provider via LLM_BASE_URL).
    LLM_API_KEY: Optional[str] = None
    LLM_BASE_URL: Optional[str] = None
    # At boot, send one single-token request per model so a wrong key or model
    # id shows up in the deploy log and /health, not on the first paper.
    LLM_STARTUP_CHECK: bool = True
    # Optional second model id on the same provider, tried once when the main
    # model keeps timing out or returning 429/5xx (e.g. its upstream is down).
    LLM_FALLBACK_MODEL: Optional[str] = None

    # --- Model II: the de-plagiarizer (core/deplagiarizer.py) ---
    # Detection is the local originality checker (core/plagiarism.py); rewriting
    # is an LLM. By default the rewriter reuses Model I's provider and key, so a
    # single Llama key runs both stages. Point it at a different (ideally
    # larger) model for better rewrites, e.g. DEPLAG_PROVIDER=groq
    # DEPLAG_MODEL=llama-3.3-70b-versatile DEPLAG_API_KEY=...
    DEPLAG_PROVIDER: Optional[Provider] = None
    DEPLAG_MODEL: Optional[str] = None
    DEPLAG_API_KEY: Optional[str] = None
    DEPLAG_BASE_URL: Optional[str] = None
    # Run Model II automatically right after a paper is generated.
    AUTO_DEPLAGIARIZE: bool = True
    # Stop rewriting once the flagged share of the paper is at or below this (%).
    DEPLAG_TARGET_FLAGGED: float = Field(default=2.0, ge=0, le=100)
    # Detect -> rewrite -> re-check rounds.
    DEPLAG_MAX_ROUNDS: int = Field(default=2, ge=1, le=5)
    # Also rewrite paraphrases that ARE cited when they sit this close (cosine)
    # to the source; cited copies always get rewritten.
    DEPLAG_CITED_PARAPHRASE_SIMILARITY: float = Field(default=0.88, ge=0, le=1)

    # --- Model III: the figure and table designer (core/figures/) ---
    # Runs on its own thread alongside the section writers and plans the
    # paper's flowcharts and tables. Every FIGURE_* value falls back to Model I's.
    FIGURES_ENABLED: bool = True
    FIGURE_PROVIDER: Optional[Provider] = None
    FIGURE_MODEL: Optional[str] = None
    FIGURE_API_KEY: Optional[str] = None
    FIGURE_BASE_URL: Optional[str] = None

    # --- Supabase (optional) ---
    # Set both to store papers in Supabase and require sign-in. Leave them unset
    # and the service runs in guest mode: no sign-in, papers kept in a local JSON
    # store (data/local_store) keyed by an anonymous browser id.
    SUPABASE_URL: Optional[str] = None
    SUPABASE_SERVICE_ROLE_KEY: Optional[str] = None
    LOCAL_STORE_PATH: Path = Path('data/local_store')
    SUPABASE_JWT_ISSUER: Optional[str] = None
    # Only used if the project still signs with the legacy HS256 shared secret
    # (its JWKS endpoint then has no usable keys). See core/auth.py.
    SUPABASE_JWT_SECRET: Optional[str] = None

    # --- Citations ---
    # Contact address sent to OpenAlex and Crossref (User-Agent mailto) so lookups
    # go through their "polite" pools. Optional, but without it OpenAlex
    # throttles bursts with 429s.
    CONTACT_EMAIL: Optional[str] = None
    # OpenAlex API key (free, https://openalex.org). Without it every request
    # draws on a tiny daily budget shared by all users of the same IP.
    OPENALEX_API_KEY: Optional[str] = None

    # --- Retrieval ---
    FAISS_INDEX_PATH: Path = Path('data/faiss_index')
    PDF_DIRECTORY: Path = Path('data/pdfs')
    EMBEDDING_MODEL: str = 'sentence-transformers/all-MiniLM-L6-v2'
    # Where fastembed keeps the ONNX model. Inside the service dir (not /tmp) so a
    # copy downloaded at build time survives into the Render runtime.
    EMBEDDING_CACHE_DIR: Path = Path('data/fastembed_cache')
    TOP_K_RETRIEVAL: int = Field(default=5, ge=1, le=50)
    CHUNK_SIZE: int = Field(default=1000, ge=100)
    CHUNK_OVERLAP: int = Field(default=200, ge=0)

    # --- Plagiarism check ---
    # Paraphrase cross-encoder (ONNX via fastembed, CPU) that double-checks the
    # closest source sentences. 'none' turns it off: the check then relies on
    # embedding similarity + shared key terms only. See core/plagiarism.py.
    PLAGIARISM_CROSS_ENCODER: str = 'cross-encoder/quora-distilroberta-base'
    PLAGIARISM_CROSS_ENCODER_FILE: str = 'onnx/model_quint8_avx2.onnx'

    # --- Similarity check (sentence index, core/corpus_index.py) ---
    # Built by `python core/plagiarism.py build-index`; not committed.
    PLAGIARISM_INDEX_PATH: Path = Path('data/plagiarism_index')
    # A 6-gram found in this many distinct PDFs or more is a common phrase and
    # is ignored by the exact layer.
    PLAGIARISM_COMMON_DF: int = Field(default=5, ge=2)

    # --- HTTP ---
    CORS_ALLOWED_ORIGINS: Annotated[list[str], NoDecode] = [
        'http://localhost:3001',
        'http://127.0.0.1:3001',
    ]
    FLASK_ENV: Literal['development', 'production'] = 'development'
    FLASK_HOST: str = '0.0.0.0'
    FLASK_PORT: int = 5002

    @field_validator('FASTROUTER_API_KEY', 'GROQ_API_KEY')
    @classmethod
    def _key_for_selected_provider(cls, v: Optional[str], info: ValidationInfo) -> Optional[str]:
        # A field-level check (not model-level) so it is reported alongside any
        # other missing variables instead of only after they are fixed.
        provider = info.data.get('LLM_PROVIDER')
        if provider and info.field_name == f'{provider.upper()}_API_KEY' and not (v and v.strip()):
            raise ValueError(f'is required when LLM_PROVIDER={provider} (or set LLM_PROVIDER=mock for an offline demo)')
        return v.strip() if v else v

    @field_validator('SUPABASE_URL')
    @classmethod
    def _supabase_url_is_https(cls, v: Optional[str]) -> Optional[str]:
        if not v or not v.strip():
            return None
        v = v.strip().rstrip('/')
        if not v.startswith('https://'):
            raise ValueError('must start with https:// (e.g. https://<project-ref>.supabase.co)')
        if v.endswith('/rest/v1'):
            raise ValueError('use the project URL, without the /rest/v1 suffix')
        return v

    @field_validator('SUPABASE_SERVICE_ROLE_KEY')
    @classmethod
    def _service_key_not_blank(cls, v: Optional[str]) -> Optional[str]:
        return v.strip() if v and v.strip() else None

    @field_validator('CORS_ALLOWED_ORIGINS', mode='before')
    @classmethod
    def _split_origins(cls, v):
        if isinstance(v, str):
            v = v.split(',')
        origins = []
        for o in v:
            o = o.strip().rstrip('/')
            if not o:
                continue
            # Render's fromService gives a bare host; browsers send a full origin.
            if '://' not in o and o != '*':
                o = ('http://' if o.startswith(('localhost', '127.0.0.1')) else 'https://') + o
            origins.append(o)
        if '*' in origins:
            raise ValueError("'*' is not allowed; list the frontend origins explicitly")
        return origins

    @field_validator('FAISS_INDEX_PATH', 'PDF_DIRECTORY', 'EMBEDDING_CACHE_DIR', 'PLAGIARISM_INDEX_PATH',
                     'LOCAL_STORE_PATH')
    @classmethod
    def _resolve_against_service_dir(cls, v: Path) -> Path:
        # Relative paths are relative to rag_service/, not the current directory.
        return v if v.is_absolute() else SERVICE_DIR / v

    @model_validator(mode='after')
    def _fill_defaults(self):
        if self.LLM_PROVIDER in ('openai', 'openrouter', 'together') and not self.LLM_API_KEY:
            raise ValueError(f'LLM_API_KEY is required when LLM_PROVIDER={self.LLM_PROVIDER}')
        if not self.MODEL_NAME:
            self.MODEL_NAME = DEFAULT_MODELS[self.LLM_PROVIDER]
        if bool(self.SUPABASE_URL) != bool(self.SUPABASE_SERVICE_ROLE_KEY):
            raise ValueError('set both SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY, or neither (guest mode)')
        if self.SUPABASE_URL and not self.SUPABASE_JWT_ISSUER:
            self.SUPABASE_JWT_ISSUER = f'{self.SUPABASE_URL}/auth/v1'
        if self.CHUNK_OVERLAP >= self.CHUNK_SIZE:
            raise ValueError('CHUNK_OVERLAP must be smaller than CHUNK_SIZE')
        return self

    @property
    def supabase_jwks_url(self) -> str:
        return f'{self.SUPABASE_URL}/auth/v1/.well-known/jwks.json'

    @property
    def storage_mode(self) -> str:
        """'supabase' (sign-in required) or 'local' (guest mode, JSON store)."""
        return 'supabase' if self.SUPABASE_URL else 'local'

    def _key_for(self, provider: str) -> Optional[str]:
        if provider == 'mock':
            return 'mock'
        if provider in ('fastrouter', 'groq'):
            return getattr(self, f'{provider.upper()}_API_KEY') or self.LLM_API_KEY
        return self.LLM_API_KEY

    @property
    def llm_base_url(self) -> str:
        return self.LLM_BASE_URL or PROVIDER_BASE_URLS[self.LLM_PROVIDER]

    @property
    def llm_api_key(self) -> str:
        return self._key_for(self.LLM_PROVIDER)

    # Model II connection: falls back to Model I's provider/key/model piece by piece.
    @property
    def deplag_provider(self) -> str:
        return self.DEPLAG_PROVIDER or self.LLM_PROVIDER

    @property
    def deplag_model(self) -> str:
        if self.DEPLAG_MODEL:
            return self.DEPLAG_MODEL
        if self.deplag_provider == self.LLM_PROVIDER:
            return self.MODEL_NAME
        return DEFAULT_MODELS[self.deplag_provider]

    @property
    def deplag_base_url(self) -> str:
        if self.DEPLAG_BASE_URL:
            return self.DEPLAG_BASE_URL
        if self.deplag_provider == self.LLM_PROVIDER:
            return self.llm_base_url
        return PROVIDER_BASE_URLS[self.deplag_provider]

    @property
    def deplag_api_key(self) -> Optional[str]:
        return self.DEPLAG_API_KEY or self._key_for(self.deplag_provider)

    # Model III connection: the same piece-by-piece fallback to Model I.
    @property
    def figure_provider(self) -> str:
        return self.FIGURE_PROVIDER or self.LLM_PROVIDER

    @property
    def figure_model(self) -> str:
        if self.FIGURE_MODEL:
            return self.FIGURE_MODEL
        if self.figure_provider == self.LLM_PROVIDER:
            return self.MODEL_NAME
        return DEFAULT_MODELS[self.figure_provider]

    @property
    def figure_base_url(self) -> str:
        if self.FIGURE_BASE_URL:
            return self.FIGURE_BASE_URL
        if self.figure_provider == self.LLM_PROVIDER:
            return self.llm_base_url
        return PROVIDER_BASE_URLS[self.figure_provider]

    @property
    def figure_api_key(self) -> Optional[str]:
        return self.FIGURE_API_KEY or self._key_for(self.figure_provider)


def _load_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as exc:
        lines = []
        for err in exc.errors():
            field = '.'.join(str(p) for p in err['loc']) or 'config'
            msg = 'is required but not set' if err['type'] == 'missing' else err['msg'].removeprefix('Value error, ')
            lines.append(f'  - {field}: {msg}')
        logger.critical(
            'Invalid configuration. Fix these environment variables '
            '(see rag_service/.env.example):\n%s',
            '\n'.join(lines),
        )
        sys.exit(1)


settings = _load_settings()
