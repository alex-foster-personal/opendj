// MOD-ZONE: RED | private-path-redacted
//! The engine actor: the single owner of playback state.
//!
//! Every sender (UI, MIDI, agent, CLI) reaches the engine through `apply`, one
//! command at a time, in mailbox order. `render` pulls audio. Both run on the
//! same thread (the audio thread in real time, the caller's thread on the fake
//! clock), so there is no second writer and no lock.
//!
//! Real-time rules for `apply` and `render`: no allocation, no lock, no IO.
//! Errors carry `&'static str` messages for that reason, and a replaced track
//! is returned to the caller instead of being dropped here.

use std::sync::Arc;

use rtrb::Producer;

use crate::control_capture::{self, ControlSource, ControlStamp};
use crate::deck::{Beat, Deck, Track};
use crate::dsp::Smoothed;
use crate::mixer::{self, Assign};
use crate::shadow_lock::{validate_shadow_start, ShadowLocks};

/// Decks the performance surface shows and the mixer maps (channels 1-4).
pub const LIVE_DECKS: usize = 4;
/// Live decks plus shadow stem slots 5-8 (refs #313, #11153).
pub const MAX_DECKS: usize = 8;
/// Largest block `render` processes in one pass; longer requests are chunked.
pub const MAX_BLOCK: usize = 1024;
/// Window of the master output meter, in frames. The page's Web Audio meter
/// reads an AnalyserNode's time-domain buffer of `fftSize` = 2048 FRAMES at
/// whatever rate the device runs (about 43 ms at 48 kHz, 46 ms at 44.1 kHz;
/// `master-silence-report.ts` `_masterRms`); a tumbling window of the same
/// frame count gives the state feed the same reading at every device rate,
/// without depending on how the device chunks its blocks.
pub const METER_WINDOW_FRAMES: u64 = 2048;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ErrorCode {
    /// A value the command vocabulary does not allow.
    Invalid,
    /// Not an engine command at all (page-only, or unknown).
    Unsupported,
    /// An engine command this build does not implement yet.
    NotImplemented,
    NoTrack,
    NoBeatgrid,
    Decode,
    Io,
    /// A command that needs a different clock (advance on a wall clock).
    WrongClock,
}

impl ErrorCode {
    pub fn as_str(self) -> &'static str {
        match self {
            ErrorCode::Invalid => "invalid",
            ErrorCode::Unsupported => "unsupported",
            ErrorCode::NotImplemented => "not_implemented",
            ErrorCode::NoTrack => "no_track",
            ErrorCode::NoBeatgrid => "no_beatgrid",
            ErrorCode::Decode => "decode",
            ErrorCode::Io => "io",
            ErrorCode::WrongClock => "wrong_clock",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct EngineError {
    pub code: ErrorCode,
    pub message: &'static str,
}

impl EngineError {
    pub const fn new(code: ErrorCode, message: &'static str) -> EngineError {
        EngineError { code, message }
    }
}

/// Deck number: live channels 1..=4 and shadow slots 5..=8.
pub type DeckId = u8;

#[inline]
pub const fn is_shadow_deck(deck: DeckId) -> bool {
    deck as usize > LIVE_DECKS
}

#[inline]
pub const fn is_live_deck(deck: DeckId) -> bool {
    deck >= 1 && deck <= LIVE_DECKS as u8
}

#[inline]
pub const fn is_shadow_slot(slot: usize) -> bool {
    slot >= LIVE_DECKS
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum EqBand {
    Low,
    Mid,
    High,
}

impl EqBand {
    pub fn parse(s: &str) -> Option<EqBand> {
        match s {
            "low" => Some(EqBand::Low),
            "mid" => Some(EqBand::Mid),
            "high" => Some(EqBand::High),
            _ => None,
        }
    }

    pub fn index(self) -> usize {
        match self {
            EqBand::Low => 0,
            EqBand::Mid => 1,
            EqBand::High => 2,
        }
    }
}

/// Who originated a captured control change (SETREC v2 `source` field).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub enum EventSource {
    #[default]
    User,
    Controller,
    Agent,
    Replay,
}

impl EventSource {
    pub fn as_str(self) -> &'static str {
        match self {
            EventSource::User => "user",
            EventSource::Controller => "controller",
            EventSource::Agent => "agent",
            EventSource::Replay => "replay",
        }
    }
}

/// One mixer control change captured for set recording v2 (SETREC-05).
#[derive(Clone, Debug, PartialEq)]
pub struct CapturedMixerEvent {
    pub control: &'static str,
    pub value: f64,
    pub sample: u64,
    pub source: EventSource,
}

/// SETREC-07 loop/cue value: a loop carries both ends in one event.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum LoopCueValue {
    Loop { in_ms: f64, out_ms: f64 },
    LoopExit,
    BeatLoop { beats: f64, in_ms: f64, out_ms: f64 },
    Beats(f64),
    Bool(bool),
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum CaptureKind {
    Set,
    Trigger,
}

impl CaptureKind {
    pub fn as_str(self) -> &'static str {
        match self {
            CaptureKind::Set => "set",
            CaptureKind::Trigger => "trigger",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct CapturedLoopCueEvent {
    pub control: &'static str,
    pub kind: CaptureKind,
    pub value: LoopCueValue,
    pub sample: u64,
    pub source: EventSource,
}

const LOOP_CUE_CAPTURE_CAP: usize = 512;

struct LoopCueCapture {
    buf: [Option<CapturedLoopCueEvent>; LOOP_CUE_CAPTURE_CAP],
    head: usize,
    tail: usize,
    dropped: u64,
}

impl LoopCueCapture {
    fn new() -> Self {
        LoopCueCapture {
            buf: std::array::from_fn(|_| None),
            head: 0,
            tail: 0,
            dropped: 0,
        }
    }

    fn push(&mut self, event: CapturedLoopCueEvent) {
        let next = (self.tail + 1) % LOOP_CUE_CAPTURE_CAP;
        if next == self.head {
            self.dropped += 1;
            return;
        }
        self.buf[self.tail] = Some(event);
        self.tail = next;
    }

    fn drain(&mut self) -> Vec<CapturedLoopCueEvent> {
        let mut out = Vec::new();
        while self.head != self.tail {
            if let Some(ev) = self.buf[self.head].take() {
                out.push(ev);
            }
            self.head = (self.head + 1) % LOOP_CUE_CAPTURE_CAP;
        }
        out
    }

    fn dropped(&self) -> u64 {
        self.dropped
    }
}

/// Coalesce continuous mixer moves to the 10 ms render quantum in
/// `private-path-redacted` (via PR #10726): first and last values kept.
pub const CAPTURE_QUANTUM_MS: u64 = 10;

const MIXER_CAPTURE_SLOTS: usize = 40;
const CAPTURE_READY_CAP: usize = 512;

#[derive(Clone, Copy, Debug, Default)]
struct CoalesceSlot {
    control: &'static str,
    window: u64,
    first: Option<(f64, u64, EventSource)>,
    last: Option<(f64, u64, EventSource)>,
    used: bool,
}

impl CoalesceSlot {
    fn clear(&mut self) {
        *self = CoalesceSlot::default();
        self.control = "";
    }
}

struct MixerCapture {
    quantum_frames: u64,
    slots: [CoalesceSlot; MIXER_CAPTURE_SLOTS],
    ready: [Option<CapturedMixerEvent>; CAPTURE_READY_CAP],
    ready_head: usize,
    ready_tail: usize,
}

impl MixerCapture {
    fn new(sample_rate: u32) -> MixerCapture {
        let quantum_frames = (u64::from(sample_rate) * CAPTURE_QUANTUM_MS / 1000).max(1);
        MixerCapture {
            quantum_frames,
            slots: [CoalesceSlot::default(); MIXER_CAPTURE_SLOTS],
            ready: std::array::from_fn(|_| None),
            ready_head: 0,
            ready_tail: 0,
        }
    }

    fn slot_index(control: &'static str) -> Option<usize> {
        mixer_control_index(control)
    }

    fn push_ready(&mut self, control: &'static str, value: f64, sample: u64, source: EventSource) {
        let next = (self.ready_tail + 1) % CAPTURE_READY_CAP;
        if next == self.ready_head {
            return;
        }
        self.ready[self.ready_tail] = Some(CapturedMixerEvent {
            control,
            value,
            sample,
            source,
        });
        self.ready_tail = next;
    }

    fn emit_slot_window(
        control: &'static str,
        first: Option<(f64, u64, EventSource)>,
        last: Option<(f64, u64, EventSource)>,
        out: &mut Self,
    ) {
        let Some((value, sample, source)) = first else {
            return;
        };
        out.push_ready(control, value, sample, source);
        if let Some((lv, ls, lsrc)) = last {
            if (lv - value).abs() > f64::EPSILON {
                out.push_ready(control, lv, ls, lsrc);
            }
        }
    }

    fn flush_slot(&mut self, slot: &mut CoalesceSlot) {
        let first = slot.first.take();
        let last = slot.last.take();
        Self::emit_slot_window(slot.control, first, last, self);
    }

    fn note(&mut self, control: &'static str, value: f64, sample: u64, source: EventSource) {
        let Some(idx) = Self::slot_index(control) else {
            return;
        };
        let window = sample / self.quantum_frames;
        if !self.slots[idx].used || self.slots[idx].control != control {
            let mut fresh = CoalesceSlot::default();
            fresh.control = control;
            fresh.used = true;
            self.slots[idx] = fresh;
        }
        if self.slots[idx].first.is_some() && self.slots[idx].window != window {
            let control_id = self.slots[idx].control;
            let first = self.slots[idx].first.take();
            let last = self.slots[idx].last.take();
            Self::emit_slot_window(control_id, first, last, self);
        }
        let slot = &mut self.slots[idx];
        slot.window = window;
        if slot.first.is_none() {
            slot.first = Some((value, sample, source));
        } else {
            slot.last = Some((value, sample, source));
        }
    }

    fn drain(&mut self) -> Vec<CapturedMixerEvent> {
        for i in 0..MIXER_CAPTURE_SLOTS {
            if self.slots[i].used {
                let mut slot = CoalesceSlot::default();
                std::mem::swap(&mut self.slots[i], &mut slot);
                self.flush_slot(&mut slot);
                if slot.used {
                    std::mem::swap(&mut self.slots[i], &mut slot);
                }
            }
        }
        let mut out = Vec::new();
        while self.ready_head != self.ready_tail {
            if let Some(ev) = self.ready[self.ready_head].take() {
                out.push(ev);
            }
            self.ready_head = (self.ready_head + 1) % CAPTURE_READY_CAP;
        }
        out
    }
}

/// Stable mixer control ids (`apps/sets/control_ids.py` mirrors this table).
pub fn mixer_control_id_trim(deck: DeckId) -> Option<&'static str> {
    match deck {
        1 => Some("deck.1.trim"),
        2 => Some("deck.2.trim"),
        3 => Some("deck.3.trim"),
        4 => Some("deck.4.trim"),
        _ => None,
    }
}

pub fn mixer_control_id_auto_gain(deck: DeckId) -> Option<&'static str> {
    match deck {
        1 => Some("deck.1.auto_gain"),
        2 => Some("deck.2.auto_gain"),
        3 => Some("deck.3.auto_gain"),
        4 => Some("deck.4.auto_gain"),
        _ => None,
    }
}

pub fn mixer_control_id_eq(deck: DeckId, band: EqBand) -> Option<&'static str> {
    let band = match band {
        EqBand::Low => "low",
        EqBand::Mid => "mid",
        EqBand::High => "high",
    };
    match deck {
        1 => Some(match band {
            "low" => "deck.1.eq.low",
            "mid" => "deck.1.eq.mid",
            _ => "deck.1.eq.high",
        }),
        2 => Some(match band {
            "low" => "deck.2.eq.low",
            "mid" => "deck.2.eq.mid",
            _ => "deck.2.eq.high",
        }),
        3 => Some(match band {
            "low" => "deck.3.eq.low",
            "mid" => "deck.3.eq.mid",
            _ => "deck.3.eq.high",
        }),
        4 => Some(match band {
            "low" => "deck.4.eq.low",
            "mid" => "deck.4.eq.mid",
            _ => "deck.4.eq.high",
        }),
        _ => None,
    }
}

pub fn mixer_control_id_filter(deck: DeckId) -> Option<&'static str> {
    match deck {
        1 => Some("deck.1.filter"),
        2 => Some("deck.2.filter"),
        3 => Some("deck.3.filter"),
        4 => Some("deck.4.filter"),
        _ => None,
    }
}

pub fn mixer_control_id_fader(deck: DeckId) -> Option<&'static str> {
    match deck {
        1 => Some("deck.1.fader"),
        2 => Some("deck.2.fader"),
        3 => Some("deck.3.fader"),
        4 => Some("deck.4.fader"),
        _ => None,
    }
}

