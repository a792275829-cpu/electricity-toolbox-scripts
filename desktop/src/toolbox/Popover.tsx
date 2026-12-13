import {
  useEffect,
  useId,
  useRef,
  type ReactNode,
} from "react";

export function Popover({
  open,
  onOpenChange,
  trigger,
  children,
  placement = "top-start",
  className = "",
  label,
  keepMounted = true,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  trigger: (props: {
    "aria-expanded": boolean;
    "aria-controls": string;
    onClick: () => void;
  }) => ReactNode;
  children: ReactNode;
  placement?: "top-start" | "top-end" | "bottom-start" | "bottom-end";
  className?: string;
  label: string;
  keepMounted?: boolean;
}) {
  const id = useId();
  const wrap = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      if (!wrap.current?.contains(event.target as Node)) onOpenChange(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        onOpenChange(false);
        wrap.current?.querySelector<HTMLElement>("button")?.focus();
      }
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open, onOpenChange]);

  return (
    <div className="tb-popover-wrap" ref={wrap}>
      {trigger({
        "aria-expanded": open,
        "aria-controls": id,
        onClick: () => onOpenChange(!open),
      })}
      {(keepMounted || open) && (
        <div
          id={id}
          role="dialog"
          aria-label={label}
          data-popover-panel="true"
          hidden={!open}
          className={`tb-popover ${placement} ${className}`}
        >
          {children}
        </div>
      )}
    </div>
  );
}
