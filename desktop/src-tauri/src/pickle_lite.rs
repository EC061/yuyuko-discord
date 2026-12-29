//! Minimal reader for the Python pickles the game puts in its packet stream.
//!
//! It only builds plain data. Class instances become `Opaque` and nothing is ever looked up or
//! called, so hostile input can at worst fail to parse. Depth and size are bounded.

use std::rc::Rc;

#[derive(Debug, Clone, PartialEq)]
pub enum Value {
    None,
    Bool(bool),
    Int(i64),
    Float(f64),
    Str(Rc<str>),
    /// Lists and tuples.
    Seq(Rc<Vec<Value>>),
    Dict(Rc<Vec<(Value, Value)>>),
    Opaque,
}

impl Value {
    pub fn as_int(&self) -> Option<i64> {
        if let Value::Int(v) = self { Some(*v) } else { None }
    }
    pub fn as_f64(&self) -> Option<f64> {
        match self {
            Value::Int(v) => Some(*v as f64),
            Value::Float(v) => Some(*v),
            _ => None,
        }
    }
    pub fn as_str(&self) -> Option<&str> {
        if let Value::Str(v) = self { Some(v) } else { None }
    }
    pub fn as_seq(&self) -> Option<&[Value]> {
        if let Value::Seq(v) = self { Some(v) } else { None }
    }
    pub fn as_dict(&self) -> Option<&[(Value, Value)]> {
        if let Value::Dict(v) = self { Some(v) } else { None }
    }
}

const MAX_STACK: usize = 200_000;

struct Reader<'a> {
    buf: &'a [u8],
    pos: usize,
}

impl<'a> Reader<'a> {
    fn take(&mut self, n: usize) -> Option<&'a [u8]> {
        let out = self.buf.get(self.pos..self.pos.checked_add(n)?)?;
        self.pos += n;
        Some(out)
    }
    fn u8(&mut self) -> Option<u8> {
        self.take(1).map(|b| b[0])
    }
    fn u16(&mut self) -> Option<usize> {
        self.take(2).map(|b| u16::from_le_bytes([b[0], b[1]]) as usize)
    }
    fn u32(&mut self) -> Option<usize> {
        self.take(4).map(|b| u32::from_le_bytes([b[0], b[1], b[2], b[3]]) as usize)
    }
    fn line(&mut self) -> Option<&'a [u8]> {
        let len = self.buf.get(self.pos..)?.iter().position(|b| *b == b'\n')?;
        let line = self.take(len)?;
        self.pos += 1;
        Some(line)
    }
    fn text(&mut self, n: usize) -> Option<Value> {
        self.take(n).map(|b| Value::Str(String::from_utf8_lossy(b).into()))
    }
}

/// Containers stay mutable on the stack (pickle appends to them after creation) until read out.
#[derive(Clone)]
enum Slot {
    Mark,
    Done(Value),
    List(usize),
    Dict(usize),
}

