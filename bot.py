"""
Control bot — edit code via Telegram voice/text, push to GitHub, auto-deploy.

Flow:
  1. User sends voice or text instruction
  2. Voice → transcribed via Whisper (OpenRouter)
  3. Instruction + repo context → Claude API → structured edits
  4. Show diff preview, wait for confirmation
  5. Apply edits, commit, push → Heroku auto-deploys
"""

import json
import logging
import os
import subprocess
import tempfile
import textwrap

import httpx
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    filters,
    CallbackContext,
)

from settings import (
    CONTROL_BOT_TOKEN,
    GITHUB_TOKEN,
    CLAUDE_API_KEY,
    OPENROUTER_TOKEN,
    REPO_URL,
    REPO_CLONE_DIR,
    CONTROL_WHITELIST,
    HEROKU_APP_NAME,
    HEROKU_API_KEY,
)

logger = logging.getLogger(__name__)

# ── repo helpers ─────────────────────────────────────────────────────────

def _git(args: list[str], cwd: str = REPO_CLONE_DIR) -> str:
    """Run a git command and return stdout."""
    result = subprocess.run(
        ["git"] + args,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr}")
    return result.stdout.strip()


def ensure_repo():
    """Clone or pull the repo so we have a fresh working copy."""
    auth_url = REPO_URL.replace(
        "https://", f"https://x-access-token:{GITHUB_TOKEN}@"
    )
    if os.path.isdir(os.path.join(REPO_CLONE_DIR, ".git")):
        _git(["fetch", "origin"])
        _git(["reset", "--hard", "origin/main"])
        _git(["clean", "-fd"])
    else:
        os.makedirs(REPO_CLONE_DIR, exist_ok=True)
        subprocess.run(
            ["git", "clone", auth_url, REPO_CLONE_DIR],
            capture_output=True,
            text=True,
            timeout=120,
            check=True,
        )
    _git(["config", "user.email", "control-bot@joint-bots"])
    _git(["config", "user.name", "Control Bot"])


def get_file_tree() -> str:
    """Return a compact file listing of the repo (no .git, __pycache__)."""
    lines = []
    for root, dirs, files in os.walk(REPO_CLONE_DIR):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", ".venv", "node_modules")]
        rel = os.path.relpath(root, REPO_CLONE_DIR)
        for f in files:
            path = f if rel == "." else os.path.join(rel, f)
            lines.append(path)
    return "\n".join(sorted(lines))


def read_repo_file(path: str) -> str:
    """Read a file from the repo clone."""
    full = os.path.join(REPO_CLONE_DIR, path)
    with open(full) as fh:
        return fh.read()


def get_all_python_files() -> dict[str, str]:
    """Read all .py files in the repo and return {path: content}."""
    files = {}
    for root, dirs, filenames in os.walk(REPO_CLONE_DIR):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", ".venv")]
        for f in filenames:
            if f.endswith(".py"):
                full = os.path.join(root, f)
                rel = os.path.relpath(full, REPO_CLONE_DIR)
                with open(full) as fh:
                    files[rel] = fh.read()
    return files


# ── Whisper transcription ────────────────────────────────────────────────

async def transcribe_voice(file_bytes: bytes) -> str:
    """Transcribe voice using OpenAI Whisper API via OpenRouter."""
    import base64

    async with httpx.AsyncClient(timeout=30.0) as client:
        # Use OpenRouter's audio transcription
        b64_audio = base64.b64encode(file_bytes).decode()
        resp = await client.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {OPENROUTER_TOKEN}",
                "Content-Type": "application/json",
            },
            json={
                "model": "openai/whisper-large-v3",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "input_audio",
                                "input_audio": {
                                    "data": b64_audio,
                                    "format": "ogg",
                                },
                            }
                        ],
                    }
                ],
            },
        )
        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["message"]["content"]


# ── Claude API — code editing ────────────────────────────────────────────

SYSTEM_PROMPT = textwrap.dedent("""\
    You are a code editing assistant. The user will give you an instruction
    and the full source code of a Python project.

    Return ONLY a valid JSON object (no markdown fences, no extra text) with this schema:
    {
      "changes": [
        {
          "file": "relative/path.py",
          "action": "edit",
          "search": "exact string to find",
          "replace": "replacement string"
        }
      ],
      "commit_message": "short imperative commit message"
    }

    Actions: "edit" (search/replace in existing file), "create" (new file, use "content" instead of search/replace), "delete" (remove file).
    For "edit": search must be an exact substring of the current file content.
    Keep changes minimal — only what the user asked for.
""")


