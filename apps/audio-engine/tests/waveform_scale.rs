//! Regression pins for tri-band peak scaling through the real decode + filter path.
//!
//! Mono must not read half-scale after mono duplication and downmix gain; stereo
//! full-scale must keep sqrt(2) downmix headroom; non-finite samples must not
//! encode as loud peaks.

mod common;

use std::f64::consts::PI;
use std::fs::File;
use std::io::Write;
use std::path::Path;

use odj_audio::waveform::{peaks_file, Profile, Reducer};

const RATE: u32 = 44_100;

fn write_mono_i16_wav(path: &Path, hz: f64, seconds: f64, amp: f64) {
    let frames = (RATE as f64 * seconds) as usize;
    let mut pcm = Vec::with_capacity(frames * 2);
    for i in 0..frames {
        let sample = (amp * (2.0 * PI * hz * i as f64 / RATE as f64).sin() * 32767.0).round() as i16;
        pcm.extend_from_slice(&sample.to_le_bytes());
    }
    let data_len = pcm.len() as u32;
    let mut file = File::create(path).unwrap();
    file.write_all(b"RIFF").unwrap();
    file.write_all(&(36 + data_len).to_le_bytes()).unwrap();
    file.write_all(b"WAVEfmt ").unwrap();
    file.write_all(&16u32.to_le_bytes()).unwrap();
    file.write_all(&1u16.to_le_bytes()).unwrap(); // PCM
    file.write_all(&1u16.to_le_bytes()).unwrap(); // mono
    file.write_all(&RATE.to_le_bytes()).unwrap();
    file.write_all(&(RATE * 2).to_le_bytes()).unwrap(); // byte rate
    file.write_all(&2u16.to_le_bytes()).unwrap(); // block align
    file.write_all(&16u16.to_le_bytes()).unwrap();
    file.write_all(b"data").unwrap();
    file.write_all(&data_len.to_le_bytes()).unwrap();
    file.write_all(&pcm).unwrap();
}

fn write_stereo_i16_wav(path: &Path, hz: f64, seconds: f64, amp: f64) {
    let frames = (RATE as f64 * seconds) as usize;
    let mut pcm = Vec::with_capacity(frames * 4);
    for i in 0..frames {
        let sample = (amp * (2.0 * PI * hz * i as f64 / RATE as f64).sin() * 32767.0).round() as i16;
        pcm.extend_from_slice(&sample.to_le_bytes());
        pcm.extend_from_slice(&sample.to_le_bytes());
    }
    let data_len = pcm.len() as u32;
    let mut file = File::create(path).unwrap();
    file.write_all(b"RIFF").unwrap();
    file.write_all(&(36 + data_len).to_le_bytes()).unwrap();
    file.write_all(b"WAVEfmt ").unwrap();
    file.write_all(&16u32.to_le_bytes()).unwrap();
    file.write_all(&1u16.to_le_bytes()).unwrap();
    file.write_all(&2u16.to_le_bytes()).unwrap();
    file.write_all(&RATE.to_le_bytes()).unwrap();
    file.write_all(&(RATE * 4).to_le_bytes()).unwrap();
    file.write_all(&4u16.to_le_bytes()).unwrap();
    file.write_all(&16u16.to_le_bytes()).unwrap();
    file.write_all(b"data").unwrap();
    file.write_all(&data_len.to_le_bytes()).unwrap();
    file.write_all(&pcm).unwrap();
}

fn steady_low_max(columns: &[[u8; 3]]) -> u8 {
    let steady = &columns[columns.len() / 4..columns.len() * 3 / 4];
    steady.iter().map(|c| c[0]).max().unwrap_or(0)
}

#[test]
fn mono_full_scale_decoded_buffer_is_not_half_scale() {
    let d = common::temp_dir("waveform-scale-mono");
    let wav = d.join("mono-60hz.wav");
    write_mono_i16_wav(&wav, 60.0, 2.0, 1.0);
    let peaks = peaks_file(&wav, &Profile::default()).expect("mono wav must decode");
    let got = steady_low_max(&peaks.columns);
    assert!(
        (110..=145).contains(&got),
        "mono full-scale 60 Hz low band read {got}, expected ~128 at 0 dBFS with +6 dBFS headroom"
    );
    let steady = &peaks.columns[peaks.columns.len() / 4..peaks.columns.len() * 3 / 4];
    assert!(steady.iter().all(|c| c[1] < 20 && c[2] < 20), "mid/high must stay quiet for 60 Hz");
}

#[test]
fn stereo_full_scale_decoded_buffer_is_not_half_scale() {
    let d = common::temp_dir("waveform-scale-stereo");
    let wav = d.join("stereo-60hz.wav");
    write_stereo_i16_wav(&wav, 60.0, 2.0, 1.0);
    let peaks = peaks_file(&wav, &Profile::default()).expect("stereo wav must decode");
    let got = steady_low_max(&peaks.columns);
    // Stereo sums (L+R)/sqrt(2); a digital full-scale tone lands above mono ~128.
    assert!(
        (150..=200).contains(&got),
        "stereo full-scale 60 Hz low band read {got}, expected ~181 with sqrt(2) downmix, not half-scale"
    );
}

#[test]
fn non_finite_sample_does_not_encode_as_full_scale_peak() {
    let mut reducer = Reducer::new(RATE, &Profile::default()).unwrap();
    let samples_per_column = RATE / Profile::default().columns_per_s;
    for _ in 0..(samples_per_column * 4) {
        reducer.push(f64::NAN);
    }
    let cols = reducer.finish();
    assert!(!cols.is_empty(), "reducer must emit columns for non-finite input");
    assert!(
        cols.iter().all(|c| c.iter().all(|&b| b < 20)),
        "non-finite samples must not read as full-scale peaks: {:?}",
        cols
    );
}