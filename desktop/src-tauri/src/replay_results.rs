//! Extract the server's end-of-battle results JSON from a finished `.wowsreplay`.
//!
//! File layout: `magic | block_count | (len, bytes) * block_count | 8-byte stream header | packets`.
//! The packet stream is Blowfish-ECB encrypted with a previous-plaintext XOR chain, then
//! zlib-compressed. Each packet is `size: u32 | type: u32 | clock: f32 | payload[size]`.
//! The battle-results packet carries `len: u32 | JSON`; its type id moves between game
//! versions, so we find it by shape (length prefix + JSON object with `playersPublicInfo`)
//! instead of by id. Field names are resolved on the server per game build.

use blowfish::cipher::{generic_array::GenericArray, BlockDecrypt, KeyInit};
use blowfish::Blowfish;
use flate2::read::ZlibDecoder;
use serde::Serialize;
use std::fs::File;
use std::io::Read;
use std::path::Path;
use std::sync::{LazyLock, Mutex};

/// Serialize replay decompression/parsing so concurrent invocations never stack 256 MiB buffers.
static EXTRACT_BUFFER_LOCK: LazyLock<Mutex<()>> = LazyLock::new(|| Mutex::new(()));

const REPLAY_MAGIC: [u8; 4] = [0x12, 0x32, 0x34, 0x11];
const REPLAY_KEY: [u8; 16] = [
    0x29, 0xB7, 0xC9, 0x09, 0x38, 0x3F, 0x84, 0x88, 0xFA, 0x98, 0xEC, 0x4E, 0x13, 0x19, 0x79, 0xFB,
];
const MAX_REPLAY_BYTES: u64 = 256 * 1024 * 1024;
const MAX_DECOMPRESSED_BYTES: u64 = 64 * 1024 * 1024;
const MAX_RESULTS_BYTES: usize = 8 * 1024 * 1024;

#[derive(Debug, Clone, Serialize)]
pub struct ReplayBattleResults {
    /// e.g. "15,10,0,13533378" (last component is the build number).
    pub client_version: String,
    pub results: serde_json::Value,
}

fn read_u32(buf: &[u8], off: usize) -> Option<u32> {
    buf.get(off..off + 4)
        .map(|b| u32::from_le_bytes([b[0], b[1], b[2], b[3]]))
}

/// Client version and decrypted, inflated packet stream (empty when the replay has none yet).
fn packets_from_bytes(bytes: &[u8]) -> Result<(String, Vec<u8>), String> {
    if bytes.len() < 12 || bytes[0..4] != REPLAY_MAGIC {
        return Err("Invalid .wowsreplay magic header".to_string());
    }
    let block_count = read_u32(bytes, 4).ok_or("Replay header truncated")? as usize;
    if block_count == 0 || block_count > 16 {
        return Err("Replay block count out of range".to_string());
    }
    let mut off = 8usize;
    let mut client_version = String::new();
    for i in 0..block_count {
        let len = read_u32(bytes, off).ok_or("Replay block header truncated")? as usize;
        off += 4;
        let block = bytes.get(off..off + len).ok_or("Replay block truncated")?;
        if i == 0 {
            let meta: serde_json::Value = serde_json::from_slice(block)
                .map_err(|e| format!("Invalid replay metadata JSON: {e}"))?;
            client_version = meta
                .get("clientVersionFromExe")
                .or_else(|| meta.get("clientVersionFromXml"))
                .and_then(|v| v.as_str())
                .unwrap_or_default()
                .to_string();
        }
        off += len;
    }
    if client_version.is_empty() {
        return Err("Replay metadata has no client version".to_string());
    }

    // 8-byte stream header (sizes), then the encrypted body in whole 8-byte blocks.
    let body = bytes.get(off..).unwrap_or_default();
    let usable = body.len() - body.len() % 8;
    if usable < 16 {
        return Ok((client_version, Vec::new()));
    }
    let cipher: Blowfish =
        Blowfish::new_from_slice(&REPLAY_KEY).map_err(|e| format!("Blowfish key: {e}"))?;
    let mut plain = Vec::with_capacity(usable);
    let mut prev = [0u8; 8];
    // Skip the 8-byte stream header; each block is XORed with the previous plaintext block.
    for chunk in body[8..usable].chunks_exact(8) {
        let mut block = GenericArray::clone_from_slice(chunk);
        cipher.decrypt_block(&mut block);
        let mut out = [0u8; 8];
        for j in 0..8 {
            out[j] = block[j] ^ prev[j];
        }
        prev = out;
        plain.extend_from_slice(&out);
    }

    let mut packets = Vec::new();
    // A replay still being written ends mid-stream; keep whatever did inflate.
    let _ = ZlibDecoder::new(plain.as_slice()).take(MAX_DECOMPRESSED_BYTES).read_to_end(&mut packets);
    Ok((client_version, packets))
}

