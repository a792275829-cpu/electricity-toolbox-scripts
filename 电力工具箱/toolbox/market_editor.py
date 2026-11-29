"""Market input dialog using the toolbox's existing themed Tk widgets."""
from __future__ import annotations

from datetime import timedelta
import tkinter as tk
from tkinter import messagebox, ttk


def market_module():
    from .runtime import load_module
    from pathlib import Path
    return load_module(
        "toolbox_market_manual", Path(__file__).resolve().parents[2]
        / "南方分公司电力市场日报/gd_power_report/manual_market.py",
    )


class MarketEditor(tk.Toplevel):
    def __init__(self, parent, report_date, initial, on_save):
        super().__init__(parent)
        self.report_date = report_date
        self.on_save = on_save
        self.kernel = market_module()
        self.values = {}
        self.deltas = {}
        self.filled = {}
        self._refresh_id = None
        self.title("手动填写数据")
        self.geometry("820x610")
        self.minsize(780, 580)
        self.transient(parent.winfo_toplevel())
        self.protocol("WM_DELETE_WINDOW", self.close)
        body = ttk.Frame(self, padding=18)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="手动填写数据", style="PageTitle.TLabel").pack(anchor="w", pady=(0, 14))
        tabs = ttk.Notebook(body)
        tabs.pack(fill="both", expand=True)
        for period, name in (("day_ahead", "日前市场"), ("realtime", "实时市场")):
            page = ttk.Frame(tabs, padding=14)
            tabs.add(page, text=name)
            current = report_date if period == "day_ahead" else report_date - timedelta(days=2)
            baseline = report_date - timedelta(days=1) if period == "day_ahead" else current
            ttk.Label(page, text=f"当前：{current.isoformat()} {'日前' if period == 'day_ahead' else '实时'}    对比：{baseline.isoformat()} 日前", style="Muted.TLabel").grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 14))
            for col, title in enumerate(("指标", "当前值", "对比值", "增减（自动）")):
                ttk.Label(page, text=title).grid(row=1, column=col, sticky="w", padx=(0, 12), pady=(0, 8))
            page.columnconfigure(0, weight=1)
            self.values[period] = {}
            self.deltas[period] = {}
            for row, field in enumerate(self.kernel.MARKET_FIELDS, 2):
                ttk.Label(page, text=f"{field.name}（{field.unit}）").grid(
                    row=row, column=0, sticky="w", padx=(0, 20), pady=7
                )
                pair = {}
                for col, key in ((1, "value"), (2, "comparison")):
                    var = tk.StringVar(self, value=initial.get(period, {}).get(field.key, {}).get(key, ""))
                    pair[key] = var
                    ttk.Entry(page, textvariable=var, width=12, justify="right").grid(row=row, column=col, sticky="ew", padx=(0, 12))
                    var.trace_add("write", self.schedule_refresh)
                self.values[period][field.key] = pair
                delta = tk.StringVar(self, value="—")
                self.deltas[period][field.key] = delta
                ttk.Label(page, textvariable=delta, width=13, anchor="e").grid(row=row, column=3, sticky="e")
            footer = ttk.Frame(page)
            footer.grid(row=len(self.kernel.MARKET_FIELDS) + 2, column=0, columnspan=4, sticky="ew", pady=(14, 0))
            ttk.Button(footer, text="清空本页", command=lambda p=period: self.clear(p)).pack(side="left")
            self.filled[period] = ttk.Label(footer, style="Muted.TLabel")
            self.filled[period].pack(side="right")
        self.status = tk.StringVar(self)
        self.status_label = ttk.Label(body, textvariable=self.status, wraplength=740)
        actions = ttk.Frame(body)
        actions.pack(side="bottom", fill="x", pady=(14, 0))
        ttk.Button(actions, text="保存并返回", command=self.save).pack(side="right")
        ttk.Button(actions, text="取消", command=self.close).pack(side="right", padx=8)
        self.refresh()
        self.grab_set()

    def snapshot(self):
        return {"report_date": self.report_date.isoformat(), **{
            period: {key: {field: var.get() for field, var in pair.items()} for key, pair in fields.items()}
            for period, fields in self.values.items()
        }}

    def schedule_refresh(self, *_):
        if self._refresh_id is not None:
            self.after_cancel(self._refresh_id)
        self._refresh_id = self.after(180, self.refresh)

    def refresh(self):
        if self._refresh_id is not None:
            self.after_cancel(self._refresh_id)
        self._refresh_id = None
        snapshot = self.snapshot()
        for period, label in self.filled.items():
            fields = snapshot[period]
            count = sum(any(value.strip() for value in pair.values()) for pair in fields.values())
            label.configure(text=f"已补录 {count} / {len(fields)} 项")
        try:
            result = self.kernel.preview_manual_market(snapshot, self.report_date)
            for period, fields in self.deltas.items():
                for key, var in fields.items():
                    delta = result["deltas"][period][key]
                    var.set("—" if delta is None else f"{delta:+g}" if delta else "0")
            self.status.set("")
            self.status_label.pack_forget()
        except (ValueError, RuntimeError) as exc:
            for fields in self.deltas.values():
                for var in fields.values():
                    var.set("—")
            self.status.set(str(exc))
            self.status_label.pack(anchor="w", pady=(8, 0))

    def clear(self, period):
        for pair in self.values[period].values():
            for var in pair.values():
                var.set("")

    def save(self):
        try:
            data = self.kernel.normalize_manual_market(self.snapshot(), self.report_date)
        except (ValueError, RuntimeError) as exc:
            messagebox.showerror("输入错误", str(exc), parent=self)
            return
        self.on_save(data)
        self.close()

    def close(self):
        self.destroy()

    def destroy(self):
        if self._refresh_id is not None:
            self.after_cancel(self._refresh_id)
            self._refresh_id = None
        super().destroy()
