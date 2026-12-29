//! Calendar joins use date + slot. Rolling windows use prior observations of
//! that slot, even across missing dates, and never include the current price.
use base64::{engine::general_purpose::STANDARD, Engine};
use serde_json::{json, Value};
use std::collections::HashMap;

type Error = Box<dyn std::error::Error>;

#[derive(Default)]
struct Window {
    count: usize,
    negative: usize,
    repeats: usize,
    last: f64,
    sum: f64,
    mean: f64,
    squares: f64,
    sum_error: [f64; 2],
    mean_error: [f64; 2],
}

impl Window {
    // Keep separate add/remove compensation, matching pandas' rolling
    // Kahan sum and Welford sample variance, including constant windows.
    fn update(&mut self, x: f64, remove: bool) {
        if !x.is_finite() {
            return;
        }
        let neg = usize::from(x.is_sign_negative());
        if remove {
            self.count -= 1;
            self.negative -= neg;
        } else {
            self.count += 1;
            self.negative += neg;
            self.repeats = if self.last == x { self.repeats + 1 } else { 1 };
            self.last = x;
        }
        let i = usize::from(remove);
        let y = (if remove { -x } else { x }) - self.sum_error[i];
        let total = self.sum + y;
        self.sum_error[i] = (total - self.sum) - y;
        self.sum = total;
        if self.count == 0 {
            self.mean = 0.0;
            self.squares = 0.0;
            return;
        }
        let previous = self.mean - self.mean_error[i];
        let corrected = x - self.mean_error[i];
        let delta = corrected - self.mean;
        self.mean_error[i] = delta + self.mean - corrected;
        let sign = if remove { -1.0 } else { 1.0 };
        self.mean += sign * delta / self.count as f64;
        self.squares = (sign * (x - previous)).mul_add(x - self.mean, self.squares);
    }

    fn metrics(&self, history: &[f64]) -> [f64; 3] {
        let n = self.count;
        if n < 2 {
            return [f64::NAN; 3];
        }
        if self.repeats >= n {
            return [self.last, self.last, 0.0];
        }
        let mut mean = self.sum / n as f64;
        if (self.negative == 0 && mean < 0.0) || (self.negative == n && mean > 0.0) {
            mean = 0.0;
        }
        let mut sorted = [0.0; 14];
        for (dest, value) in sorted
            .iter_mut()
            .zip(history.iter().filter(|v| v.is_finite()))
        {
            *dest = *value;
        }
        sorted[..n].sort_unstable_by(f64::total_cmp);
        let median = if n.is_multiple_of(2) {
            (sorted[n / 2 - 1] + sorted[n / 2]) / 2.0
        } else {
            sorted[n / 2]
        };
        let variance = self.squares / (n - 1) as f64;
        [
            mean,
            median,
            if variance < 0.0 { 0.0 } else { variance.sqrt() },
        ]
    }
}

