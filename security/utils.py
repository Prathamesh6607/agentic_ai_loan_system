import os
import json
import logging
import hmac
import hashlib
from cryptography.fernet import Fernet
from datetime import datetime

logger = logging.getLogger('agentic_audit')
logger.setLevel(logging.INFO)
handler = logging.FileHandler('audit.log')
formatter = logging.Formatter('{"ts":"%(asctime)s","level":"%(levelname)s","msg":%(message)s}')
handler.setFormatter(formatter)
logger.addHandler(handler)


def audit(event: dict):
    try:
        masked = mask_sensitive(event)
    except Exception:
        masked = event
    entry = json.dumps(masked)
    logger.info(entry)


def mask_sensitive(obj):
    # Recursively mask common sensitive keys like ssn, card, email, password
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            lk = k.lower()
            if lk in ('ssn', 'ssn_enc', 'password', 'card', 'card_number', 'cvv'):
                out[k] = '***REDACTED***'
            elif lk in ('email',):
                try:
                    s = str(v)
                    parts = s.split('@')
                    out[k] = parts[0][0] + '***@' + parts[1] if len(parts) == 2 else '***REDACTED***'
                except Exception:
                    out[k] = '***REDACTED***'
            elif lk in ('payload', 'body') and isinstance(v, dict):
                out[k] = mask_sensitive(v)
            elif isinstance(v, (dict, list)):
                out[k] = mask_sensitive(v)
            else:
                out[k] = v
        return out
    elif isinstance(obj, list):
        return [mask_sensitive(v) for v in obj]
    else:
        return obj


def make_hmac_signature(secret: str, payload: bytes, algo='sha256') -> str:
    return hmac.new(secret.encode('utf-8'), payload, getattr(hashlib, algo)).hexdigest()


def load_fernet() -> Fernet:
    key = os.environ.get('FERNET_KEY')
    if not key:
        # generate ephemeral key for dev but warn
        key = Fernet.generate_key()
    else:
        key = key.encode() if isinstance(key, str) else key
    return Fernet(key)


def encrypt_value(plain: str) -> bytes:
    f = load_fernet()
    return f.encrypt(plain.encode('utf-8'))


def decrypt_value(token: bytes) -> str:
    f = load_fernet()
    return f.decrypt(token).decode('utf-8')
