mod app;
mod capture;
mod diff;
mod ocr;
mod translate;

use anyhow::Result;
use clap::Parser;

#[derive(Parser, Debug, Clone)]
#[command(name = "transleter", version, about = "Real-time screen OCR translator (EN->RU) for Linux")]
pub struct Args {
    /// Update interval in seconds
    #[arg(short, long, default_value_t = 3.0)]
    pub interval: f64,
    /// OCR language (tesseract code)
    #[arg(long, default_value = "eng")]
    pub ocr_lang: String,
    /// Source language
    #[arg(long, default_value = "en")]
    pub src: String,
    /// Target language
    #[arg(long, default_value = "ru")]
    pub dest: String,
    /// Run once and exit (useful for testing)
    #[arg(long)]
    pub once: bool,
    /// Print translated lines as JSON to stdout
    #[arg(long)]
    pub json: bool,
    /// Dump debug screenshot+boxes to this path when changed
    #[arg(long)]
    pub dump: Option<String>,
}

fn main() -> Result<()> {
    let args = Args::parse();
    app::run(args)
}
