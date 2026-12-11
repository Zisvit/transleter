use image::{DynamicImage, GenericImageView, GrayImage};

pub struct FrameDiff {
    prev: Option<GrayImage>,
    threshold: i16,
    scale: f32,
    min_region: u32,
    pad: u32,
}

impl FrameDiff {
    pub fn new() -> Self {
        Self { prev: None, threshold: 30, scale: 0.25, min_region: 100, pad: 40 }
    }

    pub fn reset(&mut self) { self.prev = None; }

    pub fn detect_changed_bbox(&mut self, img: &DynamicImage) -> Option<(u32,u32,u32,u32)> {
        let gray = downscale_gray(img, self.scale);
        let prev = match &self.prev {
            Some(p) if p.dimensions() == gray.dimensions() => p,
            _ => { self.prev = Some(gray); return None; }
        };
        let (w,h) = gray.dimensions();
        let mut min_x = w; let mut min_y = h; let mut max_x = 0u32; let mut max_y = 0u32;
        let mut any = false;
        for y in 0..h {
            for x in 0..w {
                let a = gray.get_pixel(x,y)[0] as i16;
                let b = prev.get_pixel(x,y)[0] as i16;
                if (a-b).abs() > self.threshold {
                    any = true;
                    if x < min_x { min_x = x; }
                    if y < min_y { min_y = y; }
                    if x > max_x { max_x = x; }
                    if y > max_y { max_y = y; }
                }
            }
        }
        self.prev = Some(gray);
        if !any { return None; }
        let s = self.scale;
        let (iw, ih) = img.dimensions();
        let x1 = ((min_x as f32 / s) as i32 - self.pad as i32).max(0) as u32;
        let y1 = ((min_y as f32 / s) as i32 - self.pad as i32).max(0) as u32;
        let x2 = (((max_x as f32 / s) as u32) + self.pad).min(iw);
        let y2 = (((max_y as f32 / s) as u32) + self.pad).min(ih);
        if x2.saturating_sub(x1) < self.min_region || y2.saturating_sub(y1) < self.min_region { return None; }
        Some((x1,y1,x2,y2))
    }
}

fn downscale_gray(img: &DynamicImage, scale: f32) -> GrayImage {
    let (w,h) = img.dimensions();
    let nw = ((w as f32 * scale).max(1.0)) as u32;
    let nh = ((h as f32 * scale).max(1.0)) as u32;
    img.resize_exact(nw, nh, image::imageops::FilterType::Triangle).to_luma8()
}