/// Parse the replay bytes. `Ok(None)` = valid replay without a results packet
/// (left before the battle ended, or the replay is still being written).
pub fn extract_from_bytes(bytes: &[u8]) -> Result<Option<ReplayBattleResults>, String> {
    let (client_version, packets) = packets_from_bytes(bytes)?;
    Ok(find_results_packet(&packets).map(|results| ReplayBattleResults { client_version, results }))
}

/// Scan the packet stream for the battle-results payload (newest wins).
pub fn find_results_packet(packets: &[u8]) -> Option<serde_json::Value> {
    let mut off = 0usize;
    let mut found = None;
    while off + 12 <= packets.len() {
        let size = read_u32(packets, off)? as usize;
        let start = off + 12;
        let end = start.checked_add(size)?;
        if end > packets.len() {
            break;
        }
        let payload = &packets[start..end];
        if size > 5
            && size - 4 <= MAX_RESULTS_BYTES
            && read_u32(payload, 0) == Some((size - 4) as u32)
            && payload[4] == b'{'
        {
            let json = &payload[4..];
            if json.windows(17).any(|w| w == b"playersPublicInfo") {
                if let Ok(v) = serde_json::from_slice::<serde_json::Value>(json) {
                    if v.get("playersPublicInfo").is_some_and(|p| p.is_object()) {
                        found = Some(v);
                    }
                }
            }
        }
        off = end;
    }
    found
}

pub enum ExtractError {
    SharingViolation(String),
    Other(String),
}

impl ExtractError {
    pub fn into_string(self) -> String {
        match self {
            ExtractError::SharingViolation(s) | ExtractError::Other(s) => s,
        }
    }
}

/// Decrypted packet stream of a finished replay, to run the live decoder on real battles.
#[cfg(test)]
pub fn packets_from_file(path: &Path) -> Result<Vec<u8>, String> {
    let _guard = EXTRACT_BUFFER_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let bytes = read_replay_file(path).map_err(ExtractError::into_string)?;
    packets_from_bytes(&bytes).map(|(_, packets)| packets)
}

pub fn extract_from_file_detailed(path: &Path) -> Result<Option<ReplayBattleResults>, ExtractError> {
    let _guard = EXTRACT_BUFFER_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let bytes = read_replay_file(path)?;
    extract_from_bytes(&bytes).map_err(ExtractError::Other)
}

fn read_replay_file(path: &Path) -> Result<Vec<u8>, ExtractError> {
    let file = File::open(path).map_err(|e| {
        if e.raw_os_error() == Some(32) {
            ExtractError::SharingViolation(format!("Replay file is locked by another process: {e}"))
        } else {
            ExtractError::Other(format!("Failed to open replay: {e}"))
        }
    })?;
    let len = file
        .metadata()
        .map_err(|e| ExtractError::Other(format!("Failed to stat replay: {e}")))?
        .len();
    if len > MAX_REPLAY_BYTES {
        return Err(ExtractError::Other(
            "Replay exceeds 256 MiB safety cap".to_string(),
        ));
    }
    let mut bytes = Vec::with_capacity(len as usize);
    file.take(MAX_REPLAY_BYTES)
        .read_to_end(&mut bytes)
        .map_err(|e| {
            if e.raw_os_error() == Some(32) {
                ExtractError::SharingViolation(format!(
                    "Replay file is locked by another process: {e}"
                ))
            } else {
                ExtractError::Other(format!("Failed to read replay: {e}"))
            }
        })?;
    Ok(bytes)
}

