//! Stream selected columns without building a rectangular worksheet or shipping styles.
use crate::cells::scalar;
use calamine::{open_workbook, Data, DataRef, Reader, SheetType, Xlsx};
use serde::Deserialize;
use serde_json::{json, Value};

type Error = Box<dyn std::error::Error>;

#[derive(Deserialize)]
struct Selection {
    columns: Vec<u32>,
    sheet: Option<String>,
    contains: Option<String>,
    max_row: Option<u32>,
}

impl Selection {
    fn matches(&self, name: &str) -> bool {
        self.sheet.as_ref().is_none_or(|s| name == s)
            && self
                .contains
                .as_ref()
                .is_none_or(|s| name.split_whitespace().collect::<String>().contains(s))
    }

    fn validate(&self) -> Result<(), Error> {
        if self.columns.is_empty()
            || self.columns[0] == 0
            || self.columns.last().unwrap() > &16_384
            || self.columns.windows(2).any(|c| c[0] >= c[1])
            || matches!(self.max_row, Some(0 | 1_048_577..))
        {
            return Err("invalid column selection".into());
        }
        Ok(())
    }
}

pub fn read(path: &str, payload: Value) -> Result<Value, Error> {
    let selection: Selection = serde_json::from_value(payload)?;
    selection.validate()?;
    let mut book: Xlsx<_> = open_workbook(path)?;
    let names: Vec<_> = book
        .sheets_metadata()
        .iter()
        .filter(|s| s.typ == SheetType::WorkSheet && selection.matches(&s.name))
        .map(|s| s.name.clone())
        .collect();
    let mut sheets = Vec::new();
    for name in names {
        let mut reader = book.worksheet_cells_reader(&name)?;
        let last = reader.dimensions().end;
        // Explicit bounds override stale worksheet dimensions, as in iter_rows.
        let limit = selection.max_row.unwrap_or(if last == (0, 0) {
            1_048_576
        } else {
            last.0 + 1
        });
        let mut rows = Vec::<(u32, Vec<Value>)>::new();
        while let Some(cell) = reader.next_cell()? {
            let (r, c) = cell.get_position();
            if r >= limit {
                break;
            }
            let Ok(index) = selection.columns.binary_search(&(c + 1)) else {
                continue;
            };
            if matches!(cell.get_value(), DataRef::Empty) {
                continue;
            }
            let value = Data::from(cell.get_value().clone());
            if matches!(value, Data::Float(n) if !n.is_finite() || n.abs() >= (1_u64 << 53) as f64)
            {
                return Err("unsafe numeric cell in column selection".into());
            }
            if rows.last().is_none_or(|(number, _)| *number != r + 1) {
                rows.push((r + 1, vec![Value::Null; selection.columns.len()]));
            }
            rows.last_mut().unwrap().1[index] = match &value {
                Data::DateTime(dt) if dt.is_duration() => json!({"duration": dt.as_f64()}),
                _ => scalar(&value)?,
            };
        }
        sheets.push((name, rows));
    }
    Ok(json!({"protocol":1, "epoch1904":book.has_1904_epoch(), "sheets":sheets}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn selection_checks_limits_and_keeps_original_names() {
        let mut s = Selection {
            columns: vec![1, 2, 10, 11],
            sheet: None,
            contains: Some("快报".into()),
            max_row: Some(80),
        };
        assert!(s.validate().is_ok());
        assert!(s.matches(" 快　报（日前）"));
        assert!(!s.matches("基础信息"));
        s.sheet = Some("快报".into());
        assert!(!s.matches("快报（日前）"));
        for columns in [vec![], vec![0], vec![2, 1], vec![3, 3], vec![16_385]] {
            s.columns = columns;
            assert!(s.validate().is_err());
        }
    }
}
