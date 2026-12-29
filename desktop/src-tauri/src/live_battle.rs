//! State of the battle in progress, read from the packet stream the game writes to disk.
//!
//! While a battle runs, the game appends bare packets to `temp.wowsreplay`
//! (`size: u32 | type: u32 | clock: f32 | payload`), next to `tempArenaInfo.json`. This module tails
//! that file. It never touches the game process, and only knows what the client was sent: ships the
//! player has not seen keep their last known health.
//!
//! Method and property numbers change between game builds, so nothing here is hardcoded: each event
//! is recognised by its shape and checked against the roster.

use crate::pickle_lite::{self, Value};
use serde::Serialize;
use std::collections::{HashMap, HashSet};
use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};

const PACKET_PROPERTY: u32 = 0x07;
const PACKET_METHOD: u32 = 0x08;
const MAX_PACKET_BYTES: usize = 8 * 1024 * 1024;
/// Per poll, so catching up after a late start cannot block or use much memory.
const MAX_READ_PER_POLL: u64 = 32 * 1024 * 1024;
/// Damage statistic categories in the own-ship damage report.
const DAMAGE_DEALT: i64 = 0;
const DAMAGE_SPOTTED: i64 = 2;
const DAMAGE_POTENTIAL: i64 = 3;

/// One line of `tempArenaInfo.json`: 0 = self, 1 = ally, 2 = enemy.
#[derive(Debug, Clone, PartialEq)]
pub struct ArenaVehicle {
    pub name: String,
    pub ship_id: i64,
    pub relation: i64,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct LivePlayer {
    pub name: String,
    pub ship_id: i64,
    pub relation: i64,
    pub alive: bool,
    /// Last known health; equals `max_hp` until the client reports a change.
    pub hp: Option<f64>,
    pub max_hp: Option<f64>,
    pub died_at: Option<f32>,
    pub killed_by: Option<String>,
    /// Shared by players of one division.
    pub division: Option<i64>,
}

#[derive(Debug, Clone, Serialize, PartialEq, Default)]
pub struct OwnDamage {
    pub dealt: f64,
    pub spotted: f64,
    pub potential: f64,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct LiveBattle {
    /// Seconds on the stream clock, which starts while the battle is loading.
    pub clock: f32,
    pub players: Vec<LivePlayer>,
    pub own: OwnDamage,
}

struct Ship {
    vehicle: ArenaVehicle,
    max_hp: Option<f64>,
    division: Option<i64>,
}

/// A method that may report sinkings, and how often a call did not fit that idea.
#[derive(Default)]
struct SinkingMethod {
    /// (clock, victim, killer), one per victim.
    seen: Vec<(f32, i64, i64)>,
    misfits: usize,
}

impl SinkingMethod {
    /// One stray or repeated call must not erase confirmed sinkings, but a method that keeps
    /// misfitting reports something else.
    fn plausible(&self) -> bool {
        self.misfits <= (self.seen.len() / 2).max(1)
    }
}

/// Everything learned from the packets of one battle.
#[derive(Default)]
pub struct BattleState {
    arena: Vec<ArenaVehicle>,
    clock: f32,
    ships: HashMap<i64, Ship>,
    /// Roster entries whose name is not in `tempArenaInfo.json`. Not shown, but real participants.
    strangers: HashSet<i64>,
    /// Roster rows until the entity id column is known: (vehicle if named, integer columns).
    pending_roster: Vec<(Option<ArenaVehicle>, HashMap<i64, i64>)>,
    /// Entities that sent a 4-byte property, to find the entity id column.
    property_entities: HashSet<i64>,
    /// (property, entity) -> (first, latest) value.
    health: HashMap<(u32, i64), (f64, f64)>,
    not_health: HashSet<u32>,
    /// 12-byte methods that look like a sinking.
    sinkings: HashMap<u32, SinkingMethod>,
    damage: HashMap<(i64, i64), f64>,
}

fn u32_at(b: &[u8], at: usize) -> Option<u32> {
    b.get(at..at + 4).map(|x| u32::from_le_bytes([x[0], x[1], x[2], x[3]]))
}

impl BattleState {
    pub fn new(arena: Vec<ArenaVehicle>) -> Self {
        Self { arena, ..Self::default() }
    }

