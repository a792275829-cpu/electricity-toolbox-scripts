//! RGB quote chart recognition. Keep geometry fitting and capacity calibration
//! in the parser. Do all per-pixel work on the original, unscaled image.
use crate::compute::unmix_pixels;
use base64::{engine::general_purpose::STANDARD, Engine};
use serde::Deserialize;
use serde_json::{json, Value};
use std::ops::Range;

type Error = Box<dyn std::error::Error>;
type Color = [f64; 3];
type Palette = [Option<Color>; 3];

struct Image {
    width: usize,
    rgb: Vec<u8>,
}

impl Image {
    fn decode(p: &Value) -> Result<Self, Error> {
        let width = p["width"].as_u64().ok_or("missing width")? as usize;
        let height = p["height"].as_u64().ok_or("missing height")? as usize;
        let rgb = if let Some(path) = p["pixels_path"].as_str() {
            std::fs::read(path)?
        } else {
            STANDARD.decode(p["pixels"].as_str().ok_or("missing pixels")?)?
        };
        if rgb.is_empty()
            || width.checked_mul(height).and_then(|n| n.checked_mul(3)) != Some(rgb.len())
        {
            return Err("invalid chart dimensions".into());
        }
        Ok(Self { width, rgb })
    }

    fn height(&self) -> usize {
        self.rgb.len() / (self.width * 3)
    }

    fn rows(&self) -> impl Iterator<Item = &[u8]> {
        self.rgb.chunks_exact(self.width * 3)
    }
}

fn flags(rgb: &[u8; 3]) -> u8 {
    let (r, g, b) = (rgb[0] as i32, rgb[1] as i32, rgb[2] as i32);
    let (hi, lo) = (r.max(g).max(b), r.min(g).min(b));
    let range = hi - lo;
    // Integer thresholds are equivalent to strict saturation comparisons
    // with a positive epsilon in the denominator.
    let blue = range * 10 > hi && b > g + 8 && b > r + 18 && b > 75;
    let red = range * 20 > hi && r > b + 8 && r > g + 4 && r > 90;
    let green = range * 10 > hi && g > b + 10 && g > r + 6 && g > 85;
    let gray = (r - g).abs() < 12 && (g - b).abs() < 12 && (90..=190).contains(&r);
    let grid = range < 18 && lo > 145 && hi < 245;
    let dark = hi < 185 && range < 35;
    blue as u8
        | (red as u8) << 1
        | (green as u8) << 2
        | (gray as u8) << 3
        | (grid as u8) << 4
        | (dark as u8) << 5
}

pub fn scan(p: &Value) -> Result<Value, Error> {
    let image = Image::decode(p)?;
    let height = image.height();
    let mut masks = Vec::with_capacity(image.width * height);
    let mut grid_counts = Vec::with_capacity(height);
    for row in image.rows() {
        let mut grid_row = 0_u32;
        for px in row.as_chunks::<3>().0 {
            let f = flags(px);
            masks.push(f);
            if f & 16 != 0 {
                grid_row += 1;
            }
        }
        grid_counts.push(grid_row);
    }
    if let Some(masks_path) = p["masks_path"].as_str() {
        std::fs::write(masks_path, &masks)?;
        return Ok(json!({
            "protocol": 1,
            "masks_path": masks_path,
            "grid_counts": grid_counts,
        }));
    }
    Ok(json!({
        "protocol": 1,
        "masks": STANDARD.encode(&masks),
        "grid_counts": grid_counts,
    }))
}

fn cluster_indices(indices: &[usize]) -> Vec<(usize, usize)> {
    if indices.is_empty() {
        return Vec::new();
    }
    let mut clusters = Vec::new();
    let mut start = indices[0];
    let mut previous = indices[0];
    for &current in &indices[1..] {
        if current <= previous + 1 {
            previous = current;
            continue;
        }
        clusters.push((start, previous));
        start = current;
        previous = current;
    }
    clusters.push((start, previous));
    clusters
}

