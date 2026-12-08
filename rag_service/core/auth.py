"""
Supabase JWT verification for Flask routes.

Two verification paths, chosen once by probing the project's JWKS endpoint:

  jwks   - the project signs with asymmetric keys (ES256/RS256). Tokens are
           verified against the public keys from
           <SUPABASE_URL>/auth/v1/.well-known/jwks.json, fetched via PyJWKClient,
           which caches them (refetching only on an unknown `kid`).
  hs256  - legacy project on the shared HS256 secret. Its JWKS endpoint has no
           usable keys, so tokens are verified with SUPABASE_JWT_SECRET.

The algorithm list is pinned per path, never read from the token header, so a
token cannot pick its own verification method.

Usage:
    @app.route('/generate', methods=['POST'])
    @require_auth
    def generate(): ...   # flask.g.user_id is the verified `sub` claim
"""

import logging
import threading
import uuid
from functools import wraps

import jwt
from flask import g, jsonify, request

from config.settings import settings

logger = logging.getLogger(__name__)

AUDIENCE = 'authenticated'
ASYMMETRIC_ALGORITHMS = ['ES256', 'RS256']

MODE_JWKS = 'jwks'
MODE_HS256 = 'hs256'

# cache_jwk_set keeps the whole key set for `lifespan` seconds; an unknown kid
# (key rotation) triggers one refetch. No per-request network calls.
MODE_GUEST = 'guest'
GUEST_HEADER = 'X-Guest-Id'

_jwks_client = jwt.PyJWKClient(
    settings.supabase_jwks_url,
    cache_keys=True,
    cache_jwk_set=True,
    lifespan=600,
    timeout=5,
) if settings.storage_mode == 'supabase' else None

_mode = None
_mode_lock = threading.Lock()


class AuthUnavailable(Exception):
    """The server cannot verify tokens right now (not the caller's fault)."""


def resolve_mode():
    """
    Decide which verification path is active, once. Returns MODE_JWKS or
    MODE_HS256, or None if the JWKS endpoint could not be reached (retried on
    the next request rather than guessing).
    """
    global _mode
    if settings.storage_mode != 'supabase':
        return MODE_GUEST
    if _mode:
        return _mode

    with _mode_lock:
        if _mode:
            return _mode
        try:
            keys = _jwks_client.get_signing_keys()
            algs = sorted({k.algorithm_name for k in keys})
            logger.info("Auth: verifying Supabase JWTs via JWKS (%s, %d key(s))", ', '.join(algs), len(keys))
            _mode = MODE_JWKS
        except jwt.PyJWKClientConnectionError as e:
            logger.warning("Auth: JWKS endpoint unreachable (%s); will retry on the next request", e)
            return None
        except (jwt.PyJWKClientError, jwt.PyJWKSetError) as e:
            # Legacy projects serve {"keys": []}: nothing to verify against.
            if settings.SUPABASE_JWT_SECRET:
                logger.info("Auth: JWKS has no usable signing keys (%s); verifying via legacy HS256 secret", e)
            else:
                logger.critical(
                    "Auth: JWKS has no usable signing keys (%s) and SUPABASE_JWT_SECRET is not set. "
                    "Every authenticated request will fail until it is.", e,
                )
            _mode = MODE_HS256
        return _mode


def _verify(token):
    """Return the verified claims, or raise jwt.InvalidTokenError / AuthUnavailable."""
    mode = resolve_mode()
    if mode is None:
        raise AuthUnavailable('JWKS endpoint unreachable')

    if mode == MODE_JWKS:
        try:
            key = _jwks_client.get_signing_key_from_jwt(token).key
        except jwt.PyJWKClientConnectionError as e:
            raise AuthUnavailable(str(e)) from e
        except jwt.PyJWKClientError as e:
            # No key matches the token's kid (or no kid at all).
            raise jwt.InvalidTokenError(str(e)) from e
        algorithms = ASYMMETRIC_ALGORITHMS
    else:
        if not settings.SUPABASE_JWT_SECRET:
            raise AuthUnavailable('SUPABASE_JWT_SECRET not configured')
        key = settings.SUPABASE_JWT_SECRET
        algorithms = ['HS256']

    claims = jwt.decode(
        token,
        key,
        algorithms=algorithms,
        audience=AUDIENCE,
        issuer=settings.SUPABASE_JWT_ISSUER,
        options={'require': ['exp', 'sub', 'aud']},
    )

    # sub goes straight into DB filters; insist it is a real uuid.
    try:
        uuid.UUID(claims['sub'])
    except (ValueError, TypeError, AttributeError) as e:
        raise jwt.InvalidTokenError('sub is not a uuid') from e
    return claims


def _unauthorized(message):
    resp = jsonify({'error': 'Unauthorized', 'message': message})
    resp.status_code = 401
    resp.headers['WWW-Authenticate'] = 'Bearer'
    return resp


def require_auth(view):
    """Reject the request with 401 unless it carries a valid Supabase access token."""

    @wraps(view)
    def wrapper(*args, **kwargs):
        if settings.storage_mode != 'supabase':
            # Guest mode: an anonymous id the browser generated and keeps in
            # localStorage. It only partitions the local store; there is no
            # account behind it.
            guest = request.headers.get(GUEST_HEADER, '').strip()
            try:
                g.user_id = str(uuid.UUID(guest))
            except ValueError:
                return _unauthorized(f'Missing or invalid {GUEST_HEADER} header')
            return view(*args, **kwargs)

        scheme, _, token = request.headers.get('Authorization', '').partition(' ')
        token = token.strip()
        if scheme.lower() != 'bearer' or not token:
            return _unauthorized('Missing bearer token')

        try:
            claims = _verify(token)
        except jwt.ExpiredSignatureError:
            return _unauthorized('Token expired')
        except jwt.InvalidTokenError as e:
            # Log the reason for us; the caller only learns it was rejected.
            logger.info("Rejected token on %s: %s: %s", request.path, type(e).__name__, e)
            return _unauthorized('Invalid token')
        except AuthUnavailable as e:
            logger.error("Cannot verify tokens on %s: %s", request.path, e)
            return jsonify({'error': 'AuthUnavailable', 'message': 'Authentication is temporarily unavailable'}), 503
        except Exception:
            logger.exception("Unexpected error verifying token on %s", request.path)
            return _unauthorized('Invalid token')

        g.user_id = claims['sub']
        return view(*args, **kwargs)

    return wrapper