    /// Consume whole packets from the start of `buf`; returns the bytes used.
    pub fn feed(&mut self, buf: &[u8]) -> Result<usize, String> {
        let mut at = 0;
        while let (Some(size), Some(kind), Some(clock)) = (u32_at(buf, at), u32_at(buf, at + 4), u32_at(buf, at + 8)) {
            let size = size as usize;
            let clock = f32::from_bits(clock);
            if size > MAX_PACKET_BYTES || !clock.is_finite() || !(-3600.0..=36_000.0).contains(&clock) {
                return Err("not a packet stream".to_string());
            }
            let Some(payload) = buf.get(at + 12..at + 12 + size) else { break };
            self.clock = self.clock.max(clock);
            self.packet(kind, clock, payload);
            at += 12 + size;
        }
        Ok(at)
    }

    fn packet(&mut self, kind: u32, clock: f32, payload: &[u8]) {
        if kind != PACKET_PROPERTY && kind != PACKET_METHOD {
            return;
        }
        let (Some(entity), Some(number), Some(len)) = (u32_at(payload, 0), u32_at(payload, 4), u32_at(payload, 8)) else {
            return;
        };
        let Some(data) = payload.get(12..12usize.saturating_add(len as usize)) else { return };
        let entity = entity as i64;
        if kind == PACKET_PROPERTY {
            if data.len() == 4 {
                self.property(entity, number, f32::from_le_bytes([data[0], data[1], data[2], data[3]]) as f64);
            }
        } else if data.len() == 12 {
            self.maybe_sinking(clock, number, data);
        } else if data.len() > 2000 && self.ships.is_empty() && self.pending_roster.is_empty() {
            self.maybe_roster(data);
        } else if data.len() > 8 {
            self.maybe_damage(data);
        }
    }

    fn property(&mut self, entity: i64, number: u32, value: f64) {
        if self.ships.is_empty() {
            self.property_entities.insert(entity);
            self.resolve_roster();
        }
        if self.not_health.contains(&number) {
            return;
        }
        if !value.is_finite() || !(0.0..=1_000_000.0).contains(&value) || (value > 0.0 && value < 1e-3) {
            self.not_health.insert(number);
            self.health.retain(|(n, _), _| *n != number);
            return;
        }
        self.health.entry((number, entity)).and_modify(|v| v.1 = value).or_insert((value, value));
    }

    /// The arena roster: a pickled list with one row of `(column, value)` pairs per player.
    fn maybe_roster(&mut self, data: &[u8]) {
        let by_name: HashMap<&str, &ArenaVehicle> = self.arena.iter().map(|v| (v.name.as_str(), v)).collect();
        let mut rows = Vec::new();
        let mut at = 0;
        while let Some(start) = data.get(at..).and_then(|d| d.windows(3).position(|w| w == b"\x80\x02]")) {
            at += start;
            let Some((list, used)) = pickle_lite::read(&data[at..]) else {
                at += 3;
                continue;
            };
            at += used;
            for row in list.as_seq().unwrap_or_default() {
                let columns: Vec<(i64, &Value)> = row
                    .as_seq()
                    .unwrap_or_default()
                    .iter()
                    .filter_map(|pair| match pair.as_seq()? {
                        [k, v] => Some((k.as_int()?, v)),
                        _ => None,
                    })
                    .collect();
                let vehicle = columns.iter().find_map(|(_, v)| {
                    let found = by_name.get(v.as_str()?)?;
                    // The ship must match too, so a clan tag equal to someone's name cannot confuse rows.
                    columns.iter().any(|(_, v)| v.as_int() == Some(found.ship_id)).then_some(*found)
                });
                let ints: HashMap<i64, i64> = columns.iter().filter_map(|(k, v)| Some((*k, v.as_int()?))).collect();
                // Rows of other lists in this packet are short; a player has many columns.
                if vehicle.is_some() || ints.len() >= 5 {
                    rows.push((vehicle.cloned(), ints));
                }
            }
        }
        let named = rows.iter().filter(|(v, _)| v.is_some()).count();
        if named >= 2 && named * 4 >= self.arena.len() * 3 {
            self.pending_roster = rows;
            self.resolve_roster();
        }
    }

