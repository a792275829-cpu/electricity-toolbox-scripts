import { createPortal } from "react-dom";
import { FileListCard } from "./FileListCard";
import { FileSlot } from "./FileSlot";
import { Icon } from "./icons";
import { Popover } from "./Popover";
import { getCurrentWebview } from "@tauri-apps/api/webview";
import { invoke } from "@tauri-apps/api/core";
import { message } from "@tauri-apps/plugin-dialog";
import { call } from "../api";
import {
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from "react";
import {
  Button,
  Check,
  DateFields,
  Segments,
  choosePath,
  shiftDate,
} from "./controls";
import type { Tool, Values } from "./types";

const fileName = (path: string) =>
  path.replace(/\/+$/, "").split("/").pop() || path;
const stations = [
  ["guihu", "归湖"],
  ["tuolian", "鮀莲"],
  ["haifeng", "海风"],
];
const reportInputs = [
  ["online_workbook", "前一日（上网电量）", -1],
  ["day_ahead_workbook", "报告日（日前电量/价格）", 0],
  ["daily_workbook", "前两日（日清数据）", -2],
] as const;
const reportSources = [
  ["day_report", "D 日收益表", 0],
  ["previous_report", "D-1 日收益表", -1],
  ["d2_report", "D-2 日收益表", -2],
] as const;

export function TextField({
  field,
  value,
  onChange,
  onBlur,
  disabled = false,
  type = "text",
  label,
  readOnly = false,
  list,
  errorId,
  placeholder,
  min,
  max,
  step,
}: {
  field: string;
  value: any;
  onChange: (value: string) => void;
  onBlur?: (value: string) => void;
  disabled?: boolean;
  type?: string;
  label?: string;
  readOnly?: boolean;
  list?: string;
  errorId?: string;
  placeholder?: string;
  min?: number;
  max?: number;
  step?: number;
}) {
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (ref.current && ref.current.value !== String(value ?? ""))
      ref.current.value = String(value ?? "");
  }, [value]);
  return (
    <input
      ref={ref}
      id={`field-${field}`}
      data-field={field}
      aria-label={label ?? field}
      aria-invalid={errorId ? true : undefined}
      aria-describedby={errorId}
      type={type}
      defaultValue={value ?? ""}
      placeholder={placeholder}
      min={min}
      max={max}
      step={step}
      onInput={(event) => onChange(event.currentTarget.value)}
      onBlur={onBlur && ((event) => onBlur(event.currentTarget.value))}
      disabled={disabled}
      readOnly={readOnly}
      list={list}
    />
  );
}

type Props = {
  headerSlot?: HTMLDivElement | null;
  actionSlot?: HTMLDivElement | null;
  tool: Tool;
  values: Values;
  setValues: (patch: Values) => void;
  busy: boolean;
  matching?: boolean;
  run: (action?: string) => void;
  openOutput: () => void;
  autoMatch: () => void;
  manual: () => void;
  editor: () => void;
  reportDate: (path: string, reportError?: boolean) => void;
  resultPaths?: string[];
  uploadPreview?: {
    source: string;
    groups: {
      unit: string;
      target: string;
      files: string[];
      duplicates: string[];
    }[];
  };
};

