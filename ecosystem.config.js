module.exports = {
  apps: [
    {
      name: "mastodon-gamedev-bot",
      script: "bot.py",
      interpreter: "python3",
      interpreter_args: "-u",
      args: "--loop --config config.json --state state.json",
      cwd: __dirname,
      autorestart: true,
      watch: false,
      max_restarts: 10,
      restart_delay: 5000,
      env: {
        PYTHONUNBUFFERED: "1",
      },
    },
  ],
};