fn median_f64(values: &[f64]) -> f64 {
    let mut sorted = values.to_vec();
    sorted.sort_by(|a, b| a.total_cmp(b));
    let n = sorted.len();
    if n % 2 == 1 {
        sorted[n / 2]
    } else {
        (sorted[n / 2 - 1] + sorted[n / 2]) * 0.5
    }
}

fn select_regular_grid_rows(rows: &[usize]) -> Option<Vec<usize>> {
    if rows.len() < 10 {
        return None;
    }
    let mut best_eleven: Option<(Vec<usize>, f64, f64)> = None;
    let mut best_ten: Option<(Vec<usize>, f64, f64)> = None;
    for window_size in [11_usize, 10_usize] {
        if rows.len() < window_size {
            continue;
        }
        let mut best: Option<(Vec<usize>, f64, f64)> = None;
        for start in 0..=rows.len() - window_size {
            let window = &rows[start..start + window_size];
            let mut gaps = Vec::with_capacity(window_size - 1);
            let mut valid = true;
            for pair in window.windows(2) {
                let g = (pair[1] as f64) - (pair[0] as f64);
                if !(40.0..=160.0).contains(&g) {
                    valid = false;
                    break;
                }
                gaps.push(g);
            }
            if !valid {
                continue;
            }
            let median_gap = median_f64(&gaps);
            let max_deviation = gaps
                .iter()
                .map(|&g| (g - median_gap).abs())
                .fold(0.0_f64, f64::max);
            if max_deviation > (4.0_f64).max(median_gap * 0.08) {
                continue;
            }
            let mean = gaps.iter().sum::<f64>() / gaps.len() as f64;
            let var = gaps.iter().map(|&g| (g - mean) * (g - mean)).sum::<f64>() / gaps.len() as f64;
            let score = var.sqrt() + max_deviation * 0.25;
            if best.as_ref().is_none_or(|b| score < b.1) {
                best = Some((window.to_vec(), score, max_deviation));
            }
        }
        if window_size == 11 {
            best_eleven = best;
        } else {
            best_ten = best;
        }
    }
    if let Some((window, _, max_dev)) = best_eleven {
        if max_dev <= 4.0 {
            return Some(window);
        }
    }
    best_ten.map(|(window, _, _)| window)
}

