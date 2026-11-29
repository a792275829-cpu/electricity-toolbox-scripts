from __future__ import annotations

import json
import os
import time
import tkinter as tk
from collections.abc import Callable, Mapping
from pathlib import Path
from tkinter import messagebox, ttk

from .catalog import catalog_factories, default_catalog
from .runtime import TaskRegistry, ToolPaths
from .ui import DashboardPage, DiagnosticCenterPanel, TaskCenter, configure_theme
from .ui.credentials_panel import CredentialsPanel
from .ui.theme import SIDEBAR
from .ui.viewport import Viewport

PAGE_NAMES = (
    "导出上网电量",
    "风力预测截图",
    "出力受限分析",
    "500kV断面分析",
    "广东运行日报解析上传",
    "南方分公司电力市场日报",
    "出清结果汇总上传",
    "早报生成",
    "私有数据批量上传",
    "上传集团每日数据",
    "市场表更新",
    "现货价格分析表更新",
    "交易系统信息更新",
    "功率调整收益统计表更新",
    "广东电价预测",
    "WPS写入工具",
)
PageFactory = Callable[[tk.Misc, ToolPaths, TaskRegistry], tk.Frame]

DEFAULT_WINDOW_WIDTH = 1480
DEFAULT_WINDOW_HEIGHT = 900
MIN_WINDOW_WIDTH = 1280
MIN_WINDOW_HEIGHT = 720
SCREEN_EDGE_MARGIN = 80
RAIL_COLLAPSE_WIDTH = 1320
PAGE_LOAD_DELAY_MS = 35


def default_workspace() -> Path:
    return Path(__file__).resolve().parents[2]


def application_version() -> str:
    version = os.environ.get("TOOLBOX_APP_VERSION", "").strip()
    if not version:
        try:
            package = default_workspace() / "desktop/package.json"
            version = json.loads(package.read_text(encoding="utf-8"))["version"]
        except (OSError, ValueError, KeyError, TypeError):
            return "版本未知"
    return f"版本 v{version}"


