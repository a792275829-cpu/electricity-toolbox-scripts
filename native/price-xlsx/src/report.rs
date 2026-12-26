//! Stream plain reports into the workbook shell produced by openpyxl.
use crate::frame::{column, excel_number};
use serde::Deserialize;
use serde_json::{json, Value};
use std::fs::File;
use std::io::{BufRead, BufReader, BufWriter, Read, Write};
use zip::{write::SimpleFileOptions, ZipArchive, ZipWriter};

type Error = Box<dyn std::error::Error>;

#[derive(Deserialize)]
struct Report {
    template: String,
    sheets: Vec<Table>,
}

#[derive(Deserialize)]
struct Table {
    source: String,
    rows: usize,
    columns: usize,
}

// Match openpyxl's ASCII worksheet XML, including decimal references for Chinese.
fn text(out: &mut impl Write, value: &str) -> Result<(), Error> {
    for ch in value.chars() {
        match ch {
            '\0'..='\x08' | '\x0b' | '\x0c' | '\x0e'..='\x1f' | '\u{fffe}' | '\u{ffff}' => {
                return Err("invalid XML character in report".into());
            }
            '&' => out.write_all(b"&amp;")?,
            '<' => out.write_all(b"&lt;")?,
            '>' => out.write_all(b"&gt;")?,
            '\r' | '\u{80}'.. => write!(out, "&#{};", ch as u32)?,
            _ => out.write_all(&[ch as u8])?,
        }
    }
    Ok(())
}

fn cell(out: &mut impl Write, col: &str, row: usize, value: &Value) -> Result<(), Error> {
    if value.is_null() {
        return Ok(());
    }
    write!(out, r#"<c r="{col}{row}""#)?;
    match value {
        Value::Number(number) => {
            let n = number.as_f64().ok_or("invalid report number")?;
            write!(out, r#" t="n"><v>{}</v>"#, excel_number(n))?;
        }
        Value::Bool(b) => write!(out, r#" t="b"><v>{}</v>"#, u8::from(*b))?,
        Value::String(s) => {
            // openpyxl truncates strings before checking for illegal XML characters.
            let s = if s.len() > 32767 {
                &s[..s
                    .char_indices()
                    .nth(32767)
                    .map_or(s.len(), |(index, _)| index)]
            } else {
                s.as_str()
            };
            if s.starts_with('=') && s.len() > 1 {
                out.write_all(b"><f>")?;
                text(out, &s[1..])?;
                out.write_all(b"</f><v></v>")?;
            } else if matches!(
                s,
                "#NULL!" | "#DIV/0!" | "#VALUE!" | "#REF!" | "#NAME?" | "#NUM!" | "#N/A"
            ) {
                write!(out, r#" t="e"><v>{s}</v>"#)?;
            } else {
                out.write_all(b" t=\"inlineStr\">")?;
                if !s.is_empty() {
                    let space = if s.trim() == s {
                        ""
                    } else {
                        r#" xml:space="preserve""#
                    };
                    write!(out, "<is><t{space}>")?;
                    text(out, s)?;
                    out.write_all(b"</t></is>")?;
                }
            }
        }
        _ => return Err("unsupported report value".into()),
    }
    out.write_all(b"</c>")?;
    Ok(())
}

fn fill(out: &mut impl Write, xml: &str, table: &Table, source: impl BufRead) -> Result<(), Error> {
    let (head, rest) = xml.split_once("<sheetData>").ok_or("missing sheetData")?;
    let (_, tail) = rest
        .split_once("</sheetData>")
        .ok_or("incomplete sheetData")?;
    if table.rows > 1_048_576 || table.columns > 16_384 {
        return Err("report exceeds Excel limits".into());
    }
    let labels: Vec<_> = (1..=table.columns).map(column).collect();
    write!(out, "{head}<sheetData>")?;
    let mut count = 0;
    for line in source.lines() {
        count += 1;
        let values: Vec<Value> = serde_json::from_str(&line?)?;
        if values.len() != labels.len() || count > table.rows {
            return Err("report dimensions mismatch".into());
        }
        write!(out, r#"<row r="{count}">"#)?;
        for (label, value) in labels.iter().zip(values.iter()) {
            cell(out, label, count, value)?;
        }
        out.write_all(b"</row>")?;
    }
    if count != table.rows {
        return Err("incomplete report rows".into());
    }
    write!(out, "</sheetData>{tail}")?;
    Ok(())
}

pub fn write(path: &str, payload: Value) -> Result<Value, Error> {
    let report: Report = serde_json::from_value(payload)?;
    let mut template = ZipArchive::new(File::open(report.template)?)?;
    let mut output = ZipWriter::new(BufWriter::new(File::create(path)?));
    let mut tables = report.sheets.iter().enumerate().peekable();
    for index in 0..template.len() {
        let mut part = template.by_index(index)?;
        if let Some(&(i, table)) = tables.peek() {
            if part.name() == format!("xl/worksheets/sheet{}.xml", i + 1) {
                tables.next();
                let mut xml = String::new();
                part.read_to_string(&mut xml)?;
                output.start_file(part.name(), SimpleFileOptions::default())?;
                let mut writer = BufWriter::new(&mut output);
                fill(
                    &mut writer,
                    &xml,
                    table,
                    BufReader::new(File::open(&table.source)?),
                )?;
                writer.flush()?;
                continue;
            }
        }
        output.raw_copy_file(part)?;
    }
    if tables.next().is_some() {
        return Err("missing report sheet".into());
    }
    output.finish()?.flush()?;
    Ok(
        json!({"protocol":1, "written":true, "rows":report.sheets.iter().map(|t| t.rows).collect::<Vec<_>>()}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rejects_truncated_or_misaligned_rows() {
        let table = Table {
            source: String::new(),
            rows: 1,
            columns: 2,
        };
        for data in [
            "",
            "[1]",
            "[1,2,3]",
            "[1,2]\n[3,4]",
            "[1,{}]",
            r#"[1,"\u0001"]"#,
        ] {
            assert!(fill(
                &mut Vec::new(),
                "<sheetData></sheetData>",
                &table,
                data.as_bytes()
            )
            .is_err());
        }
    }
}