    /// Find which roster column holds the entity id: distinct everywhere, and seen in the stream.
    fn resolve_roster(&mut self) {
        let Some((_, first)) = self.pending_roster.first() else { return };
        let rows = &self.pending_roster;
        let column = |k: i64| rows.iter().map(move |(_, c)| c.get(&k).copied()).collect::<Option<Vec<i64>>>();
        let mut best: Option<(usize, i64)> = None;
        for key in first.keys().copied() {
            let Some(values) = column(key) else { continue };
            if values.iter().collect::<HashSet<_>>().len() != values.len() {
                continue;
            }
            let seen = values.iter().filter(|v| self.property_entities.contains(v)).count();
            if seen >= 2 && best.is_none_or(|(n, k)| (seen, -key) > (n, -k)) {
                best = Some((seen, key));
            }
        }
        let Some((_, id_column)) = best else { return };

        let is_max_hp = |values: &[i64]| {
            values.iter().all(|v| (1_000..=300_000).contains(v) && v % 25 == 0)
        };
        let is_division = |values: &[i64]| {
            let mut groups: HashMap<i64, Vec<i64>> = HashMap::new();
            for ((vehicle, _), v) in rows.iter().zip(values).filter(|(_, v)| **v != 0) {
                // A stranger's side is unknown, so it cannot contradict the others (0 = any).
                groups.entry(*v).or_default().push(vehicle.as_ref().map_or(0, |v| v.relation.max(1)));
            }
            !groups.is_empty()
                && groups.iter().all(|(v, sides)| *v > 1000 && (2..=3).contains(&sides.len()) && !(sides.contains(&1) && sides.contains(&2)))
        };
        let mut keys: Vec<i64> = first.keys().copied().filter(|k| *k != id_column).collect();
        keys.sort_unstable();
        let find = |test: &dyn Fn(&[i64]) -> bool| keys.iter().copied().find(|k| column(*k).is_some_and(|v| test(&v)));
        let (hp_column, division_column) = (find(&is_max_hp), find(&is_division));

        self.strangers = rows.iter().filter(|(v, _)| v.is_none()).map(|(_, c)| c[&id_column]).collect();
        self.ships = rows
            .iter()
            .filter_map(|(vehicle, c)| Some((vehicle.as_ref()?, c)))
            .map(|(vehicle, c)| {
                let ship = Ship {
                    vehicle: vehicle.clone(),
                    max_hp: hp_column.map(|k| c[&k] as f64),
                    division: division_column.map(|k| c[&k]).filter(|d| *d != 0),
                };
                (c[&id_column], ship)
            })
            .collect();
        self.pending_roster.clear();
        self.property_entities.clear();
    }

    fn maybe_sinking(&mut self, clock: f32, number: u32, data: &[u8]) {
        if self.ships.is_empty() {
            return;
        }
        let (Some(victim), Some(killer), Some(cause)) = (u32_at(data, 0), u32_at(data, 4), u32_at(data, 8)) else {
            return;
        };
        let (victim, killer) = (victim as i64, killer as i64);
        let participant = |id: &i64| self.ships.contains_key(id) || self.strangers.contains(id);
        let fits = participant(&victim) && (killer == 0 || participant(&killer)) && cause < 256;
        let method = self.sinkings.entry(number).or_default();
        if !fits || method.seen.iter().any(|(_, v, _)| *v == victim) {
            method.misfits += 1;
        } else {
            method.seen.push((clock, victim, killer));
        }
    }

