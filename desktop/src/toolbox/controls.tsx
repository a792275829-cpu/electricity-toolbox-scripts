import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { open, save } from "@tauri-apps/plugin-dialog";
import { call } from "../api";

export function Button({
  children,
  run,
  primary = false,
  icon = false,
  ...props
}: {
  children: ReactNode;
  run?: () => void;
  primary?: boolean;
  icon?: boolean;
  [key: string]: any;
}) {
  return (
    <button
      type="button"
      {...props}
      className={`tb-button ${primary ? "primary" : ""} ${icon ? "file-button" : ""} ${props.className ?? ""}`}
      onClick={run}
      title={
        props.title ?? (typeof children === "string" ? children : undefined)
      }
      aria-label={
        icon && typeof children === "string" ? children : props["aria-label"]
      }
    >
      {icon ? <span aria-hidden="true">+</span> : children}
    </button>
  );
}
export function Frame({
  title,
  children,
  className = "",
}: {
  title?: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={`tb-frame ${className}`}>
      {title && <h2 className="frame-caption">{title}</h2>}
      <div className="frame-body">{children}</div>
    </div>
  );
}
export function Check({
  label,
  value,
  onChange,
  option = false,
  disabled = false,
  field,
}: {
  label: string;
  value: boolean;
  onChange: (value: boolean) => void;
  option?: boolean;
  disabled?: boolean;
  field?: string;
}) {
  return (
    <label
      className={`tb-check ${option ? "option" : ""} ${value ? "selected" : ""}`}
    >
      <input
        type="checkbox"
        data-field={field}
        checked={value}
        onChange={(event) => onChange(event.target.checked)}
        disabled={disabled}
      />
      <span>{label}</span>
    </label>
  );
}
export function Segments({
  label,
  choices,
  value,
  onChange,
  field,
  disabled = false,
}: {
  label: string;
  choices: string[][];
  value: string;
  onChange: (value: string) => void;
  field?: string;
  disabled?: boolean;
}) {
  const groupId = useId();
  return (
    <div className="tb-segments" role="radiogroup" aria-label={label}>
      {choices.map(([key, label]) => (
        <label key={key} className={value === key ? "selected" : ""}>
          <input
            type="radio"
            data-field={field}
            name={groupId}
            value={key}
            checked={value === key}
            onChange={() => onChange(key)}
            disabled={disabled}
          />
          <span>{label}</span>
        </label>
      ))}
    </div>
  );
}
export function Modal({
  title,
  children,
  onClose,
  wide = false,
}: {
  title: string;
  children: ReactNode;
  onClose: () => void;
  wide?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const last = document.activeElement as HTMLElement | null;
    const dialog = ref.current;
    dialog?.showModal();
    return () => {
      dialog?.close();
      last?.focus();
    };
  }, []);
  return createPortal(
    <dialog
      ref={ref}
      aria-label={title}
      className={`tb-modal ${wide ? "wide" : ""}`}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
    >
      <header>
        <h2>{title}</h2>
        <Button id={`modal-close-${title}`} run={onClose} aria-label="关闭">
          ×
        </Button>
      </header>
      {children}
    </dialog>,
    document.body,
  );
}

export async function copyText(text: string) {
  try {
    if (navigator.clipboard) {
      await navigator.clipboard.writeText(text);
      return;
    }
  } catch {
    // WKWebView can decline Clipboard API access from a desktop origin.
  }
  const active = document.activeElement as HTMLElement | null;
  const box = document.createElement("textarea");
  box.value = text;
  box.readOnly = true;
  box.style.position = "fixed";
  box.style.opacity = "0";
  (active?.closest("dialog[open]") ?? document.body).append(box);
  try {
    box.select();
    if (!document.execCommand("copy")) throw new Error("复制失败");
  } finally {
    box.remove();
    active?.focus({ preventScroll: true });
  }
}

export async function choosePath(
  key: string,
  current: string,
  extensions: string[] = ["xlsx", "xls"],
  directory = false,
  multiple = false,
  saveFile = false,
  rememberDirectory = true,
): Promise<string | string[] | null> {
  const initial = await call<string>("ui.dialog.directory", { key, current });
  const options = {
    title: directory ? "选择目录" : saveFile ? "选择保存位置" : "选择文件",
    defaultPath: saveFile && current ? current : initial,
    filters: directory ? undefined : [{ name: "支持的文件", extensions }],
  };
  const selected = saveFile
    ? await save(options)
    : await open({ ...options, directory, multiple });
  if (rememberDirectory && selected)
    await call("ui.dialog.remember", {
      key,
      path: Array.isArray(selected) ? selected[0] : selected,
      directory,
      directory_only: true,
    });
  return selected;
}