pub fn score(p: &Value) -> Result<Value, Error> {
    let image = Image::decode(p)?;
    let width = image.width;
    let height = image.height();
    if width < 400 || height < 180 {
        return Ok(json!({"protocol": 1, "score": 0.0}));
    }
    // Pass 1: count horizontal grid-line pixels only in valid candidate y band.
    let y_min = 21_usize;
    let y_max = height.saturating_sub(50);
    let threshold = (width as f64) * 0.45;
    let mut candidate_ys = Vec::new();
    let row_stride = width * 3;
    for y in y_min..y_max {
        let row = &image.rgb[y * row_stride..(y + 1) * row_stride];
        let mut grid_count = 0_usize;
        for px in row.as_chunks::<3>().0 {
            let (r, g, b) = (px[0] as i32, px[1] as i32, px[2] as i32);
            let hi = r.max(g).max(b);
            let lo = r.min(g).min(b);
            if hi - lo < 18 && lo > 145 && hi < 245 {
                grid_count += 1;
            }
        }
        if (grid_count as f64) > threshold {
            candidate_ys.push(y);
        }
    }
    let rows: Vec<usize> = cluster_indices(&candidate_ys)
        .into_iter()
        .map(|(s, e)| (s + e) / 2)
        .filter(|&mid| mid > 30)
        .collect();
    if rows.len() < 5 {
        return Ok(json!({"protocol": 1, "score": 0.0}));
    }
    let (top_y, baseline_y) = if let Some(regular) = select_regular_grid_rows(&rows) {
        (regular[0], *regular.last().unwrap())
    } else {
        let top_y = rows[0];
        let limit = (rows.len() - 1).min(10);
        let gaps: Vec<f64> = (0..limit)
            .map(|i| (rows[i + 1] as f64) - (rows[i] as f64))
            .collect();
        let regular_gaps: Vec<f64> = gaps
            .iter()
            .copied()
            .filter(|&g| (30.0..=160.0).contains(&g))
            .collect();
        let spacing = if !regular_gaps.is_empty() {
            median_f64(&regular_gaps)
        } else {
            median_f64(&gaps[..gaps.len().min(5)])
        };
        let raw_base = ((top_y as f64) + 9.0 * spacing).round_ties_even() as isize;
        let baseline_y = raw_base
            .max((top_y as isize) + 10)
            .min((height as isize) - 1) as usize;
        (top_y, baseline_y)
    };

    // Pass 2: scan only the plot y-band for palette selection & column presence counts.
    let y0 = top_y.saturating_sub(5);
    let y1 = (baseline_y + 5).min(height);
    let mut green_count = 0_usize;
    let mut gray_count = 0_usize;
    let mut col_nogray = vec![0_u32; width];
    let mut col_gray = vec![0_u32; width];
    for y in y0..y1 {
        let row = &image.rgb[y * row_stride..(y + 1) * row_stride];
        for (x, px) in row.as_chunks::<3>().0.iter().enumerate() {
            let f = flags(px);
            if f & 4 != 0 {
                green_count += 1;
            }
            if f & 8 != 0 {
                gray_count += 1;
            }
            if f & 7 != 0 {
                col_nogray[x] += 1;
                col_gray[x] += 1;
            } else if f & 8 != 0 {
                col_gray[x] += 1;
            }
        }
    }
    let use_gray = green_count < 300 && gray_count > 300;
    let col_counts = if use_gray { &col_gray } else { &col_nogray };
    let active_cols: Vec<usize> = col_counts
        .iter()
        .enumerate()
        .filter_map(|(x, &c)| (c > 2).then_some(x))
        .collect();
    let clusters: Vec<(usize, usize)> = cluster_indices(&active_cols)
        .into_iter()
        .filter(|&(s, e)| e - s >= 2)
        .collect();
    if clusters.is_empty() {
        return Ok(json!({"protocol": 1, "score": 0.0}));
    }
    let centers: Vec<f64> = clusters
        .iter()
        .map(|&(s, e)| ((s + e) as f64) * 0.5)
        .collect();
    let regular_count = centers
        .windows(2)
        .filter(|w| {
            let gap = w[1] - w[0];
            (15.0..=100.0).contains(&gap)
        })
        .count();

    // Pass 3: count active rows in the narrow slice around the first bar cluster.
    let x0 = clusters[0].0.saturating_sub(3);
    let x1 = (clusters[0].1 + 4).min(width);
    let presence_bits = if use_gray { 15_u8 } else { 7_u8 };
    let mut first_height = 0_usize;
    for y in y0..y1 {
        let row = &image.rgb[y * row_stride + x0 * 3..y * row_stride + x1 * 3];
        let mut count = 0_usize;
        for px in row.as_chunks::<3>().0 {
            if flags(px) & presence_bits != 0 {
                count += 1;
                if count > 2 {
                    first_height += 1;
                    break;
                }
            }
        }
    }

    let mut result = (regular_count * 2) as f64 + (first_height as f64 / 30.0).min(20.0);
    if (width as f64) / (height.max(1) as f64) < 1.6 {
        result -= 8.0;
    }
    Ok(json!({"protocol": 1, "score": result}))
}

// For RGB samples the exact median only needs 256 bins per channel.
fn median<'a>(pixels: impl Iterator<Item = &'a [u8; 3]>) -> Option<Color> {
    let mut bins = [[0usize; 256]; 3];
    let mut n = 0;
    for pixel in pixels {
        n += 1;
        for (channel, &value) in bins.iter_mut().zip(pixel) {
            channel[value as usize] += 1;
        }
    }
    if n == 0 {
        return None;
    }
    Some(bins.map(|counts| {
        let mut total = 0;
        let mut lower = None;
        for (v, count) in counts.iter().enumerate() {
            total += count;
            if total > (n - 1) / 2 && lower.is_none() {
                lower = Some(v);
            }
            if total > n / 2 {
                return (lower.unwrap() + v) as f64 / 2.0;
            }
        }
        unreachable!()
    }))
}