pub fn mixer_control_id_assign(deck: DeckId) -> Option<&'static str> {
    match deck {
        1 => Some("deck.1.assign"),
        2 => Some("deck.2.assign"),
        3 => Some("deck.3.assign"),
        4 => Some("deck.4.assign"),
        _ => None,
    }
}

pub fn loop_control_id(deck: DeckId) -> Option<&'static str> {
    match deck {
        1 => Some("deck.1.loop"),
        2 => Some("deck.2.loop"),
        3 => Some("deck.3.loop"),
        4 => Some("deck.4.loop"),
        _ => None,
    }
}

pub fn beat_loop_control_id(deck: DeckId) -> Option<&'static str> {
    match deck {
        1 => Some("deck.1.beat_loop"),
        2 => Some("deck.2.beat_loop"),
        3 => Some("deck.3.beat_loop"),
        4 => Some("deck.4.beat_loop"),
        _ => None,
    }
}

pub fn beat_jump_control_id(deck: DeckId) -> Option<&'static str> {
    match deck {
        1 => Some("deck.1.beat_jump"),
        2 => Some("deck.2.beat_jump"),
        3 => Some("deck.3.beat_jump"),
        4 => Some("deck.4.beat_jump"),
        _ => None,
    }
}

pub fn quantize_control_id(deck: DeckId) -> Option<&'static str> {
    match deck {
        1 => Some("deck.1.quantize"),
        2 => Some("deck.2.quantize"),
        3 => Some("deck.3.quantize"),
        4 => Some("deck.4.quantize"),
        _ => None,
    }
}

pub const MIXER_CONTROL_CROSSFADER: &str = "mixer.crossfader";
pub const MIXER_CONTROL_MASTER_VOLUME: &str = "mixer.master_volume";
pub const MIXER_CONTROL_MASTER_MUTE: &str = "mixer.master_mute";

fn mixer_control_index(control: &'static str) -> Option<usize> {
    const TABLE: [&str; 35] = [
        "deck.1.trim",
        "deck.2.trim",
        "deck.3.trim",
        "deck.4.trim",
        "deck.1.auto_gain",
        "deck.2.auto_gain",
        "deck.3.auto_gain",
        "deck.4.auto_gain",
        "deck.1.eq.low",
        "deck.1.eq.mid",
        "deck.1.eq.high",
        "deck.2.eq.low",
        "deck.2.eq.mid",
        "deck.2.eq.high",
        "deck.3.eq.low",
        "deck.3.eq.mid",
        "deck.3.eq.high",
        "deck.4.eq.low",
        "deck.4.eq.mid",
        "deck.4.eq.high",
        "deck.1.filter",
        "deck.2.filter",
        "deck.3.filter",
        "deck.4.filter",
        "deck.1.fader",
        "deck.2.fader",
        "deck.3.fader",
        "deck.4.fader",
        "deck.1.assign",
        "deck.2.assign",
        "deck.3.assign",
        "deck.4.assign",
        MIXER_CONTROL_CROSSFADER,
        MIXER_CONTROL_MASTER_VOLUME,
        MIXER_CONTROL_MASTER_MUTE,
    ];
    TABLE.iter().position(|&id| id == control)
}

pub fn assign_to_capture_value(assign: Assign) -> f64 {
    match assign {
        Assign::A => 0.0,
        Assign::Thru => 0.5,
        Assign::B => 1.0,
    }
}

/// A command the engine applies. Field names and units follow the audio
/// subset of the page's `PerformanceCommand`; `Load` carries an already
/// decoded track because decoding never happens on the audio thread.
#[derive(Clone, Debug)]
pub enum EngineCmd {
    Load {
        deck: DeckId,
        track: Arc<Track>,
    },
    /// The loaded audio with a new beatgrid, built off the audio thread by
    /// `Track::with_grid` from the deck's current track.
    Regrid {
        deck: DeckId,
        track: Arc<Track>,
    },
    /// The whole decoded track for the head a progressive load put on the
    /// deck (`Deck::extend`), built off the audio thread with the deck's
    /// current grid. Refused if the deck holds anything else by then.
    Extend {
        deck: DeckId,
        track: Arc<Track>,
    },
    ShadowStart {
        shadow: DeckId,
        parent: DeckId,
        track: Arc<Track>,
    },
    ShadowStop {
        shadow: DeckId,
    },
    Unload {
        deck: DeckId,
    },
    Play {
        deck: DeckId,
        playing: bool,
    },
    /// Play if paused, pause if playing, decided when the engine applies it,
    /// so a toggle queued behind another sender's play still flips the state
    /// the engine actually has (a controller's PLAY button, plan 20-03).
    PlayToggle {
        deck: DeckId,
    },
    Cue {
        deck: DeckId,
    },
    Quantize {
        deck: DeckId,
        enabled: bool,
    },
    QuantizeGrid {
        deck: DeckId,
        beats: u8,
    },
    Seek {
        deck: DeckId,
        position_ms: f64,
        quantize: bool,
    },
    Loop {
        deck: DeckId,
        bounds_ms: Option<(f64, f64)>,
        quantize: bool,
    },
    BeatLoop {
        deck: DeckId,
        beats: f64,
        start_ms: Option<f64>,
    },
    BeatJump {
        deck: DeckId,
        beats: f64,
    },
    Tempo {
        deck: DeckId,
        ratio: f64,
    },
    /// A tempo fader position, 0..1 bottom to top, read against the deck's
    /// own pitch range when applied: 0 is -range, 0.5 is 1.0, 1 is +range
    /// (the page's `pitchRatioFromFader`, plan 20-03).
    TempoFader {
        deck: DeckId,
        value: f64,
    },
    PitchRange {
        deck: DeckId,
        range: f64,
    },
    MasterTempo {
        deck: DeckId,
        enabled: bool,
    },
    KeyNudge {
        deck: DeckId,
        semitones: i32,
    },
    Trim {
        deck: DeckId,
        value: f64,
    },
    /// Auto gain in dB at the trim stage, under the knob (AUTOGAIN-02).
    AutoGain {
        deck: DeckId,
        db: f64,
    },
    Eq {
        deck: DeckId,
        band: EqBand,
        value: f64,
    },
    Filter {
        deck: DeckId,
        value: f64,
    },
    Fader {
        deck: DeckId,
        value: f64,
    },
    Assign {
        deck: DeckId,
        assign: Assign,
    },
    Crossfader {
        value: f64,
    },
    /// The TRIM range in dB, 6 or 9 (issue #10108): one law for every deck.
    TrimRange {
        db: f64,
    },
    MasterVolume {
        value: f64,
    },
    MasterMute {
        muted: bool,
    },
    /// Issue #10127: the channel EQ corner set, for every deck (shadow slots included).
    EqVoicing {
        voicing: mixer::EqVoicing,
    },
}

/// One command the control thread enqueues for the audio thread.
pub type MailboxItem = (u64, EngineCmd, EventSource);

/// A tempo fader position (0..1) as a ratio within the deck's pitch range in
/// percent, as the page's `pitchRatioFromFader` computes it: both ends land
/// exactly on the range, never past it.
pub fn tempo_from_fader(value01: f64, range_pct: f64) -> f64 {
    1.0 + (value01 * 2.0 - 1.0) * (range_pct / 100.0)
}

/// What `apply` hands back: a track that left the engine and must be freed by
/// the caller, off the audio thread.
pub type Retired = Option<Arc<Track>>;

/// A refused command. A refused load hands its track back in `track`, so the
/// caller frees it off the audio thread just like a retired one.
#[derive(Debug)]
pub struct Rejected {
    pub error: EngineError,
    pub track: Retired,
}

impl From<EngineError> for Rejected {
    fn from(error: EngineError) -> Rejected {
        Rejected { error, track: None }
    }
}

impl std::ops::Deref for Rejected {
    type Target = EngineError;
    fn deref(&self) -> &EngineError {
        &self.error
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct DeckSnapshot {
    pub loaded: bool,
    pub playing: bool,
    pub position_ms: f64,
    pub duration_ms: f64,
    /// How much of the track is decoded: `duration_ms` once all of it is,
    /// less while a progressive load is still decoding the rest.
    pub decoded_ms: f64,
    pub tempo: f64,
    pub master_tempo: bool,
    pub key_shift: i32,
    /// None until a cue point is set (first CUE while paused, or a pause).
    pub cue_ms: Option<f64>,
    pub loop_ms: Option<(f64, f64)>,
    /// Beat length of the engaged loop when it is a beat loop, None for a
    /// loop set by bounds (the page's `LoopState.beat_length`).
    pub loop_beats: Option<f64>,
    pub trim: f64,
    pub eq: [f64; 3],
    pub eq_voicing: mixer::EqVoicing,
    pub filter: f64,
    pub fader: f64,
    pub assign: Assign,
    pub pitch_range: f64,
    pub quantize: bool,
    pub quantize_grid: u8,
}

/// Fixed-size engine state for the state feed. Copy, so publishing it from the
/// audio thread is a plain memcpy into a ring slot.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Snapshot {
    pub frame: u64,
    pub sample_rate: u32,
    pub decks: [DeckSnapshot; MAX_DECKS],
    pub crossfader: f64,
    pub master_volume: f64,
    pub master_muted: bool,
    /// The TRIM range every deck applies, 6 or 9 dB (issue #10108).
    pub trim_range_db: f64,
    /// RMS of the master bus over the last complete `METER_WINDOW_FRAMES`, after
    /// the master volume and BEFORE the master mute, mono-downmixed as
    /// (L + R) / 2: where the page's Web Audio meter taps (`_masterAnalyser`
    /// hangs off `_masterGain`, ahead of `_masterMuteGain`, and an
    /// AnalyserNode downmixes stereo that way). 0 before the first window.
    pub master_rms: f32,
}

/// Tumbling-window RMS of the master bus. Accumulates on the audio thread;
/// `rms` is the last completed window, so a snapshot reads it without `&mut`.
#[derive(Clone, Copy, Debug)]
struct MasterMeter {
    window_frames: u64,
    sum_sq: f64,
    frames: u64,
    rms: f32,
}

impl MasterMeter {
    fn new() -> MasterMeter {
        MasterMeter {
            window_frames: METER_WINDOW_FRAMES,
            sum_sq: 0.0,
            frames: 0,
            rms: 0.0,
        }
    }

    fn add(&mut self, mono: f32) {
        self.sum_sq += (mono as f64) * (mono as f64);
        self.frames += 1;
        if self.frames == self.window_frames {
            self.rms = (self.sum_sq / self.frames as f64).sqrt() as f32;
            self.sum_sq = 0.0;
            self.frames = 0;
        }
    }
}

pub struct Engine {
    sr: u32,
    decks: [Deck; MAX_DECKS],
    crossfader: f64,
    master_volume: f64,
    master_muted: bool,
    trim_range: mixer::TrimRange,
    master_gain: Smoothed,
    /// Set outright, never smoothed: the page assigns its mute node's gain
    /// exactly 0 or 1 (`master-mute.svelte.ts`), so a mute is silent from its
    /// first frame.
    mute_gain: f64,
    frame: u64,
    meter: MasterMeter,
    control_source: ControlSource,
    control_tx: Option<Producer<ControlStamp>>,
    mixer_capture: MixerCapture,
    loop_cue_capture: LoopCueCapture,
    shadow_locks: ShadowLocks,
}

impl Engine {
    pub fn new(sample_rate: u32) -> Engine {
        let sr = sample_rate as f64;
        let mut e = Engine {
            sr: sample_rate,
            decks: std::array::from_fn(|i| Deck::in_slot(sr, i)),
            crossfader: 0.5,
            master_volume: 1.0,
            master_muted: false,
            trim_range: mixer::TrimRange::default(),
            master_gain: Smoothed::new(1.0, sr, mixer::PARAM_SMOOTH_S),
            mute_gain: 1.0,
            frame: 0,
            meter: MasterMeter::new(),
            control_source: ControlSource::User,
            control_tx: None,
            mixer_capture: MixerCapture::new(sample_rate),
            loop_cue_capture: LoopCueCapture::new(),
            shadow_locks: ShadowLocks::default(),
        };
        // The page's default assign matrix (`_defaultChannel`): odd decks on
        // A, even decks on B. Shadow slots stay THRU, fader 0, unmapped.
        for (i, d) in e.decks.iter_mut().enumerate() {
            if is_shadow_slot(i) {
                d.assign = Assign::Thru;
                d.set_fader(0.0);
                d.snap_xf_gain(0.0);
            } else {
                d.assign = if i % 2 == 0 { Assign::A } else { Assign::B };
                d.snap_xf_gain(mixer::xf_gain(d.assign, e.crossfader));
            }
        }
        e.apply_crossfader();
        e
    }

    pub fn sample_rate(&self) -> u32 {
        self.sr
    }

    pub fn frame(&self) -> u64 {
        self.frame
    }

    pub fn set_control_capture(&mut self, tx: Producer<ControlStamp>, source: ControlSource) {
        self.control_tx = Some(tx);
        self.control_source = source;
    }

