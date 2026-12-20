"""
khmer_text_normalizer.py
------------------------
Pre-processes text before TTS so the voice engine reads numbers,
country names, military model codes, and punctuation clearly in Khmer.

ការកែប្រែ (Spelling / Orthography fixes):
- ប្រើអក្ខរាវិរុទ្ធស្តង់ដារខ្មែរ​ ស្ថាប័នដូចជា ។ ៕ ៖ ​ ។​
- លេខខ្មែរ និង ពាក្យខ្មែរ​ ត្រូវបានជ្រើសប្រើស្របតាម
  វចនានុក្រមខ្មែរ (Institut Bouddhique) ។
"""

import re
import unicodedata

# ---------------------------------------------------------------------------
# Khmer number words  — ស្របតាម វចនានុក្រម​ (Institut Bouddhique)
# ---------------------------------------------------------------------------
_ONES = [
    "សូន្យ", "មួយ", "ពីរ", "បី", "បួន",
    "ប្រាំ", "ប្រាំមួយ", "ប្រាំពីរ", "ប្រាំបី", "ប្រាំបួន",
]
# ម្ភៃ=20, សាមសិប=30, សែសិប=40, ហាសិប=50,
# ហុកសិប=60, ចិតសិប=70, ប៉ែតសិប=80, កៅសិប=90
_TENS = [
    "", "ដប់", "ម្ភៃ", "សាមសិប", "សែសិប",
    "ហាសិប", "ហុកសិប", "ចិតសិប", "ប៉ែតសិប", "កៅសិប",
]
_HUNDRED          = "រយ"
_THOUSAND         = "ពាន់"
_TEN_THOUSAND     = "ម៉ឺន"
_HUNDRED_THOUSAND = "សែន"
_MILLION          = "លាន"
_BILLION          = "ប៊ីលាន"

# ---------------------------------------------------------------------------
# Latin letter → Khmer phonetic  (ស្ថានភាពជាអក្ខរៈ — ស្របតាមការអានអក្សរ)
# ---------------------------------------------------------------------------
_LATIN_LETTER: dict[str, str] = {
    "A": "អេ",       "B": "ប៊ី",      "C": "ស៊ី",
    "D": "ឌី",       "E": "អ៊ី",      "F": "អេហ្វ",
    "G": "ជី",       "H": "អេហ្ច",    "I": "អាយ",
    "J": "ជេ",       "K": "កេ",       "L": "អែល",
    "M": "អ៊ែម",     "N": "អែន",      "O": "អូ",
    "P": "ភី",       "Q": "គូ",       "R": "អ័រ",
    "S": "អែស",      "T": "ទី",       "U": "យូ",
    "V": "វ៊ី",      "W": "ដូប្លុយ",  "X": "អ៊ិកស",
    "Y": "វ៉ាយ",     "Z": "ហ្សែត",
}

# ---------------------------------------------------------------------------
# Country / place name spelling corrections
# (ការកែប្រែអក្ខរាវិរុទ្ធប្រទេស — ស្របតាមការប្រើប្រាស់ជាអង្គការ)
# ---------------------------------------------------------------------------
_COUNTRY_SPELLING: dict[str, str] = {
    # Google translate output → correct Khmer standard
    "កាហ្សាក់ស្ថាន":   "កាហ្សាក់ស្ថាន",
    "ប៊ុលហ្គារី":      "ប៊ុលហ្គារី",
    "ឆេក":             "ឆែក",
    "ករ៉េ":            "កូរ៉េ",
    "ក្រូអាស៊ី":       "ក្រូអាស៊ី",
    "អ៊ូក្រែន":        "អ៊ុយក្រែន",
    "អ៊ុយក្រែន":       "អ៊ុយក្រែន",    # keep canonical
    "ប្រេស៊ីល":        "ប្រេស៊ីល",
    "ណាស្សា":          "នាសា",
    "ណាតូ":            "ណាតូ",
    "អ៊ី​ស្រ​អែល":     "អ៊ីស្រាអែល",
    "អ៊ីស្រ​អែល":      "អ៊ីស្រាអែល",
    "ឥណ្ឌIA":          "ឥណ្ឌា",
    "ហ្វ្រង់ស":        "បារាំង",
    "អាឡឺម៉ង់":        "អាល្លឺម៉ង់",
}