    /// Own-ship damage report: pickled `{(weapon, category): [hits, damage]}` with running totals.
    fn maybe_damage(&mut self, data: &[u8]) {
        let Some(start) = data.iter().take(8).position(|b| *b == 0x80) else { return };
        let Some((value, _)) = pickle_lite::read(&data[start..]) else { return };
        let Some(dict) = value.as_dict().filter(|d| !d.is_empty()) else { return };
        let parsed: Option<Vec<((i64, i64), f64)>> = dict
            .iter()
            .map(|(k, v)| match (k.as_seq()?, v.as_seq()?) {
                ([weapon, category], [count, damage]) => {
                    count.as_int()?;
                    let damage = damage.as_f64().filter(|d| d.is_finite() && *d >= 0.0)?;
                    Some(((weapon.as_int()?, category.as_int()?), damage))
                }
                _ => None,
            })
            .collect();
        for (key, damage) in parsed.unwrap_or_default() {
            let total = self.damage.entry(key).or_default();
            *total = total.max(damage);
        }
    }

    /// Health starts near the ship's maximum; other properties of the same shape do not.
    fn health_property(&self) -> Option<u32> {
        let mut scores: HashMap<u32, (f64, usize)> = HashMap::new();
        for ((number, entity), (first, _)) in &self.health {
            let Some(max) = self.ships.get(entity).and_then(|s| s.max_hp) else { continue };
            let ratio = first / max;
            let entry = scores.entry(*number).or_default();
            entry.0 += if ratio <= 1.05 { ratio } else { -1.0 };
            entry.1 += 1;
        }
        scores
            .into_iter()
            .map(|(number, (sum, n))| (number, sum / n as f64, n))
            .filter(|(_, mean, _)| *mean >= 0.6)
            .max_by(|a, b| (a.1, a.2, -(a.0 as i64)).partial_cmp(&(b.1, b.2, -(b.0 as i64))).unwrap_or(std::cmp::Ordering::Equal))
            .map(|(number, ..)| number)
    }