    fn capture_source_from_event(source: EventSource) -> ControlSource {
        match source {
            EventSource::User => ControlSource::User,
            EventSource::Controller => ControlSource::Controller,
            EventSource::Agent => ControlSource::Agent,
            EventSource::Replay => ControlSource::Replay,
        }
    }

    pub fn deck(&self, deck: DeckId) -> Option<&Deck> {
        let i = (deck as usize).checked_sub(1)?;
        self.decks.get(i)
    }

    /// The deck's current audio with a new grid, for `EngineCmd::Regrid`.
    /// Allocates: call off the audio thread.
    pub fn regridded(
        &self,
        deck: DeckId,
        beats: Vec<Beat>,
        bpm: Option<f64>,
    ) -> Result<Arc<Track>, EngineError> {
        let d = self
            .deck(deck)
            .ok_or(EngineError::new(ErrorCode::Invalid, "no such deck"))?;
        let t = d.track.as_ref().ok_or(EngineError::new(
            ErrorCode::NoTrack,
            "no track loaded on this deck",
        ))?;
        Ok(Arc::new(t.with_grid(beats, bpm)))
    }

    fn deck_mut(&mut self, deck: DeckId) -> Result<&mut Deck, EngineError> {
        let i = (deck as usize)
            .checked_sub(1)
            .filter(|&i| i < MAX_DECKS)
            .ok_or(EngineError::new(ErrorCode::Invalid, "deck must be 1..8"))?;
        self.decks
            .get_mut(i)
            .ok_or(EngineError::new(ErrorCode::Invalid, "deck must be 1..8"))
    }

    fn apply_crossfader(&mut self) {
        let x = self.crossfader;
        for d in self.decks.iter_mut() {
            let g = mixer::xf_gain(d.assign, x);
            d.set_xf_gain(g);
        }
    }

    fn capture_mixer(&mut self, control: &'static str, value: f64, source: EventSource) {
        self.mixer_capture.note(control, value, self.frame, source);
    }

    /// Mixer control rows coalesced on the audio thread, drained by the recorder.
    pub fn drain_mixer_capture(&mut self) -> Vec<CapturedMixerEvent> {
        self.mixer_capture.drain()
    }

    fn capture_loop_cue(
        &mut self,
        control: &'static str,
        kind: CaptureKind,
        value: LoopCueValue,
        source: EventSource,
    ) {
        self.loop_cue_capture.push(CapturedLoopCueEvent {
            control,
            kind,
            value,
            sample: self.frame,
            source,
        });
    }

    /// Loop and cue rows captured without coalescing (SETREC-07).
    pub fn drain_loop_cue_capture(&mut self) -> Vec<CapturedLoopCueEvent> {
        self.loop_cue_capture.drain()
    }

    pub fn loop_cue_capture_dropped(&self) -> u64 {
        self.loop_cue_capture.dropped()
    }

    /// Hard sync for a transport discontinuity (shadow start, parent seek):
    /// the shadow re-primes its stretcher at the parent's playhead.
    fn sync_locked_shadow_to_parent(&mut self, shadow: DeckId, parent: DeckId) -> Result<(), EngineError> {
        self.sync_shadow_clock(shadow, parent, false)
    }

    /// Per-block follow: an in-step shadow keeps its stretcher history.
    fn follow_locked_shadow_clock(&mut self, shadow: DeckId, parent: DeckId) -> Result<(), EngineError> {
        self.sync_shadow_clock(shadow, parent, true)
    }

    fn sync_shadow_clock(&mut self, shadow: DeckId, parent: DeckId, follow: bool) -> Result<(), EngineError> {
        let (tempo, pos, playing) = {
            let parent_ref = self
                .deck(parent)
                .ok_or(EngineError::new(ErrorCode::Invalid, "no such deck"))?;
            if parent_ref.track.is_none() {
                return Err(EngineError::new(ErrorCode::NoTrack, "no track loaded on parent deck"));
            }
            (parent_ref.tempo, parent_ref.position_ms(), parent_ref.playing)
        };
        let shadow_d = self.deck_mut(shadow)?;
        if follow {
            shadow_d.follow_clock(pos, tempo)?;
        } else {
            shadow_d.set_tempo_unchecked(tempo);
            shadow_d.seek_with_quantize(pos, false)?;
        }
        shadow_d.play(playing)?;
        Ok(())
    }

    fn sync_all_locked_shadows(&mut self) {
        let pairs: Vec<_> = self.shadow_locks.locked_pairs().collect();
        for (shadow, parent) in pairs {
            let _ = self.follow_locked_shadow_clock(shadow, parent);
        }
    }

    fn drop_locked_shadow(&mut self, shadow: DeckId) -> Result<Retired, Rejected> {
        self.shadow_locks.unlink(shadow);
        Ok(self.deck_mut(shadow)?.unload())
    }

    fn cascade_parent_seek(&mut self, parent: DeckId) -> Result<(), EngineError> {
        for shadow in self.shadow_locks.shadows_of_parent(parent) {
            self.sync_locked_shadow_to_parent(shadow, parent)?;
        }
        Ok(())
    }

    fn cascade_parent_tempo(&mut self, parent: DeckId) -> Result<(), EngineError> {
        let tempo = self
            .deck(parent)
            .ok_or(EngineError::new(ErrorCode::Invalid, "no such deck"))?
            .tempo;
        for shadow in self.shadow_locks.shadows_of_parent(parent) {
            self.deck_mut(shadow)?.set_tempo_unchecked(tempo);
        }
        Ok(())
    }

    fn cascade_parent_unload(&mut self, parent: DeckId) {
        for shadow in self.shadow_locks.shadows_of_parent(parent) {
            self.shadow_locks.unlink(shadow);
            if let Ok(d) = self.deck_mut(shadow) {
                let _ = d.unload();
                let _ = d.play(false);
            }
        }
    }

    /// Apply one command at the current frame (`source=user`).
    pub fn apply(&mut self, cmd: EngineCmd) -> Result<Retired, Rejected> {
        self.apply_with_source(cmd, EventSource::User)
    }

    /// Apply with an explicit v2 `source` tag (MIDI uses `controller`).
    pub fn apply_with_source(
        &mut self,
        cmd: EngineCmd,
        source: EventSource,
    ) -> Result<Retired, Rejected> {
        let cap_source = if self.control_tx.is_some() {
            Self::capture_source_from_event(source)
        } else {
            self.control_source
        };
        let record = control_capture::stamp_from_cmd(&cmd, self.frame, self.sr, cap_source);
        use EngineCmd::*;
        match cmd {
            // A refused load gives its track back rather than dropping it here.
            Load { deck, track } => {
                return match self.deck_mut(deck) {
                    Ok(d) => Ok(d.load(track)),
                    Err(error) => Err(Rejected {
                        error,
                        track: Some(track),
                    }),
                }
            }
            Regrid { deck, track } => {
                return match self.deck_mut(deck) {
                    Ok(d) => d.regrid(track).map(Some).map_err(|(error, t)| Rejected {
                        error,
                        track: Some(t),
                    }),
                    Err(error) => Err(Rejected {
                        error,
                        track: Some(track),
                    }),
                }
            }
            Extend { deck, track } => {
                return match self.deck_mut(deck) {
                    Ok(d) => d.extend(track).map(Some).map_err(|(error, t)| Rejected {
                        error,
                        track: Some(t),
                    }),
                    Err(error) => Err(Rejected {
                        error,
                        track: Some(track),
                    }),
                }
            }
            ShadowStart { shadow, parent, track } => {
                return match validate_shadow_start(shadow, parent) {
                    Err(error) => Err(Rejected {
                        error,
                        track: Some(track),
                    }),
                    Ok(()) => {
                        if self.deck(parent).is_none_or(|d| d.track.is_none()) {
                            return Err(Rejected {
                                error: EngineError::new(ErrorCode::NoTrack, "no track loaded on parent deck"),
                                track: Some(track),
                            });
                        }
                        let parent_playing = self.deck(parent).unwrap().playing;
                        match self.deck_mut(shadow) {
                            Ok(d) => {
                                let retired = d.load(track);
                                self.shadow_locks.link(shadow, parent);
                                self.sync_locked_shadow_to_parent(shadow, parent)
                                    .map_err(Rejected::from)?;
                                self.deck_mut(shadow)?.play(parent_playing)?;
                                Ok(retired)
                            }
                            Err(error) => Err(Rejected {
                                error,
                                track: Some(track),
                            }),
                        }
                    }
                }
            }
            ShadowStop { shadow } => {
                if !is_shadow_deck(shadow) {
                    return Err(EngineError::new(ErrorCode::Invalid, "shadow_stop deck must be 5..8").into());
                }
                self.shadow_locks.unlink(shadow);
                return Ok(self.deck_mut(shadow)?.unload());
            }
            Unload { deck } => {
                let retired = self.deck_mut(deck)?.unload();
                if is_live_deck(deck) {
                    self.cascade_parent_unload(deck);
                } else if is_shadow_deck(deck) {
                    self.shadow_locks.unlink(deck);
                }
                return Ok(retired);
            }
            Play { deck, playing } => self.deck_mut(deck)?.play(playing)?,
            PlayToggle { deck } => {
                let d = self.deck_mut(deck)?;
                let playing = !d.playing;
                d.play(playing)?
            }
            Cue { deck } => self.deck_mut(deck)?.cue()?,
            Quantize { deck, enabled } => {
                self.deck_mut(deck)?.set_quantize(enabled);
                if let Some(id) = quantize_control_id(deck) {
                    self.capture_loop_cue(
                        id,
                        CaptureKind::Set,
                        LoopCueValue::Bool(enabled),
                        source,
                    );
                }
            }
            QuantizeGrid { deck, beats } => self.deck_mut(deck)?.set_quantize_grid(beats)?,
            Seek {
                deck,
                position_ms,
                quantize,
            } => {
                self.deck_mut(deck)?
                    .seek_with_quantize(position_ms, quantize)?;
                if is_live_deck(deck) {
                    self.cascade_parent_seek(deck)?;
                }
            }
            Loop {
                deck,
                bounds_ms,
                quantize,
            } => {
                self.deck_mut(deck)?.set_loop_with(bounds_ms, quantize)?;
                let value = if bounds_ms.is_none() {
                    LoopCueValue::LoopExit
                } else {
                    let d = self.deck_mut(deck)?;
                    let t = d.track.as_ref().ok_or(EngineError::new(
                        ErrorCode::NoTrack,
                        "no track loaded on this deck",
                    ))?;
                    match d.looping {
                        Some((a, b)) => LoopCueValue::Loop {
                            in_ms: t.frames_to_ms(a),
                            out_ms: t.frames_to_ms(b),
                        },
                        None => LoopCueValue::LoopExit,
                    }
                };
                if let Some(id) = loop_control_id(deck) {
                    self.capture_loop_cue(id, CaptureKind::Set, value, source);
                }
            }
            BeatLoop {
                deck,
                beats,
                start_ms,
            } => {
                self.deck_mut(deck)?.beat_loop(beats, start_ms)?;
                let value = {
                    let d = self.deck_mut(deck)?;
                    let t = d.track.as_ref().ok_or(EngineError::new(
                        ErrorCode::NoTrack,
                        "no track loaded on this deck",
                    ))?;
                    let (a, b) = d.looping.ok_or(EngineError::new(
                        ErrorCode::Invalid,
                        "beat loop did not engage",
                    ))?;
                    LoopCueValue::BeatLoop {
                        beats,
                        in_ms: t.frames_to_ms(a),
                        out_ms: t.frames_to_ms(b),
                    }
                };
                if let Some(id) = beat_loop_control_id(deck) {
                    self.capture_loop_cue(id, CaptureKind::Trigger, value, source);
                }
            }
            BeatJump { deck, beats } => {
                self.deck_mut(deck)?.beat_jump(beats)?;
                if let Some(id) = beat_jump_control_id(deck) {
                    self.capture_loop_cue(
                        id,
                        CaptureKind::Trigger,
                        LoopCueValue::Beats(beats),
                        source,
                    );
                }
            }
            Tempo { deck, ratio } => {
                if is_shadow_deck(deck) && self.shadow_locks.is_linked(deck) {
                    return Ok(self.drop_locked_shadow(deck)?);
                }
                self.deck_mut(deck)?.set_tempo(ratio)?;
                if is_live_deck(deck) {
                    self.cascade_parent_tempo(deck)?;
                }
            }
            TempoFader { deck, value } => {
                if is_shadow_deck(deck) && self.shadow_locks.is_linked(deck) {
                    return Ok(self.drop_locked_shadow(deck)?);
                }
                let v = mixer::check_unit(value)?;
                let d = self.deck_mut(deck)?;
                d.set_tempo(tempo_from_fader(v, d.pitch_range))?;
                if is_live_deck(deck) {
                    self.cascade_parent_tempo(deck)?;
                }
            }
            PitchRange { deck, range } => self.deck_mut(deck)?.set_pitch_range(range)?,
            MasterTempo { deck, enabled } => self.deck_mut(deck)?.set_master_tempo(enabled),
            KeyNudge { deck, semitones } => self.deck_mut(deck)?.nudge_key(semitones)?,
            Trim { deck, value } => {
                let v = mixer::check_unit(value)?;
                self.deck_mut(deck)?.set_trim(v);
                if let Some(id) = mixer_control_id_trim(deck) {
                    self.capture_mixer(id, v, source);
                }
            }
            AutoGain { deck, db } => {
                let db = mixer::check_auto_gain_db(db)?;
                self.deck_mut(deck)?.set_auto_gain_db(db);
                if let Some(id) = mixer_control_id_auto_gain(deck) {
                    self.capture_mixer(id, db, source);
                }
            }
            Eq { deck, band, value } => {
                let v = mixer::check_unit(value)?;
                self.deck_mut(deck)?.set_eq(band.index(), v);
                if let Some(id) = mixer_control_id_eq(deck, band) {
                    self.capture_mixer(id, v, source);
                }
            }
            Filter { deck, value } => {
                let v = mixer::check_unit(value)?;
                self.deck_mut(deck)?.set_filter(v);
                if let Some(id) = mixer_control_id_filter(deck) {
                    self.capture_mixer(id, v, source);
                }
            }
            Fader { deck, value } => {
                let v = mixer::check_unit(value)?;
                self.deck_mut(deck)?.set_fader(v);
                if let Some(id) = mixer_control_id_fader(deck) {
                    self.capture_mixer(id, v, source);
                }
            }
            Assign { deck, assign } => {
                let x = self.crossfader;
                let d = self.deck_mut(deck)?;
                d.assign = assign;
                d.set_xf_gain(mixer::xf_gain(assign, x));
                if let Some(id) = mixer_control_id_assign(deck) {
                    self.capture_mixer(id, assign_to_capture_value(assign), source);
                }
            }
            TrimRange { db } => {
                let range = mixer::TrimRange::parse_db(db)?;
                self.trim_range = range;
                for d in self.decks.iter_mut() {
                    d.set_trim_range(range);
                }
            }
            Crossfader { value } => {
                let v = mixer::check_unit(value)?;
                self.crossfader = v;
                self.apply_crossfader();
                self.capture_mixer(MIXER_CONTROL_CROSSFADER, v, source);
            }
            MasterVolume { value } => {
                let v = mixer::check_unit(value)?;
                self.master_volume = v;
                self.master_gain.set(self.master_volume);
                self.capture_mixer(MIXER_CONTROL_MASTER_VOLUME, v, source);
            }
            MasterMute { muted } => {
                self.master_muted = muted;
                self.mute_gain = if muted { 0.0 } else { 1.0 };
                self.capture_mixer(
                    MIXER_CONTROL_MASTER_MUTE,
                    if muted { 1.0 } else { 0.0 },
                    source,
                );
            }
            EqVoicing { voicing } => {
                for d in self.decks.iter_mut() {
                    d.set_eq_voicing(voicing);
                }
            }
        }
        if let (Some(stamp), Some(tx)) = (record, self.control_tx.as_mut()) {
            let _ = tx.push(stamp);
        }
        Ok(None)
    }

