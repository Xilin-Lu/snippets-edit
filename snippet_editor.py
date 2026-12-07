#!/usr/bin/env python3
"""
VS Code Project Snippets GUI Editor (.vscode/*.code-snippets)
Zero external dependencies — uses only the Python standard library (tkinter).
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import tkinter as tk
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import font as tkfont
from tkinter import messagebox, ttk
from typing import Any


# ---------------------------------------------------------------------------
# Semantic Color Palette
# ---------------------------------------------------------------------------
COLORS = {
    "bg_app": "#F1F5F9",          # Cool neutral canvas background
    "bg_surface": "#FFFFFF",      # Toolbar & card surface
    "bg_header": "#F8FAFC",       # Card header strip
    "bg_code": "#FFFFFF",         # Code editor background
    "border": "#CBD5E1",          # Standard subtle border
    "border_light": "#E2E8F0",    # Inner hairline divider
    "border_focus": "#2563EB",    # Focused code editor outline
    "text_primary": "#0F172A",    # Main titles & input text
    "text_secondary": "#475569",  # Descriptions & labels
    "text_muted": "#94A3B8",      # Placeholders & hints
    "primary": "#2563EB",         # Add / Confirm action blue
    "primary_hover": "#1D4ED8",
    "primary_disabled": "#93C5FD",
    "secondary": "#E2E8F0",       # Config / Cancel neutral button
    "secondary_hover": "#CBD5E1",
    "danger": "#DC2626",          # Delete destructive red
    "danger_hover": "#B91C1C",
    "badge_bg": "#E0F2FE",        # Scope pill background
    "badge_fg": "#0369A1",        # Scope pill foreground
    "status_saved": "#16A34A",    # Green: saved
    "status_dirty": "#D97706",    # Amber: unsaved / pending debounce
    "status_error": "#DC2626",    # Red: save/load error
}

INVALID_FILENAME_CHARS = set('<>:"/\\|?*')
DEBOUNCE_MS = 500


# ---------------------------------------------------------------------------
# JSONC Helpers & Data Model
# ---------------------------------------------------------------------------
def strip_jsonc(text: str) -> str:
    """Strip // comments, /* */ comments, and trailing commas safely outside strings."""
    # Pass 1: Remove comments outside string literals
    out: list[str] = []
    i = 0
    n = len(text)
    in_string = False

    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
        else:
            if ch == '"':
                in_string = True
                out.append(ch)
                i += 1
            elif ch == "/" and i + 1 < n and text[i + 1] == "/":
                i += 2
                while i < n and text[i] != "\n":
                    i += 1
            elif ch == "/" and i + 1 < n and text[i + 1] == "*":
                i += 2
                while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                    if text[i] == "\n":
                        out.append("\n")
                    i += 1
                i += 2
            else:
                out.append(ch)
                i += 1

    no_comments = "".join(out)

    # Pass 2: Remove trailing commas before '}' or ']' outside string literals
    cleaned: list[str] = []
    i = 0
    n = len(no_comments)
    in_string = False

    while i < n:
        ch = no_comments[i]
        if in_string:
            cleaned.append(ch)
            if ch == "\\" and i + 1 < n:
                cleaned.append(no_comments[i + 1])
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
        else:
            if ch == '"':
                in_string = True
                cleaned.append(ch)
                i += 1
            elif ch == ",":
                j = i + 1
                while j < n and no_comments[j] in " \t\r\n":
                    j += 1
                if j < n and no_comments[j] in "}]":
                    i += 1  # Drop trailing comma
                    continue
                cleaned.append(ch)
                i += 1
            else:
                cleaned.append(ch)
                i += 1

    return "".join(cleaned)


def parse_prefixes(raw: str) -> list[str]:
    """Split comma-separated prefix input into a clean non-empty list."""
    parts = [p.strip() for p in raw.split(",")]
    return [p for p in parts if p]


def make_unique_key(desired: str, existing_keys: set[str]) -> str:
    base = desired.strip() or "snippet"
    if base not in existing_keys:
        return base
    idx = 2
    while f"{base} ({idx})" in existing_keys:
        idx += 1
    return f"{base} ({idx})"


@dataclass
class SnippetItem:
    key: str
    prefixes: list[str]
    body: str = ""
    description: str = ""
    scope: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def primary_prefix(self) -> str:
        return self.prefixes[0] if self.prefixes else self.key

    @property
    def prefix_display(self) -> str:
        return ", ".join(self.prefixes) if self.prefixes else "(无触发词)"

    @classmethod
    def from_json(cls, key: str, data: dict[str, Any]) -> "SnippetItem":
        raw_prefix = data.get("prefix", "")
        if isinstance(raw_prefix, list):
            prefixes = [str(p) for p in raw_prefix if str(p).strip()]
        elif isinstance(raw_prefix, str) and raw_prefix.strip():
            prefixes = [raw_prefix]
        else:
            prefixes = []

        raw_body = data.get("body", "")
        if isinstance(raw_body, list):
            body = "\n".join(str(line) for line in raw_body)
        elif isinstance(raw_body, str):
            body = raw_body
        else:
            body = ""

        description = str(data.get("description", "") or "")
        scope = str(data.get("scope", "") or "")
        known = {"prefix", "body", "description", "scope"}
        extra = {k: v for k, v in data.items() if k not in known}
        return cls(
            key=key,
            prefixes=prefixes,
            body=body,
            description=description,
            scope=scope,
            extra=extra,
        )

    def to_json(self) -> dict[str, Any]:
        obj: dict[str, Any] = {}
        if self.scope.strip():
            obj["scope"] = self.scope.strip()
        if len(self.prefixes) == 1:
            obj["prefix"] = self.prefixes[0]
        elif len(self.prefixes) > 1:
            obj["prefix"] = list(self.prefixes)
        else:
            obj["prefix"] = ""

        obj["body"] = self.body.split("\n") if self.body != "" else [""]

        if self.description.strip():
            obj["description"] = self.description.strip()

        for k, v in self.extra.items():
            if k not in obj:
                obj[k] = v
        return obj


