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
  Frame,
  Segments,
  choosePath,
  copyText,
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
  ["online_workbook", "前一日 Excel（上网电量）", -1],
  ["day_ahead_workbook", "报告日 Excel（日前电量/价格）", 0],
  ["daily_workbook", "前两日 Excel（日清数据）", -2],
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
      onInput={(event) => onChange(event.currentTarget.value)}
      onBlur={onBlur && ((event) => onBlur(event.currentTarget.value))}
      disabled={disabled}
      readOnly={readOnly}
      list={list}
    />
  );
}

const notes: Record<string, string> = {
  "spot-price":
    "华能（潮州潮安）新能源有限责任公司 → 归湖；华能（汕头金平）新能源有限责任公司 → 鮀莲。\n华能广东汕头海上风电有限责任公司（广澳海风场）→ 海风。\n日前出清电价 → 日前价格 B:Y；实时出清电价 → 实时价格 B:Y。\n超出表尾时连续接续日期行并沿用格式；已有日期按覆盖设置处理。\n日前、实时逐日独立更新；缺少完整 24 点的数据跳过，详情见日志。",
  "transaction-info":
    "日前 D，实际 D-3，按日期接续更新 Sheet1。\n左侧日前：统调、B类、A类、地方电、粤港联络线；西电行保留但数值留空。\n日前 B 类直接取网站数值，不扣减实际西电。\n右侧实际：写入六类数据。每类依次为最大、最小、平均、总电量。",
  "power-benefit":
    "归湖/鮀莲：C 原始功率；J 申报功率；K 日前电量；L 日前电价；M 上网电量；N 实时电价。\n海风：C 原始功率；R 申报功率；L 日前电量；N 上网电量；M 日前电价；O 实时电价。覆盖所选日期内六列的值及公式。\n均按运行日期匹配 0–23 点，每列 24 个数。归湖、鮀莲默认只补空白；勾选“覆盖非空单元格”后覆盖已有数值，公式单元格仍跳过。\n模板缺少所选日期或月份时，列出缺失日期并停止，不会仅更新部分日期。\n保留模板格式及其他收益公式；未发布字段保留原值，后续运行继续更新。",
};
const marketMappings = [
  {
    sheet: "2026年市场情况",
    rows: [
      ["D", "现货运行日报 / 市场负荷信息 / 日前", "B:U"],
      ["D-1", "现货运行日报 / 日前市场 / 发电侧申报均价起 12 项", "V:AG"],
      ["D-2", "现货运行日报 / 市场负荷信息 / 实际", "AH:BA"],
      [
        "D-2",
        "现货运行日报 / 实时市场 / 发电侧成交电量、发电侧加权均价、燃煤平均成交电价、燃气平均成交电价",
        "BB:BE",
      ],
      ["D-6", "现货运行日报 / 发电侧结算 / 12 项", "BF:BQ"],
      ["D-6", "现货运行日报 / 用电侧结算 / 7 项", "BR:BX"],
    ],
  },
  {
    sheet: "2026年运行方式及成本",
    rows: [
      ["D", "现货基础信息报送 / 机组成本信息 / 单位变动成本对应电价", "N:X"],
      [
        "D",
        "省内现货交易 / 市场行情看板 / 在线机组数、省内机组预测检修容量",
        "AA、AE",
      ],
      [
        "D",
        "公有数据管理 / 现货分时分类型出清电量 / 日前：燃煤取 23:00 开机台数，燃气取全天开机台数最大值",
        "AB:AC",
      ],
      [
        "D-1",
        "2026年运行方式及成本 / 机组运行方式 / 从 D-1 复制 B:M 至 D",
        "B:M",
      ],
    ],
  },
];

