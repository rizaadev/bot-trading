"""CLI entrypoint to launch the Octaviq v7.1 Production Crypto Trading Terminal."""

from __future__ import annotations

import os

import uvicorn

from bot.config import load_config
from bot.ops.production import configure_production_logging


def main() -> None:
    cfg = load_config()
    log_json = os.environ.get("BOT_LOG_JSON", str(cfg.bot_log_json)).strip().lower() in ("1", "true", "yes")
    log_path = configure_production_logging(cfg.logs_dir, json_format=log_json)
    host = os.environ.get("BOT_HOST", "127.0.0.1")
    port = int(os.environ.get("BOT_PORT", "8000"))
    auth_state = f"ON ({cfg.auth_username})" if (cfg.auth_enabled and cfg.auth_password_hash) else "OFF"
    print(
        f"\n>>> Octaviq v7.1 Production Terminal | http://{host}:{port}"
        f" | Mode={cfg.execution_mode} | Auth={auth_state} | Log={log_path}\n"
    )
    uvicorn.run("bot.api.server:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    main()