# Canonical country names — add "ប្រទេស" prefix when it is missing before them
_OFFICIAL_COUNTRY_NAMES = [
    "កម្ពុជា", "ថៃ", "វៀតណាម", "ឡាវ", "មីយ៉ាន់ម៉ា", "ម៉ាឡេស៊ី", "ឥណ្ឌូនេស៊ី",
    "សិង្ហបូរី", "ហ្វីលីពីន", "ប្រ៊ុយណេ", "ទីម័រខាងកើត",
    "ចិន", "ជប៉ុន", "កូរ៉េ", "កូរ៉េខាងជើង", "កូរ៉េខាងត្បូង",
    "ឥណ្ឌា", "បង់ក្លាដែស", "ស្រីលង្កា", "នេប៉ាល់", "ភូតាន", "ម៉ាល់ឌីវ",
    "ប៉ាគីស្ថាន", "អាហ្វហ្គានីស្ថាន", "អ៊ីរ៉ាក់", "អ៊ីរ៉ង់", "អ៊ីស្រាអែល",
    "ស៊ីរី", "ជ័រដានី", "ល្បាណង់", "ប៉ាលេស្ទីន", "យេម៉ែន",
    "អារ៉ាប់ស៊ូអ៊ីត", "អេមីរ៉ាតអារ៉ាប់រួម", "កុយវ៉ែត", "កាតា", "ប៊ារ៉ែន", "អូម៉ាន",
    "រុស្ស៊ី", "អ៊ុយក្រែន", "ប្រទេសប៉ូឡូញ", "ប៉ូឡូញ", "ហុងគ្រី", "រ៉ូម៉ានី",
    "ប៊ុលហ្គារី", "ឆែក", "ស្លូវ៉ាគី", "ស្លូវ៉ានី", "ក្រូអាស៊ី", "ស៊ែប", "ម៉ុងតេណេហ្គ្រូ",
    "ម៉ាស៊េដូណ", "អាល់ប៊ានី", "ក្រិក", "ស៊ីប", "ម៉ាល់ត",
    "បារាំង", "អាល្លឺម៉ង់", "អ៊ីតាលី", "អេស្ប៉ាញ", "ព័រទុយហ្គាល់",
    "អង់គ្លេស", "ហូឡង់", "បែលហ្ស៊ិក", "ស្វ៊ីស", "អូទ្រីស",
    "ស៊ុយអែត", "ន័រវែស", "ដាណឺម៉ាក", "ហ្វាំងឡង់", "អ៊ីស្លង់",
    "ល្ហ",
    "អាមេរិក", "សហរដ្ឋអាមេរិក", "កាណាដា", "មិចហ្ស៊ីក", "ម៉ិចស៊ិក",
    "ប្រេស៊ីល", "អាហ្សង់ទីន", "ឈីលី", "កូឡុំប៊ី", "ប៉េរូ",
    "អ៊ែហ្ស៊ីព", "នីហ្ស៊េរីយ៉ា", "អាហ្វ្រិកខាងត្បូង", "កេនយ៉ា", "អេត្យូពី",
    "ម៉ារ៉ុក", "អាល់ហ្ស៊េរី", "ទុយនីស", "លីប៊ី", "ហ្គាណា",
    "អូស្ត្រាលី", "នូវែលហ្សេឡង់",
    "កាហ្សាក់ស្ថាន", "អ៊ូហ្ស្បេគីស្ថាន", "ទ័រគ្មេនីស្ថាន", "ក្រហ្គីស្ថាន",
]

_WEAPON_REPLACEMENTS: dict[str, str] = {
    "HIMARS":    "ហៃម៉ាស",
    "Heimas":    "ហៃម៉ាស",
    "Exocet":    "អ៊ិចហ្សូស",
    "Tomahawk":  "តូម៉ាហក",
    "Javelin":   "ចាវ​លីន",
    "ATACMS":    "អេតាកម",
    "Patriot":   "ប៉ាទ្រីយ៉ូ",
    "THAAD":     "ថាដ",
    "S-300":     "អែស បីរយ",
    "S-400":     "អែស បួនរយ",
    "S-500":     "អែស ប្រាំរយ",
    "Kalibr":    "កាលីប",
    "Iskander":  "អ៊ីស្ហ្ការដ",
    "Kinzhal":   "គីញ​ហ្ស៊ាល",
    "Zircon":    "ហ្ស៊ីរ​កុន",
    "Sarmat":    "សារ​ម៉ាត",
    "Poseidon":  "ផូ​សៃ​ដ័ន",
    "NASAMS":    "ណាហ្សាម",
    "IRIS-T":    "អ៊ីរីស ធី",
}