fn color(samples: &[&[u8; 3]]) -> Option<Color> {
    let mut bins = [0usize; 4096];
    for p in samples {
        let key = ((p[0] >> 4) as usize) * 256 + ((p[1] >> 4) as usize) * 16 + (p[2] >> 4) as usize;
        bins[key] += 1;
    }
    // First most frequent bin in lexicographic RGB order wins.
    let key = (0..4096).rev().max_by_key(|&i| bins[i]).unwrap();
    let center = [key >> 8, (key >> 4) & 15, key & 15].map(|v| v as f64 * 16.0 + 7.5);
    median(
        samples
            .iter()
            .copied()
            .filter(|p| (0..3).all(|c| (p[c] as f64 - center[c]).abs() < 24.0)),
    )
}

fn interior(strength: &[usize], center: f64, radius: f64) -> Range<usize> {
    let left = ((center - radius).round_ties_even() as usize).min(strength.len());
    let right = ((center + radius + 1.0).round_ties_even() as usize).min(strength.len());
    if left >= right {
        return left..left;
    }
    let threshold = (*strength[left..right].iter().max().unwrap())
        .div_ceil(2)
        .max(1);
    let mut best = f64::INFINITY;
    let middle = center.round_ties_even() as usize;
    let mut span = left.max(middle.saturating_sub(2))..right.min(middle.saturating_add(3));
    let mut i = left;
    while i < right {
        if strength[i] < threshold {
            i += 1;
            continue;
        }
        let start = i;
        while i < right && strength[i] >= threshold {
            i += 1;
        }
        let distance = ((start + i - 1) as f64 / 2.0 - center).abs();
        if i - start >= 3 && distance < best {
            best = distance;
            let trim = (i - start) / 5;
            span = start + trim..i - trim;
        }
    }
    span
}

fn sum(c: Color) -> f64 {
    c[0] + c[1] + c[2]
}

fn chroma(rgb: Color, bg: Color) -> (Color, f64) {
    let delta: Color = std::array::from_fn(|i| rgb[i] - bg[i]);
    let mean = sum(delta) / 3.0;
    let vector = delta.map(|v| v - mean);
    (vector, sum(vector.map(|v| v * v)).sqrt())
}

// Least-squares fits can invent a second colour to explain JPEG noise.
// Require hue evidence or a genuine boundary between two stack colours.
fn supported(rgb: &[Color], bg: &[Color], palette: Palette, profile: &[Color]) -> Palette {
    let mut keep = [false; 3];
    for ((&pixel, &base), &weights) in rgb.iter().zip(bg).zip(profile) {
        let total = sum(weights);
        if total <= 0.08 || sum(base) / 3.0 < 245.0 {
            continue;
        }
        let (hue, length) = chroma(pixel, base);
        let mut predicted = base;
        let mut best = -1.0f64;
        for (i, source) in palette.iter().enumerate() {
            let Some(color) = source else { continue };
            let (direction, norm) = chroma(*color, base);
            let cosine =
                sum(std::array::from_fn(|j| hue[j] * direction[j])) / (length * norm).max(1.0);
            best = best.max(cosine);
            keep[i] |= (cosine > 0.94 && length > 1.5 && norm > 20.0)
                || (norm < 20.0 && length < 12.0 && weights[i] > 0.08);
            for j in 0..3 {
                predicted[j] += weights[i] * (color[j] - base[j]);
            }
        }
        if best < 0.9 || (total < 0.95 && (0..3).all(|j| (pixel[j] - predicted[j]).abs() < 2.0)) {
            for i in 0..3 {
                keep[i] |= weights[i] / total >= 0.2;
            }
        }
    }
    std::array::from_fn(|i| palette[i].filter(|_| keep[i]))
}