export function PageForms(props: Props) {
  const {
    tool,
    values: v,
    setValues: update,
    busy,
    run,
    openOutput,
    autoMatch,
    manual,
    editor,
    reportDate,
  } = props;
  const id = tool.id;
  const pdfPath = id === "daily-pdf-parser" ? String(v.pdf_path ?? "") : "";
  const [pdfDate, setPdfDate] = useState({ path: "", date: "" });
  const [guardOpen, setGuardOpen] = useState(false);
  const [paramOpen, setParamOpen] = useState(false);
  const [gdStep, setGdStep] = useState<"update" | "predict">("predict");

  useEffect(() => {
    setGuardOpen(false);
    setParamOpen(false);
  }, [id]);

  useEffect(() => {
    if (!pdfPath) return;
    let ignored = false;
    const timer = setTimeout(() => {
      void call<string>("ui.daily.date", { path: pdfPath })
        .then((date) => {
          if (!ignored) setPdfDate({ path: pdfPath, date });
        })
        .catch(() => {
          if (!ignored) setPdfDate({ path: pdfPath, date: "" });
        });
    }, 250);
    return () => {
      ignored = true;
      clearTimeout(timer);
    };
  }, [pdfPath]);

  const action = (
    label: string,
    handler: () => void,
    field?: string,
    quiet = false,
  ) => (
    <Button
      key={label}
      variant={quiet ? "quiet" : "secondary"}
      data-field={field}
      icon={
        label.startsWith("打开") ? (
          <Icon name="external" size={14} />
        ) : undefined
      }
      disabled={busy && !label.startsWith("打开")}
      run={handler}
    >
      {label}
    </Button>
  );

  const businessAction = (
    label: string,
    taskAction = "run",
    primary = true,
  ) => (
    <Button
      id={`${id}-action-${taskAction}`}
      data-action={taskAction}
      primary={primary}
      icon={primary ? <Icon name="play" size={14} /> : undefined}
      shortcut={primary ? "⌘↩" : undefined}
      disabled={busy}
      run={() => run(taskAction)}
    >
      {label}
    </Button>
  );

  const writeGuardCapsule = () => {
    const overwrite = !!v.overwrite;
    const backup = !!v.create_backup;
    const nonDefault = overwrite || !backup;
    const summary = [
      overwrite ? "覆盖开" : null,
      backup ? "备份开" : "备份关",
    ]
      .filter(Boolean)
      .join(" · ");
    return (
      <Popover
        open={guardOpen}
        onOpenChange={setGuardOpen}
        placement="top-start"
        label="写入保护选项"
        trigger={(triggerProps) => (
          <button
            type="button"
            className={`capsule-trigger ${nonDefault ? "warning" : ""}`}
            title="调整覆盖与备份保护选项"
            {...triggerProps}
          >
            {nonDefault && <Icon name="warning" size={14} />}
            <span>{summary}</span>
            <Icon name="chevron" size={14} />
          </button>
        )}
      >
        <p className="popover-heading">写入保护选项</p>
        <div className="popover-stack">
          <Check
            label="覆盖非空单元格"
            field="overwrite"
            value={overwrite}
            onChange={(value) => update({ overwrite: value })}
          />
          <Check
            label="写入前生成时间戳备份"
            field="create_backup"
            value={backup}
            onChange={(value) => update({ create_backup: value })}
          />
        </div>
      </Popover>
    );
  };

  const dates = (
    label: string,
    single?: string,
    optional = false,
    extra?: ReactNode,
  ) => (
    <div className="form-row">
      <label htmlFor={`${single ?? id}-start`}>{label}</label>
      <DateFields
        label={label}
        key={id + single}
        id={single ?? id}
        start={String(v[single ?? "start_date"] ?? "")}
        end={String(v.end_date ?? "")}
        range={!single}
        optional={optional}
        disabled={busy}
        onChange={(start, end) =>
          update(
            single ? { [single]: start } : { start_date: start, end_date: end },
          )
        }
      />
      {extra}
    </div>
  );

  async function applyPaths(
    field: string,
    paths: string[],
    directory = false,
    multiple = false,
  ) {
    const key = `${id}.${field}`;
    if (id === "group-upload" && field === "files") {
      const inspected = await call<Values>("ui.group.inspect", {
        files: paths,
      });
      update(inspected);
      if (inspected._selection)
        await call("ui.dialog.remember", {
          key,
          paths: inspected.files,
          path: paths[0],
        });
      return;
    }
    const value = multiple
      ? [...new Set([...(v[field] ?? []), ...paths])]
      : paths[0];
    update({ [field]: value });
    if (!directory && id !== "private-batch-upload")
      await call("ui.dialog.remember", {
        key,
        path: paths[0],
        ...(multiple ? { paths: value } : {}),
      });
    if (id === "daily-pdf-parser" && field === "pdf_path")
      update({
        output_path: await call<string>("ui.daily.output", {
          path: paths[0],
        }),
      });
    if (id === "market-report" && field === "day_report") reportDate(paths[0]);
  }

  const drag = useRef<
    (paths: string[], x: number, y: number, dropping: boolean) => void
  >(() => {});
  const highlighted = useRef<HTMLElement | null>(null);
  function highlight(target: HTMLElement | null) {
    if (highlighted.current === target) return;
    highlighted.current?.removeAttribute("data-drag-over");
    if (target) target.dataset.dragOver = "true";
    highlighted.current = target;
  }
  drag.current = (paths, x, y, dropping) => {
    if (busy || !paths.length || document.querySelector("dialog[open]")) {
      highlight(null);
      return;
    }
    const point = document.elementFromPoint(
      x / devicePixelRatio,
      y / devicePixelRatio,
    );
    const page = point?.closest("main[data-tool]");
    if (page?.getAttribute("data-tool") !== id) {
      highlight(null);
      return;
    }
    const node = point?.closest<HTMLElement>("[data-drop-field]") ?? null;
    const target = node?.dataset.dropField;
    const fields = [...page.querySelectorAll<HTMLElement>("[data-drop-field]")]
      .filter((item) => item.getClientRects().length > 0)
      .map((item) => item.dataset.dropField!);
    const compatible = tool.fields.filter(
      (field) =>
        fields.includes(field.key) &&
        (!target || target === field.key) &&
        ["file", "files"].includes(field.kind) &&
        (field.kind === "files"
          ? id !== "group-upload" || paths.length === 1
          : paths.length === 1) &&
        paths.every((path) =>
          (field.key === "topology_path"
            ? ["md", "json"]
            : (field.extensions ?? ["xlsx", "xls"])
          ).some((extension) => path.toLowerCase().endsWith(`.${extension}`)),
        ),
    );
    highlight(!dropping && compatible.length === 1 ? node : null);
    if (!dropping) return;
    if (compatible.length !== 1) {
      if (fields.length)
        void message("请将支持的文件直接拖到对应的文件选择项。", {
          title: "选择文件",
          kind: "warning",
        });
      return;
    }
    const field = compatible[0];
    void applyPaths(
      field.key,
      paths,
      false,
      field.kind === "files" && id !== "group-upload",
    ).catch((cause) =>
      message(String(cause), { title: "选择文件失败", kind: "error" }),
    );
  };

  useEffect(() => {
    let active = true;
    let paths: string[] = [];
    try {
      const subscribe = getCurrentWebview().onDragDropEvent(({ payload }) => {
        if (!active) return;
        if (payload.type === "leave") {
          paths = [];
          highlight(null);
          return;
        }
        if (payload.type === "enter") paths = payload.paths;
        drag.current(
          payload.type === "drop" ? payload.paths : paths,
          payload.position.x,
          payload.position.y,
          payload.type === "drop",
        );
        if (payload.type === "drop") paths = [];
      });
      void subscribe.catch(() => {});
      return () => {
        active = false;
        highlight(null);
        void subscribe.then((dispose) => dispose()).catch(() => {});
      };
    } catch {
      return;
    }
  }, []);

  async function choose(
    field: string,
    directory = false,
    multiple = false,
    extensions?: string[],
    saveFile = false,
  ) {
    try {
      const selected = await choosePath(
        `${id}.${field}`,
        String(v[field] ?? ""),
        extensions ??
          tool.fields.find((f) => f.key === field)?.extensions ?? [
            "xlsx",
            "xls",
          ],
        directory,
        multiple,
        saveFile,
        directory || id === "private-batch-upload",
      );
      if (selected)
        await applyPaths(
          field,
          Array.isArray(selected) ? selected : [selected],
          directory,
          multiple,
        );
    } catch (error) {
      await message(String(error), { title: "选择文件失败", kind: "error" });
    }
  }

  const slot = (
    field: string,
    label: string,
    options: {
      directory?: boolean;
      extensions?: string[];
      saveFile?: boolean;
      detail?: ReactNode;
      openDirOnly?: boolean;
      workbookDir?: boolean;
    } = {},
  ) => (
    <FileSlot
      key={field}
      field={field}
      label={label}
      value={String(v[field] ?? "")}
      directory={options.directory}
      saveFile={options.saveFile}
      extensions={
        options.extensions ??
        tool.fields.find((item) => item.key === field)?.extensions
      }
      detail={options.detail}
      disabled={busy}
      openDirOnly={options.openDirOnly}
      workbookDir={options.workbookDir}
      onChoose={() =>
        void choose(
          field,
          !!options.directory,
          false,
          options.extensions,
          !!options.saveFile,
        )
      }
      onChange={(value) => {
        update({ [field]: value });
        if (field === "day_report") update({ _report_date: "" });
      }}
      onBlur={
        field === "day_report"
          ? (value) => reportDate(value, false)
          : undefined
      }
    />
  );

  const selectedFiles = (v.files ?? []) as string[];
  const updateFiles = (paths: string[]) => {
    update({
      files: paths,
      ...(id === "group-upload" ? { _selection: "", _summary: "" } : {}),
    });
    if (id !== "private-batch-upload")
      void call("ui.dialog.remember", { key: `${id}.files`, paths }).catch(
        (error) =>
          message(String(error), { title: "保存文件选择失败", kind: "error" }),
      );
  };
  const files = (extensions: string[], extra?: ReactNode) => (
    <FileListCard
      paths={selectedFiles}
      extensions={extensions}
      chooseLabel={id === "group-upload" ? "选择能销文件" : undefined}
      choose={() =>
        void choose("files", false, id !== "group-upload", extensions)
      }
      clear={() => updateFiles([])}
      remove={(path) =>
        updateFiles(selectedFiles.filter((file) => file !== path))
      }
      disabled={busy}
      actions={extra}
    />
  );
  const fileRows = (list: string[]) => (
    <ul className="work-file-list">
      {list.map((file) => (
        <li key={file} title={file}>
          {fileName(file)}
        </li>
      ))}
    </ul>
  );

  const start = String(v.start_date ?? "");
  const end = String(v.end_date ?? "");
  let body: ReactNode;
  let dockActions: ReactNode;
  let headerActions: ReactNode;

  if (id === "online-energy") {
    dockActions = (
      <>
        {action("打开输出目录", openOutput, undefined, true)}
        {businessAction("开始导出")}
      </>
    );
    body = (
      <section className="section-block">
        {dates("导出日期")}
        <p className="field-hint">
          点击日期框弹出双月日历，或直接输入 YYYY-MM-DD。
        </p>
      </section>
    );
  } else if (id === "wind-forecast") {
    dockActions = (
      <>
        {action("打开输出目录", openOutput, undefined, true)}
        {businessAction("生成截图")}
      </>
    );
    body = (
      <section className="section-block">
        {dates("运行日期", "run_date")}
      </section>
    );
  } else if (id === "market-table") {
    dockActions = (
      <>
        {writeGuardCapsule()}
        {businessAction("开始更新")}
      </>
    );
    body = (
      <section className="section-block">
        {dates("日前日期")}
        {slot("workbook", "市场 Excel")}
      </section>
    );
  } else if (["spot-price", "power-benefit", "transaction-info"].includes(id)) {
    const transaction = id === "transaction-info";
    const benefit = id === "power-benefit";
    const selectedCount = stations.filter(
      ([key]) => !!v[key + "_selected"],
    ).length;
    dockActions = (
      <>
        {writeGuardCapsule()}
        {action("打开工作簿目录", openOutput, undefined, true)}
        {businessAction("抓取并更新")}
      </>
    );
    body = transaction ? (
      <section className="section-block">
        {slot("workbook", "目标工作簿")}
        {dates("日前日期", undefined, true)}
        {shiftDate(end, -3) && (
          <p className="badge info date-context">
            日前 {start || "按表接续"} 至 {end} · 实际{" "}
            {shiftDate(start, -3) || "按表接续"} 至 {shiftDate(end, -3)}
          </p>
        )}
      </section>
    ) : (
      <>
        <section className="section-block">
          {dates(benefit ? "日期范围" : "更新日期", undefined, benefit)}
        </section>
        <section className="section-block">
          <div className="section-head">
            <span>场站工作簿（已选 {selectedCount} / 3）</span>
            <span className="muted">支持直接拖入 .xlsx</span>
          </div>
          {stations.map(([key, name]) => {
            const checked = !!v[key + "_selected"];
            const workbookField = `${key}_workbook`;
            return (
              <div
                className={`station-row ${checked ? "active" : "collapsed"}`}
                key={key}
              >
                <div className="station-line">
                  <Check
                    label={name}
                    field={`${key}_selected`}
                    value={checked}
                    onChange={(selected) =>
                      update({ [`${key}_selected`]: selected })
                    }
                  />
                  {checked ? (
                    <div className="station-slot-wrap">
                      {slot(workbookField, `${name}工作簿`)}
                      {props.resultPaths?.includes(v[workbookField]) && (
                        <Button
                          variant="quiet"
                          className="station-result"
                          icon={<Icon name="external" size={14} />}
                          run={() => {
                            const targetPath = v[workbookField];
                            void invoke("open_path", { path: targetPath }).catch(
                              (error) =>
                                message(String(error), {
                                  title: "打开工作簿失败",
                                  kind: "error",
                                }),
                            );
                          }}
                        >
                          查看工作簿
                        </Button>
                      )}
                    </div>
                  ) : (
                    <>
                      <input
                        type="hidden"
                        data-field={workbookField}
                        value={String(v[workbookField] ?? "")}
                      />
                      <span className="muted station-collapsed-hint">
                        {v[workbookField]
                          ? `已记忆 ${fileName(String(v[workbookField]))} · 勾选以启用`
                          : "勾选后展开工作簿设置"}
                      </span>
                    </>
                  )}
                </div>
                {benefit && key === "haifeng" && checked && (
                  <p className="input-notice">
                    {start
                      ? "海风将覆盖所选日期内目标列的值及公式。"
                      : "海风已选，请填写开始日期。"}
                  </p>
                )}
              </div>
            );
          })}
        </section>
      </>
    );
  } else if (id === "guangdong-price") {
    const forecastStart = shiftDate(v.run_date, 1);
    const count = Number(v.forecast_days);
    const forecastEnd = shiftDate(v.run_date, count);
    const months = Number(v.training_months);
    const paramSummary = `${months > 0 ? `训练 ${months} 月` : "自动训练"} · 预测 ${count || 15} 天`;
    const paramNonDefault = (months > 0 && Number.isFinite(months)) || count !== 15;
    const modeSwitch = (
      <Segments
        label="执行阶段"
        choices={[
          ["update", "1. 补齐数据总表"],
          ["predict", "2. 运行日前预测"],
        ]}
        value={gdStep}
        disabled={busy}
        onChange={(next) => setGdStep(next as "update" | "predict")}
      />
    );
    headerActions = modeSwitch;
    dockActions = (
      <>
        <Popover
          open={paramOpen}
          onOpenChange={setParamOpen}
          placement="top-start"
          label="建模参数"
          trigger={(triggerProps) => (
            <button
              type="button"
              className={`capsule-trigger ${paramNonDefault ? "info" : ""}`}
              title="调整滚动训练月数与预测天数"
              {...triggerProps}
            >
              <Icon name="settings" size={14} />
              <span>{paramSummary}</span>
              <Icon name="chevron" size={14} />
            </button>
          )}
        >
          <p className="popover-heading">建模参数（默认无需修改）</p>
          <div className="popover-form">
            <div className="form-row">
              <label htmlFor="field-training_months">
                滚动训练月数（0 为自动）
              </label>
              <TextField
                field="training_months"
                label="滚动训练月数"
                type="number"
                min={0}
                step={1}
                value={v.training_months}
                onChange={(value) => update({ training_months: value })}
              />
            </div>
            <div className="form-row">
              <label htmlFor="field-forecast_days">预测天数（1–15）</label>
              <TextField
                field="forecast_days"
                label="预测天数"
                type="number"
                min={1}
                max={15}
                step={1}
                value={v.forecast_days}
                onChange={(value) => update({ forecast_days: value })}
              />
            </div>
          </div>
        </Popover>
        {action("打开预测目录", openOutput, undefined, true)}
        {gdStep === "predict" ? (
          <>
            {businessAction("先补齐总表", "update", false)}
            {businessAction("运行日前预测", "predict", true)}
          </>
        ) : (
          <>
            {businessAction("运行日前预测", "predict", false)}
            {businessAction("补齐数据总表", "update", true)}
          </>
        )}
      </>
    );
    body = (
      <>
        {!props.headerSlot && (
          <div className="inline-mode-switch">{modeSwitch}</div>
        )}
        <section className="section-block">
          <div className="section-head">
            <span>共享上下文</span>
          </div>
          {dates(
            "运行日 D",
            "run_date",
            false,
            forecastStart &&
              Number.isInteger(count) &&
              count >= 1 &&
              count <= 15 && (
                <span className="badge info" role="status">
                  预测 {forecastStart}
                  {count > 1 ? ` 至 ${forecastEnd}` : ""}
                </span>
              ),
          )}
          {slot("master_workbook", "数据总表", {
            openDirOnly: true,
            workbookDir: true,
          })}
        </section>
        <section
          className="section-block"
          hidden={gdStep !== "predict"}
        >
          <div className="section-head">
            <span>预测输出</span>
          </div>
          {slot("prediction_output_dir", "输出目录", { directory: true })}
        </section>
      </>
    );
  } else if (id === "summary-upload" || id === "daily-pdf-parser") {
    const summary = id === "summary-upload";
    const labels: Record<string, string | undefined> = summary
      ? { summary: "开始汇总", upload: "开始上传", both: "汇总并上传" }
      : { both: "解析并上传", parse: "开始解析", upload: "上传已有文件" };
    const preview =
      props.uploadPreview?.source === String(v.input_dir ?? "").trim()
        ? props.uploadPreview
        : undefined;
    const count = preview?.groups.reduce(
      (sum, group) => sum + group.files.length,
      0,
    );
    const uploadMode = v.mode === "upload";
    dockActions = (
      <>
        {action("打开输出目录", openOutput, undefined, true)}
        {summary &&
          v.mode !== "summary" &&
          businessAction("预览上传文件", "preview", false)}
        {businessAction(labels[v.mode] ?? "开始执行")}
      </>
    );
    body = (
      <>
        <section className="section-block">
          <div className="form-row">
            <label>执行功能</label>
            <Segments
              label="执行功能"
              field="mode"
              choices={
                summary
                  ? [
                      ["summary", "仅汇总"],
                      ["upload", "仅上传"],
                      ["both", "汇总并上传"],
                    ]
                  : [
                      ["both", "解析并上传"],
                      ["parse", "仅解析"],
                      ["upload", "仅上传"],
                    ]
              }
              value={v.mode}
              onChange={(mode) => update({ mode })}
            />
          </div>
          {summary ? (
            slot("input_dir", "复盘文件夹", { directory: true })
          ) : (
            <>
              {slot("pdf_path", "运行日报 PDF", {
                extensions: ["pdf"],
                detail: v.pdf_path ? (
                  <span
                    className={`badge ${pdfDate.path !== pdfPath ? "info" : pdfDate.date ? "success" : "warning"}`}
                  >
                    {pdfDate.path !== pdfPath
                      ? "识别日期中…"
                      : pdfDate.date
                        ? `报告日 ${pdfDate.date}`
                        : "未识别日期"}
                  </span>
                ) : undefined,
              })}
              {slot(
                "output_path",
                uploadMode ? "报价容量 Excel" : "输出 Excel",
                {
                  extensions: ["xlsx"],
                  saveFile: !uploadMode,
                },
              )}
            </>
          )}
        </section>
        {summary && preview && (
          <section className="section-block">
            <div className="section-head">
              <span>待上传文件预览（{count}）</span>
            </div>
            {count === 0 && <p className="muted">未找到可上传文件，请核对复盘目录。</p>}
            {preview.groups.map((group) => (
              <section className="upload-plan-group" key={group.unit}>
                <h3>
                  {group.unit} · {group.target}
                </h3>
                {fileRows(group.files)}
                {!!group.duplicates.length && (
                  <p className="input-notice">
                    同类文件可能覆盖：{group.duplicates.join("、")}
                  </p>
                )}
              </section>
            ))}
          </section>
        )}
      </>
    );
  } else if (id === "trade-analysis" || id === "section-analysis") {
    const section = id === "section-analysis";
    const matchFiles = !section && (
      <Button disabled={busy || props.matching} run={autoMatch}>
        {props.matching ? "匹配中…" : "自动匹配 D 和 D-2"}
      </Button>
    );
    dockActions = (
      <>
        {section && (
          <Popover
            open={paramOpen}
            onOpenChange={setParamOpen}
            placement="top-start"
            className="section-settings-popover"
            label="断面分析设置"
            trigger={(triggerProps) => (
              <button
                type="button"
                className="capsule-trigger"
                title="调整拓扑名单、结果目录、价差阈值与检修登录"
                {...triggerProps}
              >
                <Icon name="settings" size={14} />
                <span>阈值 {v.threshold || 100} · 拓扑与检修</span>
                <Icon name="chevron" size={14} />
              </button>
            )}
          >
            <p className="popover-heading">分析与拓扑设置</p>
            <div className="popover-form wide">
              {slot("topology_path", "拓扑名单", {
                extensions: ["md", "json"],
              })}
              {slot("output_root", "结果目录", { directory: true })}
              <div className="form-row">
                <label htmlFor="field-threshold">价差阈值</label>
                <TextField
                  field="threshold"
                  label="价差阈值"
                  type="number"
                  value={v.threshold}
                  onChange={(threshold) => update({ threshold })}
                />
                <span className="muted">元/MWh</span>
              </div>
              <div className="popover-divider-actions">
                {action("浏览器编辑拓扑", editor)}
                {businessAction("检修登录", "login", false)}
              </div>
            </div>
          </Popover>
        )}
        {action(
          section ? "打开结果目录" : "打开输出目录",
          openOutput,
          undefined,
          true,
        )}
        {businessAction("开始分析")}
      </>
    );
    body = (
      <>
        <section className="section-block">
          <div className="section-head">
            <span>{section ? "节点电价文件" : "待分析文件"}</span>
          </div>
          {files(["xlsx"], matchFiles)}
          {!section && v._match_rows && (
            <ul className="work-file-list">
              {v._match_rows.map(
                ({ date, path }: { date: string; path: string }) => (
                  <li key={date}>
                    {date}　
                    {selectedFiles.includes(path) ? fileName(path) : "未匹配"}
                  </li>
                ),
              )}
            </ul>
          )}
        </section>
        {!section && (
          <section className="section-block">
            {slot("output_dir", "输出目录", { directory: true })}
          </section>
        )}
      </>
    );
  } else if (id === "report" || id === "market-report") {
    const market = id === "market-report";
    const reportLabel =
      v.fetch_data && v.generate_word
        ? "生成 Excel 和 Word"
        : v.fetch_data
          ? "生成 Excel"
          : v.generate_word
            ? "生成 Word"
            : "选择输出后生成";
    dockActions = (
      <>
        {market &&
          action(v.manual_market ? "查看已补录数据" : "手动填写数据", manual)}
        {action("打开输出目录", openOutput, undefined, true)}
        {businessAction(market ? "生成日报" : reportLabel)}
      </>
    );
    body = (
      <>
        <section className="section-block">
          <div className="section-head">
            <span>报告日期与来源</span>
            {!market && (
              <Button
                variant="quiet"
                disabled={busy || props.matching}
                run={autoMatch}
              >
                {props.matching ? "匹配中…" : "按日期自动匹配 Excel"}
              </Button>
            )}
          </div>
          {market ? (
            <div className="form-row">
              <label htmlFor="field-_report_date">报告日期</label>
              <TextField
                field="_report_date"
                label="报告日期"
                value={v._report_date ?? ""}
                onChange={() => {}}
                readOnly
                placeholder="选择 D 日收益表后自动识别"
              />
            </div>
          ) : (
            dates("报告日期", "report_date")
          )}
          {market ? (
            reportSources.map(([field, name, shift]) => {
              const targetDate = shiftDate(v._report_date ?? "", shift);
              return slot(field, name, {
                detail: targetDate ? (
                  <span className="badge">{targetDate}</span>
                ) : undefined,
              });
            })
          ) : (
            <>
              {reportInputs.map(([field, name, shift]) => {
                const file = v._report_match?.[field];
                const date = shiftDate(v.report_date ?? "", shift);
                const existing = v._report_existing_dates?.[field];
                const mismatch =
                  existing &&
                  existing.path === v[field] &&
                  existing.date !== date;
                const matched =
                  v._match_date === v.report_date && file && file === v[field];
                const state = matched
                  ? "已匹配"
                  : mismatch
                    ? `日期不符(${existing.date})`
                    : v[field]
                      ? "请核对日期"
                      : "";
                return slot(field, name, {
                  detail: (
                    <>
                      {date && <span className="muted">{date}</span>}
                      {state && (
                        <span
                          className={`badge ${mismatch ? "warning" : matched ? "success" : ""}`}
                        >
                          {state}
                        </span>
                      )}
                    </>
                  ),
                });
              })}
              {slot("template_report", "Word 模板（可选）", {
                extensions: ["docx"],
              })}
            </>
          )}
        </section>
        {!market && (
          <section className="section-block">
            <div className="form-options">
              <Check
                option
                label="抓取网站数据并汇总 Excel"
                field="fetch_data"
                value={v.fetch_data}
                onChange={(fetch_data) => update({ fetch_data })}
              />
              <Check
                option
                label="生成 Word 报告"
                field="generate_word"
                value={v.generate_word}
                onChange={(generate_word) => update({ generate_word })}
              />
            </div>
          </section>
        )}
      </>
    );
  } else if (id === "group-upload" || id === "private-batch-upload") {
    const group = id === "group-upload";
    const groupForce = !!v.force;
    const privVerify = !!v.verify;
    dockActions = (
      <>
        <Popover
          open={guardOpen}
          onOpenChange={setGuardOpen}
          placement="top-start"
          label="上传选项"
          trigger={(triggerProps) => (
            <button
              type="button"
              className={`capsule-trigger ${(group ? groupForce : !privVerify) ? "warning" : ""}`}
              {...triggerProps}
            >
              {(group ? groupForce : !privVerify) && (
                <Icon name="warning" size={14} />
              )}
              <span>
                {group
                  ? groupForce
                    ? "覆盖已上传"
                    : "仅传未上传"
                  : privVerify
                    ? "上传后回读"
                    : "跳过回读"}
              </span>
              <Icon name="chevron" size={14} />
            </button>
          )}
        >
          <p className="popover-heading">上传选项</p>
          <div className="popover-stack">
            {group ? (
              <Check
                label="已上传数据也覆盖"
                field="force"
                value={groupForce}
                onChange={(force) => update({ force })}
              />
            ) : (
              <Check
                label="上传后回读数据状态"
                field="verify"
                value={privVerify}
                onChange={(verify) => update({ verify })}
              />
            )}
          </div>
        </Popover>
        {!group && !!selectedFiles.length && (
          <span className="muted">
            上传至 {v.unit} · {selectedFiles.length} 个文件
          </span>
        )}
        {businessAction("开始上传")}
      </>
    );
    body = (
      <>
        {!group && (
          <section className="section-block">
            <div className="form-row">
              <label>上传单元</label>
              <Segments
                label="上传单元"
                field="unit"
                choices={["海风", "鮀莲", "归湖", "东莞", "汕头", "海门"].map(
                  (name) => [name, name],
                )}
                value={v.unit}
                onChange={(unit) => update({ unit })}
              />
            </div>
            <div className="form-row">
              <label>账单类型</label>
              <Check
                label="月度结算单"
                value={v.summary_type !== "none"}
                onChange={(checked) =>
                  update({ summary_type: checked ? "formal" : "none" })
                }
              />
              {v.summary_type !== "none" ? (
                <Segments
                  label="账单类型"
                  field="summary_type"
                  choices={[
                    ["formal", "正式账单"],
                    ["temporary", "临时账单"],
                  ]}
                  value={v.summary_type}
                  onChange={(summary_type) => update({ summary_type })}
                />
              ) : (
                <input type="hidden" data-field="summary_type" value="none" />
              )}
            </div>
          </section>
        )}
        <section className="section-block">
          <div className="section-head">
            <span>待上传文件</span>
            {group && v._summary && (
              <span className="badge info">{v._summary}</span>
            )}
          </div>
          {files(
            group ? ["xlsx", "xls"] : ["xlsx", "xls", "csv", "pdf", "zip"],
          )}
          {group && v._selection && (
            <ul className="work-file-list">
              {String(v._selection)
                .split("\n")
                .map((item) => (
                  <li key={item}>{item}</li>
                ))}
            </ul>
          )}
        </section>
      </>
    );
  }

  return (
    <>
      {headerActions &&
        props.headerSlot &&
        createPortal(headerActions, props.headerSlot)}
      <div
        className={`page-content ${id}`}
        style={
          {
            "--label-width":
              id === "report"
                ? "142px"
                : id === "daily-pdf-parser"
                  ? "104px"
                  : "84px",
          } as CSSProperties
        }
      >
        {body}
      </div>
      {dockActions &&
        (props.actionSlot ? (
          createPortal(dockActions, props.actionSlot)
        ) : (
          <div className="dock-actions">{dockActions}</div>
        ))}
    </>
  );
}
