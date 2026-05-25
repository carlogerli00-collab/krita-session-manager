"""
Session Autosave plugin for Krita.

Sessions own their documents. A custom startup dialog (NOT Krita's native
session picker) lets the user open/create/delete sessions; everything is
managed by this plugin via a sessions.json registry, so it is fully under our
control (Krita's native picker is opaque and cannot be driven from disk).

Features:
- Custom Session Manager dialog at startup and via Tools > Scripts
- Auto-save of session documents into a hidden cache; silent Cmd+S
- Alphanumeric tab ordering, manual tab drag disabled
- Rename / Delete document (Ctrl+Shift+R / Ctrl+Shift+Backspace)
- Delete Session / Delete Session + Files (from the dialog)
"""

import os
import time
import shutil
import logging
import re
import json
from pathlib import Path
from urllib.parse import unquote

from krita import Krita, Extension
from PyQt5.QtCore import QTimer, Qt
from PyQt5.QtWidgets import (
    QInputDialog, QMessageBox, QMdiArea, QTabBar,
    QDialog, QListWidget, QListWidgetItem, QPushButton, QToolButton,
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
)


# Krita's resource folder, derived from this plugin's own location so the
# plugin works cross-platform (macOS / Windows / Linux) with no edits.
# Layout: <resource_dir>/pykrita/session_autosave/session_autosave.py
SUPPORT_DIR = Path(__file__).resolve().parents[2]
CACHE_DIR = SUPPORT_DIR / "session_cache" / "default"
TRASH_DIR = CACHE_DIR / ".trash"
LOG_FILE = SUPPORT_DIR / "pykrita" / "session_autosave" / "log.txt"
SESSIONS_DIR = SUPPORT_DIR / "sessions"
SESSIONS_JSON = CACHE_DIR.parent / "sessions.json"

AUTOSAVE_INTERVAL_MS = 30 * 1000
TRASH_RETENTION_DAYS = 7
ENABLE_TAB_SORTING = True
SESSION_DIALOG_DELAY_MS = 700


def setup_logging():
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(str(LOG_FILE))
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger = logging.getLogger("session_autosave")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        logger.addHandler(handler)
    return logger


log = setup_logging()


