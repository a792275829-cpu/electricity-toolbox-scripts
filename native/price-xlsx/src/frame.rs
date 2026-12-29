//! Stream already-normalized table cells without constructing Python Cell objects.
use serde_json::{json, Value};
use std::fmt::Write as FmtWrite;
use std::fs::File;
use std::io::{BufRead, BufReader, BufWriter, Read, Write};
use zip::{write::SimpleFileOptions, CompressionMethod, ZipArchive, ZipWriter};

type Error = Box<dyn std::error::Error>;

pub(crate) fn column(mut n: usize) -> String {
    let mut result = Vec::new();
    while n > 0 {
        n -= 1;
        result.push(b'A' + (n % 26) as u8);
        n /= 26;
    }
    result.reverse();
    String::from_utf8(result).unwrap()
}

// openpyxl.safe_string uses %.16g. Keep the same fixed/scientific notation
// so integral cells still read back as integers, even at rounding boundaries.
pub(crate) fn write_excel_number(
    out: &mut impl Write,
    value: f64,
    scratch: &mut String,
) -> std::io::Result<()> {
    if !value.is_finite() {
        return Ok(());
    }
    // Fast path for exact small integers (avoids scientific formatting completely).
    if value == 0.0 {
        return out.write_all(if value.is_sign_negative() { b"-0" } else { b"0" });
    }
    let abs = value.abs();
    if abs < 1e15 && value.fract() == 0.0 {
        let mut buf = [0_u8; 24];
        let mut n = abs as u64;
        let mut pos = buf.len();
        while n > 0 {
            pos -= 1;
            buf[pos] = b'0' + (n % 10) as u8;
            n /= 10;
        }
        if value.is_sign_negative() {
            pos -= 1;
            buf[pos] = b'-';
        }
        return out.write_all(&buf[pos..]);
    }
    // Exact 1..4-decimal fixed-point fast path: if (round(abs * 10000) / 10000.0) == abs
    // and abs in [0.0001, 1e9), its %.16g representation is exact fixed decimal with <=13 digits.
    if abs >= 0.0001 && abs < 1e9 {
        let scaled = (abs * 10_000.0).round();
        if scaled >= 1.0 && (scaled / 10_000.0) == abs {
            let mut n = scaled as u64;
            let mut frac_digits = 4_usize;
            while frac_digits > 0 && n % 10 == 0 {
                n /= 10;
                frac_digits -= 1;
            }
            let mut buf = [0_u8; 28];
            let mut pos = buf.len();
            if frac_digits > 0 {
                for _ in 0..frac_digits {
                    pos -= 1;
                    buf[pos] = b'0' + (n % 10) as u8;
                    n /= 10;
                }
                pos -= 1;
                buf[pos] = b'.';
            }
            if n == 0 {
                pos -= 1;
                buf[pos] = b'0';
            } else {
                while n > 0 {
                    pos -= 1;
                    buf[pos] = b'0' + (n % 10) as u8;
                    n /= 10;
                }
            }
            if value.is_sign_negative() {
                pos -= 1;
                buf[pos] = b'-';
            }
            return out.write_all(&buf[pos..]);
        }
    }
    scratch.clear();
    let _ = write!(scratch, "{:.15e}", abs);
    let (mantissa, exponent) = scratch.split_once('e').unwrap();
    let exp: i32 = exponent.parse().unwrap();
    let mantissa = mantissa.trim_end_matches('0').trim_end_matches('.');
    if value.is_sign_negative() {
        out.write_all(b"-")?;
    }
    if !(-4..16).contains(&exp) {
        out.write_all(mantissa.as_bytes())?;
        let mut exp_buf = [0_u8; 8];
        let sign = if exp < 0 { b'-' } else { b'+' };
        let abs_exp = exp.unsigned_abs();
        let len = if abs_exp < 100 {
            exp_buf[0] = b'e';
            exp_buf[1] = sign;
            exp_buf[2] = b'0' + (abs_exp / 10) as u8;
            exp_buf[3] = b'0' + (abs_exp % 10) as u8;
            4
        } else {
            exp_buf[0] = b'e';
            exp_buf[1] = sign;
            exp_buf[2] = b'0' + (abs_exp / 100) as u8;
            exp_buf[3] = b'0' + ((abs_exp / 10) % 10) as u8;
            exp_buf[4] = b'0' + (abs_exp % 10) as u8;
            5
        };
        return out.write_all(&exp_buf[..len]);
    }
    let mut digits = [0_u8; 20];
    let mut dlen = 0;
    for &b in mantissa.as_bytes() {
        if b != b'.' {
            digits[dlen] = b;
            dlen += 1;
        }
    }
    if exp < 0 {
        out.write_all(b"0.")?;
        let zeros = (-exp - 1) as usize;
        const ZEROS: [u8; 16] = [b'0'; 16];
        out.write_all(&ZEROS[..zeros])?;
        return out.write_all(&digits[..dlen]);
    }
    let point = exp as usize + 1;
    if point >= dlen {
        out.write_all(&digits[..dlen])?;
        let zeros = point - dlen;
        const ZEROS: [u8; 20] = [b'0'; 20];
        return out.write_all(&ZEROS[..zeros]);
    }
    out.write_all(&digits[..point])?;
    out.write_all(b".")?;
    out.write_all(&digits[point..dlen])
}

