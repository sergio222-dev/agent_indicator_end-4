# ai_alert

A bar widget for the [end-4/dots-hyprland](https://github.com/end-4/dots-hyprland) Hyprland dotfiles
(illogical-impulse, "ii", on Quickshell) that shows your live
[Claude Code](https://claude.com/claude-code), [Copilot CLI](https://docs.github.com/en/copilot/concepts/agents/about-copilot-cli) and
[Hermes Agent](https://github.com/NousResearch/hermes-agent) sessions as sparks, colored by what each session is doing.

It only works with those dots: it patches ii's bar and relies on its components.

![Example of the indicator in the bar](indicator.png)

| Color  | Meaning                                 | Claude Code / Copilot CLI event   | Hermes Agent event                |
| ------ | --------------------------------------- | --------------------------------- | --------------------------------- |
| Grey   | Session started, nothing asked yet      | `SessionStart`                    | `on_session_open`                 |
| Orange | The agent is thinking or running tools  | `UserPromptSubmit`, `PostToolUse` | `pre_llm_call`, `post_tool_call`  |
| Blue   | Needs your input (permission, question) | `Notification`                    | `on_human_input_request`          |
| Green  | Finished, waiting for your next prompt  | `Stop`, idle `Notification`       | `on_session_end`                  |

One spark per session, placed left of the system indicators. Hover for the project name and status.
The spark disappears on `SessionEnd` (`on_session_finalize` for Hermes); if a terminal dies without firing it, the
session is pruned within ~10 s.

## Requirements

- [end-4/dots-hyprland](https://github.com/end-4/dots-hyprland) installed, with Quickshell and the ii config
  (`~/.config/quickshell/ii`)
- Claude Code, Copilot CLI and/or Hermes Agent (each is hooked only if its config dir exists)
- Python 3 (standard library only)

## Install

```sh
python3 install.py          # apply (idempotent)
python3 install.py status   # check what is in place
python3 install.py remove   # undo everything
```

`apply` does three things:

1. Symlinks `~/.config/quickshell/ii/ai_alert` to `./plugin`.
2. Adds two lines (marked `// ai_alert`) to ii's `modules/ii/bar/BarContent.qml`.
3. Adds hook entries to `~/.claude/settings.json` and `~/.copilot/settings.json` (existing hooks are untouched; a backup is saved as
   `settings.json.ai_alert.bak`).
4. Appends a `hooks:` block between `# ai_alert-begin` and `# ai_alert-end` markers to `~/.hermes/config.yaml` (backup:
   `config.yaml.ai_alert.bak`) and approves it in `~/.hermes/shell-hooks-allowlist.json`, so the gateway runs it without
   a consent prompt. Hermes picks both up within ~30 s, no restart needed. If your config already has a `hooks:`
   section, the installer prints the entries to merge by hand instead of editing it; run it again afterwards to approve
   them.

Agent sessions that were already open do not pick up new hooks until restarted.

### After updating your dots

ii has no plugin system and its updater runs `rsync --delete` over `~/.config/quickshell/ii`, which wipes the
symlink and the two lines. Re-run `python3 install.py`. If ii changed the anchor lines, the script stops with
`anchor not found`; update `PATCHES` in `install.py`.

## How it works

- Claude Code hooks call `plugin/ai_alert.py hook`, which writes the session state to
  `$XDG_RUNTIME_DIR/ai_alert/state.json`. Hooks never print or fail, so they cannot disturb the agent.
- `plugin/AiAlert.qml` watches that file; `AiAlertBar.qml` and `ClaudeSpark.qml` draw the icons.
- Each session is tied to its `claude` or `copilot` process, one session per process.
- Hermes runs every session inside its gateway, so its hooks report the gateway's directory and process. The hook reads
  the session's real directory from Hermes' session store (`~/.hermes/state.db`) and ties the session to the `hermes`
  client running in that directory. Only CLI/TUI sessions are shown: messaging chats, cron jobs and delegated subagents
  are skipped.

## Try it without Claude

```sh
cd plugin
echo '{"hook_event_name":"SessionStart","session_id":"demo"}' | python3 ai_alert.py hook   # grey
echo '{"hook_event_name":"UserPromptSubmit","session_id":"demo"}' | python3 ai_alert.py hook   # orange
echo '{"hook_event_name":"Notification","session_id":"demo"}' | python3 ai_alert.py hook   # blue
echo '{"hook_event_name":"Stop","session_id":"demo"}' | python3 ai_alert.py hook   # green
echo '{"hook_event_name":"SessionEnd","session_id":"demo"}' | python3 ai_alert.py hook   # removed
```

After editing files in `plugin/`, reload ii with `touch ~/.config/quickshell/ii/shell.qml` (changes through the
symlink do not trigger hot reload).

## Tests

```sh
python3 -m unittest discover tests
```

## Credits

The Hermes caduceus (`plugin/icons/hermes.svg`) is the ☤ glyph from
[Noto Sans Symbols](https://github.com/notofonts/symbols), licensed under the SIL Open Font License 1.1
(see [`plugin/icons/NotoSansSymbols-OFL.txt`](plugin/icons/NotoSansSymbols-OFL.txt)).

Designed and built together with [Claude Code](https://claude.com/claude-code) by Anthropic.
The Claude name and spark belong to Anthropic; this project is not affiliated with or endorsed by Anthropic.