fn measure(mut rows: Vec<Color>, bg: &[Color], max_gap: usize) -> Color {
    let mut start = None;
    let mut previous = None;
    for i in 0..rows.len() {
        if sum(rows[i]) <= 0.08 {
            continue;
        }
        let before = previous.unwrap_or(i);
        let distance = i - before;
        if start.is_none() || distance > max_gap + 1 {
            start = Some(i);
        } else if distance > 1 && bg[before + 1..i].iter().any(|&v| sum(v) / 3.0 < 245.0) {
            let origin = rows[before];
            let step: Color = std::array::from_fn(|c| (rows[i][c] - origin[c]) / distance as f64);
            for j in 1..distance {
                rows[before + j] = std::array::from_fn(|c| origin[c] + step[c] * j as f64);
            }
        }
        previous = Some(i);
    }
    // Only the final connected run can reach the baseline.
    let mut counts = [0.0; 3];
    if let (Some(first), Some(last)) = (start, previous) {
        if rows.len() - 1 - last <= max_gap {
            for row in &rows[first.saturating_sub(1)..(last + 2).min(rows.len())] {
                for i in 0..3 {
                    counts[i] += row[i];
                }
            }
        }
    }
    counts
}

#[derive(Deserialize)]
struct Geometry {
    left: usize,
    right: usize,
    first: f64,
    spacing: f64,
    radius: usize,
    count: usize,
    max_gap: usize,
    gray: bool,
}

