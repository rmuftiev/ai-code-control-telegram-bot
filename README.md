# AI Code Control Telegram Bot

Control your codebase through Telegram — send a voice or text message describing what to change, review the diff, and push to production in seconds.

**Author:** Rasim Muftiev — [ai.muftiev.com](https://ai.muftiev.com)

## How It Works

```
Voice/Text in Telegram
        │
        ▼
  Whisper STT (OpenRouter)
        │
        ▼
  Claude API (Anthropic)
    → reads your full repo
    → returns precise code edits
        │
        ▼
  Diff preview in Telegram
  [Push] [Cancel]
        │
        ▼
  Git commit + push → auto-deploy
```

1. You send a voice or text message to the bot describing what to change
2. Voice messages are transcribed using OpenAI Whisper via OpenRouter
3. Your instruction + the full project source code are sent to Claude API
4. Claude returns structured edits (search/replace, create, delete)
5. The bot shows you a diff preview with **Push** and **Cancel** buttons
6. On confirmation, changes are committed and pushed to GitHub
7. Your hosting platform (e.g. Heroku) picks up the push and auto-deploys

## Commands

| Command | Description |
|---------|-------------|
| `/start` | Welcome message |
| `/status` | Show last 5 commits |
| Any text message | Code editing instruction |
| Any voice message | Transcribed and used as instruction |

## Setup

### 1. Create a Telegram Bot

- Message [@BotFather](https://t.me/BotFather) on Telegram
- `/newbot` → give it a name and username
- Copy the bot token

### 2. Get API Keys

**Claude API Key (Anthropic):**
- Sign up at [console.anthropic.com](https://console.anthropic.com)
- Go to API Keys → Create Key

**OpenRouter Token (for Whisper voice transcription):**
- Sign up at [openrouter.ai](https://openrouter.ai)
- Go to Keys → Create Key

**GitHub Personal Access Token:**
- Go to GitHub → Settings → Developer settings → Personal access tokens → Tokens (classic)
- Generate new token with `repo` scope

### 3. Get Your Telegram Chat ID

- Message [@userinfobot](https://t.me/userinfobot) on Telegram
- It will reply with your chat ID

### 4. Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `CONTROL_BOT_TOKEN` | Yes | Telegram bot token from BotFather |
| `CLAUDE_API_KEY` | Yes | Anthropic API key |
| `GITHUB_TOKEN` | Yes | GitHub PAT with `repo` scope |
| `OPENROUTER_TOKEN` | Yes | OpenRouter API key (for Whisper STT) |
| `CONTROL_WHITELIST` | No | Comma-separated Telegram chat IDs allowed to use the bot |

### 5. Configuration

Edit `settings.py` to point to your repository:

```python
REPO_URL = "https://github.com/your-username/your-repo.git"
REPO_CLONE_DIR = "/tmp/your-repo-workspace"
```

### 6. Install Dependencies

```bash
pip install python-telegram-bot httpx
```

### 7. Run

```bash
# Set environment variables
export CONTROL_BOT_TOKEN="your-token"
export CLAUDE_API_KEY="your-key"
export GITHUB_TOKEN="ghp_xxxx"
export OPENROUTER_TOKEN="sk-or-v1-xxxx"

# Run the bot
python -m control_bot.bot
```

### 8. Deploy to Heroku (Optional)

```bash
# Set all env vars on Heroku
heroku config:set \
  CONTROL_BOT_TOKEN=your-token \
  CLAUDE_API_KEY=your-key \
  GITHUB_TOKEN=ghp_xxxx \
  OPENROUTER_TOKEN=sk-or-v1-xxxx \
  CONTROL_WHITELIST=your-chat-id \
  -a your-app-name

# Enable GitHub auto-deploy in Heroku Dashboard:
# Deploy tab → Connect to GitHub → Enable Automatic Deploys
```

## How Claude Edits Work

The bot sends Claude a system prompt that constrains output to structured JSON:

```json
{
  "changes": [
    {
      "file": "src/config.py",
      "action": "edit",
      "search": "MAX_RETRIES = 3",
      "replace": "MAX_RETRIES = 5"
    }
  ],
  "commit_message": "Increase max retries to 5"
}
```

Supported actions:
- **edit** — find exact string and replace it
- **create** — create a new file with given content
- **delete** — remove a file

## Security

- **Whitelist-only access** — only specified Telegram chat IDs can use the bot
- **Confirmation required** — every change must be manually approved before pushing
- **No secrets in code** — all credentials are environment variables
- **Ephemeral workspace** — repo is cloned to `/tmp`, not persisted

## Project Structure

```
control_bot/
├── __init__.py
├── bot.py          # Main bot logic: handlers, Claude integration, git ops
├── settings.py     # Environment variable configuration
└── README.md
```

## License

MIT

---

Built with [Claude API](https://anthropic.com) and [python-telegram-bot](https://python-telegram-bot.org)