async def ask_claude(instruction: str, repo_files: dict[str, str]) -> dict:
    """Send instruction + repo context to Claude, get structured edits."""
    files_context = ""
    for path, content in sorted(repo_files.items()):
        files_context += f"\n--- {path} ---\n{content}\n"

    user_msg = f"## Instruction\n{instruction}\n\n## Project files\n{files_context}"

    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": CLAUDE_API_KEY,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": "claude-sonnet-4-6-20250514",
                "max_tokens": 4096,
                "system": SYSTEM_PROMPT,
                "messages": [{"role": "user", "content": user_msg}],
            },
        )
        resp.raise_for_status()
        data = resp.json()

    raw = data["content"][0]["text"]
    # Strip markdown fences if Claude adds them despite instructions
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1]
    if raw.endswith("```"):
        raw = raw.rsplit("```", 1)[0]
    return json.loads(raw.strip())


# ── Apply edits + git push ───────────────────────────────────────────────

def apply_edits(changes: list[dict]) -> list[str]:
    """Apply edits to repo clone. Returns list of affected file paths."""
    affected = []
    for change in changes:
        fpath = os.path.join(REPO_CLONE_DIR, change["file"])
        action = change["action"]

        if action == "edit":
            with open(fpath) as f:
                content = f.read()
            if change["search"] not in content:
                raise ValueError(
                    f"Search string not found in {change['file']}:\n{change['search'][:200]}"
                )
            content = content.replace(change["search"], change["replace"], 1)
            with open(fpath, "w") as f:
                f.write(content)

        elif action == "create":
            os.makedirs(os.path.dirname(fpath), exist_ok=True)
            with open(fpath, "w") as f:
                f.write(change["content"])

        elif action == "delete":
            if os.path.exists(fpath):
                os.remove(fpath)

        affected.append(change["file"])
    return affected


def commit_and_push(message: str, files: list[str]):
    """Stage changed files, commit, and push to origin."""
    for f in files:
        fpath = os.path.join(REPO_CLONE_DIR, f)
        if os.path.exists(fpath):
            _git(["add", f])
        else:
            _git(["rm", "--ignore-unmatch", f])
    _git(["commit", "-m", message])
    auth_url = REPO_URL.replace(
        "https://", f"https://x-access-token:{GITHUB_TOKEN}@"
    )
    _git(["push", auth_url, "main"])


# ── Format diff preview ─────────────────────────────────────────────────

def format_diff_preview(changes: list[dict], commit_msg: str) -> str:
    """Format changes into a readable Telegram message."""
    lines = [f"<b>Commit:</b> <code>{commit_msg}</code>\n"]
    for ch in changes:
        action = ch["action"]
        if action == "edit":
            lines.append(f"<b>{ch['file']}</b>")
            # Show compact diff
            old_lines = ch["search"].strip().splitlines()
            new_lines = ch["replace"].strip().splitlines()
            for l in old_lines[:5]:
                lines.append(f"<code>- {l[:80]}</code>")
            if len(old_lines) > 5:
                lines.append(f"<code>  ... ({len(old_lines) - 5} more lines)</code>")
            for l in new_lines[:5]:
                lines.append(f"<code>+ {l[:80]}</code>")
            if len(new_lines) > 5:
                lines.append(f"<code>  ... ({len(new_lines) - 5} more lines)</code>")
            lines.append("")
        elif action == "create":
            content_lines = ch["content"].splitlines()
            lines.append(f"<b>+ NEW {ch['file']}</b> ({len(content_lines)} lines)\n")
        elif action == "delete":
            lines.append(f"<b>- DELETE {ch['file']}</b>\n")
    return "\n".join(lines)


# ── Pending edits store (per chat) ───────────────────────────────────────

pending_edits: dict[int, dict] = {}


# ── Telegram handlers ───────────────────────────────────────────────────

def whitelist_check(func):
    """Decorator to restrict access to whitelisted users."""
    async def wrapper(update: Update, context: CallbackContext):
        chat_id = update.effective_chat.id
        if chat_id not in CONTROL_WHITELIST:
            await update.message.reply_text("Access denied.")
            return
        return await func(update, context)
    return wrapper