const iso = (date: Date) =>
  `${String(date.getFullYear()).padStart(4, "0")}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
export function shiftDate(value: string, offset: number): string {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return "";
  const day = new Date(`${value}T12:00:00`);
  if (!Number.isFinite(day.getTime()) || iso(day) !== value) return "";
  day.setDate(day.getDate() + offset);
  return iso(day);
}

const parsed = (value: string) =>
  shiftDate(value, 0) ? new Date(`${value}T12:00:00`) : new Date();
export function DateFields({
  start,
  end,
  onChange,
  range = true,
  disabled = false,
  id = "dates",
  optional = false,
  label,
}: {
  start: string;
  end?: string;
  onChange: (start: string, end?: string) => void;
  range?: boolean;
  disabled?: boolean;
  id?: string;
  optional?: boolean;
  label: string;
}) {
  const [popup, setPopup] = useState<{
    stage: "start" | "end";
    anchor: "start" | "end";
  } | null>(null);
  const [cursor, setCursor] = useState({ value: "", side: 0 });
  const [errors, setErrors] = useState({ start: "", end: "" });
  const moveFocus = useRef(false);
  const lastValid = useRef({
    start: shiftDate(start, 0),
    end: shiftDate(end ?? "", 0),
  });
  const trigger = useRef<HTMLElement | null>(null);
  const [month, setMonth] = useState(
    () => new Date(parsed(start).getFullYear(), parsed(start).getMonth(), 1),
  );
  const [right, setRight] = useState(
    () => new Date(month.getFullYear(), month.getMonth() + 1, 1),
  );
  const [linked, setLinked] = useState(true);
  const box = useRef<HTMLDivElement>(null);
  const a = useRef<HTMLInputElement>(null);
  const b = useRef<HTMLInputElement>(null);
  useLayoutEffect(() => {
    if (!popup || !moveFocus.current) return;
    moveFocus.current = false;
    document
      .getElementById(`${id}-calendar-${cursor.side}-${cursor.value}`)
      ?.focus({ preventScroll: true });
  }, [id, popup, cursor]);
  useLayoutEffect(() => {
    if (!popup) return;
    const place = () => {
      const anchor = (popup.anchor === "start" ? a : b).current;
      const pane = box.current;
      if (!anchor || !pane) return;
      const rect = anchor.getBoundingClientRect();
      const scroller = anchor.closest(".page-content")?.getBoundingClientRect();
      if (
        rect.bottom < (scroller?.top ?? 0) ||
        rect.top > (scroller?.bottom ?? innerHeight)
      ) {
        setPopup(null);
        return;
      }
      const width = pane.offsetWidth;
      const height = pane.offsetHeight;
      const top =
        rect.bottom + height + 3 <= innerHeight - 8
          ? rect.bottom + 3
          : rect.top - height - 3;
      const left = Math.max(8, Math.min(rect.left, innerWidth - width - 8));
      pane.style.left = `${left}px`;
      pane.style.top = `${Math.max(8, top)}px`;
    };
    place();
    window.addEventListener("resize", place);
    document.addEventListener("scroll", place, true);
    return () => {
      window.removeEventListener("resize", place);
      document.removeEventListener("scroll", place, true);
    };
  }, [popup?.anchor]);
  useEffect(() => {
    if (a.current) a.current.value = start;
    const valid = shiftDate(start, 0);
    if (valid) lastValid.current.start = valid;
  }, [start]);
  useEffect(() => {
    if (b.current) b.current.value = end ?? "";
    const valid = shiftDate(end ?? "", 0);
    if (valid) lastValid.current.end = valid;
  }, [end]);
  useEffect(() => {
    if (!popup) return;
    const outside = (event: PointerEvent) => {
      if (
        !box.current?.contains(event.target as Node) &&
        event.target !== a.current &&
        event.target !== b.current &&
        !(
          event.target instanceof Element &&
          event.target.closest(`[data-calendar-trigger="${id}"]`)
        )
      )
        setPopup(null);
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [popup]);
  function dismiss(restoreFocus = false) {
    setPopup(null);
    if (restoreFocus) trigger.current?.focus();
  }
  function show(side: "start" | "end", control: HTMLElement, focusDay = false) {
    if (disabled) return;
    if (popup?.anchor === side && !focusDay) return;
    trigger.current = control;
    const raw = (side === "start" ? a : b).current?.value ?? "";
    const current = parsed(
      shiftDate(raw, 0) || lastValid.current[side] || lastValid.current.start,
    );
    const left = new Date(current.getFullYear(), current.getMonth(), 1);
    setMonth(left);
    setRight(new Date(left.getFullYear(), left.getMonth() + 1, 1));
    moveFocus.current = focusDay;
    setCursor({ side: 0, value: iso(current) });
    setPopup({ stage: side, anchor: side });
  }
  async function normalize(input: HTMLInputElement, side: "start" | "end") {
    const original = input.value;
    if (!original.trim()) {
      setErrors((previous) => ({ ...previous, [side]: "" }));
      onChange(
        side === "start" ? "" : (a.current?.value ?? start),
        side === "end" ? "" : (b.current?.value ?? end),
      );
      return;
    }
    try {
      const value = await call<string>("ui.date.normalize", {
        value: original,
      });
      if (!input.isConnected || input.value !== original) return;
      input.value = value;
      setErrors((previous) => ({ ...previous, [side]: "" }));
      onChange(
        side === "start" ? value : (a.current?.value ?? start),
        side === "end" ? value : (b.current?.value ?? end),
      );
    } catch (error) {
      if (input.isConnected && input.value === original)
        setErrors((previous) => ({ ...previous, [side]: String(error) }));
    }
  }
  function pick(value: string, both = false) {
    setErrors({ start: "", end: "" });
    if (range && both) {
      a.current!.value = value;
      b.current!.value = value;
      onChange(value, value);
      dismiss(true);
      return;
    }
    if (!range) {
      a.current!.value = value;
      onChange(value);
      dismiss(true);
      return;
    }
    if (popup?.stage === "start") {
      a.current!.value = value;
      onChange(value, b.current?.value ?? end);
      setPopup({ ...popup, stage: "end" });
    } else {
      let first = a.current?.value ?? start;
      let last = value;
      if (first && last < first) {
        last = first;
        first = value;
      }
      a.current!.value = first;
      b.current!.value = last;
      onChange(first, last);
      dismiss(true);
    }
  }
  function change(side: number, delta: number) {
    const base = side === 0 ? month : right;
    const next = new Date(base.getFullYear(), base.getMonth() + delta, 1);
    if (linked) {
      const first =
        side === 0
          ? next
          : new Date(next.getFullYear(), next.getMonth() - 1, 1);
      setMonth(first);
      setRight(new Date(first.getFullYear(), first.getMonth() + 1, 1));
    } else side === 0 ? setMonth(next) : setRight(next);
    setCursor({ side, value: iso(next) });
  }
  function moveDay(
    event: React.KeyboardEvent<HTMLButtonElement>,
    value: string,
    side: number,
  ) {
    const offsets: Record<string, number> = {
      ArrowLeft: -1,
      ArrowRight: 1,
      ArrowUp: -7,
      ArrowDown: 7,
    };
    const day = parsed(value);
    if (event.key in offsets) day.setDate(day.getDate() + offsets[event.key]);
    else if (event.key === "Home")
      day.setDate(day.getDate() - ((day.getDay() + 6) % 7));
    else if (event.key === "End")
      day.setDate(day.getDate() + 6 - ((day.getDay() + 6) % 7));
    else if (event.key === "PageUp" || event.key === "PageDown") {
      const date = day.getDate();
      day.setDate(1);
      day.setMonth(
        day.getMonth() +
          (event.key === "PageUp" ? -1 : 1) * (event.shiftKey ? 12 : 1),
      );
      const lastDay = new Date(
        day.getFullYear(),
        day.getMonth() + 1,
        0,
      ).getDate();
      day.setDate(Math.min(date, lastDay));
    } else return;
    event.preventDefault();
    const shown = side === 0 ? month : right;
    const difference =
      (day.getFullYear() - shown.getFullYear()) * 12 +
      day.getMonth() -
      shown.getMonth();
    if (difference) change(side, difference);
    moveFocus.current = true;
    setCursor({ value: iso(day), side });
  }
  const rangeError =
    range && shiftDate(start, 0) && shiftDate(end ?? "", 0) && start > end!
      ? "结束日期不能早于开始日期。"
      : "";
  const calendar = (current: Date, side: number) => {
    const offset =
      (new Date(current.getFullYear(), current.getMonth(), 1).getDay() + 6) % 7;
    return (
      <div className="calendar-month">
        <div className="calendar-nav">
          <Button
            run={() => change(side, -12)}
            aria-label={`${side ? "右侧" : "左侧"}上一年`}
          >
            «
          </Button>
          <Button
            run={() => change(side, -1)}
            aria-label={`${side ? "右侧" : "左侧"}上个月`}
          >
            ‹
          </Button>
          <strong>
            {current.getFullYear()}年{current.getMonth() + 1}月
          </strong>
          <Button
            run={() => change(side, 1)}
            aria-label={`${side ? "右侧" : "左侧"}下个月`}
          >
            ›
          </Button>
          <Button
            run={() => change(side, 12)}
            aria-label={`${side ? "右侧" : "左侧"}下一年`}
          >
            »
          </Button>
        </div>
        <div className="calendar-grid">
          {"一二三四五六日".split("").map((day) => (
            <span key={day}>{day}</span>
          ))}
          {Array.from({ length: 42 }, (_, n) => {
            const day = new Date(
              current.getFullYear(),
              current.getMonth(),
              n - offset + 1,
            );
            const value = iso(day);
            return (
              <button
                type="button"
                key={value}
                id={`${id}-calendar-${side}-${value}`}
                aria-label={`${side ? "右侧" : "左侧"} ${value}`}
                aria-pressed={value === start || value === end}
                tabIndex={
                  cursor.side === side && cursor.value === value ? 0 : -1
                }
                onKeyDown={(event) => moveDay(event, value, side)}
                onFocus={() => setCursor({ side, value })}
                className={`${day.getMonth() !== current.getMonth() ? "adjacent" : ""} ${value === start || value === end ? "selected" : ""} ${start && end && value > start && value < end ? "in-range" : ""}`}
                onClick={() => pick(value)}
              >
                {day.getDate()}
              </button>
            );
          })}
        </div>
      </div>
    );
  };
  return (
    <span className={`tb-dates ${range ? "" : "single"}`}>
      <input
        ref={a}
        id={`${id}-start`}
        aria-label={range ? `${label} 开始日期` : label}
        aria-invalid={!!errors.start || undefined}
        aria-describedby={errors.start ? `${id}-date-start-error` : undefined}
        onInput={(event) => {
          setErrors((previous) => ({ ...previous, start: "" }));
          onChange(event.currentTarget.value, b.current?.value ?? end);
        }}
        data-field={range ? "start_date" : id}
        defaultValue={start}
        disabled={disabled}
        onClick={(event) => show("start", event.currentTarget)}
        onBlur={(event) => {
          void normalize(event.target, "start");
        }}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown") {
            event.preventDefault();
            show("start", event.currentTarget, true);
          }
          if (event.key === "Escape") setPopup(null);
          if (event.key === "Enter") setPopup(null);
        }}
      />
      <Button
        data-calendar-trigger={id}
        aria-label={`选择${label}${range ? "开始日期" : ""}`}
        aria-haspopup="dialog"
        aria-expanded={popup?.anchor === "start"}
        disabled={disabled}
        run={() => {
          if (popup?.anchor === "start") dismiss();
          else show("start", document.activeElement as HTMLElement, true);
        }}
      >
        日历
      </Button>
      {range && (
        <>
          <span>至</span>
          <input
            ref={b}
            id={`${id}-end`}
            aria-label={`${label} 结束日期`}
            aria-invalid={!!(errors.end || rangeError) || undefined}
            aria-describedby={
              errors.end || rangeError ? `${id}-date-end-error` : undefined
            }
            onInput={(event) => {
              setErrors((previous) => ({ ...previous, end: "" }));
              onChange(a.current?.value ?? start, event.currentTarget.value);
            }}
            data-field="end_date"
            defaultValue={end}
            disabled={disabled}
            onClick={(event) => show("end", event.currentTarget)}
            onBlur={(event) => {
              void normalize(event.target, "end");
            }}
            onKeyDown={(event) => {
              if (event.key === "ArrowDown") {
                event.preventDefault();
                show("end", event.currentTarget, true);
              }
              if (event.key === "Escape" || event.key === "Enter")
                setPopup(null);
            }}
          />
          <Button
            data-calendar-trigger={id}
            aria-label={`选择${label}结束日期`}
            aria-haspopup="dialog"
            aria-expanded={popup?.anchor === "end"}
            disabled={disabled}
            run={() => {
              if (popup?.anchor === "end") dismiss();
              else show("end", document.activeElement as HTMLElement, true);
            }}
          >
            日历
          </Button>
        </>
      )}
      {errors.start && (
        <span className="date-error" id={`${id}-date-start-error`} role="alert">
          {errors.start}
        </span>
      )}
      {(errors.end || rangeError) && (
        <span className="date-error" id={`${id}-date-end-error`} role="alert">
          {errors.end || rangeError}
        </span>
      )}
      {popup &&
        createPortal(
          <div
            ref={box}
            className="tb-calendar"
            role="dialog"
            aria-label="选择日期"
            onKeyDown={(event) => {
              if (event.key === "Escape") {
                event.stopPropagation();
                dismiss(true);
              }
            }}
          >
            <div className="calendar-months">
              {calendar(month, 0)}
              {range && calendar(right, 1)}
            </div>
            {range && (
              <div className="calendar-foot">
                <span>
                  {popup.stage === "start"
                    ? "请选择开始日期"
                    : "请选择结束日期"}
                  {optional ? "（开始日期可留空）" : ""}
                </span>
                <Check label="翻月联动" value={linked} onChange={setLinked} />
              </div>
            )}
            <Button run={() => pick(iso(new Date()), range)}>
              {range ? "起止均设为今天" : "今天"}
            </Button>
          </div>,
          document.body,
        )}
    </span>
  );
}