_MODEL_CODES: dict[str, str] = {
    "BM-21":  "ប៊ី អ៊ែម ម្ភៃ​មួយ",
    "BM21":   "ប៊ី អ៊ែម ម្ភៃ​មួយ",
    "RM-70":  "អ័រ អ៊ែម ចិតសិប",
    "RM70":   "អ័រ អ៊ែម ចិតសិប",
    "C-802":  "ស៊ី ប្រាំបី​សូន្យ​ពីរ",
    "C802":   "ស៊ី ប្រាំបី​សូន្យ​ពីរ",
    "DF-41":  "ឌី អេហ្វ បួន​មួយ",
    "DF41":   "ឌី អេហ្វ បួន​មួយ",
    "M-270":  "អ៊ែម ពីរ​រយ​ចិតសិប",
    "M270":   "អ៊ែម ពីរ​រយ​ចិតសិប",
    "F-16":   "អេហ្វ ដប់ប្រាំមួយ",
    "F-35":   "អេហ្វ សាមសិប​ប្រាំ",
    "Su-35":  "ស៊ូ សាមសិប​ប្រាំ",
    "Su-57":  "ស៊ូ ហាសិប​ប្រាំពីរ",
    "MiG-29": "មីហ្គ ម្ភៃប្រាំបួន",
    "T-72":   "ធី ចិតសិប​ពីរ",
    "T-80":   "ធី ប៉ែតសិប",
    "T-90":   "ធី កៅសិប",
    "AK-47":  "អេ កេ បួន​សិប​ប្រាំពីរ",
    "RPG-7":  "អ័រ ភី ជី ប្រាំពីរ",
}

_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"\d{1,3}(?:,\d{3})+(?:\.\d+)?"
    r"|(?<![A-Za-z0-9])\d+(?:\.\d+)?"
)

_ALPHANUM_RE = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]{1,8})[- ]?(\d+(?:\.\d+)?)(?![A-Za-z0-9])"
)

# ស្ថានភាពអ័រ​ឌីណាល (ordinals) ជាភាសាអង់គ្លេស
_ORDINAL_EN = {
    "1st":  "ទីមួយ",         "2nd":  "ទីពីរ",
    "3rd":  "ទីបី",           "4th":  "ទីបួន",
    "5th":  "ទីប្រាំ",       "6th":  "ទីប្រាំ​មួយ",
    "7th":  "ទីប្រាំ​ពីរ",   "8th":  "ទីប្រាំ​បី",
    "9th":  "ទីប្រាំ​បួន",   "10th": "ទីដប់",
    "11th": "ទីដប់​មួយ",     "12th": "ទីដប់​ពីរ",
    "20th": "ទី​ម្ភៃ",        "21st": "ទី​ម្ភៃ​មួយ",
    "30th": "ទី​សាមសិប",      "100th":"ទីរយ",
}

# ពាក្យ​ខ្មែរ​ដែលច្រើន​សរសេរ​ខុស — ផ្ដល់​ការ​ជំនួស​ទៅ​ជា​ស្ដង់ដារ
_KHMER_SPELLING_FIXES: dict[str, str] = {
    "រ៉ូស្ស៊ី":      "រុស្ស៊ី",
    "រុស្សី":        "រុស្ស៊ី",
    "អ៊ូក្រែន":      "អ៊ុយក្រែន",
    "អ​ូ​ក​្រ​ែ​ន":   "អ៊ុយក្រែន",
    "ករ៉េ":          "កូរ៉េ",
    "ឆេក":           "ឆែក",
    "អាឡឺម៉ង់":      "អាល្លឺម៉ង់",
    "គីឡូម៉ែត":     "គីឡូម៉ែត្រ",
    "គីឡូ​ម​ែ​ត​្រ":  "គីឡូម៉ែត្រ",
    "គីឡូ​ម":        "គីឡូម",
    "ម៉ែត":          "ម៉ែត្រ",
    "លីត":           "លីត្រ",
    "ម​ីល​្លី":       "មីល្លី",
    "ប៊ីល្លាន":      "ប៊ីលាន",
    "បីលាន":        "ប៊ីលាន",
    "ស​ហ​រ​ដ​្ឋ":    "សហរដ្ឋ",
    "\u00a0":         " ",
    "\u200b":         "",
    "\u200c":         "",
    "\u200d":         "",
    "\ufeff":         "",
}

_KHMER_MONTHS = {
    1: "មករា", 2: "កុម្ភៈ", 3: "មីនា", 4: "មេសា",
    5: "ឧសភា", 6: "មិថុនា", 7: "កក្កដា", 8: "សីហា",
    9: "កញ្ញា", 10: "តុលា", 11: "វិច្ឆិកា", 12: "ធ្នូ",
}

_KHMER_DIGIT_TRANS = str.maketrans("០១២៣៤៥៦៧៨៩", "0123456789")