class ToolboxApp(tk.Tk):
    def __init__(
        self,
        *,
        workspace: Path | None = None,
        page_factories: Mapping[str, PageFactory] | None = None,
        lazy_pages: bool | None = None,
        render_prototype: bool = False,
        check_updates: Callable[[], None] | None = None,
        check_updates_manual: Callable[[], None] | None = None,
        registry: TaskRegistry | None = None,
    ) -> None:
        super().__init__()
        self.title("电力工作工具箱")
        self.paths = ToolPaths(workspace or default_workspace())
        self._check_updates = check_updates
        self._check_updates_manual = check_updates_manual
        self._restart_requested = False
        # One shared asset serves the original Tk UI and both desktop targets.
        icon = Path(__file__).resolve().parents[2] / "desktop/assets/app-icon-256.png"
        if icon.is_file():
            self._application_icon = tk.PhotoImage(master=self, file=str(icon))
            self.iconphoto(True, self._application_icon)
        self.registry = registry if registry is not None else TaskRegistry()
        self.pages: dict[str, tk.Frame] = {}
        self.nav_buttons: dict[str, ttk.Button] = {}
        self.current_page = ""
        self._visible_page = None
        self._selected_nav = ""
        self._pending_page = None
        self._page_load_after_id = None
        self._loading_frame = None
        self._navigation_generation = 0
        self._constructing_page = None
        self.navigation_timings: list[dict[str, object]] = []
        self._nav_started_at: float | None = None
        self._nav_cold = False
        self._page_loading_suspended = False
        self.status_var = tk.StringVar(master=self, value="就绪")
        injected = page_factories is not None
        self._factories = dict(page_factories or catalog_factories())
        self._lazy_pages = (not injected) if lazy_pages is None else lazy_pages
        self._toolbox_collect_surface_specs = render_prototype
        self._configure_style()
        self.surface_cache = None
        if render_prototype:
            from .ui.surface_cache import SurfaceCache
            self.surface_cache = SurfaceCache(self)
            self.surface_cache.prepare_styles({"NavSelected.TButton": 2,
                                               "TLabelframe": 2, "TEntry": 3,
                                               "TButton": 6, "Primary.TButton": 2})
        # Keep startup limited to the shell and dashboard. Business pages are
        # created on first navigation; WPS imports its dependencies in a worker.
        self._build_shell()
        if self.surface_cache is not None:
            for button in self.nav_buttons.values():
                self.surface_cache.track(button)
        self._fit_initial_window()
        self._narrow_window = None
        self.bind("<Configure>", self._update_rail_layout, add="+")
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _configure_style(self) -> None:
        configure_theme(ttk.Style(self))

    @staticmethod
    def _default_page_factories() -> Mapping[str, PageFactory]:
        return catalog_factories()

    def _build_shell(self) -> None:
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        sidebar = ttk.Frame(self, padding=(14, 18), style="Sidebar.TFrame")
        self.sidebar = sidebar
        sidebar.grid(row=0, column=0, sticky="ns")
        ttk.Label(sidebar, text="电力工作台", style="AppTitle.TLabel").pack(anchor="w")
        self.update_area = ttk.Frame(sidebar, style="Sidebar.TFrame")
        self.update_area.pack(fill="x", pady=(8, 8))
        self.update_button = ttk.Button(
            self.update_area, text="new", command=self._check_updates,
            style="NavUpdate.TButton", cursor="hand2", width=5,
        )
        nav_host = ttk.Frame(sidebar, style="Sidebar.TFrame")
        nav_host.pack(fill="both", expand=True, pady=(4, 0))
        self.nav_canvas = tk.Canvas(nav_host, background=SIDEBAR, highlightthickness=0, width=220, height=1)
        self.nav_canvas.pack(side="left", fill="both", expand=True)
        self.nav_scrollbar = ttk.Scrollbar(nav_host, orient="vertical", command=self.nav_canvas.yview)
        self.nav_canvas.configure(yscrollcommand=self.nav_scrollbar.set)
        self.navigation = ttk.Frame(self.nav_canvas, style="Sidebar.TFrame")
        self._nav_window = self.nav_canvas.create_window(0, 0, window=self.navigation, anchor="nw")
        self.nav_canvas.bind("<Configure>", self._resize_navigation)
        self.navigation.bind("<Configure>", self._resize_navigation)
        self._nav_groups = []

        last_category = None
        for descriptor in default_catalog():
            name = descriptor.name
            if name not in self._factories:
                raise KeyError(f"缺少页面工厂：{name}")
            category = descriptor.category
            if category != last_category:
                label = ttk.Label(self.navigation, text=category, style="Section.TLabel")
                label.pack(anchor="w", padx=10, pady=(12, 4))
                self._nav_groups.append((label, []))
                last_category = category
            button = ttk.Button(self.navigation, text=name, style="Nav.TButton", command=lambda value=name: self.request_page(value), width=22)
            button.pack(fill="x", pady=1)
            self.nav_buttons[name] = button
            self._nav_groups[-1][1].append((descriptor, button))
            button.bind("<MouseWheel>", self._scroll_navigation)
        self.nav_canvas.bind("<MouseWheel>", self._scroll_navigation)
        self.navigation.bind("<MouseWheel>", self._scroll_navigation)
        for label, _items in self._nav_groups:
            label.bind("<MouseWheel>", self._scroll_navigation)
        self.page_viewport = Viewport(self, width=800)
        self.page_viewport.grid(row=0, column=1, sticky="nsew")
        self.page_host = self.page_viewport.content
        self.page_host.rowconfigure(0, weight=1)
        self.page_host.columnconfigure(0, weight=1)
        self.dashboard = DashboardPage(self.page_host, self.registry, self.request_page, self.paths)
        self.dashboard.grid(row=0, column=0, sticky="nsew")
        self.dashboard.grid_remove()

        self.right_rail = Viewport(self, width=280)
        right_rail = self.right_rail.content
        self.right_rail_visible = True
        self.right_rail.grid(row=0, column=2, sticky="nsew")
        right_rail.columnconfigure(0, weight=1)
        right_rail.rowconfigure(0, weight=1)
        self.task_center = TaskCenter(right_rail, self.registry)
        self.task_center.grid(row=0, column=0, sticky="nsew")
        ttk.Separator(right_rail, orient="horizontal").grid(row=1, column=0, sticky="ew")
        self.credentials_panel = CredentialsPanel(right_rail, self.paths.workspace)
        self.credentials_panel.grid(row=2, column=0, sticky="ew")
        ttk.Separator(right_rail, orient="horizontal").grid(row=3, column=0, sticky="ew")
        self.diagnostic_center = DiagnosticCenterPanel(
            right_rail, self.paths, navigation_summary=self.navigation_summary)
        self.diagnostic_center.grid(row=4, column=0, sticky="ew")
        if not self._lazy_pages:
            for name in PAGE_NAMES:
                self._create_page(name)

        status = ttk.Frame(self, style="Status.TFrame", padding=(14, 3))
        status.grid(row=1, column=0, columnspan=3, sticky="ew")
        status.columnconfigure(0, weight=1)
        self.status_bar = ttk.Label(status, textvariable=self.status_var, anchor="w", style="Status.TLabel")
        self.status_bar.grid(row=0, column=0, sticky="ew")
        self.rail_toggle = ttk.Button(status, text="收起辅助面板", command=self.toggle_right_rail, style="Quiet.TButton")
        self.rail_toggle.grid(row=0, column=1, sticky="e")
        self.version_label = ttk.Label(status, text=application_version(), anchor="e", style="Status.TLabel")
        self.version_label.grid(row=0, column=2, sticky="e", padx=(14, 0))
        if self._check_updates_manual is not None:
            self.version_label.configure(cursor="hand2")
            self.version_label.bind("<Button-1>", self._manual_update_check)
        if os.environ.get("TOOLBOX_SOURCE_DEBUG") == "1":
            self.restart_button = ttk.Button(status, text="重启源码版", command=self._restart, style="Quiet.TButton")
            self.restart_button.grid(row=0, column=3, sticky="e", padx=(14, 0))
        self.show_page(default_catalog()[0].name if self._lazy_pages else PAGE_NAMES[0])

    def set_update_available(self, available: bool) -> None:
        if available:
            self.update_button.pack(anchor="w")
        else:
            self.update_button.pack_forget()

    def set_update_check_failed(self, failed: bool) -> None:
        """检测失败时把版本号变成「检查更新」入口，别让失败静默成“已是最新”。"""
        text = application_version()
        self.version_label.configure(text=f"{text} · 检查更新" if failed else text)

    def _manual_update_check(self, _event=None) -> None:
        if self._check_updates_manual is not None:
            self._check_updates_manual()

    def _resize_navigation(self, _event=None) -> None:
        width = self.nav_canvas.winfo_width()
        if int(float(self.nav_canvas.itemcget(self._nav_window, "width"))) != width:
            self.nav_canvas.itemconfigure(self._nav_window, width=width)
        region = self.nav_canvas.bbox("all")
        if region != getattr(self, "_nav_scrollregion", None):
            self.nav_canvas.configure(scrollregion=region)
            self._nav_scrollregion = region
        if self.navigation.winfo_reqheight() > self.nav_canvas.winfo_height():
            if not self.nav_scrollbar.winfo_manager():
                self.nav_scrollbar.pack(side="right", fill="y")
        else:
            if self.nav_scrollbar.winfo_manager():
                self.nav_scrollbar.pack_forget()
            if self.nav_canvas.yview()[0] != 0:
                self.nav_canvas.yview_moveto(0)

    def _scroll_navigation(self, event) -> str:
        if self.navigation.winfo_reqheight() > self.nav_canvas.winfo_height():
            # macOS trackpads emit small deltas; other platforms commonly use 120.
            delta = int(event.delta)
            units = -int(delta / 120) if abs(delta) >= 120 else -delta
            self.nav_canvas.yview_scroll(units, "units")
        return "break"

    def toggle_right_rail(self) -> None:
        self._show_right_rail(not self.right_rail_visible)

    def _update_rail_layout(self, event) -> None:
        if event.widget is not self:
            return
        narrow = event.width <= RAIL_COLLAPSE_WIDTH
        if narrow != self._narrow_window:
            self._narrow_window = narrow
            self._show_right_rail(not narrow)

    def _show_right_rail(self, visible: bool) -> None:
        self.right_rail_visible = visible
        if visible:
            self.right_rail.grid()
        else:
            self.right_rail.grid_remove()
        self.rail_toggle.configure(text="收起辅助面板" if self.right_rail_visible else "展开辅助面板")

    def _fit_initial_window(self) -> None:
        """Size the first window to its content without exceeding the display."""
        self.update_idletasks()
        available_width = max(720, self.winfo_screenwidth() - SCREEN_EDGE_MARGIN)
        available_height = max(600, self.winfo_screenheight() - SCREEN_EDGE_MARGIN)
        required_height = self.sidebar.winfo_reqheight() + self.status_bar.master.winfo_reqheight()
        width = min(DEFAULT_WINDOW_WIDTH, available_width)
        height = min(max(DEFAULT_WINDOW_HEIGHT, required_height), available_height)
        self.geometry(f"{width}x{height}")
        self.minsize(min(MIN_WINDOW_WIDTH, available_width), min(MIN_WINDOW_HEIGHT, available_height))

    def _create_page(self, name: str) -> tk.Frame:
        page = self.pages.get(name)
        if page is None:
            previous_children = set(self.page_host.winfo_children())
            previous_construction = self._constructing_page
            self._constructing_page = name
            try:
                page = self._factories[name](self.page_host, self.paths, self.registry)
            except Exception:
                protected = set(self.pages.values()) | {self._loading_frame}
                for child in set(self.page_host.winfo_children()) - previous_children - protected:
                    child.destroy()
                raise
            finally:
                self._constructing_page = previous_construction
            page.grid(row=0, column=0, sticky="nsew")
            page.grid_remove()
            self.pages[name] = page
            if self.surface_cache is not None and name == "出清结果汇总上传":
                self.surface_cache.track_tree(page)
        return page

    def _select_navigation(self, name: str) -> None:
        if self._selected_nav == name:
            return
        if self._selected_nav in self.nav_buttons:
            self._set_nav_style(self._selected_nav, "Nav.TButton")
        if name in self.nav_buttons:
            self._set_nav_style(name, "NavSelected.TButton")
        self._selected_nav = name

    def _map_page(self, page) -> None:
        if self._visible_page is page:
            return
        if self._visible_page is not None:
            hide = getattr(self._visible_page, "on_navigation_hidden", None)
            if hide is not None:
                hide()
            self._visible_page.grid_remove()
        prepare = getattr(page, "prepare_for_display", None)
        if prepare is not None:
            # Sizing that must settle before the page is painted once.
            prepare()
        page.grid()
        # Only restack when something else is still mapped (the loading frame or
        # the dashboard): raising a lone child repaints it for nothing.
        if any(child.winfo_ismapped() for child in page.master.winfo_children()
               if child is not page):
            page.tkraise()
        self.page_viewport.reset()
        self._visible_page = page
        show = getattr(page, "on_navigation_shown", None)
        if show is not None:
            show()

    def _cancel_page_load(self) -> None:
        self._navigation_generation += 1
        if self._page_load_after_id is not None:
            self.after_cancel(self._page_load_after_id)
            self._page_load_after_id = None
        self._pending_page = None

    def request_page(self, name: str) -> None:
        """Cancel obsolete cold loads; cached pages keep the synchronous path."""
        if name != "今日概览" and name not in self._factories:
            raise KeyError(f"未知页面：{name}")
        if self._page_loading_suspended:
            return
        self._begin_navigation_timing(name)
        if name == "今日概览" or name in self.pages:
            self.show_page(name)
            return
        if self._pending_page == name:
            return
        self._cancel_page_load()
        self._pending_page = name
        if self._loading_frame is None:
            self._loading_frame = ttk.Frame(self.page_host, padding=18)
            self._loading_frame.grid(row=0, column=0, sticky="nsew")
            self._loading_frame.grid_remove()
            self._loading_title = ttk.Label(self._loading_frame, style="PageTitle.TLabel")
            self._loading_title.pack(anchor="w")
            self._loading_message = ttk.Label(self._loading_frame, style="Muted.TLabel")
            self._loading_message.pack(anchor="w", pady=(10, 0))
        self._loading_title.configure(text=name)
        self._loading_message.configure(text="正在加载模块…")
        self._map_page(self._loading_frame)
        self._select_navigation(name)
        self.status_var.set(f"正在加载：{name}")
        # Give another click a cancellation point before allocating its widget
        # tree. Never defer cached pages or run Tk constructors in a worker.
        self._page_load_after_id = self.after(PAGE_LOAD_DELAY_MS, self._finish_page_load)

    def suspend_page_loading(self) -> None:
        # Update input locking must not race a timer that creates new controls.
        if self._pending_page is not None or self._constructing_page is not None:
            self.show_page(self.current_page)
        self._page_loading_suspended = True
        hide = getattr(self._visible_page, "on_navigation_hidden", None)
        if hide is not None:
            hide()

    def resume_page_loading(self) -> None:
        self._page_loading_suspended = False
        show = getattr(self._visible_page, "on_navigation_shown", None)
        if show is not None:
            show()

    def _finish_page_load(self) -> None:
        self._page_load_after_id = None
        name = self._pending_page
        if name is None:
            return
        if self._constructing_page is not None:
            self._page_load_after_id = self.after(10, self._finish_page_load)
            return
        try:
            self.show_page(name)
        except Exception as exc:
            if self._selected_nav == name and self._visible_page is self._loading_frame:
                self._loading_message.configure(text="模块加载失败，点击左侧模块可重试。")
                self.status_var.set(f"加载失败：{name}")
            self.report_callback_exception(type(exc), exc, exc.__traceback__)

    def show_page(self, name: str) -> None:
        self._cancel_page_load()
        generation = self._navigation_generation
        if name == "今日概览":
            page = self.dashboard
        elif name in self._factories:
            page = self._create_page(name)
        else:
            raise KeyError(f"未知页面：{name}")
        if generation != self._navigation_generation:
            hide = getattr(page, "on_navigation_hidden", None)
            if hide is not None:
                hide()
            return
        if self.current_page == name and self._visible_page is page:
            return
        # Retain each page and its background task, but only map the visible
        # page. Stacked mapped pages otherwise repaint together on macOS.
        self._map_page(page)
        self.current_page = name
        self.status_var.set(f"当前功能：{name}")
        self._select_navigation(name)
        self._finish_navigation_timing(name)

    def _begin_navigation_timing(self, name: str) -> None:
        """Record the click so the diagnostics panel can show real open times."""
        self._nav_started_at = time.perf_counter()
        self._nav_cold = name not in self.pages

    def _finish_navigation_timing(self, name: str) -> None:
        started = self._nav_started_at
        if started is None:
            return
        self._nav_started_at = None
        cold = self._nav_cold

        def record() -> None:
            entry = {
                "module": name,
                "cold": cold,
                "ms": round((time.perf_counter() - started) * 1000, 1),
                "window": f"{self.winfo_width()}x{self.winfo_height()}",
            }
            self.navigation_timings.append(entry)
            del self.navigation_timings[:-20]

        # 一帧之后回调，量到的是"点击到画完"而不是只到 Python 处理完。
        self.after(1, record)

    def navigation_summary(self) -> str:
        entries = [item for item in self.navigation_timings if isinstance(item, dict)]
        if not entries:
            return "模块切换：暂无记录"
        recent = entries[-8:]
        values = sorted(float(item["ms"]) for item in recent)
        median = values[len(values) // 2]
        slowest = max(recent, key=lambda item: float(item["ms"]))
        cold = sum(1 for item in recent if item.get("cold"))
        return (f"模块切换：最近 {len(recent)} 次中位 {median:.0f}ms · 最慢 {float(slowest['ms']):.0f}ms"
                f"（{slowest['module']}，{'首次' if slowest.get('cold') else '再次'}）"
                f" · 其中 {cold} 次为首次打开")

    def _set_nav_style(self, name: str, style: str) -> None:
        if self.surface_cache is not None:
            self.surface_cache.set_style(self.nav_buttons[name], style)
        else:
            self.nav_buttons[name].configure(style=style)

    def _restart(self) -> None:
        if self._on_close():
            self._restart_requested = True

    def _on_close(self) -> bool:
        active = self.registry.active_snapshots()
        if active or self.registry.has_running_tasks():
            names = "\n".join(f"• {task.name}" for task in active) or "• 后台任务"
            if not messagebox.askyesno("仍有任务运行", f"以下任务仍在运行：\n\n{names}\n\n关闭工具箱将取消这些任务，确定关闭吗？", parent=self):
                return False
        for page in self.pages.values():
            confirm_close = getattr(page, 'confirm_close', None)
            if confirm_close is not None and not confirm_close():
                return False
        remaining = self.registry.terminate_all()
        if remaining:
            names = "、".join(getattr(task, "name", "后台任务") for task in remaining)
            messagebox.showwarning("任务仍在收尾", f"{names}尚未退出。请等待当前操作结束后再关闭或重启。", parent=self)
            return False
        if not self.credentials_panel.flush_autosave():
            messagebox.showwarning("账号未保存", "账号自动保存失败，请检查账号区提示后重试。", parent=self)
            return False
        self.destroy()
        return True

    def destroy(self) -> None:
        self._cancel_page_load()
        if self.surface_cache is not None:
            self.surface_cache.close()
        super().destroy()


def main() -> int:
    prototype = os.environ.get("TOOLBOX_RENDER_PROTOTYPE") == "1"
    app = ToolboxApp(render_prototype=prototype)
    if os.environ.get("TOOLBOX_SOURCE_DEBUG") == "1":
        app.title("电力工具箱 · 源码调试版")
        app.show_page("WPS写入工具")
    elif prototype:
        app.show_page("出清结果汇总上传")
    app.mainloop()
    if app._restart_requested:
        root = default_workspace()
        python = root / ".venv/bin/python"
        env = os.environ.copy()
        env.pop("PYTHONHOME", None)
        env.pop("__PYVENV_LAUNCHER__", None)
        os.execve(str(python), [str(python), str(root / "desktop/python/source_debug.py")], env)
    return 0