    /// Render `out.len() / 2` frames of interleaved stereo into `out`,
    /// overwriting it. Never allocates.
    pub fn render(&mut self, out: &mut [f32]) {
        debug_assert!(out.len().is_multiple_of(2));
        for chunk in out.chunks_mut(MAX_BLOCK * 2) {
            self.render_block(chunk);
        }
    }

    /// Like `render`, and also writes each deck's own contribution (after its
    /// strip, before the master gain) into `split[deck - 1]`, each the same
    /// length as `out`. The mix is bit-identical to `render`'s, because decks
    /// are summed in the same order from the same values.
    pub fn render_split(&mut self, out: &mut [f32], split: &mut [&mut [f32]; MAX_DECKS]) {
        debug_assert!(out.len().is_multiple_of(2));
        debug_assert!(split.iter().all(|s| s.len() == out.len()));
        let step = MAX_BLOCK * 2;
        let mut off = 0;
        while off < out.len() {
            let end = (off + step).min(out.len());
            let chunk = &mut out[off..end];
            self.sync_all_locked_shadows();
            chunk.fill(0.0);
            let sr = self.sr as f64;
            for (i, (d, s)) in self.decks.iter_mut().zip(split.iter_mut()).enumerate() {
                let s = &mut s[off..end];
                s.fill(0.0);
                d.render_add(s, sr);
                if !is_shadow_slot(i) {
                    for (o, x) in chunk.iter_mut().zip(s.iter()) {
                        *o += *x;
                    }
                }
            }
            self.finish_block(chunk);
            off = end;
        }
    }

    fn render_block(&mut self, out: &mut [f32]) {
        self.sync_all_locked_shadows();
        out.fill(0.0);
        let sr = self.sr as f64;
        for (i, d) in self.decks.iter_mut().enumerate() {
            if is_shadow_slot(i) {
                let mut scratch = [0.0f32; MAX_BLOCK * 2];
                d.render_add(&mut scratch[..out.len()], sr);
            } else {
                d.render_add(out, sr);
            }
        }
        self.finish_block(out);
    }

    /// Master gain and the frame count, shared by both render paths.
    fn finish_block(&mut self, out: &mut [f32]) {
        for o in out.chunks_exact_mut(2) {
            let master = self.master_gain.tick() as f32;
            self.meter.add((o[0] + o[1]) * 0.5 * master);
            let g = master * self.mute_gain as f32;
            o[0] *= g;
            o[1] *= g;
        }
        self.frame += (out.len() / 2) as u64;
    }

    pub fn snapshot(&self) -> Snapshot {
        let mut decks = [DeckSnapshot::default(); MAX_DECKS];
        for (s, d) in decks.iter_mut().zip(self.decks.iter()) {
            let Some(t) = d.track.as_ref() else {
                *s = DeckSnapshot {
                    tempo: d.tempo,
                    master_tempo: d.master_tempo,
                    key_shift: d.key_shift,
                    assign: d.assign,
                    pitch_range: d.pitch_range,
                    quantize: d.quantize,
                    quantize_grid: d.quantize_grid,
                    trim: d.trim,
                    eq: d.eq,
                    eq_voicing: d.eq_voicing,
                    filter: d.filter,
                    fader: d.fader,
                    ..DeckSnapshot::default()
                };
                continue;
            };
            *s = DeckSnapshot {
                loaded: true,
                playing: d.playing,
                position_ms: t.frames_to_ms(d.pos),
                duration_ms: t.duration_ms(),
                decoded_ms: if t.decoding {
                    t.frames_to_ms(t.available() as f64)
                } else {
                    t.duration_ms()
                },
                tempo: d.tempo,
                master_tempo: d.master_tempo,
                key_shift: d.key_shift,
                cue_ms: d.cue.map(|c| t.frames_to_ms(c)),
                assign: d.assign,
                pitch_range: d.pitch_range,
                quantize: d.quantize,
                quantize_grid: d.quantize_grid,
                loop_ms: d
                    .looping
                    .map(|(a, b)| (t.frames_to_ms(a), t.frames_to_ms(b))),
                loop_beats: d.looping.and(d.loop_beats),
                trim: d.trim,
                eq: d.eq,
                eq_voicing: d.eq_voicing,
                filter: d.filter,
                fader: d.fader,
            };
        }
        Snapshot {
            frame: self.frame,
            sample_rate: self.sr,
            decks,
            crossfader: self.crossfader,
            master_volume: self.master_volume,
            master_muted: self.master_muted,
            trim_range_db: self.trim_range.as_db(),
            master_rms: self.meter.rms,
        }
    }

    /// Current value of a rampable knob, for ramps that start "from here".
    pub fn knob(&self, target: KnobTarget) -> Option<f64> {
        Some(match target {
            KnobTarget::Crossfader => self.crossfader,
            KnobTarget::MasterVolume => self.master_volume,
            KnobTarget::Trim(d) => self.deck(d)?.trim,
            KnobTarget::Eq(d, b) => self.deck(d)?.eq[b.index()],
            KnobTarget::Filter(d) => self.deck(d)?.filter,
            KnobTarget::Fader(d) => self.deck(d)?.fader,
            KnobTarget::Tempo(d) => self.deck(d)?.tempo,
        })
    }
}

/// A continuous control a ramp can move.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum KnobTarget {
    Crossfader,
    MasterVolume,
    Trim(DeckId),
    Eq(DeckId, EqBand),
    Filter(DeckId),
    Fader(DeckId),
    Tempo(DeckId),
}

impl KnobTarget {
    pub fn command(self, value: f64) -> EngineCmd {
        match self {
            KnobTarget::Crossfader => EngineCmd::Crossfader { value },
            KnobTarget::MasterVolume => EngineCmd::MasterVolume { value },
            KnobTarget::Trim(deck) => EngineCmd::Trim { deck, value },
            KnobTarget::Eq(deck, band) => EngineCmd::Eq { deck, band, value },
            KnobTarget::Filter(deck) => EngineCmd::Filter { deck, value },
            KnobTarget::Fader(deck) => EngineCmd::Fader { deck, value },
            KnobTarget::Tempo(deck) => EngineCmd::Tempo { deck, ratio: value },
        }
    }