@whitelist_check
async def cmd_start(update: Update, context: CallbackContext):
    await update.message.reply_text(
        "<b>Control Bot</b>\n\n"
        "Send me a text or voice message describing what to change in the code.\n"
        "I'll show you the diff and push on your confirmation.",
        parse_mode="HTML",
    )


@whitelist_check
async def cmd_status(update: Update, context: CallbackContext):
    """Show current repo status."""
    try:
        ensure_repo()
        log = _git(["log", "--oneline", "-5"])
        await update.message.reply_text(
            f"<b>Recent commits:</b>\n<pre>{log}</pre>",
            parse_mode="HTML",
        )
    except Exception as e:
        await update.message.reply_text(f"Error: {e}")


async def process_instruction(instruction: str, update: Update, context: CallbackContext):
    """Core flow: instruction → Claude → diff preview → wait for confirm."""
    chat_id = update.effective_chat.id
    msg = await update.effective_message.reply_text("Pulling latest code...")

    try:
        ensure_repo()
        await msg.edit_text("Reading repo files...")
        repo_files = get_all_python_files()
        # Also include non-py config files
        for extra in ("Procfile", "requirements.txt", ".gitignore"):
            fpath = os.path.join(REPO_CLONE_DIR, extra)
            if os.path.exists(fpath):
                repo_files[extra] = read_repo_file(extra)

        await msg.edit_text("Asking Claude for changes...")
        result = await ask_claude(instruction, repo_files)

        changes = result.get("changes", [])
        commit_msg = result.get("commit_message", "control-bot edit")

        if not changes:
            await msg.edit_text("Claude returned no changes. Try rephrasing your instruction.")
            return

        # Store pending edits
        pending_edits[chat_id] = {
            "changes": changes,
            "commit_message": commit_msg,
        }

        preview = format_diff_preview(changes, commit_msg)
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("Push", callback_data="confirm_push"),
                InlineKeyboardButton("Cancel", callback_data="cancel_push"),
            ]
        ])

        await msg.edit_text(preview, parse_mode="HTML", reply_markup=keyboard)

    except Exception as e:
        logger.exception("Error processing instruction")
        await msg.edit_text(f"Error: {e}")


@whitelist_check
async def handle_text(update: Update, context: CallbackContext):
    await process_instruction(update.message.text, update, context)


@whitelist_check
async def handle_voice(update: Update, context: CallbackContext):
    msg = await update.message.reply_text("Transcribing voice...")
    try:
        voice = update.message.voice or update.message.audio
        file = await context.bot.get_file(voice.file_id)
        file_bytes = await file.download_as_bytearray()

        text = await transcribe_voice(bytes(file_bytes))
        await msg.edit_text(f"<i>{text}</i>\n\nProcessing...", parse_mode="HTML")
        await process_instruction(text, update, context)
    except Exception as e:
        logger.exception("Voice transcription failed")
        await msg.edit_text(f"Transcription error: {e}")


async def handle_confirm(update: Update, context: CallbackContext):
    """Handle Push / Cancel button press."""
    query = update.callback_query
    chat_id = query.message.chat_id
    await query.answer()

    if chat_id not in CONTROL_WHITELIST:
        return

    if query.data == "cancel_push":
        pending_edits.pop(chat_id, None)
        await query.edit_message_text("Cancelled.")
        return

    if query.data == "confirm_push":
        edits = pending_edits.pop(chat_id, None)
        if not edits:
            await query.edit_message_text("No pending changes found.")
            return

        try:
            await query.edit_message_text("Applying changes and pushing...")
            ensure_repo()
            affected = apply_edits(edits["changes"])
            commit_and_push(edits["commit_message"], affected)

            result_text = (
                f"Pushed to GitHub.\n"
                f"<b>Commit:</b> <code>{edits['commit_message']}</code>\n"
                f"<b>Files:</b> {', '.join(affected)}\n\n"
                f"Heroku will auto-deploy shortly."
            )
            await query.edit_message_text(result_text, parse_mode="HTML")

        except Exception as e:
            logger.exception("Push failed")
            await query.edit_message_text(f"Push failed: {e}")


# ── Entry point ──────────────────────────────────────────────────────────

def main():
    if not CONTROL_BOT_TOKEN:
        logger.warning("CONTROL_BOT_TOKEN not set, control bot disabled")
        return

    app = Application.builder().token(CONTROL_BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, handle_voice))
    app.add_handler(CallbackQueryHandler(handle_confirm))
    logger.info("Control bot started.")
    app.run_polling()


if __name__ == "__main__":
    main()
