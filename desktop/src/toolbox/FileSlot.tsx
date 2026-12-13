import { useEffect, useRef, useState, type ReactNode } from "react";
import { invoke } from "@tauri-apps/api/core";
import { message } from "@tauri-apps/plugin-dialog";
import { call } from "../api";
import { Button, copyText } from "./controls";
import { Icon } from "./icons";

const cleanPath = (path: string) => path.replace(/\/+$/, "");
const fileName = (path: string) => cleanPath(path).split("/").pop() || path;
const parentHint = (path: string) => {
  const parts = cleanPath(path).split("/").filter(Boolean);
  parts.pop();
  return parts.slice(-2).join("/");
};

export function FileSlot({
  field,
  label,
  value,
  directory = false,
  saveFile = false,
  disabled = false,
  extensions,
  detail,
  onChoose,
  onChange,
  onBlur,
  openDirOnly = false,
  workbookDir = false,
  editableWhenEmpty = false,
  extraActions,
}: {
  field: string;
  label: string;
  value: string;
  directory?: boolean;
  saveFile?: boolean;
  disabled?: boolean;
  extensions?: string[];
  detail?: ReactNode;
  onChoose: () => void;
  onChange: (value: string) => void;
  onBlur?: (value: string) => void;
  openDirOnly?: boolean;
  workbookDir?: boolean;
  editableWhenEmpty?: boolean;
  extraActions?: ReactNode;
}) {
  const text = String(value ?? "");
  const [editing, setEditing] = useState(false);
  const [copied, setCopied] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(timer);
  }, [copied]);

  useEffect(() => {
    if (editing) {
      inputRef.current?.focus();
      inputRef.current?.select();
    }
  }, [editing]);

  useEffect(() => {
    if (inputRef.current && inputRef.current.value !== text) {
      inputRef.current.value = text;
    }
  }, [text]);

  async function revealInFinder() {
    if (!text.trim()) return;
    try {
      const target = await call<string>("ui.business.directory", {
        path: text,
        workbook: workbookDir || !directory,
      });
      await invoke("open_path", { path: target });
    } catch (error) {
      await message(String(error), { title: "目录无效", kind: "error" });
    }
  }

  const showInput = editing || (editableWhenEmpty && !text);
  const extHint = extensions?.length
    ? extensions.map((ext) => `.${ext}`).join(" / ")
    : ".xlsx / .xls";

  return (
    <div
      className="file-slot-row"
      data-drop-field={!directory && !saveFile ? field : undefined}
    >
      <label className="file-slot-label" htmlFor={`field-${field}`}>
        {label}
      </label>
      <div className="file-slot-main">
        {showInput ? (
          <div className="file-slot-edit">
            <input
              ref={inputRef}
              id={`field-${field}`}
              data-field={field}
              aria-label={label}
              defaultValue={text}
              placeholder={
                directory
                  ? "输入或选择目录路径"
                  : `点击右侧选择或拖入 ${extHint}，也可粘贴路径`
              }
              disabled={disabled}
              onInput={(event) => onChange(event.currentTarget.value)}
              onBlur={(event) => {
                onBlur?.(event.currentTarget.value);
                setEditing(false);
              }}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === "Escape") {
                  event.preventDefault();
                  event.currentTarget.blur();
                }
              }}
            />
            {!openDirOnly && (
              <Button
                variant="quiet"
                icon={<Icon name={directory ? "folder" : "file"} size={14} />}
                disabled={disabled}
                run={onChoose}
              >
                {directory ? "选择目录" : saveFile ? "选择位置" : "选择"}
              </Button>
            )}
          </div>
        ) : (
          <div className={`file-slot ${text ? "filled" : "empty"}`}>
            <input
              type="hidden"
              id={`field-${field}`}
              data-field={field}
              value={text}
            />
            <button
              type="button"
              className="file-slot-hit"
              disabled={disabled}
              title={text || (directory ? "点击选择目录" : "点击选择或拖入文件")}
              aria-label={text ? `${label}：${fileName(text)}` : `选择${label}`}
              onClick={() => {
                if (openDirOnly) void revealInFinder();
                else onChoose();
              }}
            >
              <Icon
                name={directory ? "folder" : text ? "file" : "plus"}
                size={14}
              />
              {text ? (
                <>
                  <span className="file-slot-name">{fileName(text)}</span>
                  {!detail && parentHint(text) && (
                    <span className="file-slot-meta">{parentHint(text)}</span>
                  )}
                </>
              ) : (
                <span className="file-slot-placeholder">
                  {directory
                    ? "点击选择目录"
                    : saveFile
                      ? "点击选择输出位置"
                      : `点击选择或拖入 ${extHint}`}
                </span>
              )}
            </button>
            {detail && <div className="file-slot-detail">{detail}</div>}
            <div className="file-slot-actions hover-reveal">
              {extraActions}
              {text && (
                <>
                  <Button
                    variant="quiet"
                    className="micro-action"
                    icon={<Icon name={copied ? "check" : "copy"} size={14} />}
                    aria-label={`复制${label}路径`}
                    title={copied ? "已复制路径" : "复制完整路径"}
                    run={() => {
                      void copyText(text).then(
                        () => setCopied(true),
                        () => {},
                      );
                    }}
                  >
                    {null}
                  </Button>
                  <Button
                    variant="quiet"
                    className="micro-action"
                    icon={<Icon name="external" size={14} />}
                    aria-label={`打开${label}所在目录`}
                    title="在访达中打开所在目录"
                    run={() => void revealInFinder()}
                  >
                    {null}
                  </Button>
                </>
              )}
              {!openDirOnly && (
                <>
                  <Button
                    variant="quiet"
                    className="micro-action"
                    icon={<Icon name="edit" size={14} />}
                    aria-label={`手动编辑${label}路径`}
                    title="手动编辑路径"
                    disabled={disabled}
                    run={() => setEditing(true)}
                  >
                    {null}
                  </Button>
                  {text && (
                    <Button
                      variant="quiet"
                      className="micro-action"
                      disabled={disabled}
                      run={onChoose}
                    >
                      更换
                    </Button>
                  )}
                </>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