    /// The knob a command sets outright, if any: what a ramp on it must yield
    /// to. A load or unload sets its deck's tempo back to 1, so it counts as
    /// setting the tempo.
    pub fn set_by(cmd: &EngineCmd) -> Option<KnobTarget> {
        Some(match *cmd {
            EngineCmd::Crossfader { .. } => KnobTarget::Crossfader,
            EngineCmd::MasterVolume { .. } => KnobTarget::MasterVolume,
            EngineCmd::Trim { deck, .. } => KnobTarget::Trim(deck),
            EngineCmd::Eq { deck, band, .. } => KnobTarget::Eq(deck, band),
            EngineCmd::Filter { deck, .. } => KnobTarget::Filter(deck),
            EngineCmd::Fader { deck, .. } => KnobTarget::Fader(deck),
            EngineCmd::Tempo { deck, .. }
            | EngineCmd::Load { deck, .. }
            | EngineCmd::ShadowStart { shadow: deck, .. }
            | EngineCmd::ShadowStop { shadow: deck }
            | EngineCmd::Unload { deck } => KnobTarget::Tempo(deck),
            _ => return None,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::deck::Beat;

    // [if] eq_voicing djm misses a deck (shadow slots included) or moves any EQ knob or gain [then] broken, [else stop].
    #[test]
    fn eq_voicing_reaches_every_deck_and_leaves_the_knobs() {
        let mut e = Engine::new(48000);
        e.apply(EngineCmd::Eq { deck: 2, band: EqBand::Low, value: 0.0 }).unwrap();
        let before: Vec<_> = e.decks.iter().map(|d| (d.eq, d.eq_targets().2)).collect();
        e.apply(EngineCmd::EqVoicing { voicing: mixer::EqVoicing::Djm }).unwrap();
        for (d, (knobs, gains)) in e.decks.iter().zip(before) {
            let (hz, q, db) = d.eq_targets();
            assert_eq!((hz, q), ([70.0, 1000.0, 13000.0], 1.0));
            assert_eq!((d.eq, db), (knobs, gains));
        }
        assert!(e.snapshot().decks.iter().all(|d| d.eq_voicing == mixer::EqVoicing::Djm));
        e.apply(EngineCmd::EqVoicing { voicing: mixer::EqVoicing::Current }).unwrap();
        assert!(e.decks.iter().all(|d| d.eq_targets().0 == [250.0, 1200.0, 5000.0]));
    }

    fn tone(sr: u32, hz: f64, secs: f64) -> Track {
        let frames = (sr as f64 * secs) as usize;
        let mut pcm = Vec::with_capacity(frames * 2);
        for i in 0..frames {
            let v = (2.0 * std::f64::consts::PI * hz * i as f64 / sr as f64).sin() as f32 * 0.5;
            pcm.push(v);
            pcm.push(v);
        }
        let beats = (0..(secs * 2.0) as usize)
            .map(|i| Beat {
                time_ms: i as f64 * 500.0,
                downbeat: i % 4 == 0,
                bpm: None,
            })
            .collect();
        Track::new(sr, pcm, beats, None)
    }

    fn rms_db(buf: &[f32]) -> f64 {
        let s: f64 = buf.iter().map(|&x| (x as f64) * (x as f64)).sum();
        10.0 * (s / buf.len() as f64).log10()
    }

    /// Frequency by counting rising zero crossings on the left channel.
    fn freq(buf: &[f32], sr: f64) -> f64 {
        let left: Vec<f32> = buf.chunks_exact(2).map(|c| c[0]).collect();
        let mut first = None;
        let mut last = 0usize;
        let mut n = 0usize;
        for i in 1..left.len() {
            if left[i - 1] < 0.0 && left[i] >= 0.0 {
                if first.is_none() {
                    first = Some(i);
                } else {
                    n += 1;
                }
                last = i;
            }
        }
        n as f64 * sr / (last - first.unwrap()) as f64
    }

    #[test]
    fn play_toggle_flips_the_state_the_engine_has_when_it_applies() {
        let mut e = Engine::new(48000);
        // No track: refused like play, not silently accepted.
        assert_eq!(
            e.apply(EngineCmd::PlayToggle { deck: 1 }).unwrap_err().code,
            ErrorCode::NoTrack
        );
        e.apply(EngineCmd::Load {
            deck: 1,
            track: Arc::new(tone(48000, 440.0, 2.0)),
        })
        .unwrap();
        e.apply(EngineCmd::PlayToggle { deck: 1 }).unwrap();
        assert!(e.snapshot().decks[0].playing);
        // Another sender started it first: the toggle reads that and pauses,
        // where a toggle decided by the sender's stale view would play again.
        e.apply(EngineCmd::Play {
            deck: 1,
            playing: false,
        })
        .unwrap();
        e.apply(EngineCmd::Play {
            deck: 1,
            playing: true,
        })
        .unwrap();
        e.apply(EngineCmd::PlayToggle { deck: 1 }).unwrap();
        assert!(!e.snapshot().decks[0].playing);
        // A pause by toggle sets the cue where it stopped, as play(false) does.
        assert!(e.snapshot().decks[0].cue_ms.is_some());
    }

    #[test]
    fn tempo_fader_reads_the_decks_own_pitch_range() {
        let mut e = Engine::new(48000);
        e.apply(EngineCmd::Load {
            deck: 1,
            track: Arc::new(tone(48000, 440.0, 2.0)),
        })
        .unwrap();
        let tempo = |e: &Engine| e.snapshot().decks[0].tempo;
        for (v, want) in [(0.0, 0.84), (0.5, 1.0), (1.0, 1.16)] {
            e.apply(EngineCmd::TempoFader { deck: 1, value: v })
                .unwrap();
            assert_eq!(tempo(&e), want, "fader {v} at 16%");
        }
        e.apply(EngineCmd::TempoFader {
            deck: 1,
            value: 0.5,
        })
        .unwrap();
        e.apply(EngineCmd::PitchRange {
            deck: 1,
            range: 10.0,
        })
        .unwrap();
        e.apply(EngineCmd::TempoFader {
            deck: 1,
            value: 1.0,
        })
        .unwrap();
        assert_eq!(tempo(&e), 1.1, "the top of a 10% fader is +10%, not +16%");
        // Out of 0..1 is refused as a fader value, naming that, rather than
        // as the ratio it would have made; and it changes nothing.
        for v in [1.01, -0.01, f64::NAN] {
            let err = e
                .apply(EngineCmd::TempoFader { deck: 1, value: v })
                .unwrap_err();
            assert_eq!(err.code, ErrorCode::Invalid);
            assert!(err.message.contains("within 0..1"), "{v}: {}", err.message);
        }
        assert_eq!(tempo(&e), 1.1);
    }

    fn playing_tone(hz: f64, src_sr: u32) -> Engine {
        let mut e = Engine::new(48000);
        e.apply(EngineCmd::Load {
            deck: 1,
            track: Arc::new(tone(src_sr, hz, 10.0)),
        })
        .unwrap();
        e.apply(EngineCmd::Play {
            deck: 1,
            playing: true,
        })
        .unwrap();
        e
    }

    #[test]
    fn varispeed_tempo_changes_pitch_and_rate_conversion_is_exact() {
        // Control: tempo 1.0 at a 44.1 kHz source rendered at 48 kHz keeps 1 kHz.
        let mut e = playing_tone(1000.0, 44100);
        e.apply(EngineCmd::MasterTempo {
            deck: 1,
            enabled: false,
        })
        .unwrap();
        let mut buf = vec![0.0f32; 48000 * 2];
        e.render(&mut buf);
        let f = freq(&buf, 48000.0);
        assert!((f - 1000.0).abs() < 0.5, "tempo 1.0 measured {f}");

        let mut e = playing_tone(1000.0, 44100);
        e.apply(EngineCmd::MasterTempo {
            deck: 1,
            enabled: false,
        })
        .unwrap();
        e.apply(EngineCmd::Tempo {
            deck: 1,
            ratio: 1.08,
        })
        .unwrap();
        e.render(&mut buf);
        let f = freq(&buf, 48000.0);
        assert!((f - 1080.0).abs() < 0.5, "tempo 1.08 measured {f}");
        let pos = e.snapshot().decks[0].position_ms;
        assert!((pos - 1080.0).abs() < 1e-6, "position {pos}");
    }

    /// RMS of the (L + R) / 2 downmix over frames `from..to` of a stereo buffer.
    fn mono_rms(buf: &[f32], from: usize, to: usize) -> f32 {
        let s: f64 = buf[from * 2..to * 2]
            .chunks_exact(2)
            .map(|c| (((c[0] + c[1]) * 0.5) as f64).powi(2))
            .sum();
        (s / (to - from) as f64).sqrt() as f32
    }

    #[test]
    fn master_meter_window_is_2048_frames_at_44_1_khz_like_the_pages_analyser() {
        // fftSize is a frame count, so at 44.1 kHz the page still reads 2048
        // frames; a seconds-based window would give about 1882 here.
        let mut e = playing_tone(440.0, 44100);
        let w = METER_WINDOW_FRAMES as usize;
        let mut buf = vec![0.0f32; 11 * w * 2];
        e.render(&mut buf);
        let want = mono_rms(&buf, 10 * w, 11 * w);
        let got = e.snapshot().master_rms;
        assert!(want > 0.05, "the tone reaches the bus: {want}");
        assert!(
            (got - want).abs() < want * 1e-4,
            "meter {got} vs the 11th 2048-frame window {want}"
        );
    }

    #[test]
    fn master_meter_reads_the_bus_like_the_pages_analyser_and_ignores_the_mute() {
        // Control: no window has completed, so there is no level yet.
        assert_eq!(Engine::new(48000).snapshot().master_rms, 0.0);
        let mut e = playing_tone(440.0, 48000);
        let w = METER_WINDOW_FRAMES as usize;
        assert_eq!(w, 2048, "the window is the AnalyserNode's 2048 frames");
        let mut buf = vec![0.0f32; 24000 * 2];
        e.render(&mut buf);
        // 24000 frames hold 11 whole windows: the meter reads the 11th.
        let want = mono_rms(&buf, 10 * w, 11 * w);
        let got = e.snapshot().master_rms;
        assert!(want > 0.05, "the tone reaches the bus: {want}");
        assert!(
            (got - want).abs() < want * 1e-4,
            "meter {got} vs the bus {want}"
        );
        // Muted: the device gets silence, the meter still reads the bus,
        // as the page's analyser sits ahead of its mute node.
        e.apply(EngineCmd::MasterMute { muted: true }).unwrap();
        e.render(&mut buf);
        assert!(
            buf.iter().all(|&x| x == 0.0),
            "the mute silences the output"
        );
        assert!(
            e.snapshot().master_rms > 0.05,
            "a mute is not a dropout: {}",
            e.snapshot().master_rms
        );
        // Paused: the bus goes quiet and the meter reads it.
        e.apply(EngineCmd::MasterMute { muted: false }).unwrap();
        e.apply(EngineCmd::Play {
            deck: 1,
            playing: false,
        })
        .unwrap();
        e.render(&mut buf);
        assert!(
            e.snapshot().master_rms < 1e-6,
            "paused meter {}",
            e.snapshot().master_rms
        );
    }

    /// Frequency of the left channel after the stretcher's start-up.
    fn settled_freq(buf: &[f32]) -> f64 {
        freq(&buf[9600 * 2..], 48000.0)
    }

    #[test]
    fn master_tempo_keeps_pitch_and_moves_the_playhead() {
        for (mt, want_hz) in [(true, 1000.0), (false, 1080.0)] {
            let mut e = playing_tone(1000.0, 48000);
            e.apply(EngineCmd::MasterTempo {
                deck: 1,
                enabled: mt,
            })
            .unwrap();
            e.apply(EngineCmd::Tempo {
                deck: 1,
                ratio: 1.08,
            })
            .unwrap();
            let mut buf = vec![0.0f32; 48000 * 2];
            e.render(&mut buf);
            let f = settled_freq(&buf);
            assert!(
                (f - want_hz).abs() < 2.0,
                "master_tempo {mt}: {f} Hz, want {want_hz}"
            );
            // Either way the track moves at the tempo.
            let pos = e.snapshot().decks[0].position_ms;
            assert!((pos - 1080.0).abs() < 1e-6, "position {pos}");
        }
    }

    #[test]
    fn a_fresh_deck_is_key_locked_until_master_tempo_is_turned_off() {
        // No MasterTempo command: a tempo move keeps the pitch, as the page's
        // own deck default (MT lit) says it does.
        let mut e = playing_tone(1000.0, 48000);
        assert!(e.snapshot().decks[0].master_tempo);
        e.apply(EngineCmd::Tempo {
            deck: 1,
            ratio: 1.08,
        })
        .unwrap();
        let mut buf = vec![0.0f32; 48000 * 2];
        e.render(&mut buf);
        let f = settled_freq(&buf);
        assert!(
            (f - 1000.0).abs() < 2.0,
            "default deck at tempo 1.08: {f} Hz, want 1000"
        );
        // Control: turned off, the same move is varispeed again.
        let mut e = playing_tone(1000.0, 48000);
        e.apply(EngineCmd::MasterTempo {
            deck: 1,
            enabled: false,
        })
        .unwrap();
        e.apply(EngineCmd::Tempo {
            deck: 1,
            ratio: 1.08,
        })
        .unwrap();
        e.render(&mut buf);
        let f = settled_freq(&buf);
        assert!(
            (f - 1080.0).abs() < 2.0,
            "MT off at tempo 1.08: {f} Hz, want 1080"
        );
    }

    #[test]
    fn key_shift_moves_pitch_by_semitones_with_or_without_master_tempo() {
        for mt in [true, false] {
            let mut e = playing_tone(1000.0, 48000);
            e.apply(EngineCmd::MasterTempo {
                deck: 1,
                enabled: mt,
            })
            .unwrap();
            e.apply(EngineCmd::KeyNudge {
                deck: 1,
                semitones: 1,
            })
            .unwrap();
            e.apply(EngineCmd::KeyNudge {
                deck: 1,
                semitones: 1,
            })
            .unwrap();
            let mut buf = vec![0.0f32; 48000 * 2];
            e.render(&mut buf);
            let want = 1000.0 * 2f64.powf(2.0 / 12.0);
            let f = settled_freq(&buf);
            assert!(
                (f - want).abs() < 2.0,
                "master_tempo {mt}: {f} Hz, want {want}"
            );
            assert_eq!(e.snapshot().decks[0].key_shift, 2);
        }
        // The page's range is -12..12, and a load resets the shift.
        let mut e = playing_tone(1000.0, 48000);
        for _ in 0..12 {
            e.apply(EngineCmd::KeyNudge {
                deck: 1,
                semitones: -1,
            })
            .unwrap();
        }
        assert_eq!(
            e.apply(EngineCmd::KeyNudge {
                deck: 1,
                semitones: -1
            })
            .unwrap_err()
            .code,
            ErrorCode::Invalid
        );
        e.apply(EngineCmd::Load {
            deck: 1,
            track: Arc::new(tone(48000, 500.0, 1.0)),
        })
        .unwrap();
        assert_eq!(e.snapshot().decks[0].key_shift, 0);
    }

    /// Frame of the first sample above half of the peak, left channel.
    fn onset(buf: &[f32]) -> usize {
        let peak = buf.iter().step_by(2).fold(0.0f32, |m, x| m.max(x.abs()));
        buf.iter()
            .step_by(2)
            .position(|x| x.abs() > peak * 0.5)
            .unwrap()
    }

    fn clicks(sr: u32, secs: f64, every_s: f64) -> Track {
        let frames = (sr as f64 * secs) as usize;
        let mut pcm = vec![0.0f32; frames * 2];
        let mut t = every_s;
        while ((t * sr as f64) as usize) < frames - 64 {
            let i = (t * sr as f64) as usize;
            for k in 0..32 {
                let v = 0.8 * (1.0 - k as f32 / 32.0) * if k % 2 == 0 { 1.0 } else { -1.0 };
                pcm[(i + k) * 2] = v;
                pcm[(i + k) * 2 + 1] = v;
            }
            t += every_s;
        }
        Track::new(sr, pcm, vec![], None)
    }

    #[test]
    fn stretched_output_is_time_aligned_with_the_playhead() {
        // The page's worklet compensates the stretcher's latency, landing a
        // click 0 to 2 ms from where varispeed puts it (null test 20-05).
        // Same rule here, so position, loops and beat maths need no offset.
        let render = |mt: bool| {
            let mut e = Engine::new(48000);
            e.apply(EngineCmd::Load {
                deck: 1,
                track: Arc::new(clicks(48000, 3.0, 1.0)),
            })
            .unwrap();
            e.apply(EngineCmd::MasterTempo {
                deck: 1,
                enabled: mt,
            })
            .unwrap();
            e.apply(EngineCmd::Seek {
                deck: 1,
                position_ms: 500.0,
                quantize: true,
            })
            .unwrap();
            e.apply(EngineCmd::Play {
                deck: 1,
                playing: true,
            })
            .unwrap();
            let mut buf = vec![0.0f32; 48000 * 2];
            e.render(&mut buf);
            onset(&buf)
        };
        let (plain, stretched) = (render(false), render(true));
        assert_eq!(plain, 24000);
        let off_ms = (stretched as f64 - plain as f64) / 48.0;
        assert!(
            off_ms.abs() <= 2.0,
            "stretched click {off_ms:.2} ms from the varispeed one"
        );
    }

    #[test]
    fn stretched_renders_do_not_depend_on_block_size() {
        // The stretcher runs in fixed 128-frame quanta whatever the caller's
        // block, so blocks of 480 and 997 give the same bytes (D6), with a
        // key nudge landing mid-render on the same frame.
        let render = |block: usize| {
            let mut e = playing_tone(440.0, 48000);
            e.apply(EngineCmd::MasterTempo {
                deck: 1,
                enabled: true,
            })
            .unwrap();
            e.apply(EngineCmd::Tempo {
                deck: 1,
                ratio: 0.94,
            })
            .unwrap();
            let mut out = vec![0.0f32; 48000 * 2];
            let (head, tail) = out.split_at_mut(9600 * 2);
            for c in head.chunks_mut(block * 2) {
                e.render(c);
            }
            e.apply(EngineCmd::KeyNudge {
                deck: 1,
                semitones: 1,
            })
            .unwrap();
            for c in tail.chunks_mut(block * 2) {
                e.render(c);
            }
            out
        };
        let (a, b) = (render(480), render(997));
        let same = a.iter().zip(&b).all(|(x, y)| x.to_bits() == y.to_bits());
        assert!(same, "block size changed a stretched render");
        // Control: the render is not silence, so equality means something.
        assert!(rms_db(&a) > -20.0);
    }

    #[test]
    fn switching_master_tempo_mid_play_does_not_drop_out() {
        let mut e = playing_tone(440.0, 48000);
        e.apply(EngineCmd::Tempo {
            deck: 1,
            ratio: 1.04,
        })
        .unwrap();
        let mut buf = vec![0.0f32; 24000 * 2];
        e.render(&mut buf);
        let before = rms_db(&buf[12000 * 2..]);
        e.apply(EngineCmd::MasterTempo {
            deck: 1,
            enabled: true,
        })
        .unwrap();
        let mut sw = vec![0.0f32; 480 * 2];
        e.render(&mut sw);
        // 10 ms windows across the switch stay within 1.5 dB of steady play;
        // an unprimed stretcher fades in over about 40 ms instead.
        let during = rms_db(&sw);
        assert!(
            (during - before).abs() < 1.5,
            "switch window {during:.2} dB vs {before:.2} dB"
        );
        e.apply(EngineCmd::MasterTempo {
            deck: 1,
            enabled: false,
        })
        .unwrap();
        e.render(&mut sw);
        let back = rms_db(&sw);
        assert!(
            (back - before).abs() < 1.5,
            "switch back {back:.2} dB vs {before:.2} dB"
        );
    }

    #[test]
    fn eq_low_kill_cuts_bass_and_flat_leaves_it_alone() {
        let mut flat = playing_tone(100.0, 48000);
        let mut buf = vec![0.0f32; 48000 * 2];
        flat.render(&mut buf);
        let reference = rms_db(&buf[48000..]);
        // Flat EQ, unity trim and fader: a 0.5-amplitude sine is -9.03 dBFS,
        // less the equal-power crossfader's 3.01 dB at center (deck 1 is on A).
        assert!(
            (reference - (-9.0309 - 3.0103)).abs() < 0.1,
            "flat measured {reference}"
        );

        let mut cut = playing_tone(100.0, 48000);
        cut.apply(EngineCmd::Eq {
            deck: 1,
            band: EqBand::Low,
            value: 0.0,
        })
        .unwrap();
        cut.render(&mut buf);
        let killed = rms_db(&buf[48000..]);
        assert!(
            reference - killed > 20.0,
            "low kill only cut {} dB",
            reference - killed
        );
    }

    #[test]
    fn crossfader_and_mute_reach_the_output() {
        let mut e = playing_tone(1000.0, 48000);
        e.apply(EngineCmd::Assign {
            deck: 1,
            assign: Assign::A,
        })
        .unwrap();
        e.apply(EngineCmd::Crossfader { value: 1.0 }).unwrap();
        let mut buf = vec![0.0f32; 48000 * 2];
        e.render(&mut buf);
        assert!(
            rms_db(&buf[48000..]) < -120.0,
            "deck on A still audible at crossfader B"
        );
        e.apply(EngineCmd::Crossfader { value: 0.0 }).unwrap();
        e.render(&mut buf);
        assert!(rms_db(&buf[48000..]) > -10.0);
        e.apply(EngineCmd::MasterMute { muted: true }).unwrap();
        e.render(&mut buf);
        assert!(rms_db(&buf[48000..]) < -120.0, "master mute leaked");
    }

    #[test]
    fn master_mute_is_a_hard_switch_like_the_pages() {
        let mut e = playing_tone(1000.0, 48000);
        let mut buf = vec![0.0f32; 4800 * 2];
        e.render(&mut buf);
        // Muted mid-play: the very first frame is silent, as the page's
        // gain.value = 0 is, rather than gliding down over the next 200 ms.
        e.apply(EngineCmd::MasterMute { muted: true }).unwrap();
        let mut one = vec![0.0f32; 2];
        e.render(&mut one);
        assert_eq!(one, [0.0, 0.0]);
        // Unmuted: full level from the first frame back, no glide in.
        e.render(&mut buf);
        e.apply(EngineCmd::MasterMute { muted: false }).unwrap();
        let mut with = vec![0.0f32; 480 * 2];
        e.render(&mut with);
        let mut reference = playing_tone(1000.0, 48000);
        let mut skip = vec![0.0f32; (4800 + 1 + 4800) * 2];
        reference.render(&mut skip);
        let mut without = vec![0.0f32; 480 * 2];
        reference.render(&mut without);
        assert_eq!(with, without, "unmute glided in");
        // Control: master volume still glides like the page's setTargetAtTime,
        // so snapping everything is not what passes this test.
        e.apply(EngineCmd::MasterVolume { value: 0.0 }).unwrap();
        let mut tail = vec![0.0f32; 48 * 2];
        e.render(&mut tail);
        assert!(tail.iter().any(|&x| x != 0.0), "master volume snapped");
    }

    #[test]
    fn a_deck_starts_from_where_its_knobs_are_not_where_they_were() {
        // Crossfade a stopped deck out, then start it. Web Audio keeps an idle
        // channel's parameters moving, so its first frames are already
        // faded out; a strip that only moved while playing would glide down
        // from full volume and blip the deck in.
        let peak = |b: &[f32]| b.iter().fold(0.0f32, |m, &x| m.max(x.abs()));
        let mut e = Engine::new(48000);
        e.apply(EngineCmd::Load {
            deck: 2,
            track: Arc::new(tone(48000, 1000.0, 3.0)),
        })
        .unwrap();
        e.apply(EngineCmd::Assign {
            deck: 2,
            assign: Assign::B,
        })
        .unwrap();
        e.apply(EngineCmd::Crossfader { value: 0.0 }).unwrap();
        let mut buf = vec![0.0f32; 48000 * 2];
        e.render(&mut buf);
        e.apply(EngineCmd::Play {
            deck: 2,
            playing: true,
        })
        .unwrap();
        let mut first = vec![0.0f32; 480 * 2];
        e.render(&mut first);
        assert!(peak(&first) < 1e-6, "deck blipped in at {}", peak(&first));
        // Control, the other direction: an untouched deck is at its full
        // level (0.5 through the centered crossfader) from its first frames,
        // so idling does not fade decks down.
        let mut u = playing_tone(1000.0, 48000);
        u.render(&mut first);
        let full = 0.5 * mixer::xf_gain(Assign::A, 0.5) as f32;
        assert!(
            peak(&first) > full * 0.99,
            "untouched deck started at {}, full is {full}",
            peak(&first)
        );
        // And a stopped deck goes exactly silent once its tails are over.
        u.apply(EngineCmd::Play {
            deck: 1,
            playing: false,
        })
        .unwrap();
        u.render(&mut buf);
        u.render(&mut buf);
        assert_eq!(peak(&buf), 0.0);
    }

    #[test]
    fn out_of_range_and_state_errors_are_refused() {
        let mut e = Engine::new(48000);
        assert_eq!(
            e.apply(EngineCmd::Eq {
                deck: 1,
                band: EqBand::Low,
                value: 1.2
            })
            .unwrap_err()
            .code,
            ErrorCode::Invalid
        );
        assert_eq!(
            e.apply(EngineCmd::Play {
                deck: 1,
                playing: true
            })
            .unwrap_err()
            .code,
            ErrorCode::NoTrack
        );
        assert!(e
            .apply(EngineCmd::Fader {
                deck: 5,
                value: 0.5
            })
            .unwrap()
            .is_none());
        assert_eq!(
            e.apply(EngineCmd::Fader {
                deck: 9,
                value: 0.5
            })
            .unwrap_err()
            .code,
            ErrorCode::Invalid
        );
        assert_eq!(
            e.apply(EngineCmd::Fader {
                deck: 0,
                value: 0.5
            })
            .unwrap_err()
            .code,
            ErrorCode::Invalid
        );
        // A refused load hands its track back instead of dropping it here.
        let t = Arc::new(Track::new(48000, vec![0.0f32; 96], vec![], None));
        let r = e
            .apply(EngineCmd::Load {
                deck: 9,
                track: t.clone(),
            })
            .unwrap_err();
        assert_eq!(r.code, ErrorCode::Invalid);
        assert!(r.track.as_ref().is_some_and(|x| Arc::ptr_eq(x, &t)));
        assert!(e.apply(EngineCmd::Load { deck: 5, track: t.clone() }).unwrap().is_none());
        // Control: a good load keeps it on the deck.
        assert!(e
            .apply(EngineCmd::Load {
                deck: 1,
                track: t.clone()
            })
            .unwrap()
            .is_none());
        // Persistent deck controls show in the state feed.
        e.apply(EngineCmd::Assign {
            deck: 2,
            assign: Assign::B,
        })
        .unwrap();
        e.apply(EngineCmd::PitchRange {
            deck: 2,
            range: 10.0,
        })
        .unwrap();
        let s = e.snapshot();
        assert_eq!(
            (s.decks[1].assign, s.decks[1].pitch_range),
            (Assign::B, 10.0)
        );
        assert_eq!((s.decks[0].assign, s.decks[0].cue_ms), (Assign::A, None));
    }

    #[test]
    fn the_snapshot_says_whether_the_loop_is_a_beat_loop() {
        let mut e = Engine::new(48000);
        let grid = (0..20)
            .map(|i| Beat {
                time_ms: i as f64 * 500.0,
                downbeat: i % 4 == 0,
                bpm: None,
            })
            .collect();
        let t = Arc::new(Track::new(
            48000,
            vec![0.0f32; 48000 * 2 * 10],
            grid,
            Some(120.0),
        ));
        e.apply(EngineCmd::Load { deck: 1, track: t }).unwrap();
        e.apply(EngineCmd::BeatLoop {
            deck: 1,
            beats: 4.0,
            start_ms: Some(1000.0),
        })
        .unwrap();
        let d = e.snapshot().decks[0];
        assert_eq!(
            (d.loop_ms, d.loop_beats),
            (Some((1000.0, 3000.0)), Some(4.0))
        );
        e.apply(EngineCmd::Loop {
            deck: 1,
            bounds_ms: Some((1000.0, 3000.0)),
            quantize: true,
        })
        .unwrap();
        assert_eq!(e.snapshot().decks[0].loop_beats, None);
    }

    #[test]
    fn decks_start_on_the_pages_crossfader_sides() {
        let mut e = Engine::new(48000);
        let sides: Vec<_> = e.snapshot().decks.iter().take(LIVE_DECKS).map(|d| d.assign).collect();
        assert_eq!(sides, vec![Assign::A, Assign::B, Assign::A, Assign::B]);
        // So the crossfader works with no assign sent: hard to A silences
        // deck 2 and leaves deck 1 at full level.
        for deck in [1, 2] {
            e.apply(EngineCmd::Load {
                deck,
                track: Arc::new(tone(48000, 440.0, 1.0)),
            })
            .unwrap();
            e.apply(EngineCmd::Play {
                deck,
                playing: true,
            })
            .unwrap();
        }
        e.apply(EngineCmd::Crossfader { value: 0.0 }).unwrap();
        let mut buf = vec![0.0f32; 4800 * 2];
        e.render(&mut buf);
        assert!(
            (e.decks[0].level_gain() - 1.0).abs() < 1e-3,
            "{}",
            e.decks[0].level_gain()
        );
        assert!(
            e.decks[1].level_gain() < 1e-3,
            "{}",
            e.decks[1].level_gain()
        );
        // At rest in the middle, a fresh engine starts at the equal-power
        // gain rather than gliding down to it from THRU's 1.0.
        let e = Engine::new(48000);
        let mid = mixer::xf_gain(Assign::A, 0.5);
        assert!(mid < 0.99, "{mid}");
        assert_eq!(e.decks[0].level_gain(), mid);
    }

    #[test]
    fn replaced_track_is_handed_back_not_dropped() {
        let mut e = Engine::new(48000);
        let a = Arc::new(tone(48000, 440.0, 1.0));
        assert!(e
            .apply(EngineCmd::Load {
                deck: 2,
                track: a.clone()
            })
            .unwrap()
            .is_none());
        let retired = e
            .apply(EngineCmd::Load {
                deck: 2,
                track: Arc::new(tone(48000, 440.0, 1.0)),
            })
            .unwrap();
        assert!(Arc::ptr_eq(retired.as_ref().unwrap(), &a));
    }

    fn grid(every_ms: f64, secs: f64) -> Vec<Beat> {
        (0..(secs * 1000.0 / every_ms) as usize)
            .map(|i| Beat {
                time_ms: i as f64 * every_ms,
                downbeat: i % 4 == 0,
                bpm: None,
            })
            .collect()
    }

    #[test]
    fn set_beatgrid_swaps_the_grid_and_leaves_the_audio_and_transport_alone() {
        let run = |regrid: bool| {
            let mut e = Engine::new(48000);
            let t = Arc::new(tone(48000, 440.0, 4.0));
            e.apply(EngineCmd::Load {
                deck: 1,
                track: t.clone(),
            })
            .unwrap();
            e.apply(EngineCmd::Play {
                deck: 1,
                playing: true,
            })
            .unwrap();
            let mut buf = vec![0.0f32; 14400 * 2];
            e.render(&mut buf);
            let before = e.snapshot().decks[0];
            if regrid {
                let g = e.regridded(1, grid(400.0, 4.0), Some(150.0)).unwrap();
                assert!(
                    Arc::ptr_eq(&g.pcm, &t.pcm),
                    "the new grid must share the decoded samples"
                );
                let retired = e.apply(EngineCmd::Regrid { deck: 1, track: g }).unwrap();
                assert!(
                    Arc::ptr_eq(retired.as_ref().unwrap(), &t),
                    "the old track comes back to be freed off-thread"
                );
            }
            let after = e.snapshot().decks[0];
            assert_eq!(before.position_ms, after.position_ms);
            assert!(after.playing);
            let mut out = vec![0.0f32; 4800 * 2];
            e.render(&mut out);
            // 300 ms in: nearest beat is 400 ms on the new grid, 500 ms on the old.
            e.apply(EngineCmd::Play {
                deck: 1,
                playing: false,
            })
            .unwrap();
            e.apply(EngineCmd::Seek {
                deck: 1,
                position_ms: 300.0,
                quantize: true,
            })
            .unwrap();
            e.apply(EngineCmd::BeatJump {
                deck: 1,
                beats: 1.0,
            })
            .unwrap();
            (out, e.snapshot().decks[0].position_ms)
        };
        let (a, jump_new) = run(true);
        let (b, jump_old) = run(false);
        assert_eq!(a, b, "a grid swap must not touch the audio");
        assert!((jump_new - 800.0).abs() < 1e-6, "{jump_new}");
        assert!(
            (jump_old - 1000.0).abs() < 1e-6,
            "control: the old grid jumps to {jump_old}"
        );
    }

    #[test]
    fn set_beatgrid_is_refused_once_the_deck_holds_other_audio() {
        let mut e = Engine::new(48000);
        assert_eq!(
            e.regridded(1, grid(500.0, 1.0), None).unwrap_err().code,
            ErrorCode::NoTrack
        );
        e.apply(EngineCmd::Load {
            deck: 1,
            track: Arc::new(tone(48000, 440.0, 2.0)),
        })
        .unwrap();
        let stale = e.regridded(1, grid(400.0, 2.0), None).unwrap();
        let fresh = Arc::new(tone(48000, 880.0, 2.0));
        e.apply(EngineCmd::Load {
            deck: 1,
            track: fresh.clone(),
        })
        .unwrap();
        let r = e
            .apply(EngineCmd::Regrid {
                deck: 1,
                track: stale.clone(),
            })
            .unwrap_err();
        assert_eq!(r.error.code, ErrorCode::Invalid);
        assert!(
            Arc::ptr_eq(r.track.as_ref().unwrap(), &stale),
            "a refused grid is handed back, not dropped here"
        );
        assert!(Arc::ptr_eq(
            e.deck(1).unwrap().track.as_ref().unwrap(),
            &fresh
        ));
        // Control: built from the track the deck now holds, it is accepted.
        let ok = e.regridded(1, grid(400.0, 2.0), None).unwrap();
        assert!(e.apply(EngineCmd::Regrid { deck: 1, track: ok }).is_ok());
    }

    #[test]
    fn snapshot_exposes_eight_decks_with_empty_shadow_slots() {
        let e = Engine::new(48000);
        let s = e.snapshot();
        assert_eq!(s.decks.len(), MAX_DECKS);
        for (i, d) in s.decks.iter().enumerate().skip(LIVE_DECKS) {
            assert!(!d.loaded, "shadow deck {} must start empty", i + 1);
            assert!(!d.playing);
        }
    }

    #[test]
    fn shadow_deck_commands_apply_but_stay_inaudible_on_the_master() {
        let peak = |b: &[f32]| b.iter().fold(0.0f32, |m, &x| m.max(x.abs()));
        let mut e = Engine::new(48000);
        let t = Arc::new(tone(48000, 440.0, 2.0));
        e.apply(EngineCmd::Load { deck: 5, track: t }).unwrap();
        e.apply(EngineCmd::Play { deck: 5, playing: true }).unwrap();
        e.apply(EngineCmd::Fader { deck: 5, value: 1.0 }).unwrap();
        e.apply(EngineCmd::Seek {
            deck: 5,
            position_ms: 0.0,
            quantize: false,
        })
        .unwrap();
        let mut buf = vec![0.0f32; 4800 * 2];
        e.render(&mut buf);
        assert!(
            peak(&buf) < 1e-6,
            "shadow deck 5 must not reach the master bus"
        );
        let d = e.snapshot().decks[4];
        assert!(d.loaded && d.playing);
    }

    fn setup_parent_shadow() -> (Engine, Arc<Track>, Arc<Track>) {
        let mut e = Engine::new(48_000);
        let parent_t = Arc::new(tone(48_000, 440.0, 120.0));
        let shadow_t = Arc::new(tone(48_000, 220.0, 120.0));
        e.apply(EngineCmd::Load {
            deck: 1,
            track: parent_t.clone(),
        })
        .unwrap();
        e.apply(EngineCmd::Seek {
            deck: 1,
            position_ms: 90_000.0,
            quantize: false,
        })
        .unwrap();
        (e, parent_t, shadow_t)
    }

    #[test]
    fn shadow_clock_lock_starts_at_parent_position() {
        let (mut e, _, shadow_t) = setup_parent_shadow();
        e.apply(EngineCmd::Seek {
            deck: 1,
            position_ms: 20_000.0,
            quantize: false,
        })
        .unwrap();
        e.apply(EngineCmd::ShadowStart {
            shadow: 5,
            parent: 1,
            track: shadow_t,
        })
        .unwrap();
        let pos = e.snapshot().decks[4].position_ms;
        assert!(
            (pos - 20_000.0).abs() < 2.0,
            "shadow must start at parent 20s, got {pos}"
        );
        assert!((pos - 90_000.0).abs() > 1000.0, "shadow must not keep pre-lock offset");
    }

    #[test]
    fn shadow_clock_lock_parent_tempo_updates_shadow() {
        let (mut e, _, shadow_t) = setup_parent_shadow();
        e.apply(EngineCmd::Seek {
            deck: 1,
            position_ms: 0.0,
            quantize: false,
        })
        .unwrap();
        e.apply(EngineCmd::ShadowStart {
            shadow: 5,
            parent: 1,
            track: shadow_t,
        })
        .unwrap();
        e.apply(EngineCmd::Tempo {
            deck: 1,
            ratio: 1.08,
        })
        .unwrap();
        assert!((e.snapshot().decks[4].tempo - 1.08).abs() < 1e-9);
    }

    #[test]
    fn shadow_clock_lock_parent_seek_moves_shadow() {
        let (mut e, _, shadow_t) = setup_parent_shadow();
        e.apply(EngineCmd::ShadowStart {
            shadow: 5,
            parent: 1,
            track: shadow_t,
        })
        .unwrap();
        e.apply(EngineCmd::Seek {
            deck: 1,
            position_ms: 12_345.0,
            quantize: false,
        })
        .unwrap();
        assert!((e.snapshot().decks[4].position_ms - 12_345.0).abs() < 2.0);
    }

    #[test]
    fn shadow_clock_lock_render_keeps_shadow_stretcher_warm() {
        let (mut e, _, shadow_t) = setup_parent_shadow();
        e.apply(EngineCmd::ShadowStart {
            shadow: 5,
            parent: 1,
            track: shadow_t,
        })
        .unwrap();
        e.apply(EngineCmd::Play { deck: 1, playing: true }).unwrap();
        let mut buf = vec![0.0f32; 256];
        e.render(&mut buf);
        for _ in 0..20 {
            e.render(&mut buf);
            // render primes a cold stretcher at once, so check straight after
            // the per-block sync that runs ahead of it.
            e.sync_all_locked_shadows();
            assert!(
                e.deck(5).unwrap().stretch_warm(),
                "if per-block shadow sync re-primes the shadow stretcher then broken"
            );
            let snap = e.snapshot();
            assert!((snap.decks[4].position_ms - snap.decks[0].position_ms).abs() < 2.0);
        }
        e.apply(EngineCmd::Seek {
            deck: 1,
            position_ms: 30_000.0,
            quantize: false,
        })
        .unwrap();
        assert!((e.snapshot().decks[4].position_ms - 30_000.0).abs() < 2.0);
    }

    #[test]
    fn shadow_clock_lock_parent_unload_clears_shadow() {
        let (mut e, _, shadow_t) = setup_parent_shadow();
        e.apply(EngineCmd::ShadowStart {
            shadow: 5,
            parent: 1,
            track: shadow_t,
        })
        .unwrap();
        e.apply(EngineCmd::Unload { deck: 1 }).unwrap();
        assert!(!e.snapshot().decks[4].loaded);
    }

    #[test]
    fn shadow_clock_lock_shadow_tempo_drops_lock() {
        let (mut e, _, shadow_t) = setup_parent_shadow();
        e.apply(EngineCmd::ShadowStart {
            shadow: 5,
            parent: 1,
            track: shadow_t,
        })
        .unwrap();
        e.apply(EngineCmd::Tempo {
            deck: 5,
            ratio: 1.02,
        })
        .unwrap();
        assert!(!e.snapshot().decks[4].loaded);
    }

    #[test]
    fn applied_transport_command_pushes_a_control_stamp() {
        use rtrb::RingBuffer;

        use crate::control_capture::{ControlKind, ControlValue};

        let (tx, mut rx) = RingBuffer::new(8);
        let mut e = Engine::new(48_000);
        e.set_control_capture(tx, ControlSource::Controller);
        e.apply(EngineCmd::Load { deck: 1, track: Arc::new(tone(48_000, 440.0, 2.0)) }).unwrap();
        e.apply(EngineCmd::Play { deck: 1, playing: true }).unwrap();
        let stamp = rx.pop().unwrap();
        assert_eq!(stamp.control, "deck.1.play");
        assert_eq!(stamp.kind, ControlKind::Set);
        assert!(matches!(stamp.value, ControlValue::Bool(true)));
        assert_eq!(stamp.sample_rate, 48_000);
    }

    #[test]
    fn mixer_capture_crossfader_sweep_keeps_first_and_last_per_quantum() {
        let mut e = Engine::new(48000);
        for v in [0.0, 0.15, 0.35, 0.55, 0.75, 1.0] {
            e.apply(EngineCmd::Crossfader { value: v }).unwrap();
        }
        let xf: Vec<_> = e
            .drain_mixer_capture()
            .into_iter()
            .filter(|ev| ev.control == MIXER_CONTROL_CROSSFADER)
            .collect();
        assert_eq!(
            xf.len(),
            2,
            "first and last only in one 10 ms quantum, got {xf:?}"
        );
        assert_eq!(xf[0].value, 0.0);
        assert_eq!(xf[1].value, 1.0);
        let quantum = e.sample_rate() as u64 * CAPTURE_QUANTUM_MS / 1000;
        let mut buf = vec![0.0f32; (quantum * 2) as usize];
        e.render(&mut buf);
        e.apply(EngineCmd::Crossfader { value: 0.0 }).unwrap();
        e.apply(EngineCmd::Crossfader { value: 0.25 }).unwrap();
        e.apply(EngineCmd::Crossfader { value: 0.5 }).unwrap();
        let xf2: Vec<_> = e
            .drain_mixer_capture()
            .into_iter()
            .filter(|ev| ev.control == MIXER_CONTROL_CROSSFADER)
            .collect();
        assert_eq!(xf2.len(), 2);
        assert_eq!(xf2[0].value, 0.0);
        assert_eq!(xf2[1].value, 0.5);
    }

    #[test]
    fn mixer_capture_eq_from_controller_is_tagged_controller() {
        let mut e = Engine::new(48000);
        e.apply(EngineCmd::Load {
            deck: 1,
            track: Arc::new(tone(48000, 440.0, 0.5)),
        })
        .unwrap();
        e.apply_with_source(
            EngineCmd::Eq {
                deck: 1,
                band: EqBand::Low,
                value: 0.25,
            },
            EventSource::Controller,
        )
        .unwrap();
        let hit = e
            .drain_mixer_capture()
            .into_iter()
            .find(|ev| ev.control == "deck.1.eq.low")
            .expect("eq low was captured");
        assert_eq!(hit.source, EventSource::Controller);
    }

    #[test]
    fn mixer_capture_scripted_session_covers_every_mixer_control_id() {
        use crate::mixer::Assign;
        let mut e = Engine::new(48000);
        for deck in 1u8..=4 {
            e.apply(EngineCmd::Load {
                deck,
                track: Arc::new(tone(48000, 400.0 + deck as f64 * 40.0, 0.5)),
            })
            .unwrap();
        }
        let assigns = [Assign::A, Assign::B, Assign::Thru, Assign::A];
        for deck in 1u8..=4 {
            let di = deck as f64;
            let assign = assigns[(deck - 1) as usize];
            e.apply(EngineCmd::Trim {
                deck,
                value: 0.5 + di * 0.01,
            })
            .unwrap();
            e.apply(EngineCmd::AutoGain {
                deck,
                db: -2.0 + di,
            })
            .unwrap();
            for band in [EqBand::Low, EqBand::Mid, EqBand::High] {
                e.apply(EngineCmd::Eq {
                    deck,
                    band,
                    value: 0.4 + di * 0.05,
                })
                .unwrap();
            }
            e.apply(EngineCmd::Filter { deck, value: 0.5 }).unwrap();
            e.apply(EngineCmd::Fader { deck, value: 0.75 }).unwrap();
            e.apply(EngineCmd::Assign { deck, assign }).unwrap();
        }
        e.apply(EngineCmd::Crossfader { value: 0.35 }).unwrap();
        e.apply(EngineCmd::MasterVolume { value: 0.9 }).unwrap();
        e.apply(EngineCmd::MasterMute { muted: true }).unwrap();
        e.apply(EngineCmd::MasterMute { muted: false }).unwrap();
        let seen: std::collections::BTreeSet<&'static str> = e
            .drain_mixer_capture()
            .into_iter()
            .map(|ev| ev.control)
            .collect();
        const WANT: &[&str] = &[
            "deck.1.trim",
            "deck.2.trim",
            "deck.3.trim",
            "deck.4.trim",
            "deck.1.auto_gain",
            "deck.2.auto_gain",
            "deck.3.auto_gain",
            "deck.4.auto_gain",
            "deck.1.eq.low",
            "deck.1.eq.mid",
            "deck.1.eq.high",
            "deck.2.eq.low",
            "deck.2.eq.mid",
            "deck.2.eq.high",
            "deck.3.eq.low",
            "deck.3.eq.mid",
            "deck.3.eq.high",
            "deck.4.eq.low",
            "deck.4.eq.mid",
            "deck.4.eq.high",
            "deck.1.filter",
            "deck.2.filter",
            "deck.3.filter",
            "deck.4.filter",
            "deck.1.fader",
            "deck.2.fader",
            "deck.3.fader",
            "deck.4.fader",
            "deck.1.assign",
            "deck.2.assign",
            "deck.3.assign",
            "deck.4.assign",
            MIXER_CONTROL_CROSSFADER,
            MIXER_CONTROL_MASTER_VOLUME,
            MIXER_CONTROL_MASTER_MUTE,
        ];
        let missing: Vec<_> = WANT
            .iter()
            .filter(|id| !seen.contains(*id))
            .copied()
            .collect();
        assert!(
            missing.is_empty(),
            "scripted session missed controls: {missing:?}"
        );
    }

    fn grid_track() -> Arc<Track> {
        let grid = (0..20)
            .map(|i| Beat {
                time_ms: i as f64 * 500.0,
                downbeat: i % 4 == 0,
                bpm: None,
            })
            .collect();
        Arc::new(Track::new(
            48000,
            vec![0.0f32; 48000 * 2 * 10],
            grid,
            Some(120.0),
        ))
    }

    #[test]
    fn loop_cue_capture_loop_is_one_compound_event_with_both_points() {
        let mut e = Engine::new(48000);
        e.apply(EngineCmd::Load {
            deck: 1,
            track: grid_track(),
        })
        .unwrap();
        let mut buf = vec![0.0f32; 4800 * 2];
        e.render(&mut buf);
        assert_eq!(e.frame(), 4800);
        e.apply(EngineCmd::Loop {
            deck: 1,
            bounds_ms: Some((1000.0, 3000.0)),
            quantize: true,
        })
        .unwrap();
        let loop_ev: Vec<_> = e
            .drain_loop_cue_capture()
            .into_iter()
            .filter(|ev| ev.control == "deck.1.loop")
            .collect();
        assert_eq!(loop_ev.len(), 1, "one compound loop row, got {loop_ev:?}");
        assert_eq!(loop_ev[0].kind, CaptureKind::Set);
        assert_eq!(
            loop_ev[0].value,
            LoopCueValue::Loop {
                in_ms: 1000.0,
                out_ms: 3000.0
            }
        );
        assert_eq!(loop_ev[0].sample, 4800);
        e.apply(EngineCmd::Loop {
            deck: 1,
            bounds_ms: None,
            quantize: false,
        })
        .unwrap();
        let exit: Vec<_> = e.drain_loop_cue_capture();
        assert_eq!(exit.len(), 1);
        assert_eq!(exit[0].value, LoopCueValue::LoopExit);
        e.apply(EngineCmd::BeatLoop {
            deck: 1,
            beats: 4.0,
            start_ms: Some(1000.0),
        })
        .unwrap();
        let bl: Vec<_> = e
            .drain_loop_cue_capture()
            .into_iter()
            .filter(|ev| ev.control == "deck.1.beat_loop")
            .collect();
        assert_eq!(bl.len(), 1);
        assert_eq!(
            bl[0].value,
            LoopCueValue::BeatLoop {
                beats: 4.0,
                in_ms: 1000.0,
                out_ms: 3000.0
            }
        );
        let loop_family: Vec<CapturedLoopCueEvent> = loop_ev
            .into_iter()
            .chain(exit)
            .chain(bl)
            .collect();
        assert_eq!(
            loop_family.len(),
            3,
            "one row per loop-family command: {loop_family:?}"
        );
        let split: Vec<_> = loop_family
            .iter()
            .filter(|ev| ev.control.contains("loop_in") || ev.control.contains("loop_out"))
            .collect();
        assert!(split.is_empty(), "no split loop rows: {split:?}");
    }

    #[test]
    fn loop_cue_capture_keeps_every_trigger_in_one_quantum() {
        let mut e = Engine::new(48000);
        e.apply(EngineCmd::Load {
            deck: 1,
            track: grid_track(),
        })
        .unwrap();
        let jumps = [1.0, -1.0, 1.0, -1.0, 1.0, -1.0, 1.0, -1.0, 1.0, -1.0];
        for beats in jumps {
            e.apply(EngineCmd::BeatJump { deck: 1, beats }).unwrap();
        }
        for deck in 1..=4 {
            e.apply(EngineCmd::Quantize {
                deck,
                enabled: deck % 2 == 0,
            })
            .unwrap();
        }
        let events = e.drain_loop_cue_capture();
        assert_eq!(events.len(), 14, "every trigger kept: {events:?}");
        assert!(events.iter().all(|ev| ev.sample == 0));
        assert_eq!(e.loop_cue_capture_dropped(), 0);
        for (i, ev) in events.iter().take(10).enumerate() {
            assert_eq!(ev.control, beat_jump_control_id(1).expect("deck 1 beat jump"));
            assert_eq!(ev.value, LoopCueValue::Beats(jumps[i]));
        }
        for (ev, deck) in events.iter().skip(10).zip(1u8..=4) {
            assert_eq!(
                ev.control,
                quantize_control_id(deck).expect("quantize id")
            );
            assert_eq!(ev.value, LoopCueValue::Bool(deck % 2 == 0));
        }
    }

    #[test]
    fn loop_cue_capture_from_controller_is_tagged_controller() {
        let mut e = Engine::new(48000);
        e.apply(EngineCmd::Load {
            deck: 1,
            track: grid_track(),
        })
        .unwrap();
        e.apply_with_source(
            EngineCmd::Loop {
                deck: 1,
                bounds_ms: Some((1000.0, 2000.0)),
                quantize: false,
            },
            EventSource::Controller,
        )
        .unwrap();
        let hit = e
            .drain_loop_cue_capture()
            .into_iter()
            .find(|ev| ev.control == "deck.1.loop")
            .expect("loop captured");
        assert_eq!(hit.source, EventSource::Controller);
    }

    #[test]
    fn loop_cue_capture_rejected_command_logs_nothing() {
        let mut e = Engine::new(48000);
        e.apply(EngineCmd::Load {
            deck: 1,
            track: Arc::new(tone(48000, 440.0, 2.0)),
        })
        .unwrap();
        assert!(e
            .apply(EngineCmd::BeatLoop {
                deck: 1,
                beats: 4.0,
                start_ms: Some(0.0),
            })
            .is_err());
        assert!(e.drain_loop_cue_capture().is_empty());
    }

    fn render_frames(e: &mut Engine, frames: u64) {
        let samples = (frames * 2) as usize;
        let mut buf = vec![0.0f32; samples];
        e.render(&mut buf);
    }

    #[test]
    fn loop_cue_capture_scripted_session_stamps_every_trigger() {
        let mut e = Engine::new(48000);
        for deck in 1u8..=4 {
            e.apply(EngineCmd::Load {
                deck,
                track: grid_track(),
            })
            .unwrap();
        }
        let mut expected_samples = Vec::with_capacity(20);
        for deck in 1..=4 {
            render_frames(&mut e, 480);
            expected_samples.push(e.frame());
            e.apply(EngineCmd::Quantize {
                deck,
                enabled: true,
            })
            .unwrap();
            render_frames(&mut e, 480);
            expected_samples.push(e.frame());
            e.apply(EngineCmd::Loop {
                deck,
                bounds_ms: Some((1000.0, 3000.0)),
                quantize: true,
            })
            .unwrap();
            render_frames(&mut e, 480);
            expected_samples.push(e.frame());
            e.apply(EngineCmd::Loop {
                deck,
                bounds_ms: None,
                quantize: false,
            })
            .unwrap();
            render_frames(&mut e, 480);
            expected_samples.push(e.frame());
            e.apply(EngineCmd::BeatLoop {
                deck,
                beats: 4.0,
                start_ms: Some(1000.0),
            })
            .unwrap();
            render_frames(&mut e, 480);
            expected_samples.push(e.frame());
            e.apply(EngineCmd::BeatJump { deck, beats: 1.0 }).unwrap();
        }
        let events = e.drain_loop_cue_capture();
        assert_eq!(events.len(), 20, "five loop/cue commands per deck: {events:?}");
        for (i, ev) in events.iter().enumerate() {
            assert_eq!(
                ev.sample, expected_samples[i],
                "event {i} control {} stamp",
                ev.control
            );
        }
        let seen: std::collections::BTreeSet<&'static str> =
            events.iter().map(|ev| ev.control).collect();
        const WANT: &[&str] = &[
            "deck.1.loop",
            "deck.2.loop",
            "deck.3.loop",
            "deck.4.loop",
            "deck.1.beat_loop",
            "deck.2.beat_loop",
            "deck.3.beat_loop",
            "deck.4.beat_loop",
            "deck.1.beat_jump",
            "deck.2.beat_jump",
            "deck.3.beat_jump",
            "deck.4.beat_jump",
            "deck.1.quantize",
            "deck.2.quantize",
            "deck.3.quantize",
            "deck.4.quantize",
        ];
        let missing: Vec<_> = WANT
            .iter()
            .filter(|id| !seen.contains(*id))
            .copied()
            .collect();
        assert!(missing.is_empty(), "scripted loop/cue missed: {missing:?}");
    }
}