/// Read one pickle from the start of `buf`; returns the value and the bytes used.
pub fn read(buf: &[u8]) -> Option<(Value, usize)> {
    let mut r = Reader { buf, pos: 0 };
    let mut stack: Vec<Slot> = Vec::new();
    let mut memo: Vec<Option<Slot>> = Vec::new();
    let mut lists: Vec<Vec<Slot>> = Vec::new();
    let mut dicts: Vec<Vec<(Slot, Slot)>> = Vec::new();

    fn to_mark(stack: &mut Vec<Slot>) -> Option<Vec<Slot>> {
        let at = stack.iter().rposition(|s| matches!(s, Slot::Mark))?;
        let items = stack.split_off(at + 1);
        stack.pop();
        Some(items)
    }
    fn put(memo: &mut Vec<Option<Slot>>, at: usize, slot: Slot) -> Option<()> {
        if at >= MAX_STACK {
            return None;
        }
        if memo.len() <= at {
            memo.resize(at + 1, None);
        }
        memo[at] = Some(slot);
        Some(())
    }

    loop {
        if stack.len() > MAX_STACK {
            return None;
        }
        match r.u8()? {
            0x80 => {
                r.u8()?;
            }
            b'.' => {
                let top = stack.pop()?;
                let mut finisher = Finisher {
                    lists: &lists,
                    dicts: &dicts,
                    done_lists: vec![Progress::Todo; lists.len()],
                    done_dicts: vec![Progress::Todo; dicts.len()],
                };
                return Some((finisher.value(&top, 0)?, r.pos));
            }
            b'(' => stack.push(Slot::Mark),
            b'0' => {
                stack.pop()?;
            }
            b'N' => stack.push(Slot::Done(Value::None)),
            0x88 => stack.push(Slot::Done(Value::Bool(true))),
            0x89 => stack.push(Slot::Done(Value::Bool(false))),
            b'J' => {
                let v = r.u32()? as u32 as i32;
                stack.push(Slot::Done(Value::Int(v as i64)));
            }
            b'K' => {
                let v = r.u8()?;
                stack.push(Slot::Done(Value::Int(v as i64)));
            }
            b'M' => {
                let v = r.u16()?;
                stack.push(Slot::Done(Value::Int(v as i64)));
            }
            // Text integers; "00" and "01" are protocol 0 booleans.
            op @ (b'I' | b'L') => {
                let line = std::str::from_utf8(r.line()?).ok()?;
                let value = match line {
                    "00" if op == b'I' => Value::Bool(false),
                    "01" if op == b'I' => Value::Bool(true),
                    _ => Value::Int(line.trim_end_matches('L').parse().ok()?),
                };
                stack.push(Slot::Done(value));
            }
            0x8a => {
                let n = r.u8()? as usize;
                let bytes = r.take(n)?;
                let value = if n > 8 {
                    Value::Opaque
                } else {
                    let negative = bytes.last().is_some_and(|b| b & 0x80 != 0);
                    let mut full = [if negative { 0xff } else { 0 }; 8];
                    full[..n].copy_from_slice(bytes);
                    Value::Int(i64::from_le_bytes(full))
                };
                stack.push(Slot::Done(value));
            }
            b'G' => {
                let b: [u8; 8] = r.take(8)?.try_into().ok()?;
                stack.push(Slot::Done(Value::Float(f64::from_be_bytes(b))));
            }
            b'U' => {
                let n = r.u8()? as usize;
                stack.push(Slot::Done(r.text(n)?));
            }
            b'T' | b'X' => {
                let n = r.u32()?;
                stack.push(Slot::Done(r.text(n)?));
            }
            b']' => {
                lists.push(Vec::new());
                stack.push(Slot::List(lists.len() - 1));
            }
            b'}' => {
                dicts.push(Vec::new());
                stack.push(Slot::Dict(dicts.len() - 1));
            }
            b')' => {
                lists.push(Vec::new());
                stack.push(Slot::List(lists.len() - 1));
            }
            b't' => {
                let items = to_mark(&mut stack)?;
                lists.push(items);
                stack.push(Slot::List(lists.len() - 1));
            }
            op @ 0x85..=0x87 => {
                let n = (op - 0x84) as usize;
                let at = stack.len().checked_sub(n)?;
                lists.push(stack.split_off(at));
                stack.push(Slot::List(lists.len() - 1));
            }
            b'a' => {
                let item = stack.pop()?;
                let Slot::List(at) = stack.last()? else { return None };
                lists[*at].push(item);
            }
            b'e' => {
                let items = to_mark(&mut stack)?;
                let Slot::List(at) = stack.last()? else { return None };
                lists[*at].extend(items);
            }
            b's' => {
                let (value, key) = (stack.pop()?, stack.pop()?);
                let Slot::Dict(at) = stack.last()? else { return None };
                dicts[*at].push((key, value));
            }
            b'u' => {
                let items = to_mark(&mut stack)?;
                let Slot::Dict(at) = stack.last()? else { return None };
                for pair in items.chunks_exact(2) {
                    dicts[*at].push((pair[0].clone(), pair[1].clone()));
                }
            }
            b'q' => {
                let at = r.u8()? as usize;
                put(&mut memo, at, stack.last()?.clone())?;
            }
            b'r' => {
                let at = r.u32()?;
                put(&mut memo, at, stack.last()?.clone())?;
            }
            b'h' => {
                let at = r.u8()? as usize;
                stack.push(memo.get(at)?.clone()?);
            }
            b'j' => {
                let at = r.u32()?;
                stack.push(memo.get(at)?.clone()?);
            }
            b'c' => {
                r.line()?;
                r.line()?;
                stack.push(Slot::Done(Value::Opaque));
            }
            // REDUCE / NEWOBJ: drop the arguments, keep an opaque instance.
            b'R' | 0x81 => {
                stack.pop()?;
                stack.pop()?;
                stack.push(Slot::Done(Value::Opaque));
            }
            // BUILD: drop the state.
            b'b' => {
                stack.pop()?;
                stack.last()?;
            }
            _ => return None,
        }
    }
}

#[derive(Clone)]
enum Progress {
    Todo,
    /// Being built: meeting it again means the container holds itself.
    Building,
    Done(Value),
}