type Props = {
  tool: Tool;
  values: Values;
  setValues: (patch: Values) => void;
  busy: boolean;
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
  const [copiedPath, setCopiedPath] = useState({ field: "", text: "" });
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
    fn = () => run(),
    primary = false,
    icon = false,
  ) => (
    <Button
      key={label}
      primary={primary}
      icon={icon}
      disabled={busy && !label.startsWith("打开")}
      run={fn}
    >
      {label}
    </Button>
  );
  const businessAction = (
    label: string,
    taskAction = "run",
    primary = true,
    reason = "",
  ) => (
    <div className="business-action" key={taskAction}>
      <Button
        id={`${id}-action-${taskAction}`}
        data-action={taskAction}
        primary={primary}
        disabled={busy || !!reason}
        aria-describedby={
          reason ? `${id}-action-${taskAction}-reason` : undefined
        }
        run={() => run(taskAction)}
      >
        {label}
      </Button>
      {reason && (
        <p id={`${id}-action-${taskAction}-reason`} className="muted">
          {reason}
        </p>
      )}
    </div>
  );
  const options = (
    <div className="form-options">
      <Check
        label="覆盖非空单元格"
        field="overwrite"
        value={!!v.overwrite}
        onChange={(overwrite) => update({ overwrite })}
      />
      <Check
        label="写入前生成时间戳备份"
        field="create_backup"
        value={!!v.create_backup}
        onChange={(create_backup) => update({ create_backup })}
      />
    </div>
  );
  const dates = (label: string, single?: string, optional = false) => (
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
    </div>
  );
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
      if (selected) {
        const paths = Array.isArray(selected) ? selected : [selected];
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
              path: String(selected),
            }),
          });
        if (id === "market-report" && field === "day_report")
          reportDate(String(selected));
      }
    } catch (error) {
      await message(String(error), { title: "选择文件失败", kind: "error" });
    }
  }
  const path = (
    field: string,
    label: string,
    directory = false,
    button = "选择文件",
    extensions?: string[],
    saveFile = false,
    detail?: string,
  ) => (
    <div className="file-field" key={field}>
      <div className="form-row path-row">
        <label htmlFor={`field-${field}`}>{label}</label>
        <div className="file-value">
          <details>
            <summary title={String(v[field] ?? "")}>
              {v[field]
                ? fileName(String(v[field]))
                : directory
                  ? "未选择目录"
                  : "未选择文件"}
            </summary>
            <TextField
              field={field}
              label={label}
              value={v[field]}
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
            {v[field] && (
              <div className="path-copy">
                <Button
                  run={() => {
                    void copyText(String(v[field])).then(
                      () => setCopiedPath({ field, text: "路径已复制" }),
                      () => setCopiedPath({ field, text: "路径复制失败" }),
                    );
                  }}
                >
                  复制路径
                </Button>
                {copiedPath.field === field && (
                  <span className="muted" role="status">
                    {copiedPath.text}
                  </span>
                )}
              </div>
            )}
          </details>
          {detail && <p className="muted file-context">{detail}</p>}
        </div>
        <Button
          run={() => {
            if (button === "打开目录") {
              void call<string>("ui.business.directory", {
                path: String(v[field] ?? ""),
                workbook: field === "master_workbook",
              })
                .then((path) => invoke("open_path", { path }))
                .catch((error) =>
                  message(String(error), { title: "目录无效", kind: "error" }),
                );
            } else void choose(field, directory, false, extensions, saveFile);
          }}
          disabled={busy}
        >
          {button}
        </Button>
      </div>
    </div>
  );
  const files = (title?: string) => (
    <div className="file-list-container">
      {title && <div className="frame-caption">{title}</div>}
      <select
        multiple
        aria-label={title ?? "待处理文件"}
        className="file-list"
        size={6}
        value={(v._selected_files ?? []).filter((file: string) =>
          (v.files ?? []).includes(file),
        )}
        onChange={(event) =>
          update({
            _selected_files: Array.from(event.target.selectedOptions).map(
              (option) => option.value,
            ),
          })
        }
      >
        {(v.files ?? []).map((file: string) => (
          <option key={file} value={file} title={file}>
            {fileName(file)}
          </option>
        ))}
      </select>
      <p className="muted" role="status">
        已选{" "}
        {
          (v._selected_files ?? []).filter((file: string) =>
            (v.files ?? []).includes(file),
          ).length
        }{" "}
        / 共 {(v.files ?? []).length} 个文件
      </p>
    </div>
  );
  const updateFiles = (paths: string[]) => {
    update({
      files: paths,
      _selected_files: (v._selected_files ?? []).filter((file: string) =>
        paths.includes(file),
      ),
    });
    if (id !== "private-batch-upload")
      void call("ui.dialog.remember", { key: `${id}.files`, paths }).catch(
        (error) =>
          message(String(error), { title: "保存文件选择失败", kind: "error" }),
      );
  };
  const remove = () =>
    updateFiles(
      (v.files ?? []).filter(
        (file: string) => !(v._selected_files ?? []).includes(file),
      ),
    );
  const selectedFiles = (v.files ?? []) as string[];
  const fileRows = (files: string[]) => (
    <ul className="work-file-list">
      {files.map((file) => (
        <li key={file} title={file}>
          {fileName(file)}
        </li>
      ))}
    </ul>
  );
  const start = String(v.start_date ?? "");
  const end = String(v.end_date ?? "");
  let body: ReactNode;
  if (id === "online-energy") {
    body = (
      <>
        <Frame title="导出设置">
          {dates("导出日期")}
          <div className="page-actions">
            {businessAction("开始导出")}
            {action("打开输出目录", openOutput)}
          </div>
        </Frame>
      </>
    );
  } else if (id === "wind-forecast") {
    body = (
      <>
        <Frame title="抓取设置">
          {dates("运行日期", "run_date")}
          <div className="page-actions">
            {businessAction("生成截图")}
            {action("打开输出目录", openOutput)}
          </div>
        </Frame>
      </>
    );
  } else if (id === "market-table") {
    body = (
      <>
        <Frame title="更新设置">
          {dates("日前日期范围")}
          {path("workbook", "市场 Excel")}
          {options}
          <div className="page-actions">{businessAction("开始更新")}</div>
        </Frame>
        <details className="workflow-details">
          <summary>写入映射</summary>
          {marketMappings.map(({ sheet, rows }) => (
            <table className="market-mapping" key={sheet}>
              <caption>{sheet}</caption>
              <thead>
                <tr>
                  <th scope="col">来源日期</th>
                  <th scope="col">来源与字段</th>
                  <th scope="col">目标列</th>
                </tr>
              </thead>
              <tbody>
                {rows.map(([date, source, columns]) => (
                  <tr key={columns}>
                    <td>{date}</td>
                    <td>{source}</td>
                    <td>{columns}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ))}
        </details>
      </>
    );
  } else if (["spot-price", "power-benefit", "transaction-info"].includes(id)) {
    const transaction = id === "transaction-info";
    const benefit = id === "power-benefit";
    const missingStation = stations.some(
      ([key]) => v[key + "_selected"] && !v[key + "_workbook"],
    );
    body = (
      <>
        <Frame title="更新设置">
          {transaction ? (
            <>
              {path("workbook", "目标工作簿")}
              {dates("日前日期范围", undefined, true)}
              {shiftDate(end, -3) && (
                <p className="muted date-context">
                  日前 {start || "按表接续"} 至 {end}，实际{" "}
                  {shiftDate(start, -3) || "按表接续"} 至 {shiftDate(end, -3)}。
                </p>
              )}
            </>
          ) : (
            <>
              {dates(benefit ? "日期范围" : "更新日期", undefined, benefit)}
              {stations.map(([key, name]) => (
                <section className="station-setting" key={key}>
                  <Check
                    label={name}
                    option
                    field={key + "_selected"}
                    value={!!v[key + "_selected"]}
                    onChange={(selected) =>
                      update({ [key + "_selected"]: selected })
                    }
                  />
                  {path(key + "_workbook", name + "工作簿")}

                  {props.resultPaths?.includes(v[key + "_workbook"]) && (
                    <Button
                      className="station-result"
                      run={() => {
                        const path = v[key + "_workbook"];
                        void invoke("open_path", { path }).catch((error) =>
                          message(String(error), {
                            title: "打开工作簿失败",
                            kind: "error",
                          }),
                        );
                      }}
                    >
                      查看本次工作簿
                    </Button>
                  )}
                </section>
              ))}
              {benefit && v.haifeng_selected && (
                <p className="input-notice">
                  {start
                    ? "海风将覆盖所选日期内目标列的值及公式。"
                    : "海风已选，请填写开始日期。"}
                </p>
              )}
            </>
          )}
          {options}
          <div className="page-actions">
            {businessAction(
              "抓取并更新",
              "run",
              true,
              transaction
                ? !v.workbook
                  ? "请选择工作簿。"
                  : ""
                : !stations.some(([key]) => v[key + "_selected"])
                  ? "请至少选择一个场站。"
                  : missingStation
                    ? `请选择${stations
                        .filter(
                          ([key]) =>
                            v[key + "_selected"] && !v[key + "_workbook"],
                        )
                        .map(([, name]) => name)
                        .join("、")}工作簿。`
                    : benefit && v.haifeng_selected && !start
                      ? "请填写海风更新的开始日期。"
                      : "",
            )}
            {action("打开工作簿目录", openOutput)}
          </div>
        </Frame>
        <details className="workflow-details">
          <summary>{id === "spot-price" ? "固定映射" : "更新口径"}</summary>
          <p className="verbatim">{notes[id]}</p>
        </details>
      </>
    );
  } else if (id === "guangdong-price") {
    const forecastStart = shiftDate(v.run_date, 1);
    const count = Number(v.forecast_days);
    const forecastEnd = shiftDate(v.run_date, count);
    body = (
      <>
        <Frame title="1. 补齐历史数据总表" className="compact">
          {dates("运行日 D", "run_date")}
          {path("master_workbook", "数据总表", false, "打开目录")}
          <div className="page-actions">
            {businessAction("补齐数据总表", "update")}
          </div>
        </Frame>
        <Frame title="2. 使用总表预测 D+1 至 D+15" className="compact">
          <div className="form-row">
            <label>建模输入表</label>
            <span className="wrap" title={v.master_workbook}>
              {fileName(v.master_workbook ?? "")}
            </span>
          </div>
          {path("prediction_output_dir", "预测输出目录", true, "选择目录")}
          <div className="form-row">
            <label htmlFor="field-training_months">
              滚动训练月数（0 为自动）
            </label>
            <TextField
              field="training_months"
              label="滚动训练月数"
              type="number"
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
              value={v.forecast_days}
              onChange={(value) => update({ forecast_days: value })}
            />
          </div>
          {forecastStart &&
            Number.isInteger(count) &&
            count >= 1 &&
            count <= 15 && (
              <p role="status">
                本次预测 {forecastStart}
                {count > 1 ? ` 至 ${forecastEnd}` : ""}
              </p>
            )}
          <div className="page-actions">
            {businessAction("运行日前预测", "predict")}
            {action("打开预测目录", openOutput)}
          </div>
        </Frame>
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
    body = (
      <>
        <Frame title={summary ? "数据与功能" : undefined}>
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
            path("input_dir", "复盘文件夹", true, "选择文件夹")
          ) : (
            <>
              {path("pdf_path", "运行日报 PDF", false, "选择 PDF", ["pdf"])}
              {path(
                "output_path",
                uploadMode ? "已有报价容量 Excel" : "输出 Excel",
                false,
                uploadMode ? "选择 Excel" : "选择位置",
                ["xlsx"],
                !uploadMode,
              )}
            </>
          )}
          {!summary && v.pdf_path && (
            <p className="muted input-notice">
              {pdfDate.path !== pdfPath
                ? "正在识别报告日期"
                : pdfDate.date
                  ? `报告日期 ${pdfDate.date}`
                  : "未能识别报告日期，请核对 PDF"}
            </p>
          )}
          <div className="page-actions">
            {businessAction(
              labels[v.mode] ?? "开始执行",
              "run",
              true,
              summary
                ? !v.input_dir
                  ? "请选择复盘文件夹。"
                  : ""
                : !v.pdf_path
                  ? "请选择运行日报 PDF。"
                  : uploadMode && !v.output_path
                    ? "请选择已有报价容量 Excel。"
                    : "",
            )}
            {summary &&
              v.mode !== "summary" &&
              businessAction(
                "预览上传文件",
                "preview",
                false,
                !v.input_dir ? "请选择复盘文件夹。" : "",
              )}
            {action("打开输出目录", openOutput)}
          </div>
        </Frame>
        {summary && preview && (
          <Frame title={`待上传文件预览（${count}）`}>
            {count === 0 && <p>未找到可上传文件，请核对复盘目录。</p>}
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
          </Frame>
        )}
      </>
    );
  } else if (id === "trade-analysis" || id === "section-analysis") {
    const section = id === "section-analysis";
    const fileTools = (
      <div className="page-actions">
        {action(
          section ? "添加电价文件" : "添加文件",
          () => void choose("files", false, true, ["xlsx"]),
        )}
        {!section && action("自动匹配D和D-2", autoMatch)}
        {!!selectedFiles.length && action("移除选中", remove)}
        {!!selectedFiles.length && action("清空列表", () => updateFiles([]))}
      </div>
    );
    body = (
      <>
        <Frame title={section ? "节点电价文件" : "待分析文件"}>
          {fileTools}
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
          {!!selectedFiles.length && files()}
        </Frame>
        {section ? (
          <Frame title="分析设置">
            {path("topology_path", "拓扑名单", false, "选择文件", [
              "md",
              "json",
            ])}
            {path("output_root", "结果目录", true, "选择目录")}
            <div className="form-row">
              <label htmlFor="field-threshold">价差阈值</label>
              <TextField
                field="threshold"
                label="价差阈值"
                type="number"
                value={v.threshold}
                onChange={(threshold) => update({ threshold })}
              />
              <span className="muted">元/MWh，严格大于</span>
            </div>
          </Frame>
        ) : (
          path("output_dir", "输出目录", true, "选择目录")
        )}
        <div className="page-actions">
          {businessAction(
            "开始分析",
            "run",
            true,
            !selectedFiles.length ? "请至少添加一个输入文件。" : "",
          )}
          {action(section ? "打开结果目录" : "打开输出目录", openOutput)}
        </div>
        {section && (
          <details className="workflow-details">
            <summary>拓扑与检修</summary>
            <div className="page-actions">
              {action("浏览器编辑", editor)}
              {businessAction("检修登录", "login", false)}
            </div>
          </details>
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
    const inner = (
      <>
        {market ? (
          <div className="form-row">
            <label>报告日期</label>
            <TextField
              field="_report_date"
              label="报告日期"
              value={v._report_date ?? ""}
              onChange={() => {}}
              readOnly
            />
          </div>
        ) : (
          dates("报告日期", "report_date")
        )}
        {market ? (
          reportSources.map(([field, name, shift]) =>
            path(
              field,
              name,
              false,
              "选择文件",
              undefined,
              false,
              shiftDate(v._report_date ?? "", shift) || undefined,
            ),
          )
        ) : (
          <>
            <div className="page-actions">
              {action("按日期自动匹配 Excel", autoMatch)}
            </div>
            {reportInputs.map(([field, name, shift]) => {
              const file = v._report_match?.[field];
              const date = shiftDate(v.report_date ?? "", shift);
              const existing = v._report_existing_dates?.[field];
              const mismatch =
                existing &&
                existing.path === v[field] &&
                existing.date !== date;
              const state =
                v._match_date !== v.report_date
                  ? ""
                  : file && file === v[field]
                    ? "已自动匹配"
                    : mismatch
                      ? `日期不符，文件名日期 ${existing.date}`
                      : v[field]
                        ? "已填写，请核对文件日期"
                        : "未匹配";
              return path(
                field,
                name,
                false,
                "浏览",
                undefined,
                false,
                [date, state].filter(Boolean).join(" · "),
              );
            })}
            {path("template_report", "Word 模板（可选）", false, "浏览", [
              "docx",
            ])}
          </>
        )}
      </>
    );
    body = (
      <Frame title={market ? "输入" : "报告设置"}>
        {inner}
        {!market && (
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
        )}
        <div className="page-actions">
          {businessAction(
            market ? "生成日报" : reportLabel,
            "run",
            true,
            market
              ? reportSources.some(([field]) => !v[field])
                ? `请选择${reportSources
                    .filter(([field]) => !v[field])
                    .map(([, label]) => label)
                    .join("、")}。`
                : !v._report_date
                  ? "报告日期尚未识别，请检查 D 日收益表。"
                  : ""
              : !v.fetch_data && !v.generate_word
                ? "请选择至少一项报告操作。"
                : "",
          )}
          {market &&
            action(v.manual_market ? "查看已补录数据" : "手动填写数据", manual)}
          {action("打开输出目录", openOutput)}
        </div>
      </Frame>
    );
  } else if (id === "group-upload" || id === "private-batch-upload") {
    const group = id === "group-upload";
    body = (
      <Frame title={group ? "待上传文件" : "上传单元与文件"}>
        {group ? (
          v._summary && <p>{v._summary}</p>
        ) : (
          <>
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
              <Segments
                label="账单类型"
                field="summary_type"
                choices={[
                  ["formal", "正式账单"],
                  ["temporary", "临时账单"],
                ]}
                value={v.summary_type}
                disabled={v.summary_type === "none"}
                onChange={(summary_type) => update({ summary_type })}
              />
            </div>
          </>
        )}
        {group && v._selection ? (
          <ul className="work-file-list">
            {String(v._selection)
              .split("\n")
              .map((item) => (
                <li key={item}>{item}</li>
              ))}
          </ul>
        ) : selectedFiles.length ? (
          fileRows(selectedFiles)
        ) : (
          <p className="muted">未选择文件</p>
        )}
        <div className="page-actions">
          {action(
            group ? "选择能销文件" : "选择文件",
            () =>
              void choose(
                "files",
                false,
                !group,
                group ? ["xlsx", "xls"] : ["xlsx", "xls", "csv", "pdf", "zip"],
              ),
          )}
          {!group &&
            !!selectedFiles.length &&
            action("清空列表", () => updateFiles([]))}
          {group ? (
            <Check
              label="已上传数据也覆盖"
              field="force"
              value={v.force}
              onChange={(force) => update({ force })}
            />
          ) : (
            <Check
              label="上传后回读数据状态"
              field="verify"
              value={v.verify}
              onChange={(verify) => update({ verify })}
            />
          )}
          {!group && !!selectedFiles.length && (
            <span className="muted">
              上传至 {v.unit}，共 {selectedFiles.length} 个文件
            </span>
          )}
          {businessAction(
            "开始上传",
            "run",
            true,
            group
              ? !v._selection
                ? "请添加可识别的能销文件。"
                : ""
              : !selectedFiles.length
                ? "请至少添加一个上传文件。"
                : "",
          )}
        </div>
      </Frame>
    );
  }
  return (
    <>
      <div
        className={`page-content ${id}`}
        style={
          {
            "--label-width":
              id === "report"
                ? "159px"
                : id === "daily-pdf-parser"
                  ? "122px"
                  : "92px",
          } as CSSProperties
        }
      >
        {body}
      </div>
    </>
  );
}