def load_snippets_file(path: Path) -> list[SnippetItem]:
    raw_text = path.read_text(encoding="utf-8-sig")
    if not raw_text.strip():
        return []
    parsed = json.loads(strip_jsonc(raw_text))
    if not isinstance(parsed, dict):
        raise ValueError("Snippets JSON 根节点必须是对象 ({ ... })。")
    items: list[SnippetItem] = []
    for key, val in parsed.items():
        if isinstance(val, dict):
            items.append(SnippetItem.from_json(str(key), val))
    return items


def save_snippets_file(path: Path, items: list[SnippetItem]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {item.key: item.to_json() for item in items}
    content = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"

    fd, tmp_path = tempfile.mkstemp(
        prefix=".tmp_snippet_", suffix=".json", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# UI Helpers
# ---------------------------------------------------------------------------
def make_flat_button(
    parent: tk.Misc,
    text: str,
    command,
    bg: str,
    fg: str,
    hover_bg: str,
    font_spec: tuple | tkfont.Font,
    padx: int = 12,
    pady: int = 5,
    **kwargs,
) -> tk.Button:
    btn = tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=hover_bg,
        activeforeground=fg,
        relief="flat",
        bd=0,
        cursor="hand2",
        font=font_spec,
        padx=padx,
        pady=pady,
        **kwargs,
    )

    def _on_enter(_e: tk.Event) -> None:
        if str(btn["state"]) != "disabled":
            btn.configure(bg=hover_bg)

    def _on_leave(_e: tk.Event) -> None:
        if str(btn["state"]) != "disabled":
            btn.configure(bg=bg)

    btn.bind("<Enter>", _on_enter)
    btn.bind("<Leave>", _on_leave)
    return btn


def center_modal(dialog: tk.Toplevel, parent: tk.Misc) -> None:
    dialog.update_idletasks()
    w = dialog.winfo_reqwidth()
    h = dialog.winfo_reqheight()
    px = parent.winfo_rootx()
    py = parent.winfo_rooty()
    pw = parent.winfo_width()
    ph = parent.winfo_height()
    x = max(0, px + (pw - w) // 2)
    y = max(0, py + (ph - h) // 2)
    dialog.geometry(f"+{x}+{y}")


# ---------------------------------------------------------------------------
# Modal Dialogs
# ---------------------------------------------------------------------------
class NewFileDialog(tk.Toplevel):
    """Popup dialog for creating a new .vscode/<name>.code-snippets file."""

    def __init__(self, parent: tk.Misc, existing_names: set[str], ui_font: tuple) -> None:
        super().__init__(parent)
        self.title("新建 Snippets 文件")
        self.configure(bg=COLORS["bg_surface"])
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self.existing_lower = {name.lower() for name in existing_names}
        self.result: str | None = None

        body = tk.Frame(self, bg=COLORS["bg_surface"], padx=20, pady=18)
        body.pack(fill="both", expand=True)

        tk.Label(
            body,
            text="Snippets 文件名：",
            bg=COLORS["bg_surface"],
            fg=COLORS["text_primary"],
            font=(ui_font[0], ui_font[1], "bold"),
            anchor="w",
        ).pack(fill="x")

        tk.Label(
            body,
            text="将自动保存到 .vscode/<文件名>.code-snippets",
            bg=COLORS["bg_surface"],
            fg=COLORS["text_secondary"],
            font=(ui_font[0], max(8, ui_font[1] - 1)),
            anchor="w",
        ).pack(fill="x", pady=(2, 10))

        self.name_var = tk.StringVar()
        entry_wrap = tk.Frame(body, bg=COLORS["border"], padx=1, pady=1)
        entry_wrap.pack(fill="x")
        self.entry = tk.Entry(
            entry_wrap,
            textvariable=self.name_var,
            font=ui_font,
            bg="#FFFFFF",
            fg=COLORS["text_primary"],
            relief="flat",
            width=36,
        )
        self.entry.pack(fill="x", ipady=5, ipadx=6)

        self.error_lbl = tk.Label(
            body,
            text="",
            bg=COLORS["bg_surface"],
            fg=COLORS["danger"],
            font=(ui_font[0], max(8, ui_font[1] - 1)),
            anchor="w",
        )
        self.error_lbl.pack(fill="x", pady=(6, 10))

        btn_row = tk.Frame(body, bg=COLORS["bg_surface"])
        btn_row.pack(fill="x")

        make_flat_button(
            btn_row,
            text="确定",
            command=self._on_confirm,
            bg=COLORS["primary"],
            fg="#FFFFFF",
            hover_bg=COLORS["primary_hover"],
            font_spec=(ui_font[0], ui_font[1], "bold"),
            padx=18,
            pady=6,
        ).pack(side="right")

        make_flat_button(
            btn_row,
            text="取消",
            command=self._on_cancel,
            bg=COLORS["secondary"],
            fg=COLORS["text_primary"],
            hover_bg=COLORS["secondary_hover"],
            font_spec=ui_font,
            padx=16,
            pady=6,
        ).pack(side="right", padx=(0, 8))

        self.bind("<Return>", lambda _e: self._on_confirm())
        self.bind("<Escape>", lambda _e: self._on_cancel())
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)

        center_modal(self, parent)
        self.entry.focus_set()

    def _on_confirm(self) -> None:
        raw = self.name_var.get().strip()
        if raw.lower().endswith(".code-snippets"):
            stem = raw[: -len(".code-snippets")].strip()
        else:
            stem = raw

        if not stem or stem in {".", ".."}:
            self.error_lbl.configure(text="请输入有效的文件名。")
            return
        if any(ch in INVALID_FILENAME_CHARS for ch in stem):
            self.error_lbl.configure(text='文件名不能包含 <>:"/\\|?* 等非法字符。')
            return

        filename = f"{stem}.code-snippets"
        if filename.lower() in self.existing_lower:
            self.error_lbl.configure(text=f"文件 {filename} 已存在。")
            return

        self.result = filename
        self.destroy()

    def _on_cancel(self) -> None:
        self.result = None
        self.destroy()


class SnippetConfigDialog(tk.Toplevel):
    """Shared popup dialog for creating a new snippet or configuring/deleting an existing one."""

    def __init__(
        self,
        parent: tk.Misc,
        ui_font: tuple,
        existing_keys: set[str],
        item: SnippetItem | None = None,
    ) -> None:
        super().__init__(parent)
        self.is_edit = item is not None
        self.title("配置触发" if self.is_edit else "新增触发")
        self.configure(bg=COLORS["bg_surface"])
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self.existing_keys = set(existing_keys)
        self.original_item = item
        if item is not None:
            self.existing_keys.discard(item.key)

        self.result_action: str | None = None  # "save" | "delete" | None
        self.result_data: dict[str, Any] | None = None

        self._key_manually_edited = False
        if item is not None and item.key != item.primary_prefix:
            self._key_manually_edited = True

        body = tk.Frame(self, bg=COLORS["bg_surface"], padx=22, pady=18)
        body.pack(fill="both", expand=True)

        self.prefix_var = tk.StringVar(
            value=", ".join(item.prefixes) if item is not None else ""
        )
        self.desc_var = tk.StringVar(value=item.description if item is not None else "")
        self.scope_var = tk.StringVar(value=item.scope if item is not None else "")
        self.key_var = tk.StringVar(value=item.key if item is not None else "")

        self.prefix_entry = self._add_field(
            body,
            "触发字符串 (prefix) *",
            "多个触发词用英文逗号分隔，如：dsu, uf",
            self.prefix_var,
            ui_font,
        )
        self._add_field(
            body,
            "描述 (description)",
            "简短说明该代码片段的用途（选填）",
            self.desc_var,
            ui_font,
        )
        self._add_field(
            body,
            "生效语言 (scope)",
            "如 cpp,c 或 python；留空表示对所有语言生效（选填）",
            self.scope_var,
            ui_font,
        )
        self.key_entry = self._add_field(
            body,
            "条目名称 (JSON Key)",
            "留空将自动使用首个触发词（重名自动追加序号）",
            self.key_var,
            ui_font,
        )

        # Keep key synced with primary prefix until user manually edits key
        self._syncing_key = False
        self.prefix_var.trace_add("write", self._on_prefix_changed)
        self.key_var.trace_add("write", self._on_key_changed)

        self.error_lbl = tk.Label(
            body,
            text="",
            bg=COLORS["bg_surface"],
            fg=COLORS["danger"],
            font=(ui_font[0], max(8, ui_font[1] - 1)),
            anchor="w",
        )
        self.error_lbl.pack(fill="x", pady=(4, 12))

        btn_row = tk.Frame(body, bg=COLORS["bg_surface"])
        btn_row.pack(fill="x")

        if self.is_edit:
            make_flat_button(
                btn_row,
                text="删除该触发",
                command=self._on_delete,
                bg=COLORS["danger"],
                fg="#FFFFFF",
                hover_bg=COLORS["danger_hover"],
                font_spec=(ui_font[0], ui_font[1], "bold"),
                padx=14,
                pady=6,
            ).pack(side="left")

        make_flat_button(
            btn_row,
            text="确定",
            command=self._on_confirm,
            bg=COLORS["primary"],
            fg="#FFFFFF",
            hover_bg=COLORS["primary_hover"],
            font_spec=(ui_font[0], ui_font[1], "bold"),
            padx=20,
            pady=6,
        ).pack(side="right")

        make_flat_button(
            btn_row,
            text="取消",
            command=self._on_cancel,
            bg=COLORS["secondary"],
            fg=COLORS["text_primary"],
            hover_bg=COLORS["secondary_hover"],
            font_spec=ui_font,
            padx=16,
            pady=6,
        ).pack(side="right", padx=(0, 8))

        self.bind("<Return>", lambda _e: self._on_confirm())
        self.bind("<Escape>", lambda _e: self._on_cancel())
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)

        center_modal(self, parent)
        self.prefix_entry.focus_set()
        self.prefix_entry.icursor("end")

    def _add_field(
        self,
        parent: tk.Misc,
        label: str,
        hint: str,
        var: tk.StringVar,
        ui_font: tuple,
    ) -> tk.Entry:
        tk.Label(
            parent,
            text=label,
            bg=COLORS["bg_surface"],
            fg=COLORS["text_primary"],
            font=(ui_font[0], ui_font[1], "bold"),
            anchor="w",
        ).pack(fill="x", pady=(6, 1))

        tk.Label(
            parent,
            text=hint,
            bg=COLORS["bg_surface"],
            fg=COLORS["text_muted"],
            font=(ui_font[0], max(8, ui_font[1] - 2)),
            anchor="w",
        ).pack(fill="x", pady=(0, 4))

        wrap = tk.Frame(parent, bg=COLORS["border"], padx=1, pady=1)
        wrap.pack(fill="x", pady=(0, 4))
        entry = tk.Entry(
            wrap,
            textvariable=var,
            font=ui_font,
            bg="#FFFFFF",
            fg=COLORS["text_primary"],
            relief="flat",
            width=44,
        )
        entry.pack(fill="x", ipady=5, ipadx=6)
        return entry

    def _on_prefix_changed(self, *_args) -> None:
        if self._key_manually_edited:
            return
        prefixes = parse_prefixes(self.prefix_var.get())
        self._syncing_key = True
        self.key_var.set(
            make_unique_key(prefixes[0], self.existing_keys) if prefixes else ""
        )
        self._syncing_key = False

    def _on_key_changed(self, *_args) -> None:
        if not self._syncing_key:
            self._key_manually_edited = bool(self.key_var.get().strip())

    def _on_confirm(self) -> None:
        prefixes = parse_prefixes(self.prefix_var.get())
        if not prefixes:
            self.error_lbl.configure(text="触发字符串 (prefix) 不能为空。")
            self.prefix_entry.focus_set()
            return

        raw_key = self.key_var.get().strip()
        if raw_key and self._key_manually_edited:
            if raw_key in self.existing_keys:
                self.error_lbl.configure(
                    text=f'条目名称 "{raw_key}" 已存在，请修改或留空自动生成。'
                )
                self.key_entry.focus_set()
                return
            key = raw_key
        else:
            key = make_unique_key(raw_key or prefixes[0], self.existing_keys)

        self.result_action = "save"
        self.result_data = {
            "key": key,
            "prefixes": prefixes,
            "description": self.desc_var.get().strip(),
            "scope": self.scope_var.get().strip(),
        }
        self.destroy()

    def _on_delete(self) -> None:
        title = self.original_item.prefix_display if self.original_item else ""
        ok = messagebox.askyesno(
            "确认删除",
            f"确定要删除触发 “{title}” 吗？\n删除后将立即同步保存到当前 snippets 文件。",
            parent=self,
        )
        if ok:
            self.result_action = "delete"
            self.destroy()

    def _on_cancel(self) -> None:
        self.result_action = None
        self.destroy()


# ---------------------------------------------------------------------------
# Snippet Card Widget
# ---------------------------------------------------------------------------
class SnippetCard(tk.Frame):
    """One snippet card: collapsible header (prefix + scope + description + Config) + auto-sizing code editor."""

    def __init__(
        self,
        parent: tk.Misc,
        item: SnippetItem,
        ui_font: tuple,
        code_font: tkfont.Font,
        on_body_change,
        on_config_click,
        on_wheel_scroll,
        on_collapse_change,
    ) -> None:
        super().__init__(
            parent,
            bg=COLORS["bg_surface"],
            highlightbackground=COLORS["border"],
            highlightcolor=COLORS["border"],
            highlightthickness=1,
            bd=0,
        )
        self.item = item
        self.ui_font = ui_font
        self.code_font = code_font
        self._on_body_change = on_body_change
        self._on_config_click = on_config_click
        self._on_wheel_scroll = on_wheel_scroll
        self._on_collapse_change = on_collapse_change

        self._collapsed = False
        self._loading = True
        self._current_height = 0

        self._build_header()
        self._build_editor()
        self.refresh_header()
        self._load_body(item.body)
        self._loading = False

    def _build_header(self) -> None:
        self.header = tk.Frame(self, bg=COLORS["bg_header"], padx=12, pady=9)
        self.header.pack(fill="x")

        top_row = tk.Frame(self.header, bg=COLORS["bg_header"])
        top_row.pack(fill="x")

        # Collapse toggle button
        self.toggle_btn = tk.Button(
            top_row,
            text="▼",
            command=self.toggle_collapse,
            bg=COLORS["bg_header"],
            fg=COLORS["text_secondary"],
            activebackground=COLORS["secondary"],
            activeforeground=COLORS["text_primary"],
            relief="flat",
            bd=0,
            cursor="hand2",
            font=(self.ui_font[0], max(8, self.ui_font[1] - 1)),
            width=2,
            padx=2,
            pady=0,
        )
        self.toggle_btn.pack(side="left", padx=(0, 4))

        # Trigger prefix title
        self.title_lbl = tk.Label(
            top_row,
            text="",
            bg=COLORS["bg_header"],
            fg=COLORS["text_primary"],
            font=(self.ui_font[0], self.ui_font[1] + 2, "bold"),
            anchor="w",
            cursor="hand2",
        )
        self.title_lbl.pack(side="left")
        self.title_lbl.bind("<Button-1>", lambda _e: self.toggle_collapse())

        # Optional scope badge
        self.scope_lbl = tk.Label(
            top_row,
            text="",
            bg=COLORS["badge_bg"],
            fg=COLORS["badge_fg"],
            font=(self.ui_font[0], max(8, self.ui_font[1] - 2), "bold"),
            padx=7,
            pady=1,
        )

        # Collapsed line-count hint
        self.collapsed_hint_lbl = tk.Label(
            top_row,
            text="",
            bg=COLORS["bg_header"],
            fg=COLORS["text_muted"],
            font=(self.ui_font[0], max(8, self.ui_font[1] - 2)),
        )

        # Config button on the right
        self.config_btn = make_flat_button(
            top_row,
            text="Config",
            command=lambda: self._on_config_click(self),
            bg=COLORS["secondary"],
            fg=COLORS["text_primary"],
            hover_bg=COLORS["secondary_hover"],
            font_spec=(self.ui_font[0], max(8, self.ui_font[1] - 1), "bold"),
            padx=10,
            pady=3,
        )
        self.config_btn.pack(side="right")

        # Description below title
        self.desc_lbl = tk.Label(
            self.header,
            text="",
            bg=COLORS["bg_header"],
            fg=COLORS["text_secondary"],
            font=(self.ui_font[0], max(8, self.ui_font[1] - 1)),
            anchor="w",
            justify="left",
        )
        self.desc_lbl.pack(fill="x", padx=(26, 0), pady=(3, 0))

        self.divider = tk.Frame(self, bg=COLORS["border_light"], height=1)
        self.divider.pack(fill="x")

    def _build_editor(self) -> None:
        self.editor_container = tk.Frame(self, bg=COLORS["bg_surface"], padx=10, pady=8)
        self.editor_container.pack(fill="x")

        self.editor_border = tk.Frame(
            self.editor_container,
            bg=COLORS["border_light"],
            padx=1,
            pady=1,
        )
        self.editor_border.pack(fill="x")

        tab_width = self.code_font.measure("    ")
        self.text = tk.Text(
            self.editor_border,
            font=self.code_font,
            bg=COLORS["bg_code"],
            fg=COLORS["text_primary"],
            insertbackground=COLORS["primary"],
            selectbackground="#BFDBFE",
            selectforeground=COLORS["text_primary"],
            relief="flat",
            bd=0,
            wrap="none",
            undo=True,
            maxundo=-1,
            autoseparators=True,
            tabs=(tab_width,),
            padx=8,
            pady=6,
        )
        self.text.pack(fill="x")

        self.hscroll = ttk.Scrollbar(
            self.editor_border, orient="horizontal", command=self.text.xview
        )
        self.text.configure(xscrollcommand=self._on_xscroll)

        # Focus highlight so the active snippet is unmistakable
        self.text.bind(
            "<FocusIn>",
            lambda _e: self.editor_border.configure(bg=COLORS["border_focus"]),
        )
        self.text.bind(
            "<FocusOut>",
            lambda _e: self.editor_border.configure(bg=COLORS["border_light"]),
        )

        # Content change tracking (covers typing, paste, cut, undo, redo)
        self.text.bind("<<Modified>>", self._handle_modified)

        # Code-friendly shortcuts & Tab / Shift-Tab indentation
        self.text.bind("<Tab>", self._handle_tab)
        self.text.bind("<Shift-Tab>", self._handle_shift_tab)
        self.text.bind("<ISO_Left_Tab>", self._handle_shift_tab)
        self.text.bind("<Control-a>", lambda _e: self._select_all())
        self.text.bind("<Control-A>", lambda _e: self._select_all())
        self.text.bind("<Control-Shift-Z>", self._handle_redo)
        self.text.bind("<Control-Shift-z>", self._handle_redo)

        # Forward vertical mouse wheel to outer list; Shift+Wheel scrolls horizontally
        self.text.bind("<MouseWheel>", self._forward_mousewheel)
        self.text.bind("<Button-4>", self._forward_mousewheel)
        self.text.bind("<Button-5>", self._forward_mousewheel)
        self.text.bind("<Shift-MouseWheel>", self._handle_shift_mousewheel)

        # Right-click context menu
        self._build_context_menu()
        self.text.bind("<Button-3>", self._show_context_menu)

    def _build_context_menu(self) -> None:
        self.ctx_menu = tk.Menu(self.text, tearoff=0)
        self.ctx_menu.add_command(
            label="撤销", command=lambda: self.text.event_generate("<<Undo>>")
        )
        self.ctx_menu.add_command(
            label="重做", command=lambda: self.text.event_generate("<<Redo>>")
        )
        self.ctx_menu.add_separator()
        self.ctx_menu.add_command(
            label="剪切", command=lambda: self.text.event_generate("<<Cut>>")
        )
        self.ctx_menu.add_command(
            label="复制", command=lambda: self.text.event_generate("<<Copy>>")
        )
        self.ctx_menu.add_command(
            label="粘贴", command=lambda: self.text.event_generate("<<Paste>>")
        )
        self.ctx_menu.add_separator()
        self.ctx_menu.add_command(label="全选", command=self._select_all)

    def _show_context_menu(self, event: tk.Event) -> None:
        self.text.focus_set()
        try:
            self.ctx_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.ctx_menu.grab_release()

    def _select_all(self) -> str:
        self.text.tag_add("sel", "1.0", "end-1c")
        self.text.mark_set("insert", "end-1c")
        return "break"

    def _handle_redo(self, _event: tk.Event) -> str:
        try:
            self.text.edit_redo()
        except tk.TclError:
            pass
        return "break"

    def _on_xscroll(self, first: str, last: str) -> None:
        self.hscroll.set(first, last)
        if float(first) <= 0.0 and float(last) >= 1.0:
            if self.hscroll.winfo_manager():
                self.hscroll.pack_forget()
        else:
            if not self.hscroll.winfo_manager():
                self.hscroll.pack(side="bottom", fill="x")

    def _forward_mousewheel(self, event: tk.Event) -> str:
        self._on_wheel_scroll(event)
        return "break"

    def _handle_shift_mousewheel(self, event: tk.Event) -> str:
        if event.delta:
            step = -1 if event.delta > 0 else 1
            self.text.xview_scroll(step * 3, "units")
        return "break"

    def _handle_tab(self, _event: tk.Event) -> str:
        try:
            sel_start = self.text.index("sel.first")
            sel_end = self.text.index("sel.last")
        except tk.TclError:
            self.text.insert("insert", "\t")
            return "break"

        start_line = int(sel_start.split(".")[0])
        end_line = int(sel_end.split(".")[0])
        if sel_end.endswith(".0") and end_line > start_line:
            end_line -= 1

        self.text.edit_separator()
        for line in range(start_line, end_line + 1):
            self.text.insert(f"{line}.0", "\t")
        self.text.edit_separator()
        self.text.tag_remove("sel", "1.0", "end")
        self.text.tag_add("sel", f"{start_line}.0", f"{end_line}.end")
        return "break"

    def _handle_shift_tab(self, _event: tk.Event) -> str:
        try:
            sel_start = self.text.index("sel.first")
            sel_end = self.text.index("sel.last")
            has_sel = True
        except tk.TclError:
            sel_start = self.text.index("insert")
            sel_end = sel_start
            has_sel = False

        start_line = int(sel_start.split(".")[0])
        end_line = int(sel_end.split(".")[0])
        if has_sel and sel_end.endswith(".0") and end_line > start_line:
            end_line -= 1

        self.text.edit_separator()
        for line in range(start_line, end_line + 1):
            line_text = self.text.get(f"{line}.0", f"{line}.4")
            if line_text.startswith("\t"):
                self.text.delete(f"{line}.0", f"{line}.1")
            else:
                spaces = 0
                for ch in line_text:
                    if ch == " ":
                        spaces += 1
                    else:
                        break
                if spaces > 0:
                    self.text.delete(f"{line}.0", f"{line}.{spaces}")
        self.text.edit_separator()
        return "break"

    def _load_body(self, body: str) -> None:
        self.text.delete("1.0", "end")
        if body:
            self.text.insert("1.0", body)
        self.text.edit_reset()
        self.text.edit_modified(False)
        self._resize_text()

    def _resize_text(self) -> None:
        content = self.text.get("1.0", "end-1c")
        if content == "":
            target_lines = 3
        else:
            target_lines = content.count("\n") + 1 + 3
        if target_lines != self._current_height:
            self._current_height = target_lines
            self.text.configure(height=target_lines)

    def _handle_modified(self, _event: tk.Event) -> None:
        if not self.text.edit_modified():
            return
        self.text.edit_modified(False)
        self._resize_text()
        if self._loading:
            return
        self.item.body = self.text.get("1.0", "end-1c")
        self._update_collapsed_hint()
        self._on_body_change()

    def _update_collapsed_hint(self) -> None:
        if not self._collapsed:
            if self.collapsed_hint_lbl.winfo_manager():
                self.collapsed_hint_lbl.pack_forget()
            return
        line_count = 0 if self.item.body == "" else self.item.body.count("\n") + 1
        self.collapsed_hint_lbl.configure(text=f"（已折叠 · {line_count} 行）")
        if not self.collapsed_hint_lbl.winfo_manager():
            self.collapsed_hint_lbl.pack(side="left", padx=(8, 0))

    def refresh_header(self) -> None:
        self.title_lbl.configure(text=self.item.prefix_display)

        if self.item.scope.strip():
            self.scope_lbl.configure(text=self.item.scope.strip())
            if not self.scope_lbl.winfo_manager():
                self.scope_lbl.pack(side="left", padx=(8, 0), after=self.title_lbl)
        else:
            if self.scope_lbl.winfo_manager():
                self.scope_lbl.pack_forget()

        if self.item.description.strip():
            self.desc_lbl.configure(
                text=self.item.description.strip(),
                fg=COLORS["text_secondary"],
            )
            if not self.desc_lbl.winfo_manager():
                self.desc_lbl.pack(fill="x", padx=(26, 0), pady=(3, 0))
        else:
            if self.desc_lbl.winfo_manager():
                self.desc_lbl.pack_forget()

        self._update_collapsed_hint()

    def set_collapsed(self, collapsed: bool) -> None:
        if self._collapsed == collapsed:
            return
        self._collapsed = collapsed
        if collapsed:
            self.toggle_btn.configure(text="▶")
            self.divider.pack_forget()
            self.editor_container.pack_forget()
        else:
            self.toggle_btn.configure(text="▼")
            self.divider.pack(fill="x")
            self.editor_container.pack(fill="x")
        self._update_collapsed_hint()

    def toggle_collapse(self) -> None:
        self.set_collapsed(not self._collapsed)
        self._on_collapse_change()

    def focus_editor(self) -> None:
        self.set_collapsed(False)
        self.text.focus_set()
        self.text.mark_set("insert", "1.0")


# ---------------------------------------------------------------------------
# Main Application Window
# ---------------------------------------------------------------------------
class SnippetEditorApp(tk.Tk):
    def __init__(self, project_dir: Path) -> None:
        super().__init__()
        self.project_dir = project_dir
        self.vscode_dir = project_dir / ".vscode"

        self.title(f"VS Code Snippets 编辑器 — {self.project_dir.name}")
        self.geometry("960x760")
        self.minsize(640, 480)
        self.configure(bg=COLORS["bg_app"])

        # Fonts
        self.ui_font = self._pick_ui_font()
        self.code_font = self._pick_code_font()

        # State
        self.snippet_files: list[Path] = []
        self.current_file: Path | None = None
        self.items: list[SnippetItem] = []
        self.cards: list[SnippetCard] = []
        self._load_failed = False
        self._dirty = False
        self._save_timer: str | None = None

        self._configure_ttk_styles()
        self._build_layout()
        self._bind_shortcuts()

        self.refresh_file_list(select_first=True)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _pick_ui_font(self) -> tuple[str, int]:
        families = set(tkfont.families())
        for name in ("Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Segoe UI", "Noto Sans CJK SC"):
            if name in families:
                return (name, 10)
        return ("TkDefaultFont", 10)

    def _pick_code_font(self) -> tkfont.Font:
        families = set(tkfont.families())
        for name in ("Cascadia Mono", "JetBrains Mono", "Consolas", "Menlo", "DejaVu Sans Mono", "Courier New"):
            if name in families:
                return tkfont.Font(family=name, size=10)
        return tkfont.nametofont("TkFixedFont")

    def _configure_ttk_styles(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "Snippet.TCombobox",
            fieldbackground="#FFFFFF",
            background=COLORS["secondary"],
            foreground=COLORS["text_primary"],
            bordercolor=COLORS["border"],
            arrowsize=14,
            padding=(8, 5),
        )

    def _build_layout(self) -> None:
        # 1. Top Toolbar: File Dropdown + '+' New File Button + Collapse All + Save Status
        top_bar = tk.Frame(self, bg=COLORS["bg_surface"], padx=14, pady=10)
        top_bar.pack(fill="x")

        tk.Label(
            top_bar,
            text="Snippets 文件：",
            bg=COLORS["bg_surface"],
            fg=COLORS["text_secondary"],
            font=(self.ui_font[0], self.ui_font[1], "bold"),
        ).pack(side="left", padx=(0, 6))

        self.file_var = tk.StringVar()
        self.file_combo = ttk.Combobox(
            top_bar,
            textvariable=self.file_var,
            state="readonly",
            font=self.ui_font,
            width=30,
            style="Snippet.TCombobox",
        )
        self.file_combo.pack(side="left", fill="x", expand=True)
        self.file_combo.bind("<<ComboboxSelected>>", self._on_file_selected)

        self.new_file_btn = make_flat_button(
            top_bar,
            text="+",
            command=self._on_new_file,
            bg=COLORS["primary"],
            fg="#FFFFFF",
            hover_bg=COLORS["primary_hover"],
            font_spec=(self.ui_font[0], self.ui_font[1] + 2, "bold"),
            padx=12,
            pady=2,
        )
        self.new_file_btn.pack(side="left", padx=(8, 12))

        self.collapse_all_btn = make_flat_button(
            top_bar,
            text="全部折叠",
            command=self._on_toggle_all_collapse,
            bg=COLORS["secondary"],
            fg=COLORS["text_primary"],
            hover_bg=COLORS["secondary_hover"],
            font_spec=(self.ui_font[0], max(8, self.ui_font[1] - 1)),
            padx=10,
            pady=5,
        )
        self.collapse_all_btn.pack(side="left", padx=(0, 12))

        self.status_lbl = tk.Label(
            top_bar,
            text="",
            bg=COLORS["bg_surface"],
            fg=COLORS["text_muted"],
            font=(self.ui_font[0], max(8, self.ui_font[1] - 1), "bold"),
            anchor="e",
            width=18,
        )
        self.status_lbl.pack(side="right")

        # Subtle directory subtitle bar
        path_bar = tk.Frame(self, bg=COLORS["bg_surface"], padx=14, pady=0)
        path_bar.pack(fill="x")
        tk.Label(
            path_bar,
            text=f"目录：{self.vscode_dir}    |    自动保存已开启（Ctrl+S 立即保存）",
            bg=COLORS["bg_surface"],
            fg=COLORS["text_muted"],
            font=(self.ui_font[0], max(8, self.ui_font[1] - 2)),
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        tk.Frame(self, bg=COLORS["border"], height=1).pack(fill="x")

        # 2. Middle Fixed Action Strip: Full-width '+' Add Trigger Button
        add_bar = tk.Frame(self, bg=COLORS["bg_app"], padx=14, pady=10)
        add_bar.pack(fill="x")

        self.add_snippet_btn = make_flat_button(
            add_bar,
            text="+ 新增触发 (Snippet)",
            command=self._on_add_snippet,
            bg=COLORS["primary"],
            fg="#FFFFFF",
            hover_bg=COLORS["primary_hover"],
            font_spec=(self.ui_font[0], self.ui_font[1], "bold"),
            padx=12,
            pady=7,
        )
        self.add_snippet_btn.pack(fill="x")

        # 3. Main Scrollable Snippet List
        list_outer = tk.Frame(self, bg=COLORS["bg_app"])
        list_outer.pack(fill="both", expand=True)

        self.canvas = tk.Canvas(
            list_outer,
            bg=COLORS["bg_app"],
            highlightthickness=0,
            bd=0,
        )
        self.vscroll = ttk.Scrollbar(
            list_outer, orient="vertical", command=self.canvas.yview
        )
        self.canvas.configure(yscrollcommand=self.vscroll.set)

        self.vscroll.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)

        self.list_frame = tk.Frame(self.canvas, bg=COLORS["bg_app"])
        self.canvas_window = self.canvas.create_window(
            (0, 0), window=self.list_frame, anchor="nw"
        )

        self.list_frame.bind("<Configure>", self._on_list_frame_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)

        self.empty_lbl = tk.Label(
            self.list_frame,
            text="",
            bg=COLORS["bg_app"],
            fg=COLORS["text_muted"],
            font=(self.ui_font[0], self.ui_font[1] + 1),
            justify="center",
            pady=60,
        )

    def _bind_shortcuts(self) -> None:
        self.bind_all("<Control-s>", self._on_ctrl_s)
        self.bind_all("<Control-S>", self._on_ctrl_s)
        self.bind_all("<MouseWheel>", self._on_global_mousewheel)
        self.bind_all("<Button-4>", self._on_global_mousewheel)
        self.bind_all("<Button-5>", self._on_global_mousewheel)

    # -----------------------------------------------------------------------
    # Scrolling Helpers
    # -----------------------------------------------------------------------
    def _on_list_frame_configure(self, _event: tk.Event) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event: tk.Event) -> None:
        self.canvas.itemconfigure(self.canvas_window, width=event.width)

    def _on_global_mousewheel(self, event: tk.Event) -> None:
        # Don't scroll main list when a modal dialog or combobox popdown is active
        widget = event.widget
        if not isinstance(widget, tk.Misc) or widget.winfo_toplevel() is not self:
            return
        if isinstance(widget, ttk.Combobox):
            return
        self._scroll_canvas(event)

    def _scroll_canvas(self, event: tk.Event) -> None:
        bbox = self.canvas.bbox("all")
        if not bbox:
            return
        content_height = bbox[3] - bbox[1]
        if content_height <= self.canvas.winfo_height():
            return

        if getattr(event, "num", None) == 4:
            self.canvas.yview_scroll(-3, "units")
        elif getattr(event, "num", None) == 5:
            self.canvas.yview_scroll(3, "units")
        elif getattr(event, "delta", 0):
            units = -int(event.delta / 120) * 3
            if units == 0:
                units = -1 if event.delta > 0 else 1
            self.canvas.yview_scroll(units, "units")

    # -----------------------------------------------------------------------
    # File Management
    # -----------------------------------------------------------------------
    def refresh_file_list(
        self, select_file: Path | None = None, select_first: bool = False
    ) -> None:
        if self.vscode_dir.is_dir():
            self.snippet_files = sorted(
                self.vscode_dir.glob("*.code-snippets"),
                key=lambda p: p.name.lower(),
            )
        else:
            self.snippet_files = []

        names = [p.name for p in self.snippet_files]
        self.file_combo["values"] = names

        if not self.snippet_files:
            self.file_var.set("")
            self.current_file = None
            self.items = []
            self._load_failed = False
            self._set_add_enabled(False)
            self._render_all_cards()
            self._set_status("未选择文件", COLORS["text_muted"])
            return

        target: Path | None = None
        if select_file is not None and select_file in self.snippet_files:
            target = select_file
        elif self.current_file in self.snippet_files:
            target = self.current_file
        elif select_first:
            target = self.snippet_files[0]

        if target is not None:
            self.file_var.set(target.name)
            self.load_file(target)

    def _set_add_enabled(self, enabled: bool) -> None:
        if enabled:
            self.add_snippet_btn.configure(
                state="normal", bg=COLORS["primary"], cursor="hand2"
            )
        else:
            self.add_snippet_btn.configure(
                state="disabled", bg=COLORS["primary_disabled"], cursor="arrow"
            )

    def _on_file_selected(self, _event: tk.Event) -> None:
        selected_name = self.file_var.get()
        for path in self.snippet_files:
            if path.name == selected_name:
                if path != self.current_file:
                    self._flush_save()
                    self.load_file(path)
                break

    def _on_new_file(self) -> None:
        self._flush_save()
        existing = {p.name for p in self.snippet_files}
        dlg = NewFileDialog(self, existing, self.ui_font)
        self.wait_window(dlg)
        if not dlg.result:
            return

        new_path = self.vscode_dir / dlg.result
        try:
            save_snippets_file(new_path, [])
        except Exception as exc:
            messagebox.showerror("创建失败", f"无法创建文件：\n{exc}", parent=self)
            return

        self.refresh_file_list(select_file=new_path)
        self._set_status("● 已新建并保存", COLORS["status_saved"])

    def load_file(self, path: Path) -> None:
        self._cancel_save_timer()
        self._dirty = False
        self.current_file = path
        self._load_failed = False

        try:
            self.items = load_snippets_file(path)
        except Exception as exc:
            self.items = []
            self._load_failed = True
            self._set_add_enabled(False)
            self._render_all_cards(
                error_msg=f"解析 {path.name} 失败：\n{exc}\n\n为防止覆盖原文件，已暂停保存。请修复 JSON 语法后重新选择。"
            )
            self._set_status("● 解析失败", COLORS["status_error"])
            return

        self._set_add_enabled(True)
        self._render_all_cards()
        self.canvas.yview_moveto(0.0)
        self._set_status("● 已加载", COLORS["status_saved"])

    # -----------------------------------------------------------------------
    # Card List Rendering & Actions
    # -----------------------------------------------------------------------
    def _clear_cards(self) -> None:
        for card in self.cards:
            card.destroy()
        self.cards.clear()
        if self.empty_lbl.winfo_manager():
            self.empty_lbl.pack_forget()

    def _show_empty_state(self, custom_msg: str | None = None) -> None:
        if custom_msg is not None:
            msg = custom_msg
        elif self.current_file is None:
            msg = "当前项目的 .vscode 目录下还没有 .code-snippets 文件。\n点击右上角「+」按钮新建一个吧。"
        else:
            msg = f"当前文件 {self.current_file.name} 中还没有任何触发。\n点击上方「+ 新增触发」按钮添加第一条吧。"
        self.empty_lbl.configure(text=msg)
        if not self.empty_lbl.winfo_manager():
            self.empty_lbl.pack(fill="both", expand=True, padx=24, pady=40)

    def _create_card(self, item: SnippetItem) -> SnippetCard:
        return SnippetCard(
            self.list_frame,
            item=item,
            ui_font=self.ui_font,
            code_font=self.code_font,
            on_body_change=self._schedule_save,
            on_config_click=self._on_config_card,
            on_wheel_scroll=self._scroll_canvas,
            on_collapse_change=self._update_collapse_all_label,
        )

    def _render_all_cards(self, error_msg: str | None = None) -> None:
        self._clear_cards()
        if error_msg is not None or not self.items:
            self._show_empty_state(error_msg)
            self._update_collapse_all_label()
            return

        for item in self.items:
            card = self._create_card(item)
            card.pack(fill="x", padx=14, pady=(0, 12))
            self.cards.append(card)
        self._update_collapse_all_label()

    def _on_add_snippet(self) -> None:
        if self.current_file is None or self._load_failed:
            return
        existing_keys = {item.key for item in self.items}
        dlg = SnippetConfigDialog(self, self.ui_font, existing_keys, item=None)
        self.wait_window(dlg)
        if dlg.result_action != "save" or not dlg.result_data:
            return

        new_item = SnippetItem(
            key=dlg.result_data["key"],
            prefixes=dlg.result_data["prefixes"],
            body="",
            description=dlg.result_data["description"],
            scope=dlg.result_data["scope"],
        )

        # Insert at top so user can paste immediately
        if self.empty_lbl.winfo_manager():
            self.empty_lbl.pack_forget()

        card = self._create_card(new_item)
        if self.cards:
            card.pack(fill="x", padx=14, pady=(0, 12), before=self.cards[0])
        else:
            card.pack(fill="x", padx=14, pady=(0, 12))

        self.items.insert(0, new_item)
        self.cards.insert(0, card)
        self._update_collapse_all_label()

        self.update_idletasks()
        self.canvas.yview_moveto(0.0)
        card.focus_editor()
        self._schedule_save()

    def _on_config_card(self, card: SnippetCard) -> None:
        if self.current_file is None or self._load_failed:
            return
        existing_keys = {item.key for item in self.items}
        dlg = SnippetConfigDialog(self, self.ui_font, existing_keys, item=card.item)
        self.wait_window(dlg)

        if dlg.result_action == "save" and dlg.result_data:
            card.item.key = dlg.result_data["key"]
            card.item.prefixes = dlg.result_data["prefixes"]
            card.item.description = dlg.result_data["description"]
            card.item.scope = dlg.result_data["scope"]
            card.refresh_header()
            self._schedule_save()
        elif dlg.result_action == "delete":
            if card.item in self.items:
                self.items.remove(card.item)
            if card in self.cards:
                self.cards.remove(card)
            card.destroy()
            if not self.cards:
                self._show_empty_state()
            self._update_collapse_all_label()
            self._save_now()

    def _update_collapse_all_label(self) -> None:
        if self.cards and all(c._collapsed for c in self.cards):
            self.collapse_all_btn.configure(text="全部展开")
        else:
            self.collapse_all_btn.configure(text="全部折叠")

    def _on_toggle_all_collapse(self) -> None:
        if not self.cards:
            return
        all_collapsed = all(c._collapsed for c in self.cards)
        target = not all_collapsed
        for card in self.cards:
            card.set_collapsed(target)
        self._update_collapse_all_label()

    # -----------------------------------------------------------------------
    # Debounced Auto-Save & Ctrl+S
    # -----------------------------------------------------------------------
    def _set_status(self, text: str, color: str) -> None:
        self.status_lbl.configure(text=text, fg=color)

    def _cancel_save_timer(self) -> None:
        if self._save_timer is not None:
            try:
                self.after_cancel(self._save_timer)
            except tk.TclError:
                pass
            self._save_timer = None

    def _schedule_save(self) -> None:
        if self.current_file is None or self._load_failed:
            return
        self._dirty = True
        self._set_status("● 编辑中...", COLORS["status_dirty"])
        self._cancel_save_timer()
        self._save_timer = self.after(DEBOUNCE_MS, self._save_now)

    def _save_now(self) -> bool:
        self._cancel_save_timer()
        if self.current_file is None or self._load_failed:
            return True
        try:
            save_snippets_file(self.current_file, self.items)
        except Exception as exc:
            self._set_status("● 保存失败", COLORS["status_error"])
            messagebox.showerror("保存失败", f"写入文件失败：\n{exc}", parent=self)
            return False

        self._dirty = False
        ts = time.strftime("%H:%M:%S")
        self._set_status(f"✓ 已保存 {ts}", COLORS["status_saved"])
        return True

    def _flush_save(self) -> bool:
        if self._dirty or self._save_timer is not None:
            return self._save_now()
        return True

    def _on_ctrl_s(self, event: tk.Event) -> str | None:
        widget = event.widget
        if isinstance(widget, tk.Misc) and widget.winfo_toplevel() is not self:
            return None
        self._save_now()
        return "break"

    def _on_close(self) -> None:
        if self._flush_save():
            self.destroy()


def enable_windows_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            import ctypes

            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def main() -> None:
    enable_windows_dpi_awareness()
    project_dir = Path(__file__).resolve().parent
    app = SnippetEditorApp(project_dir)
    app.mainloop()


if __name__ == "__main__":
    main()