    /// None until the roster has arrived.
    pub fn snapshot(&self) -> Option<LiveBattle> {
        if self.ships.is_empty() {
            return None;
        }
        let health = self.health_property();
        // Several methods can fit before the first few sinkings; the real one has the most.
        let sunk: HashMap<i64, (f32, i64)> = self
            .sinkings
            .iter()
            .filter(|(_, method)| method.plausible())
            .max_by_key(|(number, method)| (method.seen.len(), std::cmp::Reverse((method.misfits, **number))))
            .map(|(_, method)| method.seen.iter().map(|(t, victim, killer)| (*victim, (*t, *killer))).collect())
            .unwrap_or_default();
        let mut players: Vec<LivePlayer> = self
            .ships
            .iter()
            .map(|(id, ship)| {
                let died = sunk.get(id).copied();
                let latest = health.and_then(|h| self.health.get(&(h, *id))).map(|v| v.1);
                LivePlayer {
                    name: ship.vehicle.name.clone(),
                    ship_id: ship.vehicle.ship_id,
                    relation: ship.vehicle.relation,
                    alive: died.is_none(),
                    hp: if died.is_some() { Some(0.0) } else { latest.or(ship.max_hp) },
                    max_hp: ship.max_hp,
                    died_at: died.map(|d| d.0),
                    killed_by: died.and_then(|d| self.ships.get(&d.1)).map(|s| s.vehicle.name.clone()),
                    division: ship.division,
                }
            })
            .collect();
        players.sort_by(|a, b| (a.relation, &a.name).cmp(&(b.relation, &b.name)));
        let sum = |category: i64| self.damage.iter().filter(|((_, c), _)| *c == category).map(|(_, d)| d).sum();
        Some(LiveBattle {
            clock: self.clock,
            players,
            own: OwnDamage { dealt: sum(DAMAGE_DEALT), spotted: sum(DAMAGE_SPOTTED), potential: sum(DAMAGE_POTENTIAL) },
        })
    }
}

/// Follows one growing stream file between polls.
#[derive(Default)]
pub struct LiveTail {
    path: PathBuf,
    offset: u64,
    rest: Vec<u8>,
    arena: Vec<ArenaVehicle>,
    state: BattleState,
    broken: bool,
}

impl LiveTail {
    /// Read what was appended since the last call. A new battle (other roster, other file, or a
    /// file that shrank) starts over.
    pub fn poll(&mut self, stream: &Path, arena: Vec<ArenaVehicle>) -> Result<Option<LiveBattle>, String> {
        let mut file = match File::open(stream) {
            Ok(f) => f,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
            Err(e) => return Err(format!("Failed to open the live stream: {e}")),
        };
        let len = file.metadata().map_err(|e| format!("Failed to stat the live stream: {e}"))?.len();
        if self.path != stream || self.arena != arena || len < self.offset {
            *self = Self { path: stream.to_path_buf(), state: BattleState::new(arena.clone()), arena, ..Self::default() };
        }
        if self.broken {
            return Ok(None);
        }
        file.seek(SeekFrom::Start(self.offset)).map_err(|e| format!("Failed to seek the live stream: {e}"))?;
        let read = file
            .take(MAX_READ_PER_POLL)
            .read_to_end(&mut self.rest)
            .map_err(|e| format!("Failed to read the live stream: {e}"))?;
        self.offset += read as u64;
        match self.state.feed(&self.rest) {
            Ok(used) => {
                self.rest.drain(..used);
                Ok(self.state.snapshot())
            }
            Err(_) => {
                // Not the format we know: stay quiet for this battle instead of guessing.
                self.broken = true;
                self.rest = Vec::new();
                Ok(None)
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    fn packet(kind: u32, clock: f32, payload: &[u8]) -> Vec<u8> {
        let mut p = (payload.len() as u32).to_le_bytes().to_vec();
        p.extend(kind.to_le_bytes());
        p.extend(clock.to_le_bytes());
        p.extend(payload);
        p
    }

    fn call(kind: u32, clock: f32, entity: u32, number: u32, data: &[u8]) -> Vec<u8> {
        let mut p = entity.to_le_bytes().to_vec();
        p.extend(number.to_le_bytes());
        p.extend((data.len() as u32).to_le_bytes());
        p.extend(data);
        packet(kind, clock, &p)
    }

    fn property(clock: f32, entity: u32, number: u32, value: f32) -> Vec<u8> {
        call(PACKET_PROPERTY, clock, entity, number, &value.to_le_bytes())
    }

    fn sinking(clock: f32, number: u32, victim: u32, killer: u32) -> Vec<u8> {
        let data: Vec<u8> = [victim, killer, 17].iter().flat_map(|v| v.to_le_bytes()).collect();
        call(PACKET_METHOD, clock, 1, number, &data)
    }

    fn int(v: i64) -> Vec<u8> {
        format!("I{v}\n").into_bytes()
    }

    fn text(v: &str) -> Vec<u8> {
        let mut out = vec![b'X'];
        out.extend((v.len() as u32).to_le_bytes());
        out.extend(v.as_bytes());
        out
    }

    const SHIPS: u32 = 8;
    fn entity(i: u32) -> u32 {
        5000 + i * 2
    }

    fn arena() -> Vec<ArenaVehicle> {
        (0..SHIPS)
            .map(|i| ArenaVehicle {
                name: format!("P{i}"),
                ship_id: 4_000_000_000 + i as i64,
                relation: if i == 0 { 0 } else if i < 4 { 1 } else { 2 },
            })
            .collect()
    }

    /// Rows of (column, value), padded so the packet is as large as a real roster.
    fn roster() -> Vec<u8> {
        let mut data = b"head\x80\x02](".to_vec();
        for (i, v) in arena().iter().enumerate() {
            let i = i as u32;
            data.extend(b"](");
            let mut column = |k: i64, value: Vec<u8>| {
                data.extend(int(k));
                data.extend(value);
                data.push(0x86);
            };
            column(0, int(900_000 + i as i64)); // account id: distinct, but never an entity
            column(2, int(entity(i) as i64));
            column(5, int(if (1..=2).contains(&i) { 77_001 } else { 0 }));
            column(7, int(40_000 + 2_500 * (i as i64 % 3)));
            column(8, text(&v.name));
            column(9, int(v.ship_id));
            column(10, text(&"x".repeat(200)));
            data.push(b'e');
        }
        data.extend(b"e.");
        call(PACKET_METHOD, 0.0, 1, 154, &data)
    }

    fn started() -> Vec<u8> {
        let mut s = packet(0x16, 0.0, b"version");
        s.extend(roster());
        for i in 0..3 {
            s.extend(property(30.0, entity(i), 28, 39_000.0)); // health
            s.extend(property(30.0, entity(i), 29, 900.0)); // healable damage
        }
        s
    }

    fn find<'a>(b: &'a LiveBattle, name: &str) -> &'a LivePlayer {
        b.players.iter().find(|p| p.name == name).unwrap()
    }

    #[test]
    fn reads_roster_health_divisions_and_sinkings() {
        let mut stream = started();
        stream.extend(property(100.0, entity(1), 28, 12_345.0));
        stream.extend(sinking(120.0, 83, entity(5), entity(0)));
        // Same shape but not ships: must not win over the real sinkings.
        stream.extend(call(PACKET_METHOD, 121.0, 1, 84, &[9; 12]));
        let mut state = BattleState::new(arena());
        assert_eq!(state.feed(&stream).unwrap(), stream.len());
        let battle = state.snapshot().unwrap();
        assert_eq!(battle.players.len(), SHIPS as usize);
        assert_eq!(find(&battle, "P1").hp, Some(12_345.0));
        assert_eq!(find(&battle, "P7").hp, find(&battle, "P7").max_hp); // never seen: assumed full
        assert_eq!(find(&battle, "P1").max_hp, Some(42_500.0));
        let sunk = find(&battle, "P5");
        assert_eq!((sunk.alive, sunk.hp, sunk.died_at), (false, Some(0.0), Some(120.0)));
        assert_eq!(sunk.killed_by.as_deref(), Some("P0"));
        assert_eq!(find(&battle, "P1").division, Some(77_001));
        assert_eq!(find(&battle, "P2").division, Some(77_001));
        assert_eq!(find(&battle, "P3").division, None);
    }

    #[test]
    fn a_player_with_another_name_does_not_erase_sinkings() {
        let mut arena = arena();
        arena[6].name = "renamed".to_string(); // P6 is in the stream roster only
        let mut stream = started();
        stream.extend(sinking(100.0, 83, entity(5), entity(0)));
        stream.extend(sinking(110.0, 83, entity(6), entity(0))); // victim we cannot name
        stream.extend(sinking(120.0, 83, entity(1), entity(6))); // killer we cannot name
        stream.extend(sinking(130.0, 83, entity(5), entity(0))); // repeated
        let mut state = BattleState::new(arena);
        state.feed(&stream).unwrap();
        let battle = state.snapshot().unwrap();
        assert_eq!(battle.players.len(), SHIPS as usize - 1);
        assert_eq!((find(&battle, "P5").alive, find(&battle, "P5").died_at), (false, Some(100.0)));
        assert_eq!((find(&battle, "P1").alive, find(&battle, "P1").killed_by.clone()), (false, None));
        assert!(find(&battle, "P7").alive);
    }

    #[test]
    fn a_repeated_first_sinking_still_counts() {
        let mut stream = started();
        stream.extend(sinking(100.0, 83, entity(5), entity(0)));
        stream.extend(sinking(100.0, 83, entity(5), entity(0)));
        let mut state = BattleState::new(arena());
        state.feed(&stream).unwrap();
        assert!(!find(&state.snapshot().unwrap(), "P5").alive);
    }

    #[test]
    fn own_damage_keeps_running_totals() {
        let report = |damage: i64| {
            let mut d = 1.0f32.to_le_bytes().to_vec();
            d.extend(b"\x80\x02}(K\x01K\x00\x86]("); // {(1, 0): [3, damage],
            d.extend(b"K\x03");
            d.extend(int(damage));
            d.extend(b"eK\x02K\x02\x86](K\x01K\x32eu."); // (2, 2): [1, 50]}
            call(PACKET_METHOD, 60.0, 1, 164, &d)
        };
        let mut stream = started();
        stream.extend(report(5_000));
        stream.extend(report(9_000));
        let mut state = BattleState::new(arena());
        state.feed(&stream).unwrap();
        assert_eq!(state.snapshot().unwrap().own, OwnDamage { dealt: 9_000.0, spotted: 50.0, potential: 0.0 });
    }

    #[test]
    fn no_roster_means_no_snapshot_and_garbage_is_refused() {
        let mut state = BattleState::new(arena());
        state.feed(&property(1.0, 5, 28, 10.0)).unwrap();
        assert!(state.snapshot().is_none());
        assert!(BattleState::new(arena()).feed(&[0xff; 64]).is_err());
    }

    #[test]
    fn tail_follows_a_growing_file_and_restarts_for_a_new_battle() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("temp.wowsreplay");
        let mut tail = LiveTail::default();
        assert_eq!(tail.poll(&path, arena()).unwrap(), None);

        let mut stream = started();
        stream.extend(sinking(90.0, 83, entity(4), entity(0)));
        let mut file = File::create(&path).unwrap();
        let mut last = None;
        for piece in stream.chunks(700) {
            file.write_all(piece).unwrap(); // packets are cut anywhere
            last = tail.poll(&path, arena()).unwrap();
        }
        assert!(!find(&last.unwrap(), "P4").alive);

        // Next battle: the file starts again and is shorter.
        std::fs::write(&path, started()).unwrap();
        assert!(find(&tail.poll(&path, arena()).unwrap().unwrap(), "P4").alive);

        // Unknown format: quiet, and it stays quiet.
        std::fs::write(&path, [0xff; 40]).unwrap();
        assert_eq!(tail.poll(&path, arena()).unwrap(), None);
        assert_eq!(tail.poll(&path, arena()).unwrap(), None);
    }