/// Turns slots into values. Each container is built once and shared by everything that refers to it,
/// so the result is never larger than the input that described it.
struct Finisher<'a> {
    lists: &'a [Vec<Slot>],
    dicts: &'a [Vec<(Slot, Slot)>],
    done_lists: Vec<Progress>,
    done_dicts: Vec<Progress>,
}

impl Finisher<'_> {
    fn value(&mut self, slot: &Slot, depth: usize) -> Option<Value> {
        if depth > 16 {
            return None;
        }
        match slot {
            Slot::Mark => None,
            Slot::Done(v) => Some(v.clone()),
            Slot::List(at) => {
                match &self.done_lists[*at] {
                    Progress::Done(v) => return Some(v.clone()),
                    Progress::Building => return None,
                    Progress::Todo => self.done_lists[*at] = Progress::Building,
                }
                let lists = self.lists;
                let items = lists[*at].iter().map(|s| self.value(s, depth + 1)).collect::<Option<_>>()?;
                let value = Value::Seq(Rc::new(items));
                self.done_lists[*at] = Progress::Done(value.clone());
                Some(value)
            }
            Slot::Dict(at) => {
                match &self.done_dicts[*at] {
                    Progress::Done(v) => return Some(v.clone()),
                    Progress::Building => return None,
                    Progress::Todo => self.done_dicts[*at] = Progress::Building,
                }
                let dicts = self.dicts;
                let items = dicts[*at]
                    .iter()
                    .map(|(k, v)| Some((self.value(k, depth + 1)?, self.value(v, depth + 1)?)))
                    .collect::<Option<_>>()?;
                let value = Value::Dict(Rc::new(items));
                self.done_dicts[*at] = Progress::Done(value.clone());
                Some(value)
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_nested_containers_numbers_and_memo() {
        // pickle.dumps([{1: 'ab', (2, 3): [4, 1.5]}, -7, 3000000000, None, True], 2)
        let raw = b"\x80\x02]q\x00(}q\x01(K\x01X\x02\x00\x00\x00abq\x02K\x02K\x03\x86q\x03]q\x04(K\x04G?\xf8\x00\x00\x00\x00\x00\x00euJ\xf9\xff\xff\xff\x8a\x05\x00^\xd0\xb2\x00N\x88e.tail";
        let (value, used) = read(raw).expect("parses");
        assert_eq!(used, raw.len() - 4);
        let list = value.as_seq().unwrap();
        let dict = list[0].as_dict().unwrap();
        assert_eq!(dict[0], (Value::Int(1), Value::Str("ab".into())));
        assert_eq!(dict[1].1.as_seq().unwrap()[1], Value::Float(1.5));
        assert_eq!(list[1..], [Value::Int(-7), Value::Int(3_000_000_000), Value::None, Value::Bool(true)]);
    }

    #[test]
    fn reads_text_integers_and_booleans() {
        let (value, _) = read(b"\x80\x02](I4284429648\nI-3\nI01\nL12L\ne.").unwrap();
        assert_eq!(value.as_seq().unwrap(), [Value::Int(4_284_429_648), Value::Int(-3), Value::Bool(true), Value::Int(12)]);
    }

    #[test]
    fn class_instances_are_opaque_and_never_resolved() {
        // GLOBAL os.system, ('x',) REDUCE
        let raw = b"\x80\x02cos\nsystem\nX\x01\x00\x00\x00x\x85R.";
        assert_eq!(read(raw).unwrap().0, Value::Opaque);
    }

    #[test]
    fn shared_containers_are_built_once() {
        // Each level is a list holding the level below 200 times: 200^8 values if expanded.
        let mut raw = b"\x80\x02]q\x00".to_vec();
        for level in 1..=8u8 {
            raw.extend([b']', b'q', level, b'(']);
            for _ in 0..200 {
                raw.extend([b'h', level - 1]);
            }
            raw.push(b'e');
        }
        raw.push(b'.');
        let (value, _) = read(&raw).expect("parses at once");
        let Value::Seq(top) = &value else { panic!("list") };
        let (Value::Seq(a), Value::Seq(b)) = (&top[0], &top[199]) else { panic!("lists") };
        assert!(Rc::ptr_eq(a, b));
    }

    #[test]
    fn truncated_cyclic_and_unknown_input_fails_cleanly() {
        assert!(read(b"\x80\x02](K\x01").is_none());
        assert!(read(b"\x80\x02]q\x00h\x00a.").is_none()); // list containing itself
        assert!(read(b"\x80\x02\xff.").is_none());
        assert!(read(b"\x80\x02a.").is_none());
        assert!(read(b"").is_none());
    }
}
