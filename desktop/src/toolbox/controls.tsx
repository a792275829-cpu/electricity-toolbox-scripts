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
  const [popup, setPopup] = useState<{ draftStart: string | null } | null>(
    null,
  );
  const [cursor, setCursor] = useState({ value: "", side: 0 });
  const [errors, setErrors] = useState({ start: "", end: "" });
  const moveFocus = useRef(false);
  const lastValid = useRef({
    start: shiftDate(start, 0),
    end: shiftDate(end ?? "", 0),
  });
  const trigger = useRef<HTMLElement | null>(null);
  const calendarButton = useRef<HTMLButtonElement>(null);
  const isOpen = popup !== null;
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
    if (!isOpen) return;
    const place = () => {
      const anchor = a.current;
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
  }, [isOpen, popup?.draftStart]);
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
    if (!isOpen) return;
    const outside = (event: PointerEvent) => {
      if (
        !box.current?.contains(event.target as Node) &&
        (range || event.target !== a.current) &&
        !calendarButton.current?.contains(event.target as Node)
      )
        setPopup(null);
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [isOpen, range]);
  function dismiss(restoreFocus = false) {
    setPopup(null);
    if (restoreFocus) trigger.current?.focus();
  }
  function show(side: "start" | "end", control: HTMLElement, focusDay = false) {
    if (disabled) return;
    if (popup && !focusDay) return;
    trigger.current = control;
    const raw = (side === "start" ? a : b).current?.value ?? "";
    const current = parsed(
      shiftDate(raw, 0) ||
        lastValid.current[side] ||
        lastValid.current.start ||
        shiftDate(b.current?.value ?? "", 0),
    );
    const left = new Date(current.getFullYear(), current.getMonth(), 1);
    setMonth(left);
    setRight(new Date(left.getFullYear(), left.getMonth() + 1, 1));
    moveFocus.current = focusDay;
    setCursor({ side: 0, value: iso(current) });
    const first = shiftDate(a.current?.value ?? start, 0);
    setPopup({
      draftStart: side === "end" && (first || optional) ? first : null,
    });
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
    if (!popup) return;
    if (range && !both && popup.draftStart === null) {
      setPopup({ draftStart: value });
      return;
    }
    let first = both || !range ? value : (popup.draftStart ?? "");
    let last = value;
    if (range && first && last < first) [first, last] = [last, first];
    setErrors({ start: "", end: "" });
    a.current!.value = first;
    if (range) b.current!.value = last;
    onChange(first, range ? last : undefined);
    dismiss(true);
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
  const selectingEnd = !!popup && popup.draftStart !== null;
  const highlightedStart = selectingEnd ? popup.draftStart : start;
  const highlightedEnd = selectingEnd || !range ? undefined : end;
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
            const selected =
              value === highlightedStart || value === highlightedEnd;
            const inRange =
              highlightedStart &&
              highlightedEnd &&
              value > highlightedStart &&
              value < highlightedEnd;
            return (
              <button
                type="button"
                key={value}
                id={`${id}-calendar-${side}-${value}`}
                aria-label={`${side ? "右侧" : "左侧"} ${value}`}
                aria-pressed={selected}
                tabIndex={
                  cursor.side === side && cursor.value === value ? 0 : -1
                }
                onKeyDown={(event) => moveDay(event, value, side)}
                onFocus={() => setCursor({ side, value })}
                className={`${day.getMonth() !== current.getMonth() ? "adjacent" : ""} ${selected ? "selected" : ""} ${inRange ? "in-range" : ""}`}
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
        onClick={
          range ? undefined : (event) => show("start", event.currentTarget)
        }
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
        </>
      )}
      <Button
        ref={calendarButton}
        id={`${id}-calendar-trigger`}
        aria-label={`选择${label}`}
        aria-haspopup="dialog"
        aria-expanded={isOpen}
        aria-controls={isOpen ? `${id}-calendar-popup` : undefined}
        disabled={disabled}
        run={() => {
          if (isOpen) dismiss(true);
          else if (calendarButton.current)
            show("start", calendarButton.current, true);
        }}
      >
        日历
      </Button>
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
            id={`${id}-calendar-popup`}
            className="tb-calendar"
            role="dialog"
            aria-label={range ? "选择日期范围" : "选择日期"}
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
                <span role="status">
                  {selectingEnd ? "请选择结束日期" : "请选择开始日期"}
                </span>
                <Check label="翻月联动" value={linked} onChange={setLinked} />
              </div>
            )}
            {range && optional && !selectingEnd && (
              <Button
                run={() => {
                  moveFocus.current = true;
                  setPopup({ draftStart: "" });
                }}
              >
                仅选结束日期
              </Button>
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
