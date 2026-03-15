import os

CONTROL_BOT_TOKEN = os.environ.get("CONTROL_BOT_TOKEN")
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN")
CLAUDE_API_KEY = os.environ.get("CLAUDE_API_KEY")
REPO_URL = "https://github.com/rmuftiev/joint-bots.git"
REPO_CLONE_DIR = "/tmp/joint-bots-workspace"
HEROKU_APP_NAME = "joint-bots"
HEROKU_API_KEY = os.environ.get("HEROKU_API_KEY")

# OpenRouter for Whisper transcription
OPENROUTER_TOKEN = os.environ.get("OPENROUTER_TOKEN")

_DEFAULT_CONTROL_WHITELIST = {514841075}
_env_whitelist = os.environ.get("CONTROL_WHITELIST", "")
CONTROL_WHITELIST = (
    {int(x.strip()) for x in _env_whitelist.split(",") if x.strip()}
    if _env_whitelist
    else _DEFAULT_CONTROL_WHITELIST
)