pub fn extract_from_file(path: &Path) -> Result<Option<ReplayBattleResults>, String> {
    extract_from_file_detailed(path).map_err(ExtractError::into_string)
}

#[cfg(test)]
mod tests {
    use super::*;
    use blowfish::cipher::BlockEncrypt;
    use flate2::write::ZlibEncoder;
    use flate2::Compression;
    use std::io::Write;

    fn packet(ptype: u32, payload: &[u8]) -> Vec<u8> {
        let mut p = Vec::new();
        p.extend_from_slice(&(payload.len() as u32).to_le_bytes());
        p.extend_from_slice(&ptype.to_le_bytes());
        p.extend_from_slice(&1.5f32.to_le_bytes());
        p.extend_from_slice(payload);
        p
    }

    /// Build a synthetic replay the same way the client does (inverse of `extract_from_bytes`).
    fn build_replay(packets: &[u8]) -> Vec<u8> {
        let mut z = ZlibEncoder::new(Vec::new(), Compression::default());
        z.write_all(packets).unwrap();
        let mut compressed = z.finish().unwrap();
        while compressed.len() % 8 != 0 {
            compressed.push(0);
        }
        let cipher: Blowfish = Blowfish::new_from_slice(&REPLAY_KEY).unwrap();
        let mut enc = Vec::new();
        let mut prev = [0u8; 8];
        for chunk in compressed.chunks_exact(8) {
            let mut x = [0u8; 8];
            for j in 0..8 {
                x[j] = chunk[j] ^ prev[j];
            }
            prev.copy_from_slice(chunk);
            let mut block = GenericArray::clone_from_slice(&x);
            cipher.encrypt_block(&mut block);
            enc.extend_from_slice(&block);
        }
        let meta = br#"{"clientVersionFromExe":"15,10,0,13533378","vehicles":[]}"#;
        let mut out = Vec::new();
        out.extend_from_slice(&REPLAY_MAGIC);
        out.extend_from_slice(&2u32.to_le_bytes());
        out.extend_from_slice(&(meta.len() as u32).to_le_bytes());
        out.extend_from_slice(meta);
        out.extend_from_slice(&0u32.to_le_bytes());
        out.extend_from_slice(&[0u8; 8]); // stream sizes header
        out.extend_from_slice(&enc);
        out
    }

    #[test]
    fn extracts_results_packet_from_encrypted_stream() {
        let results = br#"{"arenaUniqueID":1,"accountDBID":7,"commonList":[],"playersPublicInfo":{"7":[7,"Me"]}}"#;
        let mut payload = (results.len() as u32).to_le_bytes().to_vec();
        payload.extend_from_slice(results);
        let mut stream = packet(0x08, &[1, 2, 3, 4, 5, 6]);
        stream.extend(packet(0x22, &payload));
        stream.extend(packet(0x24, &[9; 20]));

        let replay = build_replay(&stream);
        let out = extract_from_bytes(&replay)
            .unwrap()
            .expect("results packet");
        assert_eq!(out.client_version, "15,10,0,13533378");
        assert_eq!(out.results["playersPublicInfo"]["7"][1], "Me");
    }

    #[test]
    fn returns_none_without_results_packet() {
        let stream = packet(0x08, &[1, 2, 3, 4]);
        let replay = build_replay(&stream);
        assert!(extract_from_bytes(&replay).unwrap().is_none());
    }

    #[test]
    fn rejects_bad_magic() {
        assert!(extract_from_bytes(&[0u8; 32]).is_err());
    }

    /// Real replay check, run with `WOWS_REPLAY_SAMPLE=/path/x.wowsreplay cargo test -- --ignored`.
    #[test]
    #[ignore]
    fn parses_real_replay_sample() {
        let path = std::env::var("WOWS_REPLAY_SAMPLE").expect("WOWS_REPLAY_SAMPLE");
        let out = extract_from_file(Path::new(&path))
            .unwrap()
            .expect("results packet");
        assert!(out.results["playersPublicInfo"].as_object().unwrap().len() >= 2);
        println!(
            "{} players, version {}",
            out.results["playersPublicInfo"].as_object().unwrap().len(),
            out.client_version
        );
    }
}
