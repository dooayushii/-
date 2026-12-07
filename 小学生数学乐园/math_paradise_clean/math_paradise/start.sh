#!/usr/bin/env bash
set -e
cd -- "$(dirname -- "$0")"
echo '启动后打开 http://127.0.0.1:8000；首次管理员密码显示在终端。'
exec python3 server.py
