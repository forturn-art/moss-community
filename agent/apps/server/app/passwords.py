"""密码哈希与验证（决定账 #52 任务3）。

用标准库 pbkdf2_hmac（sha256，带盐，可调迭代次数），不引入新依赖。
存储格式：`pbkdf2_sha256$<iterations>$<salt_hex>$<hash_hex>`，含算法版本便于未来迁移。
外部提交的密码即使长得像编码后的哈希，也一律当作用户明文处理（不二次哈希已哈希值）。
"""
from __future__ import annotations

import hashlib
import hmac
import secrets

_ALGO = "pbkdf2_sha256"
_ITERATIONS = 200_000
_SCHEME = f"{_ALGO}${_ITERATIONS}"


def hash_password(password: str) -> str:
    """把明文密码哈希为可存储字符串（每次随机盐）。"""
    if not isinstance(password, str):
        raise ValueError("password 必须是字符串")
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _ITERATIONS)
    return f"{_ALGO}${_ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """校验明文密码与存储哈希（常量时间比较）。stored 为旧明文时按明文比较（迁移期兼容）。"""
    if not isinstance(password, str) or not isinstance(stored, str) or not stored:
        return False
    if not stored.startswith(_ALGO + "$"):
        # 旧明文存储（迁移前）：按明文常量时间比较
        return hmac.compare_digest(password, stored)
    try:
        algo, iterations_s, salt_hex, hash_hex = stored.split("$", 3)
        iterations = int(iterations_s)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except (ValueError, TypeError):
        return False
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(dk, expected)


def is_hashed(stored: str | None) -> bool:
    """存储值是否已是哈希格式（用于迁移判定，避免重复哈希）。"""
    return isinstance(stored, str) and stored.startswith(_ALGO + "$")
