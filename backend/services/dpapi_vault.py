# Role: adapter
"""Cofre de Credenciais Local via Windows DPAPI (`backend/services/dpapi_vault.py`).

Responsabilidades:
- Criptografa e descriptografa a chave da API ElevenLabs em repouso vinculada à conta do usuário
  do Windows (`CryptProtectData` / `CryptUnprotectData` em `ctypes.windll.crypt32`, flag `CRYPTPROTECT_UI_FORBIDDEN = 0x1`).
- Migra transparentemente arquivos `data/elevenlabs_config.json` legados que contenham `"api_key"`
  em texto plano para `"dpapi_encrypted_key"` (Base64 do blob DPAPI), removendo o texto plano do disco.
"""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

_LOGGER = logging.getLogger(__name__)
_CRYPTPROTECT_UI_FORBIDDEN = 0x01


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def dpapi_encrypt(plaintext: str) -> str:
    """Criptografa uma string UTF-8 via Windows DPAPI e retorna o blob em Base64 (`dpapi:v1:<b64>`)."""
    if not plaintext:
        return ""
    raw = plaintext.encode("utf-8")
    if sys.platform != "win32":
        return "b64:" + base64.b64encode(raw).decode("ascii")

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    buf = ctypes.create_string_buffer(raw, len(raw))
    blob_in = _DataBlob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = _DataBlob()

    ok = crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        "EchosphereStudio-ElevenLabs-Key",
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(blob_out),
    )
    if not ok or not blob_out.pbData or blob_out.cbData <= 0:
        return "b64:" + base64.b64encode(raw).decode("ascii")

    try:
        encrypted = ctypes.string_at(blob_out.pbData, blob_out.cbData)
        return "dpapi:v1:" + base64.b64encode(encrypted).decode("ascii")
    finally:
        kernel32.LocalFree(blob_out.pbData)


def dpapi_decrypt(token: str) -> str:
    """Descriptografa um token `dpapi:v1:<b64>` (ou fallback `b64:`) de volta para string UTF-8."""
    if not token:
        return ""
    cleaned = token.strip()
    if cleaned.startswith("b64:"):
        try:
            return base64.b64decode(cleaned[4:].encode("ascii")).decode("utf-8")
        except Exception as exc:
            _LOGGER.warning("Falha ao decodificar token b64 no cofre DPAPI: %s", exc)
            return ""
    if not cleaned.startswith("dpapi:v1:"):
        return cleaned

    try:
        raw_enc = base64.b64decode(cleaned[len("dpapi:v1:") :].encode("ascii"))
    except Exception as exc:
        _LOGGER.warning("Falha ao decodificar blob Base64 DPAPI: %s", exc)
        return ""

    if sys.platform != "win32" or not raw_enc:
        return ""

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    buf = ctypes.create_string_buffer(raw_enc, len(raw_enc))
    blob_in = _DataBlob(len(raw_enc), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = _DataBlob()

    ok = crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(blob_out),
    )
    if not ok or not blob_out.pbData or blob_out.cbData <= 0:
        return ""

    try:
        plain_bytes = ctypes.string_at(blob_out.pbData, blob_out.cbData)
        return plain_bytes.decode("utf-8", errors="replace")
    finally:
        kernel32.LocalFree(blob_out.pbData)


def load_api_key_from_config(config_path: Path) -> str:
    """Lê a chave da API de `config_path`, migrando texto plano legado para DPAPI."""
    if not config_path.exists():
        return ""
    try:
        data: Dict[str, Any] = json.loads(config_path.read_text(encoding="utf-8"))
    except Exception as exc:
        _LOGGER.warning("Falha ao ler arquivo de credenciais %s: %s", config_path, exc)
        return ""
    if not isinstance(data, dict):
        return ""

    enc_token = str(data.get("dpapi_encrypted_key") or "").strip()
    if enc_token:
        plain = dpapi_decrypt(enc_token).strip()
        if plain:
            if "api_key" in data:
                save_api_key_to_config(config_path, plain)
            return plain

    legacy_plain = str(data.get("api_key") or "").strip()
    if legacy_plain:
        save_api_key_to_config(config_path, legacy_plain)
        return legacy_plain
    return ""


def save_api_key_to_config(config_path: Path, plaintext_key: str) -> Optional[str]:
    """Grava a chave criptografada via DPAPI em `config_path` sem expor `api_key` em texto puro."""
    cleaned = (plaintext_key or "").strip()
    config_path.parent.mkdir(parents=True, exist_ok=True)
    enc = dpapi_encrypt(cleaned) if cleaned else ""
    payload = {
        "dpapi_encrypted_key": enc,
        "encryption": "WIN32_DPAPI" if enc.startswith("dpapi:v1:") else ("NONE" if not enc else "BASE64"),
        "updated_at": int(time.time()),
    }
    try:
        config_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return enc
    except OSError as exc:
        _LOGGER.warning("Falha ao gravar configuração DPAPI em %s: %s", config_path, exc)
        return None


def save_api_key_to_sqlite(kv_repo: Any, plaintext_key: str) -> str:
    """Grava a chave criptografada no banco via SqliteAppKvRepository sem expor texto puro."""
    cleaned = (plaintext_key or "").strip()
    enc = dpapi_encrypt(cleaned) if cleaned else ""
    payload = {
        "dpapi_encrypted_key": enc,
        "encryption": "WIN32_DPAPI" if enc.startswith("dpapi:v1:") else ("NONE" if not enc else "BASE64"),
        "updated_at": int(time.time()),
    }
    kv_repo.set_config("elevenlabs_config", payload)
    return enc


def load_api_key_from_sqlite(kv_repo: Any, fallback_config_path: Optional[Path] = None) -> str:
    """Lê a chave do SQLite (migrando arquivo legado no disco ou campo em texto puro se existirem)."""
    cfg = kv_repo.get_config("elevenlabs_config") if kv_repo is not None else None
    if isinstance(cfg, dict):
        enc = str(cfg.get("dpapi_encrypted_key") or "").strip()
        if enc:
            plain = dpapi_decrypt(enc).strip()
            if plain:
                if "api_key" in cfg:
                    save_api_key_to_sqlite(kv_repo, plain)
                return plain
        legacy_plain = str(cfg.get("api_key") or "").strip()
        if legacy_plain:
            save_api_key_to_sqlite(kv_repo, legacy_plain)
            return legacy_plain

    if fallback_config_path and fallback_config_path.exists():
        legacy_disk_key = load_api_key_from_config(fallback_config_path)
        if legacy_disk_key:
            if kv_repo is not None:
                save_api_key_to_sqlite(kv_repo, legacy_disk_key)
            try:
                fallback_config_path.unlink(missing_ok=True)
            except OSError as exc:
                _LOGGER.warning("Falha ao remover arquivo legado de chave %s: %s", fallback_config_path, exc)
            return legacy_disk_key
    return ""
