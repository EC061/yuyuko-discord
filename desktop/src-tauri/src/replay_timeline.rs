//! Separate, best-effort `.wowsreplay` timeline & arena-loadout extractor (Tier B-lite / Tier B).
//!
//! Runs strictly AFTER Tier A battle-results upload succeeds, outside `EXTRACT_BUFFER_LOCK`,
//! with strict payload size (<24 KiB target, <128 KiB hard cap) and wall-clock bounds so it can
//! never delay or fail a valid Tier A battle-results attachment.

use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::path::Path;

#[allow(dead_code)]
pub const MAX_TIMELINE_JSON_BYTES: usize = 64 * 1024;
// Used by `compact_hp_curve`, which is staged for the packet-stream extractor (still a stub below).
#[cfg_attr(not(test), allow(dead_code))]
pub const BUCKET_MS: i64 = 10_000;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct HpPoint {
    pub t_ms: i64,
    pub hp: i64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DecodeInterval {
    pub start_ms: i64,
    pub end_ms: i64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct VerifiedHitMarker {
    pub t_ms: i64,
    pub hp_lost: i64,
    pub cause: String,
    pub hits: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CombatTimelineV1 {
    pub schema_version: u32,
    pub extractor_status: String,
    pub equipped_consumables: Vec<String>,
    pub self_hp_curve: Vec<HpPoint>,
    pub decode_intervals: Vec<DecodeInterval>,
    pub verified_hits: Vec<VerifiedHitMarker>,
}

/// Compact a full-resolution HP trace into <=256 points while preserving:
/// - first and last point of every contiguous decode interval,
/// - both sides of sudden drops (>=15% max HP) and heals,
/// - death (`hp == 0`),
/// - first/last/min/max within each 10-second bucket for ordinary runs.
///
/// Only exercised by tests until `extract_timeline_from_file` decodes real packet streams.
#[cfg_attr(not(test), allow(dead_code))]
pub fn compact_hp_curve(
    raw: &[HpPoint],
    intervals: &[DecodeInterval],
    max_hp: i64,
) -> Vec<HpPoint> {
    if raw.is_empty() {
        return Vec::new();
    }
    let mut sorted = raw.to_vec();
    sorted.sort_by_key(|p| p.t_ms);
    // Collapse consecutive terminal zero-HP samples to the first death timestamp.
    let mut deduped: Vec<HpPoint> = Vec::with_capacity(sorted.len());
    for p in sorted {
        if let Some(last) = deduped.last() {
            if last.hp == 0 && p.hp == 0 {
                continue;
            }
        }
        deduped.push(p);
    }
    if deduped.len() <= 2 {
        return deduped;
    }

    let abrupt_step = ((max_hp.max(1) as f64) * 0.15) as i64;
    let mut mandatory: BTreeMap<i64, i64> = BTreeMap::new();
    let mut optional: BTreeMap<i64, i64> = BTreeMap::new();

    // Mandatory landmarks: global endpoints, decode interval boundaries, death, sudden drops & heals.
    mandatory.insert(deduped[0].t_ms, deduped[0].hp);
    let last = deduped.last().unwrap();
    mandatory.insert(last.t_ms, last.hp);

    for iv in intervals {
        if let Some(first_in) = deduped.iter().find(|p| p.t_ms >= iv.start_ms && p.t_ms <= iv.end_ms) {
            mandatory.insert(first_in.t_ms, first_in.hp);
        }
        if let Some(last_in) = deduped.iter().rev().find(|p| p.t_ms >= iv.start_ms && p.t_ms <= iv.end_ms) {
            mandatory.insert(last_in.t_ms, last_in.hp);
        }
    }

    for win in deduped.windows(2) {
        let a = &win[0];
        let b = &win[1];
        let delta = b.hp - a.hp;
        if b.hp == 0 || delta > 0 || (-delta) >= abrupt_step {
            mandatory.insert(a.t_ms, a.hp);
            mandatory.insert(b.t_ms, b.hp);
        }
    }

    // Optional 10-second bucket extrema for ordinary runs.
    let mut buckets: BTreeMap<i64, Vec<&HpPoint>> = BTreeMap::new();
    for p in &deduped {
        buckets.entry(p.t_ms / BUCKET_MS).or_default().push(p);
    }
    for pts in buckets.values() {
        for cand in [
            pts.first().copied(),
            pts.last().copied(),
            pts.iter().min_by_key(|p| p.hp).copied(),
            pts.iter().max_by_key(|p| p.hp).copied(),
        ]
        .into_iter()
        .flatten()
        {
            if !mandatory.contains_key(&cand.t_ms) {
                optional.insert(cand.t_ms, cand.hp);
            }
        }
    }

    const MAX_OUT: usize = 240;
    let mut combined: BTreeMap<i64, i64> = BTreeMap::new();
    if mandatory.len() >= MAX_OUT {
        // Bound even pathological mandatory sets while always keeping global endpoints & death.
        let mand_vec: Vec<(i64, i64)> = mandatory.into_iter().collect();
        let step = (mand_vec.len() + MAX_OUT - 1) / MAX_OUT;
        let len = mand_vec.len();
        for (i, (t, hp)) in mand_vec.into_iter().enumerate() {
            if i == 0 || i == len - 1 || hp == 0 || i % step == 0 {
                combined.insert(t, hp);
            }
        }
    } else {
        combined.extend(mandatory);
        let remaining = MAX_OUT - combined.len();
        if optional.len() <= remaining {
            combined.extend(optional);
        } else if remaining > 0 {
            let opt_vec: Vec<(i64, i64)> = optional.into_iter().collect();
            let step = (opt_vec.len() + remaining - 1) / remaining;
            for (i, (t, hp)) in opt_vec.into_iter().enumerate() {
                if i % step == 0 && combined.len() < MAX_OUT {
                    combined.insert(t, hp);
                }
            }
        }
    }

    combined
        .into_iter()
        .map(|(t_ms, hp)| HpPoint { t_ms, hp })
        .collect()
}

/// Best-effort extraction stub for local `.wowsreplay` packet-stream timeline.
/// Returns `Ok(None)` cleanly when entity-def specs for the current build are unavailable so
/// Tier A battle-results upload is never blocked or degraded.
pub fn extract_timeline_from_file(path: &Path) -> Result<Option<CombatTimelineV1>, String> {
    if !path.exists() {
        return Ok(None);
    }
    // Full wows-toolkit entity-def packet decoding is gated on local game-build `.def` specs
    // (Phase 0 spike). Until build-matched specs are active on this client, gracefully emit None.
    Ok(None)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn compacts_five_minute_continuous_attrition_preserving_endpoints_and_buckets() {
        // 70,000 -> 10,000 HP continuously over 5 minutes (every 5s = 61 points)
        let raw: Vec<HpPoint> = (0..=60)
            .map(|i| HpPoint {
                t_ms: 240_000 + i * 5_000,
                hp: 70_000 - i * 1_000,
            })
            .collect();
        let intervals = vec![DecodeInterval {
            start_ms: 240_000,
            end_ms: 540_000,
        }];
        let compacted = compact_hp_curve(&raw, &intervals, 70_000);
        assert_eq!(compacted.first().unwrap().hp, 70_000);
        assert_eq!(compacted.last().unwrap().hp, 10_000);
        assert!(compacted.len() >= 30);
        assert!(compacted.len() <= 240);
    }

    #[test]
    fn preserves_sudden_drop_and_heal_boundaries() {
        let raw = vec![
            HpPoint { t_ms: 0, hp: 50_000 },
            HpPoint { t_ms: 60_000, hp: 50_000 },
            HpPoint { t_ms: 61_000, hp: 20_000 }, // sudden 60% drop
            HpPoint { t_ms: 75_000, hp: 32_000 }, // heal
            HpPoint { t_ms: 120_000, hp: 0 },     // death
        ];
        let intervals = vec![DecodeInterval { start_ms: 0, end_ms: 120_000 }];
        let compacted = compact_hp_curve(&raw, &intervals, 50_000);
        assert!(compacted.iter().any(|p| p.t_ms == 60_000 && p.hp == 50_000));
        assert!(compacted.iter().any(|p| p.t_ms == 61_000 && p.hp == 20_000));
        assert!(compacted.iter().any(|p| p.t_ms == 75_000 && p.hp == 32_000));
        assert!(compacted.iter().any(|p| p.t_ms == 120_000 && p.hp == 0));
    }
}