pub(crate) fn excel_number(value: f64) -> String {
    let mut out = Vec::new();
    let mut scratch = String::new();
    write_excel_number(&mut out, value, &mut scratch).unwrap();
    String::from_utf8(out).unwrap()
}

fn write_usize(out: &mut impl Write, mut n: usize) -> std::io::Result<()> {
    let mut buf = [0_u8; 20];
    let mut pos = buf.len();
    if n == 0 {
        return out.write_all(b"0");
    }
    while n > 0 {
        pos -= 1;
        buf[pos] = b'0' + (n % 10) as u8;
        n /= 10;
    }
    out.write_all(&buf[pos..])
}

fn write_u32(out: &mut impl Write, n: u32) -> std::io::Result<()> {
    write_usize(out, n as usize)
}

fn escape_xml_text(value: &str) -> String {
    quick_xml::escape::escape(value).replace('\r', "&#13;")
}

fn write_json_cell(
    out: &mut impl Write,
    label: &[u8],
    row: usize,
    cell: &Value,
) -> Result<(), Error> {
    if cell.is_null() {
        return Ok(());
    }
    let kind = cell[0].as_str().ok_or("missing cell type")?;
    let value = cell[1].as_str().ok_or("missing cell value")?;
    let style = cell[2].as_u64().ok_or("missing cell style")?;
    out.write_all(b"<c r=\"")?;
    out.write_all(label)?;
    write_usize(out, row)?;
    out.write_all(b"\" s=\"")?;
    write_usize(out, style as usize)?;
    out.write_all(b"\" t=\"")?;
    out.write_all(kind.as_bytes())?;
    out.write_all(b"\">")?;
    if !value.is_empty() {
        let text = escape_xml_text(value);
        match kind {
            "inlineStr" => {
                out.write_all(b"<is><t xml:space=\"preserve\">")?;
                out.write_all(text.as_bytes())?;
                out.write_all(b"</t></is>")?;
            }
            _ if cell.get(3).and_then(Value::as_bool).unwrap_or(false) => {
                out.write_all(b"<f>")?;
                out.write_all(text.as_bytes())?;
                out.write_all(b"</f><v></v>")?;
            }
            _ => {
                out.write_all(b"<v>")?;
                out.write_all(text.as_bytes())?;
                out.write_all(b"</v>")?;
            }
        }
    }
    out.write_all(b"</c>")?;
    Ok(())
}

enum ColumnSpec {
    F64 {
        prefix: Vec<u8>,
        val_mid: Vec<u8>,
        inf_mid: Vec<u8>,
        empty_mid: Vec<u8>,
    },
    Str {
        prefix: Vec<u8>,
        empty_mid: Vec<u8>,
        vocab_mids: Vec<Vec<u8>>,
    },
    Mixed {
        label: Vec<u8>,
    },
}

