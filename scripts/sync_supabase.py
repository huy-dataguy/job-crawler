"""Deprecated shim — logic đã chuyển sang `scripts/sync_neon.py`.

Giữ file này để cron/systemd/Windmill cũ không gãy trong lúc chuyển đổi.
Mọi cấu hình mới đọc `DATABASE_URL_UNPOOLED` (Neon), không còn Supabase.
"""
from __future__ import annotations

import sys

from sync_neon import main

if __name__ == "__main__":
    main(full="--full" in sys.argv)
