//! Bulk XLSX transport and scoped native kernels; existing Decimal rules stay in Python.
use calamine::{open_workbook, Data, Reader, Xlsx};
use rust_xlsxwriter::Workbook;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::io::{self, BufReader, BufWriter, Write};
mod benefit;
mod cells;
mod chart;
mod columns;
mod compute;
mod dedup500;
mod features;
mod forecast;
mod frame;
mod frame_read;
mod market;
mod market_table;
mod nodes;
mod report;
mod power_adjust;
mod sections;
mod snapshot;
mod spot_patch;
mod stats;
mod styled;
mod template;
mod tx_patch;
mod wps;
mod wps_formula;
mod wps_read;

#[derive(Deserialize)]
struct Request {
    protocol: u32,
    operation: String,
    path: String,
    #[serde(default)]
    sheets: Vec<Sheet>,
    #[serde(default)]
    selected: Vec<String>,
    #[serde(default)]
    paths: Vec<String>,
    #[serde(default)]
    payload: Value,
}

#[derive(Deserialize, Serialize)]
struct Sheet {
    name: String,
    rows: Vec<Vec<Value>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    row_offset: Option<u32>,
}

fn cell_value(cell: &Data) -> Result<Value, String> {
    match cell {
        Data::Empty => Ok(Value::Null),
        Data::String(s) => Ok(Value::String(s.clone())),
        Data::Int(n) if n.unsigned_abs() <= (1_u64 << 53) => Ok(Value::from(*n)),
        Data::Float(n) if n.is_finite() && n.abs() <= (1_u64 << 53) as f64 => Ok(Value::from(*n)),
        Data::Bool(b) => Ok(Value::Bool(*b)),
        // Dates and errors need openpyxl's type/format interpretation.
        _ => Err("unsupported cell type; use Python backend".into()),
    }
}

