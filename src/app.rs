use anyhow::{Context, Result};
use std::path::PathBuf;
use std::thread;
use std::time::{Duration, Instant};

use crate::capture::ScreenCapture;
use crate::diff::FrameDiff;
use crate::ocr;
use crate::translate::Translator;
use crate::Args;

#[derive(Debug, Clone, serde::Serialize)]
pub struct OutputItem {
    pub bbox: [i32;4],
    pub text_original: String,
    pub text_translated: String,
    pub conf: f32,
}

pub fn run(args: Args) -> Result<()> {
    let capture = ScreenCapture::new()?;
    let mut translator = Translator::new(args.src.clone(), args.dest.clone());
    let mut diff = FrameDiff::new();
    let mut prev_items: Vec<OutputItem> = Vec::new();
    let mut full_counter: u64 = 0;
    let mut prev_ttl: u8 = 0;

    eprintln!("Transleter v{} (Rust)", env!("CARGO_PKG_VERSION"));
    eprintln!("  Захват: {} ({})", capture.method.as_str(), capture.session_type);
    eprintln!("  Перевод: {}", translator.mode);
    eprintln!("  OCR: {}", args.ocr_lang);
    eprintln!("  Интервал: {}с", args.interval);
    if !args.once {
        eprintln!("  Режим: loop (Ctrl+C для выхода)");
    }

    loop {
        let t0 = Instant::now();
        match process_frame(&args, &capture, &mut translator, &mut diff, &mut prev_items, &mut full_counter, &mut prev_ttl) {
            Ok(items) => {
                let dt = t0.elapsed().as_secs_f32();
                if args.json {
                    println!("{}", serde_json::to_string(&items)?);
                } else {
                    print_frame(&items, dt, &translator.mode);
                }
                if let Some(dump) = &args.dump {
                    // best-effort dump of current items as json sidecar
                    let p = PathBuf::from(dump);
                    let side = p.with_extension("json");
                    let _ = std::fs::write(&side, serde_json::to_string_pretty(&items).unwrap_or_default());
                }
            }
            Err(e) => {
                eprintln!("[error] {:#}", e);
            }
        }
        if args.once { break; }
        thread::sleep(Duration::from_secs_f64(args.interval.max(0.1)));
    }
    Ok(())
}

fn process_frame(
    args: &Args,
    capture: &ScreenCapture,
    translator: &mut Translator,
    diff: &mut FrameDiff,
    prev_items: &mut Vec<OutputItem>,
    full_counter: &mut u64,
    prev_ttl: &mut u8,
) -> Result<Vec<OutputItem>> {
    let image = capture.grab().context("screen capture failed")?;
    let (_img_w, img_h) = (image.width() as i32, image.height() as i32);

    *full_counter += 1;
    let force_full = *full_counter % 10 == 1;
    let changed = if force_full { diff.reset(); None } else { diff.detect_changed_bbox(&image) };

    if changed.is_none() && !prev_items.is_empty() && !force_full {
        // nothing changed, reuse
        return Ok(prev_items.clone());
    }

    // Save image (full or crop) for tesseract
    let tmp = tempfile::tempdir().context("tempdir for ocr")?;
    let img_path = tmp.path().join("frame.png");
    let (offset_x, offset_y) = if let Some((x1,y1,x2,y2)) = changed {
        let crop = image.crop_imm(x1,y1,x2-x1,y2-y1);
        crop.save(&img_path).context("save crop")?;
        (x1 as i32, y1 as i32)
    } else {
        image.save(&img_path).context("save frame")?;
        (0,0)
    };

    let mut words = ocr::extract_words(&img_path, &args.ocr_lang).unwrap_or_default();
    for w in &mut words { w.x1 += offset_x; w.y1 += offset_y; w.x2 += offset_x; w.y2 += offset_y; }

    // filter noisy regions
    words.retain(|w| w.y1 > 50 && w.y2 < img_h - 50 && w.height() < img_h / 2);

    if words.is_empty() {
        if *prev_ttl > 0 && !prev_items.is_empty() {
            *prev_ttl -= 1;
            return Ok(prev_items.clone());
        }
        prev_items.clear();
        return Ok(vec![]);
    }
    *prev_ttl = 3;

    let lines = ocr::group_words_to_lines(words);
    let mut items: Vec<OutputItem> = Vec::new();
    let mut to_translate: Vec<String> = Vec::new();
    let mut idx_map: Vec<usize> = Vec::new();

    for line in &lines {
        if ocr::is_translatable(&line.text) {
            idx_map.push(items.len());
            to_translate.push(line.text.clone());
            items.push(OutputItem { bbox:[line.x1,line.y1,line.x2,line.y2], text_original: line.text.clone(), text_translated: String::new(), conf: line.conf });
        }
    }

    if !to_translate.is_empty() {
        let trs = translator.translate_batch(&to_translate);
        for (k, tr) in idx_map.into_iter().zip(trs.into_iter()) {
            items[k].text_translated = tr;
        }
    }

    // Merge with previous when region scan
    if changed.is_some() && !prev_items.is_empty() {
        let mut merged: Vec<OutputItem> = Vec::new();
        for ni in &items {
            let mut overlap = false;
            for pi in prev_items.iter() {
                if ni.bbox[1] < pi.bbox[3] && ni.bbox[3] > pi.bbox[1] && ni.bbox[0] < pi.bbox[2] && ni.bbox[2] > pi.bbox[0] {
                    overlap = true; break;
                }
            }
            if !overlap { merged.push(ni.clone()); }
        }
        merged.extend(prev_items.clone());
        *prev_items = merged;
    } else {
        *prev_items = items.clone();
    }

    Ok(prev_items.clone())
}

fn print_frame(items: &[OutputItem], dt: f32, mode: &str) {
    println!("--- {} lines | {:.1}s | {} ---", items.len(), dt, mode);
    for it in items.iter().take(30) {
        if it.text_translated.is_empty() { continue; }
        println!("- {} => {}", it.text_original, it.text_translated);
    }
}