def is_under(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def sanitize_name(name: str) -> str:
    cleaned = "".join(c for c in name if c.isalnum() or c in " _-").strip()
    return cleaned or "Untitled"


def natural_sort_key(text: str):
    stripped = text.rstrip(" *")
    return [int(c) if c.isdigit() else c.lower() for c in re.split(r"(\d+)", stripped)]


class SessionManagerDialog(QDialog):
    """Our own startup picker. Returns a chosen action via self.chosen."""

    def __init__(self, ext, parent=None):
        super().__init__(parent)
        self.ext = ext
        self.chosen = None  # ("open"|"new", name) or None
        self.setWindowTitle("Session Manager")
        self.setMinimumWidth(400)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Scegli una sessione da aprire:"))

        self.listw = QListWidget()
        self.listw.currentItemChanged.connect(lambda *_: self._update_pencils())
        self._reload()
        self.listw.itemDoubleClicked.connect(lambda *_: self._open())
        layout.addWidget(self.listw)

        row1 = QHBoxLayout()
        b_open = QPushButton("Apri")
        b_open.setDefault(True)
        b_open.clicked.connect(self._open)
        b_new = QPushButton("Nuova sessione")
        b_new.clicked.connect(self._new)
        row1.addWidget(b_open)
        row1.addWidget(b_new)
        layout.addLayout(row1)

        row2 = QHBoxLayout()
        b_del = QPushButton("Elimina")
        b_del.clicked.connect(self._delete)
        b_delf = QPushButton("Elimina + File")
        b_delf.clicked.connect(self._delete_files)
        row2.addWidget(b_del)
        row2.addWidget(b_delf)
        layout.addLayout(row2)

        b_blank = QPushButton("Apri senza sessione")
        b_blank.clicked.connect(self.reject)
        layout.addWidget(b_blank)

    def _reload(self):
        self.listw.clear()
        active = self.ext.current_session() or self.ext.active_session
        for name in self.ext.session_names_sorted():
            item = QListWidgetItem()
            item.setData(Qt.UserRole, name)
            self.listw.addItem(item)

            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(8, 2, 8, 2)
            prefix = "●" if name == active else "○"
            suffix = "   (aperta)" if name == active else ""
            h.addWidget(QLabel(f"{prefix}  {name}{suffix}"))
            h.addStretch()
            pencil = QToolButton()
            pencil.setText("✎")  # ✎
            pencil.setAutoRaise(True)
            pencil.setToolTip("Rinomina sessione")
            pencil.setVisible(False)
            pencil.clicked.connect(lambda _=False, n=name: self._rename_session(n))
            h.addWidget(pencil)

            item.setSizeHint(row.sizeHint())
            self.listw.setItemWidget(item, row)
            if name == active:
                self.listw.setCurrentItem(item)
        self._update_pencils()

    def _update_pencils(self):
        cur = self.listw.currentItem()
        for i in range(self.listw.count()):
            it = self.listw.item(i)
            w = self.listw.itemWidget(it)
            if w:
                btn = w.findChild(QToolButton)
                if btn:
                    btn.setVisible(it is cur)

    def _selected(self):
        it = self.listw.currentItem()
        return it.data(Qt.UserRole) if it else None

    def _rename_session(self, name):
        new, ok = QInputDialog.getText(self, "Rinomina sessione",
                                       "Nuovo nome:", text=name)
        if not ok:
            return
        new = sanitize_name(new)
        if new == name:
            return
        if self.ext.session_exists(new):
            QMessageBox.warning(self, "Rinomina sessione",
                                f"Esiste già una sessione chiamata '{new}'.")
            return
        self.ext.rename_session(name, new)
        self._reload()

    def _open(self):
        name = self._selected()
        if not name:
            QMessageBox.information(self, "Apri", "Seleziona una sessione.")
            return
        self.chosen = ("open", name)
        self.accept()

    def _new(self):
        name, ok = QInputDialog.getText(self, "Nuova sessione", "Nome della sessione:")
        if not ok:
            return
        name = sanitize_name(name)
        if self.ext.session_exists(name):
            QMessageBox.warning(self, "Nuova sessione",
                                f"Esiste già una sessione chiamata '{name}'.")
            return
        self.ext.create_session(name)
        self.chosen = ("new", name)
        self.accept()

    def _delete(self):
        name = self._selected()
        if name and self.ext.do_delete_session(name, with_files=False, parent=self):
            self._reload()

    def _delete_files(self):
        name = self._selected()
        if name and self.ext.do_delete_session(name, with_files=True, parent=self):
            self._reload()


class SessionAutosaveExtension(Extension):
    def __init__(self, parent):
        super().__init__(parent)
        self.timer = QTimer()
        self.timer.timeout.connect(self.autosave_tick)
        self._adopting = set()
        self._sorting = False
        self.active_session = None
        # Per-window session routing: list of (qwindow, session_name).
        self.window_sessions = []

    def setup(self):
        log.info("=" * 50)
        log.info("Session Autosave plugin starting")
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        TRASH_DIR.mkdir(parents=True, exist_ok=True)
        self.cleanup_trash()
        self._ensure_registry()

        notifier = Krita.instance().notifier()
        notifier.setActive(True)
        notifier.viewCreated.connect(self.on_view_created)
        notifier.applicationClosing.connect(self.on_application_closing)

        self.timer.start(AUTOSAVE_INTERVAL_MS)
        log.info(f"Cache dir: {CACHE_DIR}")
        log.info("Plugin ready")

        # Show our own session picker shortly after the main window is up.
        QTimer.singleShot(SESSION_DIALOG_DELAY_MS,
                          lambda: self.show_session_manager(startup=True))

    def createActions(self, window):
        rename = window.createAction("session_autosave_rename",
                                     "Rename Current Document...", "tools/scripts")
        rename.triggered.connect(self.rename_current_document)

        delete = window.createAction("session_autosave_delete",
                                     "Delete Current Document...", "tools/scripts")
        delete.triggered.connect(self.delete_current_document)

        sort_tabs = window.createAction("session_autosave_sort_tabs",
                                        "Sort Tabs Alphanumerically", "tools/scripts")
        sort_tabs.triggered.connect(self.sort_tabs)

        mgr = window.createAction("session_autosave_session_manager",
                                  "Session Manager...", "tools/scripts")
        mgr.triggered.connect(self.show_session_manager)

    # ---------- Registry ----------

    def _load_registry(self) -> dict:
        try:
            if SESSIONS_JSON.exists():
                return json.loads(SESSIONS_JSON.read_text())
        except Exception:
            log.exception("Failed to read registry; starting empty")
        return {}

    def _save_registry(self, reg: dict):
        try:
            SESSIONS_JSON.parent.mkdir(parents=True, exist_ok=True)
            SESSIONS_JSON.write_text(json.dumps(reg, indent=2, ensure_ascii=False))
        except Exception:
            log.exception("Failed to write registry")

    def _ensure_registry(self):
        """First run: migrate existing Krita sessions into our own registry."""
        if SESSIONS_JSON.exists():
            return
        reg = {}
        for name in self._session_names():
            files = sorted(str(p) for p in self._referenced_kra(name))
            reg[name] = files
        self._save_registry(reg)
        log.info(f"Registry migrated: {list(reg.keys())}")

    def session_names_sorted(self):
        return sorted(self._load_registry().keys(), key=natural_sort_key)

    def session_exists(self, name):
        return name in self._load_registry()

    def session_files(self, name):
        return self._load_registry().get(name, [])

    def create_session(self, name):
        reg = self._load_registry()
        reg.setdefault(name, [])
        self._save_registry(reg)
        log.info(f"Created session '{name}'")

    def rename_session(self, old, new):
        reg = self._load_registry()
        if old not in reg:
            return
        reg[new] = reg.pop(old)
        self._save_registry(reg)
        if self.active_session == old:
            self.active_session = new
        self.window_sessions = [(w, new if n == old else n)
                                for (w, n) in self.window_sessions]
        log.info(f"Renamed session '{old}' -> '{new}'")

    def set_active(self, name):
        self.active_session = name
        log.info(f"Active session: {name}")

    def _bind_window(self, qwindow, name):
        """Remember that this Krita window is showing this session."""
        if qwindow is None:
            return
        self.window_sessions = [(w, n) for (w, n) in self.window_sessions
                                if w is not qwindow]
        self.window_sessions.append((qwindow, name))

    def current_session(self):
        """Session of the currently active window, else the global fallback."""
        win = Krita.instance().activeWindow()
        qw = win.qwindow() if win else None
        if qw is not None:
            for (w, n) in self.window_sessions:
                if w is qw:
                    return n
        return self.active_session

    def add_file_to_active(self, path):
        name = self.current_session()
        if not name:
            return
        reg = self._load_registry()
        files = reg.setdefault(name, [])
        if path not in files:
            files.append(path)
            self._save_registry(reg)

    def remove_file_from_active(self, path):
        name = self.current_session()
        if not name:
            return
        reg = self._load_registry()
        files = reg.get(name, [])
        if path in files:
            files.remove(path)
            self._save_registry(reg)

    # ---------- Session manager dialog ----------

    def show_session_manager(self, startup=False):
        try:
            win = Krita.instance().activeWindow()
            parent = win.qwindow() if win else None
            dlg = SessionManagerDialog(self, parent)
            dlg.exec_()
            if dlg.chosen:
                action, name = dlg.chosen
                self.set_active(name)
                # At startup, reuse the existing window. Otherwise open the
                # session in a NEW Krita window so sessions run in parallel.
                if action == "open":
                    self.open_session(name, new_window=not startup)
                elif action == "new" and not startup:
                    new_win = self._open_new_window()
                    self._bind_window(new_win.qwindow() if new_win else parent, name)
                else:
                    self._bind_window(parent, name)
        except Exception:
            log.exception("show_session_manager error")

    def _open_new_window(self):
        """Create and show a new Krita main window, with graceful fallback."""
        app = Krita.instance()
        try:
            new_win = app.openWindow()
            qw = new_win.qwindow() if new_win else None
            if qw is not None:
                qw.show()
                log.info("Opened a new Krita window")
                return new_win
            log.error("openWindow() returned no usable window; using current")
        except Exception:
            log.exception("openWindow() failed; falling back to current window")
        return app.activeWindow()

    def open_session(self, name, new_window=False):
        app = Krita.instance()
        win = self._open_new_window() if new_window else app.activeWindow()
        self._bind_window(win.qwindow() if win else None, name)
        opened = 0
        for path in self.session_files(name):
            try:
                if Path(path).exists():
                    doc = app.openDocument(path)
                    if doc is not None and win is not None:
                        win.addView(doc)
                        opened += 1
            except Exception:
                log.exception(f"Failed to open {path}")
        log.info(f"Opened session '{name}': {opened} file(s) (new_window={new_window})")
        QTimer.singleShot(400, self.sort_tabs)

    # ---------- Helpers ----------

    def is_session_owned(self, doc) -> bool:
        if doc is None:
            return False
        fname = doc.fileName()
        if not fname:
            return False
        return is_under(Path(fname), CACHE_DIR)

    def unique_path(self, base_name: str) -> Path:
        stem = sanitize_name(Path(base_name).stem if base_name else "Untitled")
        candidate = CACHE_DIR / f"{stem}.kra"
        n = 2
        while candidate.exists():
            candidate = CACHE_DIR / f"{stem}_{n}.kra"
            n += 1
        return candidate

    def _session_names(self):
        names = set()
        if SESSIONS_DIR.exists():
            for p in SESSIONS_DIR.glob("*.ksn"):
                names.add(re.sub(r"\.\d{4}$", "", p.stem))
        return names

    def _best_document_ksn(self, name: str):
        best, best_mt = None, -1.0
        for c in SESSIONS_DIR.glob("*.ksn"):
            if re.sub(r"\.\d{4}$", "", c.stem) != name:
                continue
            try:
                if c.stat().st_size > 200:
                    text = c.read_text(errors="ignore")
                    if "src=" in text or ".kra" in text:
                        mt = c.stat().st_mtime
                        if mt > best_mt:
                            best, best_mt = c, mt
            except OSError:
                pass
        return best

    def _referenced_kra(self, name: str):
        files = set()
        best = self._best_document_ksn(name)
        if best is None:
            return files
        try:
            text = best.read_text(errors="ignore")
        except OSError:
            return files
        for m in re.finditer(r'src="([^"]+)"', text):
            raw = m.group(1)
            path_str = unquote(raw[len("file://"):] if raw.startswith("file://") else raw)
            p = Path(path_str)
            try:
                if is_under(p, CACHE_DIR) and p.exists():
                    files.add(p.resolve())
            except OSError:
                pass
        return files

    # ---------- Tab ordering ----------

    def _find_mdi(self):
        win = Krita.instance().activeWindow()
        if win is None:
            return None
        qwin = win.qwindow()
        if qwin is None:
            return None
        return qwin.findChild(QMdiArea)

    def _find_tab_bar(self):
        mdi = self._find_mdi()
        return mdi.findChild(QTabBar) if mdi else None

    def _dedupe_views(self):
        """Close redundant subwindows that show the same document.

        Saving an imported image as .kra makes Krita spawn a second view of
        the same document (verified via diagnostics), producing duplicate tabs.
        Here we keep the first subwindow per title and close the extras.
        """
        try:
            mdi = self._find_mdi()
            if mdi is None:
                return
            seen = set()
            for sub in list(mdi.subWindowList()):
                title = sub.windowTitle().rstrip(" *").strip()
                if not title:
                    continue
                if title in seen:
                    sub.close()
                    log.info(f"Closed duplicate view: {title}")
                else:
                    seen.add(title)
        except Exception:
            log.exception("_dedupe_views error")

    def sort_tabs(self):
        if not ENABLE_TAB_SORTING or self._sorting:
            return
        tab_bar = self._find_tab_bar()
        if tab_bar is None:
            return
        self._sorting = True
        try:
            if tab_bar.isMovable():
                tab_bar.setMovable(False)
            count = tab_bar.count()
            if count < 2:
                return
            desired = sorted((tab_bar.tabText(i) for i in range(count)),
                             key=natural_sort_key)
            for target in range(count):
                want = desired[target]
                for cur in range(target, tab_bar.count()):
                    if tab_bar.tabText(cur) == want:
                        if cur != target:
                            tab_bar.moveTab(cur, target)
                        break
        except Exception:
            log.exception("sort_tabs error")
        finally:
            self._sorting = False

    # ---------- Event handlers ----------

    def on_view_created(self):
        QTimer.singleShot(150, self._handle_new_view)

    def _handle_new_view(self):
        doc = Krita.instance().activeDocument()
        if doc is None:
            return

        if not self.is_session_owned(doc):
            current = doc.fileName()
            if current not in self._adopting:
                self._adopting.add(current)
                try:
                    base = Path(current).name if current else "Untitled"
                    new_path = self.unique_path(base)
                    log.info(f"Adopting: '{current or '(new)'}' -> {new_path}")
                    # setFileName + save (NOT saveAs): saveAs can spawn a second
                    # view of the same document, causing duplicate tabs.
                    doc.setFileName(str(new_path))
                    if doc.save():
                        doc.setModified(False)
                        log.info(f"Adopted: {new_path}")
                    else:
                        log.error(f"save() returned False for {new_path}")
                except Exception:
                    log.exception("Error adopting document")
                finally:
                    self._adopting.discard(current)

        if self.is_session_owned(doc):
            self.add_file_to_active(doc.fileName())

        QTimer.singleShot(300, self._dedupe_views)
        QTimer.singleShot(380, self.sort_tabs)

    def autosave_tick(self):
        for doc in Krita.instance().documents():
            try:
                if self.is_session_owned(doc) and doc.modified():
                    if not doc.save():
                        log.error(f"save() returned False for {doc.fileName()}")
            except Exception:
                log.exception("Autosave tick error")

    def on_application_closing(self):
        log.info("applicationClosing - flushing dirty session docs")
        for doc in Krita.instance().documents():
            try:
                if self.is_session_owned(doc) and doc.modified():
                    doc.save()
            except Exception:
                log.exception("Error on closing save")

    # ---------- Rename ----------

    def rename_current_document(self):
        doc = Krita.instance().activeDocument()
        if doc is None:
            QMessageBox.warning(None, "Rename", "No active document.")
            return
        if not self.is_session_owned(doc):
            QMessageBox.warning(None, "Rename",
                                "This document is not in the session cache.")
            return

        old_path = Path(doc.fileName())
        new_stem, ok = QInputDialog.getText(None, "Rename Document", "New name:",
                                            text=old_path.stem)
        if not ok:
            return
        new_stem = sanitize_name(new_stem)
        if new_stem == old_path.stem:
            return
        new_path = CACHE_DIR / f"{new_stem}.kra"
        if new_path.exists():
            QMessageBox.warning(None, "Rename",
                                f"A document named '{new_stem}' already exists.")
            return
        try:
            if doc.modified():
                doc.save()
            old_path.rename(new_path)
            doc.setFileName(str(new_path))
            self.remove_file_from_active(str(old_path))
            self.add_file_to_active(str(new_path))
            log.info(f"Renamed: {old_path.name} -> {new_path.name}")
            QTimer.singleShot(80, self.sort_tabs)
        except Exception:
            log.exception("Rename failed")
            QMessageBox.critical(None, "Rename", "Rename failed. Check the log.")

    # ---------- Delete document ----------

    def delete_current_document(self):
        doc = Krita.instance().activeDocument()
        if doc is None:
            QMessageBox.warning(None, "Delete", "No active document.")
            return
        if not self.is_session_owned(doc):
            QMessageBox.warning(None, "Delete",
                                "This document is not in the session cache.")
            return

        path = Path(doc.fileName())
        reply = QMessageBox.question(
            None, "Delete Document",
            f"Eliminare definitivamente '{path.stem}'?\n\n"
            f"Verrà spostato nel cestino e cancellato dopo {TRASH_RETENTION_DAYS} giorni.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply != QMessageBox.Yes:
            return
        try:
            doc.setModified(False)
            action = Krita.instance().action("file_close")
            if action is not None:
                action.trigger()
            self._move_to_trash(path)
            self.remove_file_from_active(str(path))
            log.info(f"Deleted document: {path.name}")
        except Exception:
            log.exception("Delete failed")
            QMessageBox.critical(None, "Delete", "Delete failed. Check the log.")

    # ---------- Delete session ----------

    def _ksn_paths_for(self, name: str):
        out = []
        for c in SESSIONS_DIR.glob("*.ksn"):
            if re.sub(r"\.\d{4}$", "", c.stem) == name:
                out.append(c)
        return out

    def _move_to_trash(self, path: Path, prefix: str = ""):
        TRASH_DIR.mkdir(parents=True, exist_ok=True)
        target = TRASH_DIR / f"{int(time.time())}_{prefix}{path.name}"
        shutil.move(str(path), str(target))
        return target

    def do_delete_session(self, name, with_files, parent=None) -> bool:
        title = "Delete Session + Files" if with_files else "Delete Session"

        # Determine which project files to remove (only those not shared).
        kra_to_delete = set()
        if with_files:
            reg = self._load_registry()
            kra_to_delete = {Path(p).resolve() for p in reg.get(name, [])
                             if Path(p).exists()}
            for other, files in reg.items():
                if other != name:
                    kra_to_delete -= {Path(p).resolve() for p in files}

        if with_files:
            confirm, ok = QInputDialog.getText(
                parent, title,
                f"Stai per eliminare la sessione '{name}' e {len(kra_to_delete)} "
                f"file progetto.\nAndranno nel cestino (recuperabili "
                f"{TRASH_RETENTION_DAYS} giorni).\n\nDigita 'delete' per confermare:")
            if not ok or confirm.strip().lower() != "delete":
                QMessageBox.information(parent, title, "Annullato: conferma non valida.")
                return False
        else:
            reply = QMessageBox.question(
                parent, title,
                f"Eliminare la sessione '{name}'?\n(I file progetto restano salvati.)",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if reply != QMessageBox.Yes:
                return False

        try:
            for k in self._ksn_paths_for(name):
                self._move_to_trash(k, prefix="ksn_")
            removed = 0
            if with_files:
                for kra in kra_to_delete:
                    if kra.exists():
                        self._move_to_trash(kra)
                        removed += 1
            reg = self._load_registry()
            reg.pop(name, None)
            self._save_registry(reg)
            if self.active_session == name:
                self.active_session = None
            log.info(f"Deleted session '{name}' (with_files={with_files}, kra={removed})")
            QMessageBox.information(
                parent, title,
                f"Sessione '{name}' eliminata.\n"
                + (f"{removed} file progetto nel cestino." if with_files
                   else "I file progetto sono stati mantenuti."))
            return True
        except Exception:
            log.exception("do_delete_session error")
            QMessageBox.critical(parent, title, "Errore durante l'eliminazione. Vedi il log.")
            return False

    # ---------- Trash cleanup ----------

    def cleanup_trash(self):
        if not TRASH_DIR.exists():
            return
        cutoff = time.time() - (TRASH_RETENTION_DAYS * 24 * 3600)
        removed = 0
        for item in TRASH_DIR.iterdir():
            try:
                if item.stat().st_mtime < cutoff:
                    if item.is_dir():
                        shutil.rmtree(item)
                    else:
                        item.unlink()
                    removed += 1
            except Exception:
                log.exception(f"Trash cleanup error for {item}")
        if removed:
            log.info(f"Trash cleanup: removed {removed} item(s)")