#[inline]
fn format_row_bytes(mut row: usize, buf: &mut [u8; 20]) -> &[u8] {
    let mut pos = buf.len();
    if row == 0 {
        pos -= 1;
        buf[pos] = b'0';
        return &buf[pos..];
    }
    while row > 0 {
        pos -= 1;
        buf[pos] = b'0' + (row % 10) as u8;
        row /= 10;
    }
    &buf[pos..]
}

fn write_f64_cell(
    out: &mut impl Write,
    source: &mut BufReader<File>,
    label: &[u8],
    row: usize,
    style: u32,
    empty_style: u32,
    scratch: &mut String,
) -> Result<(), Error> {
    let mut bytes = [0_u8; 8];
    source.read_exact(&mut bytes)?;
    let value = f64::from_le_bytes(bytes);
    if value.is_nan() {
        if empty_style == 0 {
            return Ok(());
        }
        out.write_all(b"<c r=\"")?;
        out.write_all(label)?;
        write_usize(out, row)?;
        out.write_all(b"\" s=\"")?;
        write_u32(out, empty_style)?;
        out.write_all(b"\" t=\"n\"></c>")?;
        return Ok(());
    }
    out.write_all(b"<c r=\"")?;
    out.write_all(label)?;
    write_usize(out, row)?;
    out.write_all(b"\" s=\"")?;
    write_u32(out, style)?;
    out.write_all(b"\" t=\"n\">")?;
    if value.is_finite() {
        out.write_all(b"<v>")?;
        write_excel_number(out, value, scratch)?;
        out.write_all(b"</v>")?;
    }
    out.write_all(b"</c>")?;
    Ok(())
}

