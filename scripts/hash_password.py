#!/usr/bin/env python3
"""Sinh AUTH_PASSWORD_HASH (PBKDF2-HMAC-SHA256) cho login username/password.

Chạy:
  .venv/bin/python scripts/hash_password.py 'mật-khẩu-của-bạn'
  .venv/bin/python scripts/hash_password.py          # hỏi getpass

Dán dòng `AUTH_PASSWORD_HASH=...` vào .env / Vercel env. Không lưu mật khẩu
dạng plaintext ở đâu cả.
"""
from __future__ import annotations

import getpass
import hashlib
import secrets
import sys


def hash_password(password: str, iterations: int = 260_000) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}"


def main() -> None:
    pw = sys.argv[1] if len(sys.argv) > 1 else getpass.getpass("Password: ")
    if len(pw) < 8:
        raise SystemExit("Mật khẩu tối thiểu 8 ký tự")
    print(f"AUTH_PASSWORD_HASH={hash_password(pw)}")


if __name__ == "__main__":
    main()