# Curated core lexicon for longest-match Khmer word segmentation without heavy external deps.
_KHMER_LEXICON = frozenset({
    "នៅ", "ពី", "ទៅ", "មក", "ក្នុង", "លើ", "ក្រោម", "ជាមួយ", "សម្រាប់", "ដោយ",
    "អំពី", "របស់", "នៃ", "ដល់", "តាម", "បាន", "នឹង", "កំពុង", "ហើយ", "ប៉ុន្តែ",
    "ឬ", "និង", "ទេ", "មិន", "អត់", "គ្មាន", "កុំ", "គាត់", "នាង", "គេ", "ខ្ញុំ",
    "យើង", "ពួកគេ", "ពួកគាត់", "អ្នកស្រី", "លោក", "អ្នក", "ប្រទេស", "ទីក្រុង",
    "រុស្ស៊ី", "រុស្សី", "រ៉ូស្ស៊ី", "អ៊ុយក្រែន", "អ៊ូក្រែន", "កូរ៉េ", "ករ៉េ",
    "ឆែក", "ឆេក", "អាមេរិក", "ចិន", "ជប៉ុន", "ថៃ", "កម្ពុជា", "វៀតណាម",
    "បារាំង", "អាល្លឺម៉ង់", "អាឡឺម៉ង់", "អង់គ្លេស", "ឥណ្ឌា", "អ៊ីស្រាអែល",
    "គីឡូម៉ែត្រ", "គីឡូម៉ែត", "គីឡូក្រាម", "ម៉ែត្រ", "ម៉ែត", "លីត្រ", "លីត",
    "ប៊ីលាន", "លាន", "សែន", "ម៉ឺន", "ពាន់", "រយ", "ភាគរយ", "ដុល្លារ",
    "សូន្យ", "មួយ", "ពីរ", "បី", "បួន", "ប្រាំ", "ប្រាំមួយ", "ប្រាំពីរ", "ប្រាំបី", "ប្រាំបួន", "ដប់",
    "ទីនោះ", "ទីនេះ", "ស្ពៃ", "ហ្នឹង", "ញ៉ាំ",
})

try:
    from khmernltk import word_tokenize as _khmernltk_tokenize  # type: ignore
except ImportError:
    _khmernltk_tokenize = None


def _is_khmer_char(ch: str) -> bool:
    # Include Khmer consonants/vowels/subscripts (\u1780-\u17d3, \u17dd); exclude Khmer punctuation (។៕៖...) and digits.
    return ("\u1780" <= ch <= "\u17d3") or ch == "\u17dd"


def segment_khmer_words(text: str) -> list[str]:
    """Segment Khmer text into word/punctuation/whitespace tokens for boundary-safe fixes."""
    if not text:
        return []
    if _khmernltk_tokenize is not None:
        try:
            tokens = _khmernltk_tokenize(text, return_tokens=True)
            if isinstance(tokens, list) and tokens:
                return tokens
        except Exception:
            pass

    vocab = _KHMER_LEXICON | set(_KHMER_SPELLING_FIXES) | set(_COUNTRY_SPELLING) | set(_OFFICIAL_COUNTRY_NAMES)
    vocab = {w for w in vocab if w.strip() and any(_is_khmer_char(c) for c in w)}
    max_len = max((len(w) for w in vocab), default=1)
    tokens: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if not _is_khmer_char(ch):
            j = i + 1
            while j < n and not _is_khmer_char(text[j]) and ch.isspace() == text[j].isspace():
                j += 1
            tokens.append(text[i:j])
            i = j
            continue
        matched = None
        for length in range(min(max_len, n - i), 1, -1):
            candidate = text[i:i + length]
            if candidate in vocab:
                # Never split before a trailing coeng/vowel/diacritic combining sign.
                if i + length < n and "\u17b6" <= text[i + length] <= "\u17dd":
                    continue
                if i + length < n and text[i + length] == "\u17d2":
                    continue
                matched = candidate
                break
        if matched is not None:
            tokens.append(matched)
            i += len(matched)
        else:
            j = i + 1
            while j < n and _is_khmer_char(text[j]):
                # Stop at any position where a known lexicon word begins.
                if any(text.startswith(w, j) for w in vocab if len(w) >= 2):
                    break
                j += 1
            tokens.append(text[i:j])
            i = j
    return tokens