fn stream_sheet_xml(
    out: &mut impl Write,
    head: &str,
    tail: &str,
    p: &Value,
    numeric: bool,
) -> Result<usize, Error> {
    out.write_all(head.as_bytes())?;
    out.write_all(b"<sheetData>")?;
    let mut scratch = String::with_capacity(32);

    // Fast columnar spec mode (supports f64 + str + optional mixed JSONL, with direct header JSON).
    if let Some(specs_val) = p.get("column_specs").and_then(Value::as_array) {
        let header_cells = p["header_cells"]
            .as_array()
            .ok_or("missing header_cells")?;
        let row_count = p["row_count"]
            .as_u64()
            .ok_or("missing row_count")? as usize;
        if header_cells.len() != specs_val.len() || header_cells.len() > 16_384 {
            return Err("invalid column_specs dimensions".into());
        }
        if row_count + 1 > 1_048_576 {
            return Err("Excel table dimensions exceeded".into());
        }
        let columns: Vec<Vec<u8>> = (1..=header_cells.len())
            .map(|c| column(c).into_bytes())
            .collect();

        let mut specs = Vec::with_capacity(specs_val.len());
        let mut f64_count = 0_usize;
        let mut str_count = 0_usize;
        let mut has_mixed = false;
        for (item, label) in specs_val.iter().zip(columns.iter()) {
            let mut prefix = Vec::with_capacity(6 + label.len());
            prefix.extend_from_slice(b"<c r=\"");
            prefix.extend_from_slice(label);
            match item["kind"].as_str().ok_or("missing column spec kind")? {
                "f64" => {
                    f64_count += 1;
                    let style = item["style"].as_u64().ok_or("missing f64 style")? as u32;
                    let empty_style = item["empty_style"].as_u64().unwrap_or(style as u64) as u32;
                    let val_mid = format!("\" s=\"{style}\" t=\"n\"><v>").into_bytes();
                    let inf_mid = format!("\" s=\"{style}\" t=\"n\"></c>").into_bytes();
                    let empty_mid = if empty_style == 0 {
                        Vec::new()
                    } else {
                        format!("\" s=\"{empty_style}\" t=\"n\"></c>").into_bytes()
                    };
                    specs.push(ColumnSpec::F64 {
                        prefix,
                        val_mid,
                        inf_mid,
                        empty_mid,
                    });
                }
                "str" => {
                    str_count += 1;
                    let style = item["style"].as_u64().ok_or("missing str style")? as u32;
                    let empty_style = item["empty_style"].as_u64().unwrap_or(0) as u32;
                    let empty_mid = if empty_style == 0 {
                        Vec::new()
                    } else {
                        format!("\" s=\"{empty_style}\" t=\"n\"></c>").into_bytes()
                    };
                    let vocab_arr = item["vocab"].as_array().ok_or("missing str vocab")?;
                    let mut vocab_mids = Vec::with_capacity(vocab_arr.len());
                    for entry in vocab_arr {
                        let escaped = escape_xml_text(
                            entry.as_str().ok_or("non-string vocab entry")?,
                        );
                        let mid = if escaped.is_empty() {
                            format!("\" s=\"{style}\" t=\"inlineStr\"></c>").into_bytes()
                        } else {
                            format!(
                                "\" s=\"{style}\" t=\"inlineStr\"><is><t xml:space=\"preserve\">{escaped}</t></is></c>"
                            )
                            .into_bytes()
                        };
                        vocab_mids.push(mid);
                    }
                    specs.push(ColumnSpec::Str {
                        prefix,
                        empty_mid,
                        vocab_mids,
                    });
                }
                "mixed" => {
                    has_mixed = true;
                    specs.push(ColumnSpec::Mixed {
                        label: label.clone(),
                    });
                }
                _ => return Err("unknown column spec kind".into()),
            }
        }
        let mut f64_reader = if f64_count > 0 && row_count > 0 {
            let np = p["numeric_path"].as_str().ok_or("missing numeric_path")?;
            Some(BufReader::with_capacity(512 * 1024, File::open(np)?))
        } else {
            None
        };
        let mut str_reader = if str_count > 0 && row_count > 0 {
            let sp = p["string_path"].as_str().ok_or("missing string_path")?;
            Some(BufReader::with_capacity(256 * 1024, File::open(sp)?))
        } else {
            None
        };
        let mut mixed_lines = if has_mixed && row_count > 0 {
            let rp = p["rows_path"].as_str().ok_or("missing rows_path")?;
            Some(BufReader::with_capacity(128 * 1024, File::open(rp)?).lines())
        } else {
            None
        };

        // Row 1: header
        out.write_all(b"<row r=\"1\">")?;
        for (label, cell) in columns.iter().zip(header_cells.iter()) {
            write_json_cell(out, label, 1, cell)?;
        }
        out.write_all(b"</row>")?;

        // Data rows: 2 ..= row_count + 1
        let mut f64_row_bytes = vec![0_u8; f64_count * 8];
        let mut str_row_bytes = vec![0_u8; str_count * 4];
        let mut row_buf = Vec::with_capacity(specs.len() * 64 + 64);
        let mut num_buf = [0_u8; 20];

        for data_idx in 0..row_count {
            let row = data_idx + 2;
            let row_bytes = format_row_bytes(row, &mut num_buf);
            row_buf.clear();
            row_buf.extend_from_slice(b"<row r=\"");
            row_buf.extend_from_slice(row_bytes);
            row_buf.extend_from_slice(b"\">");

            if let Some(reader) = f64_reader.as_mut() {
                reader.read_exact(&mut f64_row_bytes)?;
            }
            if let Some(reader) = str_reader.as_mut() {
                reader.read_exact(&mut str_row_bytes)?;
            }
            let mixed_row: Vec<Value> = if let Some(lines) = mixed_lines.as_mut() {
                let line = lines.next().ok_or("short mixed rows stream")??;
                serde_json::from_str(&line)?
            } else {
                Vec::new()
            };
            let mut mixed_iter = mixed_row.iter();
            let mut f64_pos = 0_usize;
            let mut str_pos = 0_usize;

            for spec in &specs {
                match spec {
                    ColumnSpec::F64 {
                        prefix,
                        val_mid,
                        inf_mid,
                        empty_mid,
                    } => {
                        let bytes: [u8; 8] = f64_row_bytes[f64_pos..f64_pos + 8].try_into().unwrap();
                        f64_pos += 8;
                        let value = f64::from_le_bytes(bytes);
                        if value.is_nan() {
                            if !empty_mid.is_empty() {
                                row_buf.extend_from_slice(prefix);
                                row_buf.extend_from_slice(row_bytes);
                                row_buf.extend_from_slice(empty_mid);
                            }
                        } else if value.is_finite() {
                            row_buf.extend_from_slice(prefix);
                            row_buf.extend_from_slice(row_bytes);
                            row_buf.extend_from_slice(val_mid);
                            write_excel_number(&mut row_buf, value, &mut scratch)?;
                            row_buf.extend_from_slice(b"</v></c>");
                        } else {
                            row_buf.extend_from_slice(prefix);
                            row_buf.extend_from_slice(row_bytes);
                            row_buf.extend_from_slice(inf_mid);
                        }
                    }
                    ColumnSpec::Str {
                        prefix,
                        empty_mid,
                        vocab_mids,
                    } => {
                        let bytes: [u8; 4] = str_row_bytes[str_pos..str_pos + 4].try_into().unwrap();
                        str_pos += 4;
                        let idx = i32::from_le_bytes(bytes);
                        if idx < 0 {
                            if !empty_mid.is_empty() {
                                row_buf.extend_from_slice(prefix);
                                row_buf.extend_from_slice(row_bytes);
                                row_buf.extend_from_slice(empty_mid);
                            }
                        } else {
                            let mid = vocab_mids
                                .get(idx as usize)
                                .ok_or("string vocab index out of bounds")?;
                            row_buf.extend_from_slice(prefix);
                            row_buf.extend_from_slice(row_bytes);
                            row_buf.extend_from_slice(mid);
                        }
                    }
                    ColumnSpec::Mixed { label } => {
                        let cell = mixed_iter.next().ok_or("short table row")?;
                        write_json_cell(&mut row_buf, label, row, cell)?;
                    }
                }
            }
            if mixed_iter.next().is_some() {
                return Err("long table row".into());
            }
            row_buf.extend_from_slice(b"</row>");
            out.write_all(&row_buf)?;
        }
        if let Some(reader) = f64_reader.as_mut() {
            if !reader.fill_buf()?.is_empty() {
                return Err("unexpected trailing numeric data".into());
            }
        }
        if let Some(reader) = str_reader.as_mut() {
            if !reader.fill_buf()?.is_empty() {
                return Err("unexpected trailing string data".into());
            }
        }
        if let Some(lines) = mixed_lines.as_mut() {
            if lines.next().is_some() {
                return Err("unexpected trailing mixed rows".into());
            }
        }
        out.write_all(b"</sheetData>")?;
        out.write_all(tail.as_bytes())?;
        return Ok(row_count + 1);
    }

    // Legacy rows_path mode (supports write_frame and legacy write_frame_numeric payloads).
    let mut numbers = if numeric {
        let styles: Vec<Option<u32>> = serde_json::from_value(p["numeric_styles"].clone())?;
        if styles.len() > 16_384 || !styles.iter().any(Option::is_some) {
            return Err("invalid numeric columns".into());
        }
        let source = BufReader::with_capacity(
            256 * 1024,
            File::open(p["numeric_path"].as_str().ok_or("missing numeric path")?)?,
        );
        Some((source, styles))
    } else {
        None
    };
    let rows = p["rows_path"].as_str().ok_or("missing rows path")?;
    let mut count = 0;
    let mut columns: Vec<Vec<u8>> = Vec::new();
    for (index, line) in BufReader::with_capacity(128 * 1024, File::open(rows)?)
        .lines()
        .enumerate()
    {
        let cells: Vec<Value> = serde_json::from_str(&line?)?;
        if index >= 1_048_576 || cells.len() > 16_384 {
            return Err("Excel table dimensions exceeded".into());
        }
        if index == 0 {
            columns = (1..=cells.len()).map(|c| column(c).into_bytes()).collect();
            if numbers
                .as_ref()
                .is_some_and(|(_, styles)| styles.len() != columns.len())
            {
                return Err("numeric column count differs from header".into());
            }
        }
        let row = index + 1;
        out.write_all(b"<row r=\"")?;
        write_usize(out, row)?;
        out.write_all(b"\">")?;
        let mut cells = cells.iter();
        for (col, label) in columns.iter().enumerate() {
            if let Some((source, styles)) = numbers.as_mut().filter(|_| index > 0) {
                if let Some(style) = styles[col] {
                    write_f64_cell(out, source, label, row, style, style, &mut scratch)?;
                    continue;
                }
            }
            let cell = cells.next().ok_or("short table row")?;
            write_json_cell(out, label, row, cell)?;
        }
        if cells.next().is_some() {
            return Err("long table row".into());
        }
        out.write_all(b"</row>")?;
        count += 1;
    }
    if let Some((source, _)) = numbers.as_mut() {
        if !source.fill_buf()?.is_empty() {
            return Err("unexpected trailing numeric data".into());
        }
    }
    out.write_all(b"</sheetData>")?;
    out.write_all(tail.as_bytes())?;
    Ok(count)
}

