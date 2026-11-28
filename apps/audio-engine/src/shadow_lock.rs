//! Parent clock-lock for shadow decks 5-8 (issue #15197).

use crate::deck::Deck;
use crate::engine::{is_live_deck, is_shadow_deck, DeckId, EngineError, ErrorCode, LIVE_DECKS, MAX_DECKS};

/// Fixed parent link per shadow slot (decks 5-8).
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct ShadowLocks {
    parents: [Option<DeckId>; MAX_DECKS - LIVE_DECKS],
}

fn shadow_index(deck: DeckId) -> Option<usize> {
    is_shadow_deck(deck).then_some(deck as usize - LIVE_DECKS - 1)
}

impl ShadowLocks {
    pub fn parent_of(&self, shadow: DeckId) -> Option<DeckId> {
        let i = shadow_index(shadow)?;
        self.parents[i]
    }

    pub fn is_linked(&self, shadow: DeckId) -> bool {
        self.parent_of(shadow).is_some()
    }

    pub fn link(&mut self, shadow: DeckId, parent: DeckId) {
        if let Some(i) = shadow_index(shadow) {
            self.parents[i] = Some(parent);
        }
    }

    pub fn unlink(&mut self, shadow: DeckId) {
        if let Some(i) = shadow_index(shadow) {
            self.parents[i] = None;
        }
    }

    pub fn shadows_of_parent(&self, parent: DeckId) -> Vec<DeckId> {
        (0..self.parents.len())
            .filter(|&i| self.parents[i] == Some(parent))
            .map(|i| (LIVE_DECKS + 1 + i) as DeckId)
            .collect()
    }

    pub fn locked_pairs(&self) -> impl Iterator<Item = (DeckId, DeckId)> + '_ {
        self.parents
            .iter()
            .enumerate()
            .filter_map(|(i, p)| p.map(|parent| ((LIVE_DECKS + 1 + i) as DeckId, parent)))
    }
}

pub fn follow_parent_clock(shadow: &mut Deck, parent: &Deck) -> Result<(), EngineError> {
    shadow.follow_clock(parent.position_ms(), parent.tempo)
}

pub(crate) fn validate_shadow_start(shadow: DeckId, parent: DeckId) -> Result<(), EngineError> {
    if !is_shadow_deck(shadow) {
        return Err(EngineError::new(ErrorCode::Invalid, "shadow_start deck must be 5..8"));
    }
    if !is_live_deck(parent) {
        return Err(EngineError::new(ErrorCode::Invalid, "shadow_start parent must be 1..4"));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::deck::{Beat, Track};
    use std::sync::Arc;

    fn tone(sr: u32) -> Track {
        // This clock-follow test seeks to 20 seconds, so its fixture must
        // represent a track that actually contains that position.
        let frames = sr as usize * 30;
        let pcm = vec![0.1f32; frames * 2];
        Track::new(sr, pcm, vec![Beat { time_ms: 0.0, downbeat: true, bpm: None }], None)
    }

    #[test]
    fn link_and_shadows_of_parent() {
        let mut locks = ShadowLocks::default();
        locks.link(5, 1);
        locks.link(7, 1);
        locks.link(6, 2);
        assert_eq!(locks.parent_of(5), Some(1));
        assert_eq!(locks.shadows_of_parent(1), vec![5, 7]);
        locks.unlink(5);
        assert_eq!(locks.parent_of(5), None);
        assert_eq!(locks.shadows_of_parent(1), vec![7]);
    }

    #[test]
    fn follow_parent_clock_copies_tempo_and_position() {
        let sr = 48_000u32;
        let mut parent = Deck::in_slot(sr as f64, 0);
        let mut shadow = Deck::in_slot(sr as f64, 4);
        parent.load(Arc::new(tone(sr)));
        shadow.load(Arc::new(tone(sr)));
        parent.set_tempo(1.12).unwrap();
        parent.seek_with_quantize(20_000.0, false).unwrap();
        follow_parent_clock(&mut shadow, &parent).unwrap();
        assert!((shadow.tempo - 1.12).abs() < 1e-9);
        assert!((shadow.position_ms() - 20_000.0).abs() < 1.0);
    }

    fn warm_pair(sr: u32) -> (Deck, Deck) {
        let mut parent = Deck::in_slot(sr as f64, 0);
        let mut shadow = Deck::in_slot(sr as f64, 4);
        for d in [&mut parent, &mut shadow] {
            d.load(Arc::new(tone(sr)));
            d.set_tempo(1.05).unwrap();
            d.seek_with_quantize(5_000.0, false).unwrap();
            d.play(true).unwrap();
        }
        let mut scratch = [0.0f32; 256];
        for _ in 0..2 {
            follow_parent_clock(&mut shadow, &parent).unwrap();
            scratch.fill(0.0);
            parent.render_add(&mut scratch, sr as f64);
            scratch.fill(0.0);
            shadow.render_add(&mut scratch, sr as f64);
        }
        (parent, shadow)
    }

    #[test]
    fn follow_parent_clock_keeps_stretcher_warm_while_in_step() {
        let sr = 48_000u32;
        let (mut parent, mut shadow) = warm_pair(sr);
        let mut scratch = [0.0f32; 256];
        for _ in 0..20 {
            assert!(shadow.stretch_warm(), "if follow_parent_clock re-primes the stretcher while in step then broken");
            follow_parent_clock(&mut shadow, &parent).unwrap();
            assert!(shadow.stretch_warm(), "if follow_parent_clock re-primes the stretcher while in step then broken");
            scratch.fill(0.0);
            parent.render_add(&mut scratch, sr as f64);
            scratch.fill(0.0);
            shadow.render_add(&mut scratch, sr as f64);
        }
        assert!((shadow.position_ms() - parent.position_ms()).abs() < 1.0);
    }

    #[test]
    fn follow_parent_clock_hard_seeks_on_a_discontinuity() {
        let sr = 48_000u32;
        let (mut parent, mut shadow) = warm_pair(sr);
        assert!(shadow.stretch_warm());
        parent.seek_with_quantize(15_000.0, false).unwrap();
        follow_parent_clock(&mut shadow, &parent).unwrap();
        assert!((shadow.position_ms() - 15_000.0).abs() < 1.0, "if a parent seek does not move the shadow then broken");
        assert!(!shadow.stretch_warm(), "if a parent seek does not re-prime the shadow stretcher then broken");
    }
}