def _int_to_khmer(n: int) -> str:
    """Convert non-negative integer to Khmer word string."""
    if n < 0:
        return "ដក " + _int_to_khmer(-n)
    if n == 0:
        return _ONES[0]

    parts: list[str] = []
    if n >= 1_000_000_000:
        parts.append(_int_to_khmer(n // 1_000_000_000) + _BILLION)
        n %= 1_000_000_000
    if n >= 1_000_000:
        parts.append(_int_to_khmer(n // 1_000_000) + _MILLION)
        n %= 1_000_000
    if n >= 100_000:
        parts.append(_int_to_khmer(n // 100_000) + _HUNDRED_THOUSAND)
        n %= 100_000
    if n >= 10_000:
        t = n // 10_000
        prefix = "មួយ" if t == 1 else _int_to_khmer(t)
        parts.append(prefix + _TEN_THOUSAND)
        n %= 10_000
    if n >= 1_000:
        parts.append(_int_to_khmer(n // 1_000) + _THOUSAND)
        n %= 1_000
    if n >= 100:
        parts.append(_ONES[n // 100] + _HUNDRED)
        n %= 100
    if n >= 10:
        parts.append(_TENS[n // 10])
        n %= 10
    if n > 0:
        parts.append(_ONES[n])
    return "".join(parts)


def _dec_part_to_khmer(dec_part: str) -> str:
    if not dec_part:
        return ""
    return " ".join(_ONES[int(digit)] for digit in dec_part)


def _digits_spoken(digits: str) -> str:
    return " ".join(_ONES[int(d)] for d in digits if d.isdigit())


def _latin_spelled(word: str) -> str:
    return " ".join(_LATIN_LETTER.get(c.upper(), c) for c in word if c.isalpha())


def _number_to_khmer(match: re.Match) -> str:
    raw = match.group(0).replace(",", "")
    if "." in raw:
        int_part, dec_part = raw.split(".", 1)
        int_words = _int_to_khmer(int(int_part)) if int_part else _ONES[0]
        dec_words = _dec_part_to_khmer(dec_part)
        return f"{int_words}ចុច{dec_words}" if dec_words else int_words
    return _int_to_khmer(int(raw))


def _alphanum_to_tts(match: re.Match) -> str:
    letters = match.group(1)
    digits = match.group(2).replace(".", "")
    return f"{_latin_spelled(letters)} {_digits_spoken(digits)}".strip()


def _apply_currency(pattern: str, unit: str, text: str) -> str:
    def _repl(m: re.Match) -> str:
        num_raw = m.group(1)
        num_word = _NUM_RE.sub(_number_to_khmer, num_raw)
        return num_word + unit
    return re.sub(pattern, _repl, text)


def _apply_replacements(text: str, mapping: dict[str, str]) -> str:
    for src, dst in sorted(mapping.items(), key=lambda x: -len(x[0])):
        text = re.sub(re.escape(src), dst, text, flags=re.IGNORECASE)
    return text


def _fix_country_names(text: str) -> str:
    """Correct standalone names via word boundaries without breaking surrounding words."""
    tokens = segment_khmer_words(text)
    if not tokens:
        return text
    fixed = [_COUNTRY_SPELLING.get(tok, tok) for tok in tokens]
    return "".join(fixed)


def _clean_zwsp(text: str) -> str:
    """Remove zero-width and invisible Unicode characters."""
    text = unicodedata.normalize("NFC", text)
    for c in ("\u200b", "\u200c", "\u200d", "\ufeff", "\u00a0"):
        text = text.replace(c, "" if c != "\u00a0" else " ")
    return text


def _apply_khmer_spelling_fixes(text: str) -> str:
    """Correct common Khmer spelling mistakes using word segmentation boundaries."""
    tokens = segment_khmer_words(text)
    if not tokens:
        return text
    return "".join(_KHMER_SPELLING_FIXES.get(tok, tok) for tok in tokens)


def _ascii_digits(s: str) -> str:
    return s.translate(_KHMER_DIGIT_TRANS)


_PHONE_RE = re.compile(
    r"(?<![A-Za-z0-9\u17e0-\u17e9./-])"
    r"(?:\+?855[\s-]?(?:0|០)?\d{7,9}|[0០][0-9\u17e0-\u17e9]{1,2}(?:[-\s][0-9\u17e0-\u17e9]{3}){1,2}[0-9\u17e0-\u17e9]{0,2}|[0០][0-9\u17e0-\u17e9]{7,10})"
    r"(?![A-Za-z0-9\u17e0-\u17e9./-])"
)
_DATE_DMY_RE = re.compile(r"(?<![A-Za-z0-9\u17e0-\u17e9])([0-9\u17e0-\u17e9]{1,2})[/\-]([0-9\u17e0-\u17e9]{1,2})[/\-]([0-9\u17e0-\u17e9]{4})(?![A-Za-z0-9\u17e0-\u17e9])")
_DATE_YMD_RE = re.compile(r"(?<![A-Za-z0-9\u17e0-\u17e9])([0-9\u17e0-\u17e9]{4})[/\-]([0-9\u17e0-\u17e9]{1,2})[/\-]([0-9\u17e0-\u17e9]{1,2})(?![A-Za-z0-9\u17e0-\u17e9])")
_TIME_RE = re.compile(r"(ម៉ោង\s*)?(?<![0-9\u17e0-\u17e9.:])([0-9\u17e0-\u17e9]{1,2}):([0-9\u17e0-\u17e9]{2})(?!:[0-9\u17e0-\u17e9])(?:\s*នាទី)?")
_RANGE_RE = re.compile(r"(?<![A-Za-z0-9\u17e0-\u17e9\-/])(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)(?![A-Za-z0-9\u17e0-\u17e9\-/])")


def _expand_special_numbers(text: str) -> str:
    """Expand phone numbers, dates, clock times, and numeric ranges naturally for TTS."""
    def _phone_repl(m: re.Match) -> str:
        raw = _ascii_digits(m.group(0)).strip()
        if raw.startswith("+"):
            groups = [g for g in re.split(r"[\s-]+", raw[1:]) if g]
            return "បូក " + ", ".join(_digits_spoken(g) for g in groups)
        groups = [g for g in re.split(r"[\s-]+", raw) if g]
        if len(groups) > 1:
            return ", ".join(_digits_spoken(g) for g in groups)
        return _digits_spoken(raw)

    def _date_words(day: int, month: int, year: int) -> str | None:
        if not (1 <= day <= 31 and 1 <= month <= 12 and 1000 <= year <= 2999):
            return None
        month_word = _KHMER_MONTHS.get(month, _int_to_khmer(month))
        return f"ថ្ងៃទី {_int_to_khmer(day)} ខែ {month_word} ឆ្នាំ {_int_to_khmer(year)}"

    def _dmy_repl(m: re.Match) -> str:
        d, mo, y = int(_ascii_digits(m.group(1))), int(_ascii_digits(m.group(2))), int(_ascii_digits(m.group(3)))
        return _date_words(d, mo, y) or m.group(0)

    def _ymd_repl(m: re.Match) -> str:
        y, mo, d = int(_ascii_digits(m.group(1))), int(_ascii_digits(m.group(2))), int(_ascii_digits(m.group(3)))
        return _date_words(d, mo, y) or m.group(0)

    def _time_repl(m: re.Match) -> str:
        hour, minute = int(_ascii_digits(m.group(2))), int(_ascii_digits(m.group(3)))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return m.group(0)
        hour_word = _int_to_khmer(hour)
        if minute == 0:
            return f"ម៉ោង {hour_word} គត់"
        return f"ម៉ោង {hour_word} {_int_to_khmer(minute)} នាទី"

    def _range_repl(m: re.Match) -> str:
        a = _number_to_khmer_str(m.group(1))
        b = _number_to_khmer_str(m.group(2))
        return f"{a} ដល់ {b}"

    text = _DATE_DMY_RE.sub(_dmy_repl, text)
    text = _DATE_YMD_RE.sub(_ymd_repl, text)
    text = _TIME_RE.sub(_time_repl, text)
    text = _PHONE_RE.sub(_phone_repl, text)
    text = _RANGE_RE.sub(_range_repl, text)
    return text


def _number_to_khmer_str(raw: str) -> str:
    raw = raw.replace(",", "")
    if "." in raw:
        int_part, dec_part = raw.split(".", 1)
        int_words = _int_to_khmer(int(int_part)) if int_part else _ONES[0]
        dec_words = _dec_part_to_khmer(dec_part)
        return f"{int_words}ចុច{dec_words}" if dec_words else int_words
    return _int_to_khmer(int(raw))


def normalize_subtitle_text(text: str) -> str:
    """Clean invisible chars & fix Khmer spelling for subtitle display (never alters numbers/terms)."""
    if not text:
        return text
    text = _clean_zwsp(text)
    text = _fix_country_names(text)
    text = _apply_khmer_spelling_fixes(text)
    return re.sub(r"[ \t]+", " ", text).strip()


def apply_pronunciation_map(text: str, pronunciation_map: dict[str, str] | None = None) -> str:
    """Apply per-project or provider pronunciation overrides cleanly on word boundaries."""
    if not text or not pronunciation_map:
        return text
    khmer_overrides = {k: v for k, v in pronunciation_map.items() if k and any(_is_khmer_char(c) for c in k)}
    other_overrides = {k: v for k, v in pronunciation_map.items() if k and k not in khmer_overrides}
    if khmer_overrides:
        tokens = segment_khmer_words(text)
        text = "".join(khmer_overrides.get(tok, tok) for tok in tokens)
    for src, dst in sorted(other_overrides.items(), key=lambda x: -len(x[0])):
        text = re.sub(rf"(?<![A-Za-z0-9]){re.escape(src)}(?![A-Za-z0-9])", dst, text)
    return text


def prepare_tts_text(
    khmer_text: str,
    tts_text: str = "",
    engine: str = "edge-tts",
    pronunciation_map: dict[str, str] | None = None,
) -> str:
    """Resolve spoken TTS text separately from display subtitle text."""
    base = (tts_text or "").strip() or (khmer_text or "").strip()
    if not base:
        return ""
    base = apply_pronunciation_map(base, pronunciation_map)
    if engine == "voxpocket-clone":
        return normalize_for_voxpocket(base) or base
    if engine in {"kiri-tts", "kiri-clone"}:
        return normalize_for_kiri(base) or base
    return normalize_for_tts(base) or base


# Do not repeat an entire unspaced Khmer clause when a lightweight tokenizer
# cannot identify the final word. Expand known reduplicants at the mark only.
_VOX_REPEATED_WORDS = (
    "នីមួយ", "សន្សឹម", "ភ្លាម", "ម្ដង", "ម្តង", "បន្តិច", "ប្រឡោះ", "មួយ", "អ្វី",
    "តូច", "ធំ", "ស្រស់", "ល្អ", "ថ្មី", "ចាស់", "ផ្សេង", "ច្រើន", "តិច", "ឆាប់",
    "យឺត", "ញឹក", "ខ្លាំង", "ស្ងាត់", "ស្រួល", "ស្មើ", "វែង", "ខ្លី", "ឆ្ងាយ",
    "ជិត", "រឿយ", "ច្បាស់", "ខ្ពស់", "ទាប", "ងាយ", "ត្រង់", "ស្ដើង", "ក្រាស់",
    "លឿន", "រាល់", "ដដែល", "ទៀត", "ស្រាល", "ធ្ងន់", "ភ្ញាក់", "ជាប់", "ប្លែក",
    "កុះករ", "ហូរហែ",
)
_VOX_REPETITION = re.compile(
    "(" + "|".join(re.escape(word) for word in sorted(_VOX_REPEATED_WORDS, key=len, reverse=True))
    + r")\s*ៗ"
)
_VOX_UNSEEN_REPETITION = re.compile(r"([\u1780-\u17d6\u17d8-\u17ff]+)\s*ៗ")


def _expand_unseen_repetition(match: re.Match) -> str:
    chunk = match.group(1)
    tokens = [tok for tok in segment_khmer_words(chunk) if tok.strip()]
    if not tokens:
        return chunk
    last = tokens[-1]
    if len(last) >= 2 and all(_is_khmer_char(ch) for ch in last):
        return chunk + last
    return chunk


def normalize_for_voxpocket(text: str) -> str:
    """Keep native Khmer/English reading and expand supported repetition marks.

    VoxPocket's external normalizer is disabled. Its model card specifically
    asks for doubled words to be written out; display subtitles stay untouched.
    """
    normalized = normalize_for_kiri(text)
    normalized = _VOX_REPETITION.sub(lambda match: match[1] + match[1], normalized)
    if "\u17d7" in normalized:
        normalized = _VOX_UNSEEN_REPETITION.sub(_expand_unseen_repetition, normalized)
    return normalized


def _ensure_unit_spacing(text: str) -> str:
    """Ensure a space between numbers/Khmer chars and unit words."""
    # Matching any Khmer character also split គីឡូម៉ែត្រ into គីឡូ ម៉ែត្រ.
    return re.sub(
        r"(\d|សូន្យ|មួយ|ពីរ|បី|បួន|ប្រាំ|រយ|ពាន់|ម៉ឺន|សែន|លាន|ដប់|ម្ភៃ|សិប)"
        r"(គីឡូម៉ែត្រ|គីឡូក្រាម|គីឡូ|ម៉ែត្រ)", r"\1 \2", text,
    )


def _kiri_numbers(text: str) -> str:
    """Let the native engine read model codes; expand other numeric tokens."""
    parts, start = [], 0
    for code in _ALPHANUM_RE.finditer(text):
        parts.append(_NUM_RE.sub(_number_to_khmer, text[start:code.start()]))
        parts.append(code.group(0))
        start = code.end()
    parts.append(_NUM_RE.sub(_number_to_khmer, text[start:]))
    return "".join(parts)


def normalize_proper_nouns(text: str) -> str:
    """Fix country / weapon names in translated Khmer (display + TTS)."""
    if not text:
        return text
    text = _clean_zwsp(text)
    text = _fix_country_names(text)
    text = _apply_replacements(text, _WEAPON_REPLACEMENTS)
    text = _apply_khmer_spelling_fixes(text)
    return text


def normalize_for_kiri(text: str) -> str:
    """
    Light normalisation for native Kiri Khmer TTS.

    Keeps Khmer orthography natural — fixes country names, applies Khmer
    spelling corrections, and converts numbers to Khmer words, but leaves
    Latin model codes untouched so Kiri pronounces them natively.
    """
    if not text:
        return text

    text = _clean_zwsp(text)
    text = normalize_proper_nouns(text)

    # Ordinals
    for suffix, word in sorted(_ORDINAL_EN.items(), key=lambda x: -len(x[0])):
        text = re.sub(re.escape(suffix), word, text, flags=re.IGNORECASE)

    # Units / symbols
    text = text.replace("%", " ភាគរយ")
    text = text.replace("°C", " អង្សាសេ")
    text = text.replace("°F", " អង្សាហ្វារ៉ិនហៃ")
    text = re.sub(r"(?<=\d)\s*km\b", " គីឡូម៉ែត្រ", text, flags=re.IGNORECASE)
    text = re.sub(r"(?<=\d)\s*kg\b", " គីឡូក្រាម", text, flags=re.IGNORECASE)
    text = _apply_currency(r'\$\s*(\d[\d,]*(?:\.\d+)?)', "ដុល្លារ", text)

    # Numbers → Khmer words (special phone/date/time/range formats first)
    text = _expand_special_numbers(text)
    text = _kiri_numbers(text)
    text = _ensure_unit_spacing(text)

    # Clean up punctuation for smooth reading
    text = _speech_punctuation(text)

    return re.sub(r"\s+", " ", text).strip()


def normalize_for_tts(text: str) -> str:
    """
    Full normalisation for Edge TTS / fallback engines.
    Converts all Latin/numeric content to Khmer-pronounceable words.
    """
    if not text:
        return text

    text = _clean_zwsp(text)
    text = normalize_proper_nouns(text)
    text = _apply_replacements(text, _MODEL_CODES)

    # Ordinals
    for suffix, word in sorted(_ORDINAL_EN.items(), key=lambda x: -len(x[0])):
        text = re.sub(re.escape(suffix), word, text, flags=re.IGNORECASE)

    # Alpha-numeric codes (e.g. "B52", "MiG29")
    text = _ALPHANUM_RE.sub(_alphanum_to_tts, text)

    # Currency
    text = _apply_currency(r'\$\s*(\d[\d,]*(?:\.\d+)?)', "ដុល្លារ", text)
    text = _apply_currency(r'€\s*(\d[\d,]*(?:\.\d+)?)', "អឺរ៉ូ", text)
    text = _apply_currency(r'£\s*(\d[\d,]*(?:\.\d+)?)', "ផោន", text)
    text = text.replace("$", "ដុល្លារ").replace("€", "អឺរ៉ូ").replace("£", "ផោន")

    # Units / symbols
    text = text.replace("%", " ភាគរយ")
    text = text.replace("#", "លេខ ")
    text = text.replace("°C", " អង្សាសេ")
    text = text.replace("°F", " អង្សាហ្វារ៉ិនហៃ")
    text = re.sub(r"(\d)\s*km\b",  r"\1 គីឡូម៉ែត្រ", text, flags=re.IGNORECASE)
    text = re.sub(r"(\d)\s*kg\b",  r"\1 គីឡូក្រាម",  text, flags=re.IGNORECASE)
    text = re.sub(r"(\d)\s*m\b",   r"\1 ម៉ែត្រ",      text, flags=re.IGNORECASE)

    # Numbers → Khmer words (special phone/date/time/range formats first)
    text = _expand_special_numbers(text)
    text = _NUM_RE.sub(_number_to_khmer, text)
    text = _ensure_unit_spacing(text)

    text = _speech_punctuation(text)

    return re.sub(r"\s+", " ", text).strip()


def _speech_punctuation(text: str) -> str:
    """Keep the question, emphasis and breathing cues understood by TTS."""
    text = text.replace("！", "!").replace("？", "?")
    text = re.sub(r"\s*[–—]+\s*", ", ", text)
    text = re.sub(r"\s+-\s+", ", ", text)
    return re.sub(r"[(){}\[\]]", " ", text)


def compute_rate_for_duration(
    text: str,
    target_seconds: float,
    base_chars_per_second: float = 4.8,
    min_rate: float = -40.0,
    max_rate: float = 80.0,
    safety_margin: float = 0.90,
) -> float:
    """
    Estimate edge-tts rate% so speech roughly fits target_seconds.

    Khmer TTS with normalised numbers/country names speaks slower than
    plain Latin text, so base_chars_per_second is conservative.  Final
    duration is still corrected with ffmpeg atempo after synthesis.
    """
    if target_seconds <= 0:
        return 0.0
    char_count = len(text.replace(" ", ""))
    if char_count == 0:
        return 0.0
    usable_target = max(0.3, target_seconds * safety_margin)
    ratio = (char_count / base_chars_per_second) / usable_target
    return max(min_rate, min(max_rate, (ratio - 1.0) * 100.0))
