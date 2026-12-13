"""凭据加密存储（决定账 #43 / #55 阶段3）。

用 AES-256-GCM 加密凭据 value；密钥来源优先级：
1. 环境变量 DSH_CREDENTIAL_KEY（32 字节 hex）；
2. apps/server/data/.credential_key（首次生成，0600 权限，机器级）。

不明文存凭据；密钥文件不进 Git。
"""
from __future__ import annotations

import os
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def _key_path() -> Path:
    from .store import DATA_DIR
    return DATA_DIR / ".credential_key"


def _load_or_create_key() -> bytes:
    """加载或生成 32 字节主密钥。env 优先，否则读/生成机器密钥文件。

    已存在但长度错误的密钥文件视为损坏：报错停用凭据读取，绝不自动覆写（避免旧密文无法解密）。
    """
    env = os.environ.get("DSH_CREDENTIAL_KEY", "").strip()
    if env:
        try:
            raw = bytes.fromhex(env)
            if len(raw) == 32:
                return raw
        except ValueError:
            pass
    p = _key_path()
    if p.exists():
        raw = p.read_bytes()
        if len(raw) == 32:
            return raw
        # 已存在但长度不对 → 损坏，报错不覆写
        raise RuntimeError(f"凭据密钥文件损坏（长度 {len(raw)} != 32）：{p}；请从受控备份恢复，勿自动重建")
    import secrets
    raw = secrets.token_bytes(32)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(raw)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return raw


def encrypt_secret(plaintext: str) -> str:
    """加密明文为 `gcm$<nonce_hex>$<ciphertext_hex>`。"""
    key = _load_or_create_key()
    aes = AESGCM(key)
    import secrets
    nonce = secrets.token_bytes(12)
    ct = aes.encrypt(nonce, plaintext.encode("utf-8"), None)
    return f"gcm${nonce.hex()}${ct.hex()}"


def decrypt_secret(stored: str) -> str:
    """解密 `gcm$...`；格式不符或密钥不匹配抛 ValueError。"""
    if not isinstance(stored, str) or not stored.startswith("gcm$"):
        raise ValueError("非加密格式")
    try:
        _, nonce_hex, ct_hex = stored.split("$", 2)
        nonce = bytes.fromhex(nonce_hex)
        ct = bytes.fromhex(ct_hex)
    except (ValueError, TypeError):
        raise ValueError("加密格式损坏")
    key = _load_or_create_key()
    aes = AESGCM(key)
    return aes.decrypt(nonce, ct, None).decode("utf-8")


def is_encrypted(stored: str | None) -> bool:
    return isinstance(stored, str) and stored.startswith("gcm$")