fn execute(request: Request) -> Result<Value, Box<dyn std::error::Error>> {
    if request.protocol != 1 {
        return Err("unsupported price XLSX protocol".into());
    }
    match request.operation.as_str() {
        "capabilities" => Ok(serde_json::json!({
            "protocol": 1,
            "stream": true,
            "operations": [
                "write_report", "snapshot_rows", "read_template", "read_columns", "node_prices", "chart_scan", "chart_bars", "chart_score", "section_gaps", "forecast_history",
                "forecast_days", "forecast_calendar", "forecast_increment", "unmix", "sheet_data", "read_frame", "read_frame_binary", "write_frame", "write_frame_numeric", "wps_url_choices",
                "market_manual", "read_topology", "wps_formula_caches", "inspect_benefit", "patch_benefit", "read_styled", "workbook_stats", "inspect_market", "patch_market",
                "workbook_sheets", "wps_read_ranges", "patch_spot", "patch_transaction", "filter_500kv"
            ]
        })),
        "workbook_sheets" => wps_read::sheets(&request.path),
        "wps_read_ranges" => wps_read::read_ranges(&request.path, request.payload),
        "patch_spot" => spot_patch::patch(&request.path, request.payload),
        "patch_transaction" => tx_patch::patch(&request.path, request.payload),
        "filter_500kv" => dedup500::filter_workbook(&request.path, request.payload),
        "market_manual" => market::execute(&request.payload).map_err(Into::into),
        "inspect_benefit" => benefit::inspect(&request.path, request.payload),
        "patch_benefit" => benefit::patch(&request.path, request.payload),
        "inspect_market" => market_table::inspect(&request.path, request.payload),
        "patch_market" => market_table::patch(&request.path, request.payload),
        "workbook_stats" => stats::read(&request.path),
        "read_styled" => styled::read(&request.path, &request.selected, request.payload),
        "wps_url_choices" => wps::url_choices(&request.payload),
        "wps_formula_caches" => wps_formula::inspect(&request.path, &request.payload),
        "node_prices" => nodes::project(&request.path, &request.selected),
        "chart_scan" => chart::scan(&request.payload),
        "chart_bars" => chart::bars(&request.payload),
        "chart_score" => chart::score(&request.payload),
        "section_gaps" => sections::analyze(request.payload),
        "forecast_increment" => forecast::increment(request.payload),
        "forecast_days" => forecast::days(&request.payload),
        "forecast_calendar" => forecast::calendar(request.payload),
        "forecast_history" => features::history(&request.payload),
        "unmix" => compute::unmix(&request.payload),
        "sheet_data" => compute::sheet_data(&request.payload),
        "write_frame" => frame::write(&request.payload, false),
        "write_frame_numeric" => frame::write(&request.payload, true),
        "write_report" => report::write(&request.path, request.payload),
        "snapshot_rows" => snapshot::read(&request.path, request.payload),
        "read_template" => template::read(&request.path, &request.selected, request.payload),
        "read_columns" => columns::read(&request.path, request.payload),
        "read_cells" => cells::read(&request.path, &request.selected),
        "read_frame" => cells::frame(&request.path, &request.selected),
        "read_frame_binary" => {
            frame_read::read_binary(&request.path, &request.selected, &request.payload)
        }
        "read_cells_many" => Ok(cells::read_many(&request.paths, &request.selected)),
        "read" | "read_topology" => {
            let topology = request.operation == "read_topology";
            let mut book: Xlsx<_> = open_workbook(&request.path)?;
            let mut sheets = Vec::new();
            for name in book.sheet_names().to_vec() {
                let range = book.worksheet_range(&name)?;
                let mut rows = Vec::new();
                let start = range.start();
                if let Some((row_offset, col_offset)) = start {
                    // Price cleaning requires a header on row 1. Catalog import
                    // can find a header anywhere and needs the original row numbers.
                    if row_offset > 0 && !topology {
                        rows.push(Vec::new());
                    } else {
                        for row in range.rows() {
                            let mut values = vec![Value::Null; col_offset as usize];
                            for cell in row {
                                values.push(cell_value(cell)?);
                            }
                            rows.push(values);
                        }
                    }
                }
                sheets.push(Sheet {
                    name,
                    rows,
                    row_offset: topology.then(|| start.map_or(0, |(row, _)| row)),
                });
            }
            Ok(serde_json::json!({"protocol": 1, "sheets": sheets}))
        }
        "write" => {
            let mut book = Workbook::new();
            for sheet in request.sheets {
                let ws = book.add_worksheet();
                ws.set_name(&sheet.name)?;
                for (row, cells) in sheet.rows.iter().enumerate() {
                    let row = u32::try_from(row)?;
                    for (col, cell) in cells.iter().enumerate() {
                        let col = u16::try_from(col)?;
                        match cell {
                            Value::Null => (),
                            Value::String(s) => {
                                ws.write_string(row, col, s)?;
                            }
                            Value::Number(n) => {
                                ws.write_number(row, col, n.as_f64().ok_or("invalid number")?)?;
                            }
                            Value::Bool(b) => {
                                ws.write_boolean(row, col, *b)?;
                            }
                            _ => return Err("unsupported output cell".into()),
                        }
                    }
                }
            }
            book.save(&request.path)?;
            Ok(serde_json::json!({"protocol": 1, "written": true}))
        }
        _ => Err("unknown operation".into()),
    }
}

fn main() {
    if let Some(mode) = std::env::args().nth(1) {
        let result = match mode.as_str() {
            "--power-adjust" => Some(power_adjust::serve()),
            "--power-adjust-book" => Some(power_adjust::station_book::run()),
            _ => None,
        };
        if let Some(result) = result {
            if let Err(error) = result {
                eprintln!("{error}");
                std::process::exit(1);
            }
            return;
        }
    }
    if std::env::args().any(|a| a == "--serve") {
        use std::io::BufRead;
        for line in BufReader::new(io::stdin()).lines() {
            let response = line
                .map_err(|e| e.to_string())
                .and_then(|s| serde_json::from_str::<Request>(&s).map_err(|e| e.to_string()))
                .and_then(|r| execute(r).map_err(|e| e.to_string()))
                .unwrap_or_else(|e| serde_json::json!({"protocol":1,"error":e}));
            println!("{}", response);
            if io::stdout().flush().is_err() {
                break;
            }
        }
        return;
    }
    let result = serde_json::from_reader::<_, Request>(BufReader::new(io::stdin()))
        .map_err(|e| e.to_string())
        .and_then(|r| execute(r).map_err(|e| e.to_string()));
    match result {
        Ok(value) => {
            let mut output = BufWriter::new(io::stdout());
            if serde_json::to_writer(&mut output, &value).is_err() || output.flush().is_err() {
                std::process::exit(1);
            }
        }
        Err(error) => {
            eprintln!("{error}");
            std::process::exit(1);
        }
    }
}
