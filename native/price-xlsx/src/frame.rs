//! Stream already-normalized table cells without constructing Python Cell objects.
use serde_json::{json, Value};
use std::io::{BufRead, BufReader, BufWriter, Read, Write};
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
pub(crate) fn excel_number(value: f64) -> String {
    if !value.is_finite() {
        return String::new();
    }
    let scientific = format!("{:.15e}", value.abs());
    let (mantissa, exponent) = scientific.split_once('e').unwrap();
    let exp: i32 = exponent.parse().unwrap();
    let mantissa = mantissa.trim_end_matches('0').trim_end_matches('.');
    let sign = if value.is_sign_negative() { "-" } else { "" };
    if !(-4..16).contains(&exp) {
        return format!("{sign}{mantissa}e{exp:+03}");
    }
    let digits = mantissa.replace('.', "");
    if exp < 0 {
        return format!("{sign}0.{}{digits}", "0".repeat((-exp - 1) as usize));
    }
    let point = exp as usize + 1;
    if point >= digits.len() {
        return format!("{sign}{digits}{}", "0".repeat(point - digits.len()));
    }
    format!("{sign}{}.{}", &digits[..point], &digits[point..])
}

struct Numbers {
    source: BufReader<std::fs::File>,
    styles: Vec<Option<u32>>,
}

impl Numbers {
    fn write_cell(
        &mut self,
        out: &mut impl Write,
        col: &str,
        row: usize,
        style: u32,
    ) -> Result<(), Error> {
        let mut bytes = [0; 8];
        self.source.read_exact(&mut bytes)?;
        let value = f64::from_le_bytes(bytes);
        if value.is_nan() && style == 0 {
            return Ok(());
        }
        write!(out, r#"<c r="{col}{row}" s="{style}" t="n">"#)?;
        if value.is_finite() {
            write!(out, "<v>{}</v>", excel_number(value))?;
        }
        out.write_all(b"</c>")?;
        Ok(())
    }
}

pub fn write(p: &Value, numeric: bool) -> Result<Value, Error> {
    let mut numbers = if numeric {
        let styles: Vec<Option<u32>> = serde_json::from_value(p["numeric_styles"].clone())?;
        if styles.len() > 16_384 || !styles.iter().any(Option::is_some) {
            return Err("invalid numeric columns".into());
        }
        let source = BufReader::new(std::fs::File::open(
            p["numeric_path"].as_str().ok_or("missing numeric path")?,
        )?);
        Some(Numbers { source, styles })
    } else {
        None
    };
    let path = p["path"].as_str().ok_or("missing skeleton")?;
    let rows = p["rows_path"].as_str().ok_or("missing rows path")?;
    let source = std::fs::read_to_string(path)?;
    let (head, tail) = source
        .split_once("<sheetData></sheetData>")
        .ok_or("unsupported table skeleton")?;
    let mut out = BufWriter::new(std::fs::File::create(path)?);
    out.write_all(head.as_bytes())?;
    out.write_all(b"<sheetData>")?;
    let mut count = 0;
    let mut columns = Vec::new();
    for (index, line) in BufReader::new(std::fs::File::open(rows)?)
        .lines()
        .enumerate()
    {
        let cells: Vec<Value> = serde_json::from_str(&line?)?;
        if index >= 1_048_576 || cells.len() > 16_384 {
            return Err("Excel table dimensions exceeded".into());
        }
        if index == 0 {
            columns = (1..=cells.len()).map(column).collect();
            if numbers
                .as_ref()
                .is_some_and(|n| n.styles.len() != columns.len())
            {
                return Err("numeric column count differs from header".into());
            }
        }
        let row = index + 1;
        write!(out, "<row r=\"{row}\">")?;
        let mut cells = cells.iter();
        for (col, label) in columns.iter().enumerate() {
            if let Some(block) = numbers.as_mut().filter(|_| index > 0) {
                if let Some(style) = block.styles[col] {
                    block.write_cell(&mut out, label, row, style)?;
                    continue;
                }
            }
            let cell = cells.next().ok_or("short table row")?;
            if cell.is_null() {
                continue;
            }
            let kind = cell[0].as_str().ok_or("missing cell type")?;
            let value = cell[1].as_str().ok_or("missing cell value")?;
            let style = cell[2].as_u64().ok_or("missing cell style")?;
            let coordinate = format!("{label}{row}");
            write!(out, "<c r=\"{coordinate}\" s=\"{style}\" t=\"{kind}\">")?;
            if !value.is_empty() {
                let text = quick_xml::escape::escape(value).replace('\r', "&#13;");
                match kind {
                    "inlineStr" => write!(out, "<is><t xml:space=\"preserve\">{text}</t></is>")?,
                    _ if cell.get(3).and_then(Value::as_bool).unwrap_or(false) => {
                        write!(out, "<f>{text}</f><v></v>")?
                    }
                    _ => write!(out, "<v>{text}</v>")?,
                }
            }
            out.write_all(b"</c>")?;
        }
        if cells.next().is_some() {
            return Err("long table row".into());
        }
        out.write_all(b"</row>")?;
        count += 1;
    }
    if let Some(block) = numbers.as_mut() {
        if !block.source.fill_buf()?.is_empty() {
            return Err("unexpected trailing numeric data".into());
        }
    }
    out.write_all(b"</sheetData>")?;
    out.write_all(tail.as_bytes())?;
    out.flush()?;
    Ok(json!({"protocol":1,"written":true,"rows":count}))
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
        ] {
            assert_eq!(excel_number(n), expected);
        }
    }
}