pub fn write(p: &Value, numeric: bool) -> Result<Value, Error> {
    if let Some(zip_output) = p.get("zip_output_path").and_then(Value::as_str) {
        let zip_skeleton = p["zip_skeleton_path"]
            .as_str()
            .ok_or("missing zip_skeleton_path")?;
        let sheet_entry = p["sheet_entry_name"]
            .as_str()
            .ok_or("missing sheet_entry_name")?;
        let mut archive = ZipArchive::new(File::open(zip_skeleton)?)?;
        let skeleton_xml = {
            let mut s = String::new();
            archive.by_name(sheet_entry)?.read_to_string(&mut s)?;
            s
        };
        let (head, tail) = skeleton_xml
            .split_once("<sheetData></sheetData>")
            .ok_or("unsupported table skeleton")?;

        let out_file = File::create(zip_output)?;
        let mut writer = ZipWriter::new(BufWriter::with_capacity(256 * 1024, out_file));
        let mut written_rows = 0;
        let mut replaced_sheet = false;
        for i in 0..archive.len() {
            let entry = archive.by_index_raw(i)?;
            if entry.name() == sheet_entry {
                drop(entry);
                let options = SimpleFileOptions::default()
                    .compression_method(CompressionMethod::Deflated)
                    .compression_level(Some(1))
                    .large_file(true);
                writer.start_file(sheet_entry, options)?;
                {
                    let mut buf_entry = BufWriter::with_capacity(256 * 1024, &mut writer);
                    written_rows = stream_sheet_xml(&mut buf_entry, head, tail, p, numeric)?;
                    buf_entry.flush()?;
                }
                replaced_sheet = true;
            } else {
                writer.raw_copy_file(entry)?;
            }
        }
        if !replaced_sheet {
            return Err("sheet entry missing in skeleton zip".into());
        }
        writer.finish()?.flush()?;
        return Ok(json!({"protocol": 1, "written": true, "rows": written_rows}));
    }

    let path = p["path"].as_str().ok_or("missing skeleton")?;
    let source = std::fs::read_to_string(path)?;
    let (head, tail) = source
        .split_once("<sheetData></sheetData>")
        .ok_or("unsupported table skeleton")?;
    let mut out = BufWriter::with_capacity(256 * 1024, File::create(path)?);
    let count = stream_sheet_xml(&mut out, head, tail, p, numeric)?;
    out.flush()?;
    Ok(json!({"protocol": 1, "written": true, "rows": count}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn matches_excel_sixteen_significant_digits() {
        for (n, expected) in [
            (0.0, "0"),
            (-0.0, "-0"),
            (1.0, "1"),
            (100.125, "100.125"),
            (-0.0001, "-0.0001"),
            (0.00001, "1e-05"),
            (1e16, "1e+16"),
            (1000000000000000.5, "1000000000000000"),
            (1000000000000001.5, "1000000000000002"),
            (f64::MAX, "1.797693134862316e+308"),
            (f64::from_bits(1), "4.940656458412465e-324"),
            (123456789012345.0, "123456789012345"),
            (-42.0, "-42"),
        ] {
            assert_eq!(excel_number(n), expected);
        }
    }
}
