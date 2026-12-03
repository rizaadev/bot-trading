module.exports = {
  apps: [
    {
      name: "octaviq-bot",
      cwd: __dirname + "/..",
      script: ".venv/bin/python",
      args: "-m bot.main",
      interpreter: "none",
      autorestart: true,
      watch: false,
      max_restarts: 20,
      restart_delay: 5000,
      max_memory_restart: "450M",
      env: {
        BOT_HOST: "127.0.0.1",
        BOT_PORT: "8100",
        PYTHONUNBUFFERED: "1"
      }
    }
  ]
};