pub fn bars(p: &Value) -> Result<Value, Error> {
    let image = Image::decode(p)?;
    let g: Geometry = serde_json::from_value(p["geometry"].clone())?;
    if g.left >= g.right
        || g.right > image.width
        || g.count > image.width
        || g.spacing <= 0.0
        || g.max_gap == usize::MAX
    {
        return Err("invalid plot geometry".into());
    }
    let mut bg = Vec::new();
    let mut strength = vec![0usize; image.width];
    let mut ink = Vec::with_capacity(image.rgb.len() / 3);
    for row in image.rows() {
        let base = median(row[g.left * 3..g.right * 3].as_chunks::<3>().0.iter()).unwrap();
        bg.push(base);
        for (x, pixel) in row.as_chunks::<3>().0.iter().enumerate() {
            let contrast = (0..3)
                .map(|i| (pixel[i] as f64 - base[i]).abs())
                .fold(0.0, f64::max);
            let mask = flags(pixel) & if g.gray { 15 } else { 7 };
            if mask != 0 && contrast > 25.0 {
                strength[x] += 1;
            }
            ink.push(if contrast > 35.0 { mask } else { 0 });
        }
    }
    let spans: Vec<_> = (0..g.count)
        .map(|i| interior(&strength, g.first + i as f64 * g.spacing, g.radius as f64))
        .collect();
    let mut samples = [Vec::new(), Vec::new(), Vec::new()];
    for (row, mask) in image.rows().zip(ink.chunks_exact(image.width)) {
        for span in &spans {
            for x in span.clone() {
                for (i, flag) in [1, 2, 12].into_iter().enumerate() {
                    if mask[x] & flag != 0 {
                        samples[i].push(&row.as_chunks::<3>().0[x]);
                    }
                }
            }
        }
    }
    let palette = samples.map(|pixels| color(&pixels));
    let mut counts = Vec::new();
    for span in spans {
        if span.is_empty() {
            counts.push([0.0; 3]);
            continue;
        }
        let mut pixels = Vec::with_capacity(bg.len() * span.len() * 3);
        let mut rgb = Vec::with_capacity(bg.len());
        for row in image.rows() {
            let stripe = &row[span.start * 3..span.end * 3];
            pixels.extend(stripe.iter().copied().map(f64::from));
            rgb.push(median(stripe.as_chunks::<3>().0.iter()).unwrap());
        }
        let profile = |colors| {
            let values = unmix_pixels(&pixels, bg.as_flattened(), span.len(), colors, true);
            values.as_chunks::<3>().0.to_vec()
        };
        let mut rows = profile(palette);
        let filtered = supported(&rgb, &bg, palette, &rows);
        if filtered != palette {
            rows = profile(filtered);
        }
        counts.push(measure(rows, &bg, g.max_gap));
    }
    Ok(json!({"protocol":1, "counts": counts}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn grid_repairs_do_not_attach_detached_speckles() {
        let mut bg = [[255.0; 3]; 10];
        bg[7] = [210.0; 3];
        let mut rows = vec![[0.0; 3]; 10];
        rows[0] = [0.0, 1.0, 0.0];
        rows[6] = [0.25, 0.0, 0.0];
        rows[8] = [0.75, 0.0, 0.0];
        assert_eq!(measure(rows.clone(), &bg, 3), [1.5, 0.0, 0.0]);
        bg[7] = [255.0; 3];
        assert_eq!(measure(rows, &bg, 3), [1.0, 0.0, 0.0]);
    }

    #[test]
    fn median_and_dominant_bin_are_deterministic() {
        let pixels = [[210, 110, 40], [90, 100, 145]];
        assert_eq!(median(pixels.iter()), Some([150., 105., 92.5]));
        assert_eq!(color(&[&pixels[0], &pixels[1]]), Some([90., 100., 145.]));
        assert_eq!(color(&[]), None);
    }

    #[test]
    fn invalid_frames_and_plot_bounds_are_rejected() {
        assert!(scan(&json!({"pixels":"", "width":0, "height":1})).is_err());
        assert!(bars(&json!({"pixels":"AAAA", "width":1, "height":1,
            "geometry":{"left":0,"right":2,"spacing":10,"first":1,"radius":1,
            "count":1,"max_gap":3,"gray":false}}))
        .is_err());
    }

    #[test]
    fn file_backed_scan_and_score_match_inline() {
        let width = 500_usize;
        let height = 600_usize;
        let mut rgb = vec![255_u8; width * height * 3];
        // Draw 10 regular horizontal grid lines at y = 60, 105, ..., 465.
        for i in 0..10 {
            let y = 60 + i * 45;
            for x in 40..460 {
                let idx = (y * width + x) * 3;
                rgb[idx] = 200;
                rgb[idx + 1] = 200;
                rgb[idx + 2] = 200;
            }
        }
        // Draw 5 blue bars spaced by 40px.
        for b in 0..5 {
            let x_start = 80 + b * 40;
            for y in 200..465 {
                for x in x_start..x_start + 12 {
                    let idx = (y * width + x) * 3;
                    rgb[idx] = 20;
                    rgb[idx + 1] = 60;
                    rgb[idx + 2] = 210;
                }
            }
        }
        let tmp = std::env::temp_dir().join(format!("chart_test_{}.bin", std::process::id()));
        let masks_tmp = std::env::temp_dir().join(format!("chart_masks_{}.bin", std::process::id()));
        std::fs::write(&tmp, &rgb).unwrap();
        let file_scan = scan(&json!({
            "width": width,
            "height": height,
            "pixels_path": tmp.to_str().unwrap(),
            "masks_path": masks_tmp.to_str().unwrap(),
        }))
        .unwrap();
        let inline_scan = scan(&json!({
            "width": width,
            "height": height,
            "pixels": STANDARD.encode(&rgb),
        }))
        .unwrap();
        assert_eq!(file_scan["grid_counts"], inline_scan["grid_counts"]);
        assert_eq!(
            std::fs::read(&masks_tmp).unwrap(),
            STANDARD.decode(inline_scan["masks"].as_str().unwrap()).unwrap()
        );
        let scored = score(&json!({
            "width": width,
            "height": height,
            "pixels_path": tmp.to_str().unwrap(),
        }))
        .unwrap();
        let val = scored["score"].as_f64().unwrap();
        // 4 regular gaps * 2 = 8, first_height = 265 -> 265/30 = 8.8333, width/height < 1.6 -> -8.0
        assert!((val - (8.0 + 265.0 / 30.0 - 8.0)).abs() < 1e-9, "got {val}");
        let _ = std::fs::remove_file(&tmp);
        let _ = std::fs::remove_file(&masks_tmp);
    }
}