    /// Real battle check: `WOWS_REPLAY_SAMPLE=/path/x.wowsreplay cargo test -- --ignored`.
    #[test]
    #[ignore]
    fn follows_a_real_battle_to_its_results() {
        let path = std::env::var("WOWS_REPLAY_SAMPLE").expect("WOWS_REPLAY_SAMPLE");
        let path = Path::new(&path);
        let header = crate::wows::read_replay_header_file(path).unwrap();
        let arena: Vec<ArenaVehicle> = header
            .vehicles
            .iter()
            .map(|v| ArenaVehicle { name: v.name.clone(), ship_id: v.ship_id as i64, relation: v.relation as i64 })
            .collect();
        let packets = crate::replay_results::packets_from_file(path).unwrap();
        let mut state = BattleState::new(arena.clone());
        let mut used = 0;
        for end in (0..packets.len()).step_by(50_021).chain([packets.len()]) {
            used += state.feed(&packets[used..end]).unwrap();
        }
        let battle = state.snapshot().expect("roster");
        assert_eq!(battle.players.len(), arena.len());
        assert!(battle.players.iter().all(|p| p.max_hp.is_some_and(|m| p.hp.unwrap() <= m * 1.001)));
        assert!(battle.players.iter().any(|p| !p.alive));
        assert!(battle.own.dealt > 0.0);
    }
}
