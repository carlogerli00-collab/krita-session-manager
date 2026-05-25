# Krita Session Manager

A Krita plugin that turns **sessions into self-managing project containers**.
Open Krita, pick a session, and all your projects reopen exactly as you left
them — saved automatically, with no manual file juggling.

It replaces Krita's "save each file by hand, lose track of where things are"
workflow with a simple idea: **a session owns its documents**. You work, you
close Krita, you reopen it, your projects are right there.

> Built and tested on **macOS with Krita 5.3.1**. Paths are derived from the
> plugin's own location, so it should work on Windows/Linux too, though those
> are currently untested.

---

## What it does

- **Automatic saving.** Every document you create or open is silently saved as
  a `.kra` into a hidden session cache and re-saved every 30 seconds. No more
  "where do I save this?" dialogs. `Ctrl+S` just overwrites silently.
- **Custom Session Manager.** A clean startup dialog (replacing Krita's native
  picker) lets you open, create, and delete sessions. The active session is
  marked with `●`.
- **Sessions reopen your projects.** Choosing a session reopens all its
  documents as tabs, in order.
- **Open images become projects.** Open a PNG/JPG and it's automatically
  adopted as a `.kra` project — the original file is left untouched.
- **Parallel sessions.** Open a session from the menu and it launches in a
  **new Krita window**, so you can keep several sessions side by side.
- **Alphanumeric tabs.** Tabs are kept in natural order (`1, 2, 10`, not
  `1, 10, 2`). Manual tab-dragging is disabled to avoid accidental reordering.
- **Rename / delete from inside Krita.** Rename a project (file + tab) or send
  it to a safety trash, without touching Finder/Explorer.
- **Safe deletes.** Deleted projects and sessions go to a trash folder that is
  auto-purged after 7 days. Deleting a session can optionally delete its
  project files too — with a `type "delete" to confirm` prompt, and it never
  removes files still shared with another session.

## Keyboard shortcuts

| Action | Shortcut | Also in |
|---|---|---|
| Rename current document | `Ctrl+Shift+R` | Tools → Scripts |
| Delete current document | `Ctrl+Shift+Backspace` | Tools → Scripts |
| Sort tabs alphanumerically | `Ctrl+Alt+T` | Tools → Scripts |
| Open Session Manager | — | Tools → Scripts |

All shortcuts are remappable in **Settings → Configure Krita → Keyboard
Shortcuts** (category *Scripts*).

## Installation

1. In Krita, open **Settings → Manage Resources → Open Resource Folder**. This
   opens Krita's resource directory.
2. Copy the contents of this repo's [`src/`](src) folder into that resource
   directory, merging the `pykrita/` and `actions/` folders:
   - `src/pykrita/session_autosave/`  → `<resources>/pykrita/session_autosave/`
   - `src/pykrita/session_autosave.desktop` → `<resources>/pykrita/`
   - `src/actions/session_autosave.action`  → `<resources>/actions/`
3. Restart Krita.
4. Go to **Settings → Configure Krita → Python Plugin Manager**, enable
   **Session Autosave**, and restart Krita again.
5. **Recommended:** disable Krita's native session picker so only this plugin's
   manager appears at startup — see [Configuration](#configuration).

## Configuration

This plugin works best when Krita's native session picker is turned off, so the
custom Session Manager is the single entry point at startup.

In **Settings → Configure Krita → General → Window**:

- **On startup:** set to *Open default window* (so the native session prompt
  doesn't appear). This plugin shows its own manager instead.

Equivalent `kritarc` settings:

```ini
sessionOnStartup=0
saveSessionOnQuit=false
```

A few tunables live at the top of
[`session_autosave.py`](src/pykrita/session_autosave/session_autosave.py):

```python
AUTOSAVE_INTERVAL_MS = 30 * 1000   # autosave cadence
TRASH_RETENTION_DAYS = 7           # how long deleted items survive
ENABLE_TAB_SORTING   = True        # alphanumeric tab ordering + no drag
```

## How it works

- Projects live in `<resources>/session_cache/default/` as `.kra` files.
- Each session is described by a small registry, `session_cache/sessions.json`,
  mapping a session name to its list of project files.
- The plugin hooks Krita's `viewCreated` and `applicationClosing` signals plus a
  timer for autosave, and uses a small Qt dialog for the manager UI.
- Your original imported images and any files outside the cache are never
  modified.

## Uninstalling

Disable the plugin in the Python Plugin Manager, or delete
`<resources>/pykrita/session_autosave/`. Your `.kra` files in
`session_cache/` are plain Krita documents and remain usable on their own.

## License

[GPL-3.0](LICENSE) — the same license as Krita.

## Disclaimer

This is an independent community plugin, not affiliated with the Krita project.
It manipulates how and where your documents are saved; it has been used daily by
the author, but use it at your own risk and keep backups of important work.