pub fn history(p: &Value) -> Result<Value, Error> {
    let keys = if let Some(path) = p.get("keys_path").and_then(Value::as_str) {
        std::fs::read(path)?
    } else {
        STANDARD.decode(p["keys"].as_str().ok_or("missing date/slot keys")?)?
    };
    let prices = if let Some(path) = p.get("prices_path").and_then(Value::as_str) {
        let raw = std::fs::read(path)?;
        if raw.len() % 8 != 0 {
            return Err("invalid prices byte length".into());
        }
        raw.chunks_exact(8)
            .map(|c| f64::from_le_bytes(c.try_into().unwrap()))
            .collect::<Vec<f64>>()
    } else {
        crate::compute::floats(&p["prices"])?
    };
    let n = prices.len();
    if keys.len() != n * 8 || n > i32::MAX as usize {
        return Err("invalid history shape".into());
    }
    let mut index = HashMap::with_capacity(n);
    let mut slots: HashMap<i32, Vec<usize>> = HashMap::new();
    let lags: [i32; 5] = serde_json::from_value(p["lags"].clone())?;
    let mut positions = vec![-1i32; n * lags.len()];
    for (row, key) in keys.as_chunks::<8>().0.iter().enumerate() {
        let day = i32::from_le_bytes(key[..4].try_into()?);
        let slot = i32::from_le_bytes(key[4..].try_into()?);
        if index.insert((day, slot), row as i32).is_some() {
            return Err("duplicate date/slot".into());
        }
        slots.entry(slot).or_default().push(row);
    }
    for (&(day, slot), &row) in &index {
        for (column, lag) in lags.into_iter().enumerate() {
            if let Some(&pos) = index.get(&(day.checked_sub(lag).ok_or("invalid date")?, slot)) {
                positions[column * n + row as usize] = pos;
            }
        }
    }
    let mut rolling = vec![f64::NAN; n * 9];
    for rows in slots.values() {
        let values: Vec<_> = rows.iter().map(|&row| prices[row]).collect();
        for (k, width) in [3, 7, 14].into_iter().enumerate() {
            let mut window = Window::default();
            for (i, &row) in rows.iter().enumerate() {
                if i > width {
                    window.update(values[i - width - 1], true);
                }
                if i > 0 {
                    window.update(values[i - 1], false);
                }
                let metrics = window.metrics(&values[i.saturating_sub(width)..i]);
                for (j, value) in metrics.into_iter().enumerate() {
                    rolling[(k * 3 + j) * n + row] = value;
                }
            }
        }
    }
    if let Some(out_dir) = p.get("output_dir").and_then(Value::as_str) {
        use std::fs::File;
        use std::io::{BufWriter, Write};
        use std::path::Path;
        let dir = Path::new(out_dir);
        let pos_path = dir.join("positions.i32");
        let roll_path = dir.join("rolling.f64");
        let mut pos_file = BufWriter::with_capacity(256 * 1024, File::create(&pos_path)?);
        let mut chunk = Vec::with_capacity(64 * 1024);
        for block in positions.chunks(16384) {
            chunk.clear();
            for v in block {
                chunk.extend_from_slice(&v.to_le_bytes());
            }
            pos_file.write_all(&chunk)?;
        }
        pos_file.flush()?;
        let mut roll_file = BufWriter::with_capacity(256 * 1024, File::create(&roll_path)?);
        for block in rolling.chunks(8192) {
            chunk.clear();
            for v in block {
                chunk.extend_from_slice(&v.to_le_bytes());
            }
            roll_file.write_all(&chunk)?;
        }
        roll_file.flush()?;
        return Ok(json!({
            "protocol": 1,
            "positions_path": pos_path.to_string_lossy(),
            "rolling_path": roll_path.to_string_lossy(),
        }));
    }
    Ok(json!({
        "protocol": 1,
        "positions": STANDARD.encode(positions.into_iter().flat_map(i32::to_le_bytes).collect::<Vec<_>>()),
        "rolling": STANDARD.encode(rolling.into_iter().flat_map(f64::to_le_bytes).collect::<Vec<_>>()),
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sample_statistics_ignore_invalid_observations_and_expire_old_values() {
        let mut w = Window::default();
        let prices = [2.0, f64::NAN, 4.0, 4.0];
        w.update(prices[0], false);
        assert!(w.metrics(&prices[..1]).iter().all(|v| v.is_nan()));
        w.update(prices[1], false);
        w.update(prices[2], false);
        assert_eq!(w.metrics(&prices[..3]), [3.0, 3.0, 2.0f64.sqrt()]);
        w.update(prices[0], true);
        w.update(prices[3], false);
        assert_eq!(w.metrics(&prices[1..]), [4.0, 4.0, 0.0]);
    }

    #[test]
    fn invalid_or_duplicate_keys_fail_before_computing_history() {
        let mut p = json!({"keys":STANDARD.encode([0;16]), "prices":STANDARD.encode([0;16]), "lags":[1,2,3,7,14]});
        assert!(history(&p).unwrap_err().to_string().contains("duplicate"));
        p["keys"] = json!("");
        assert!(history(&p).is_err());
    }
}
