// Preserve large integer tokens for host revisions and effect IDs.
#[derive(Clone, Debug, Default, PartialEq)]
pub enum Json {
    #[default]
    Null,
    Bool(bool),
    Num(f64),
    LargeUint(u64),
    Str(String),
    Array(Vec<Json>),
    Object(Vec<(String, Json)>),
}

impl std::ops::Index<&str> for Json {
    type Output = Self;
    fn index(&self, key: &str) -> &Self {
        self.entries()
            .iter()
            .rev()
            .find(|(k, _)| k == key)
            .map_or(&Json::Null, |(_, v)| v)
    }
}

impl Json {
    pub fn entries(&self) -> &[(String, Json)] {
        if let Self::Object(o) = self { o } else { &[] }
    }
    pub fn list(&self) -> Option<&[Json]> {
        if let Self::Array(a) = self {
            Some(a)
        } else {
            None
        }
    }
    pub fn text(&self) -> Option<&str> {
        if let Self::Str(s) = self {
            Some(s)
        } else {
            None
        }
    }
    pub fn number(&self) -> Option<f32> {
        if let Self::Num(n) = self {
            Some(*n as f32)
        } else {
            None
        }
    }
    pub fn uint(&self) -> Option<u32> {
        if let Self::Num(n) = self {
            let i = *n as u32;
            return (*n == i as f64).then_some(i);
        }
        None
    }
    pub fn uint64(&self) -> Option<u64> {
        match self {
            Self::LargeUint(n) => Some(*n),
            _ => self.uint().map(u64::from),
        }
    }
    pub fn flag(&self) -> Option<bool> {
        if let Self::Bool(b) = self {
            Some(*b)
        } else {
            None
        }
    }
    pub fn parse(bytes: &[u8]) -> Option<Self> {
        let mut p = Parser(std::str::from_utf8(bytes).ok()?);
        let value = p.value(0)?;
        p.space();
        p.0.is_empty().then_some(value)
    }
}

pub fn quote(s: &str) -> String {
    use std::fmt::Write;
    let mut out = String::from("\"");
    for c in s.chars() {
        match c {
            '"' | '\\' => {
                out.push('\\');
                out.push(c);
            }
            '\0'..='\x1f' => write!(out, "\\u{:04x}", c as u32).unwrap(),
            _ => out.push(c),
        }
    }
    out.push('"');
    out
}

struct Parser<'a>(&'a str);
impl Parser<'_> {
    fn space(&mut self) {
        self.0 = self.0.trim_start_matches([' ', '\n', '\t', '\r']);
    }
    fn take(&mut self, prefix: &str) -> bool {
        if let Some(t) = self.0.strip_prefix(prefix) {
            self.0 = t;
            true
        } else {
            false
        }
    }
    fn hex(&mut self) -> Option<u32> {
        let digits = self.0.get(..4)?;
        if !digits.bytes().all(|b| b.is_ascii_hexdigit()) {
            return None;
        }
        self.0 = &self.0[4..];
        u32::from_str_radix(digits, 16).ok()
    }
    fn string(&mut self) -> Option<String> {
        self.take("\"").then_some(())?;
        let mut out = String::new();
        loop {
            let n = self.0.find(|c: char| c == '"' || c == '\\' || c < ' ')?;
            out.push_str(&self.0[..n]);
            self.0 = &self.0[n..];
            if self.take("\"") {
                return Some(out);
            }
            self.take("\\").then_some(())?;
            let escape = self.0.chars().next()?;
            self.0 = &self.0[escape.len_utf8()..];
            out.push(match escape {
                '"' | '/' | '\\' => escape,
                'n' => '\n',
                'r' => '\r',
                't' => '\t',
                'b' => '\x08',
                'f' => '\x0c',
                'u' => {
                    let mut c = self.hex()?;
                    if (0xd800..=0xdbff).contains(&c) {
                        self.take("\\u").then_some(())?;
                        let low = self.hex()?;
                        (0xdc00..=0xdfff).contains(&low).then_some(())?;
                        c = 0x10000 + (c - 0xd800) * 1024 + (low - 0xdc00);
                    }
                    char::from_u32(c)?
                }
                _ => return None,
            });
        }
    }
    fn digits(&mut self) -> Option<()> {
        let before = self.0.len();
        self.0 = self.0.trim_start_matches(|c: char| c.is_ascii_digit());
        (before != self.0.len()).then_some(())
    }
    fn value(&mut self, depth: u32) -> Option<Json> {
        if depth > 48 {
            return None;
        }
        self.space();
        let object = self.take("{");
        if object || self.take("[") {
            let end = if object { "}" } else { "]" };
            let mut pairs = Vec::new();
            let mut values = Vec::new();
            self.space();
            if !self.take(end) {
                loop {
                    if object {
                        let key = self.string()?;
                        self.space();
                        self.take(":").then_some(())?;
                        pairs.push((key, self.value(depth + 1)?));
                    } else {
                        values.push(self.value(depth + 1)?);
                    }
                    self.space();
                    if self.take(end) {
                        break;
                    }
                    self.take(",").then_some(())?;
                    self.space();
                }
            }
            return Some(if object {
                Json::Object(pairs)
            } else {
                Json::Array(values)
            });
        }
        if self.0.starts_with('"') {
            return self.string().map(Json::Str);
        }
        if self.take("null") {
            return Some(Json::Null);
        }
        if self.take("true") {
            return Some(Json::Bool(true));
        }
        if self.take("false") {
            return Some(Json::Bool(false));
        }
        let start = self.0;
        self.take("-");
        if !self.take("0") {
            self.digits()?
        }
        if self.take(".") {
            self.digits()?
        }
        if self.take("e") || self.take("E") {
            if !self.take("-") {
                self.take("+");
            }
            self.digits()?;
        }
        let token = &start[..start.len() - self.0.len()];
        if token.len() >= 10 && token.bytes().all(|c| c.is_ascii_digit()) {
            if let Ok(n) = token.parse::<u64>()
                && n > u64::from(u32::MAX)
            {
                return Some(Json::LargeUint(n));
            }
        }
        let n = token.parse::<f64>().ok()?;
        (n as f32).is_finite().then_some(Json::Num(n))
    }
}
