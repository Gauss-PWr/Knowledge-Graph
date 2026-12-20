"""
MathChunker: Markdown książki matematycznej (np. z Markera) -> chunki -> JSON.

Użycie:
    from math_chunker import MathChunker

    ch = MathChunker(max_chars=6000, max_prose=2500)
    chunks = ch.chunk(md_text, book="Øksendal, SDE", book_id=22)
    print(ch.report(chunks))
    ch.save(chunks, "oksendal.chunks.json")

    # wiele książek naraz, np. z bazy: [(book_id, tytuł, markdown), ...]
    all_chunks = ch.chunk_many(rows)

Co robi:
  1. czyści Markdown: obrazki, linki, tagi HTML (<span>, <sup>), encje; wzory LaTeX są nietknięte,
  2. dzieli na akapity - wzór $$...$$, tabela i blok kodu zawsze w jednym akapicie,
  3. grupuje akapity w sekcje według nagłówków # (ścieżka "Rozdział 2 > 2.3 Granice"),
  4. wydziela jednostki: definicja / twierdzenie (+ dowód) / przykład / uwaga / dowód / proza,
     - dowód dołącza do twierdzenia, ∎ □ QED zamyka jednostkę,
     - twierdzenie bez dowodu kończy się, gdy zaczyna się zwykły tekst (nie połyka reszty sekcji),
  5. za długie jednostki tnie tylko między akapitami, nigdy przy wzorze/tabeli ani po ':' / ',',
     a każda część twierdzenia zaczyna się od jego nagłówka,
  6. buduje chunki: id, unit_id (części jednej jednostki), sekcja, typ, numer, odwołania
     ("Theorem 2.4" -> id chunka), dowód <-> twierdzenie, prev_id / next_id, embed_text.

  7. sprząta po Markerze: żywa pagina, numery stron, przypisy -> [Przypisy] na końcu chunka,
     akapity przecięte końcem strony są sklejane, resztki typu "i", "54", "---" są pomijane,
  8. tabele: bez spacji wypełniających, długie dzielone po wierszach (z nagłówkiem tabeli),
     indeksy i spisy treści cięte po liniach; typy "index", "toc", "references" do odfiltrowania,
  9. twardy limit hard_max (domyślnie 2 * max_chars) - żaden chunk go nie przekroczy.

Style nagłówków: "Theorem 2.4.", "2.4 Theorem.", "(3) Theorem." (numer z sekcji -> 1.3.3),
"Lemma A.1", "COROLLARY.", "Proof of Theorem 2.4", polskie odpowiedniki. Dowody kończą
się na ∎ □ QED, przykłady na ● ◊ ▲.

Słowa rozpoznające typy jednostek można podać w konstruktorze (kind_words).
"""
from __future__ import annotations

import html
import json
import re
from collections import Counter
from difflib import SequenceMatcher
from dataclasses import dataclass, field

DEFAULT_KIND_WORDS = {
    "definition": ["Definition", "Definicja"],
    "theorem": ["Theorem", "Twierdzenie", "Lemma", "Lemat", "Proposition", "Propozycja",
                "Corollary", "Wniosek", "Stwierdzenie", "Claim", "Fact", "Fakt"],
    "conjecture": ["Conjecture", "Hipoteza"],
    "assumption": ["Assumption", "Założenie"],
    "proof": ["Proof", "Dowód"],
    "example": ["Example", "Przykład"],
    "remark": ["Remark", "Uwaga"],
    "exercise": ["Exercise", "Problem", "Ćwiczenie", "Zadanie"],
}
# typy, których treść (wypowiedź) zwykle kończy się po kilku akapitach
STATEMENT_KINDS = {"theorem", "definition", "conjecture", "assumption"}

# 2.4, A.1 (dodatek) albo pojedyncza WIELKA litera (Theorem A)
LABEL = r"((?-i:[A-Z])\.\d+(?:\.\d+)*|\d+(?:\.\d+)*|(?-i:[A-Z])\b)"
END_PROOF = re.compile(r"(?:∎|□|■|◻|\\square|\\Box|\\blacksquare|\\qed\b|\bQ\.?\s?E\.?\s?D\.?)\W*$", re.I)
EMPHASIS = re.compile(r"[*_]{1,3}")
HEADER = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
PAGE_MARK = re.compile(r"^\{(\d+)\}-{3,}\s*$")       # Marker z paginate_output: "{12}-----"
LIST_START = re.compile(r"^\s*(?:[-*•]\s|\(?[ivxlcdm]+\)\s|\(?[a-z]\)\s|\(?\d+\)\s|\d+\.\s)", re.I)
NUMBERED = re.compile(r"^(\d{1,3}(?:\.\d{1,3})*)\.?\s+\S")             # "3.1. The model"
EMPH_TITLE = re.compile(r"^([*_]{1,3})\s*(\d{1,3}(?:\.\d{1,3})*\.?\s+[A-ZĄĆĘŁŃÓŚŹŻ][^*_\n]{1,120}?)\s*\1$")
ITALIC_PARA = re.compile(r"^\s*[*_](?![*_]).*[^*_][*_]\s*$", re.S)   # "*...*", nie "**...**"
FOOTNOTE = re.compile(r"^\[\^[^\]]+\]:")                          # "[^3]: treść przypisu"
GLUED_PAGE = re.compile(r"^\d{1,4}(?=[a-z])(?!(?:st|nd|rd|th)\b)")      # "22in the CMP" -> "in the CMP"
SENTENCE_END = (".", "!", "?", ":", ";")
PAGE_NUMBER = re.compile(r"^\s*\d{1,4}\s*$")
EQ_TAIL = re.compile(r"(?:\$\$|\\\]|\\tag\*?\{[^}]*\}|\\q?quad|\\[,;!]|\(\d{1,3}[a-z]?\)"
                     r"|\\end\{\w+\*?\}|\\\\|[\s*_$])+$")
BACKMATTER = {
    "references": re.compile(r"\b(references|bibliography|bibliografia|literatura)\b", re.I),
    "index": re.compile(r"(?:^|\d|\W)(index|indeks|skorowidz)\W*$", re.I),      # też "658Index", "Subject Index"
    "toc": re.compile(r"^\W*(contents|table of contents|spis treści)\W*$", re.I),
}
END_EXAMPLE = re.compile(r"(?:●|◊|▲|◆|♦|◼|⊲|⊳|△)\s*\$?\s*$")             # koniec przykładu/uwagi
JUNK = re.compile(r"^[\W_]*(?:[ivxlcdm]{1,4}|\d{1,4})?[\W_]*$", re.I)       # "i", "54", "---", "*"


@dataclass
class Para:
    """Akapit Markdowna."""
    kind: str                 # "text" | "equation" | "table" | "header"
    text: str
    page: int | None = None
    level: int = 0            # poziom nagłówka (liczba #)


@dataclass
class Unit:
    """Jednostka logiczna przed cięciem na chunki: twierdzenie z dowodem, definicja, proza..."""
    kind: str = "prose"
    number: str | None = None
    title: str | None = None
    word: str | None = None   # słowo z nagłówka, np. "lemma" - odróżnia Lemma 2.3 od Theorem 2.3
    paras: list[Para] = field(default_factory=list)
    has_proof: bool = False
    proves: tuple[str | None, str] | None = None   # (słowo, numer) dowodzonego twierdzenia
    in_proof: bool = False
    depth: int = 0            # zagnieżdżone dowody wewnątrz dowodu
    inner: list = field(default_factory=list)   # (słowo, numer) lematów/uwag wewnątrz dowodu


class MathChunker:
    def __init__(self, max_chars: int = 6000, max_prose: int = 2500,
                 kind_words: dict[str, list[str]] | None = None, head_repeat: int = 300,
                 hard_max: int | None = None):
        """
        max_chars   - miękki limit znaków dla twierdzeń/definicji itp. (z dowodem)
        max_prose   - limit dla zwykłego tekstu
        kind_words  - {typ: [słowa]}; domyślnie DEFAULT_KIND_WORDS
        head_repeat - ile znaków nagłówka twierdzenia powtarzać w kolejnych częściach
        hard_max    - twardy limit znaków chunka; powyżej tnie nawet przy wzorze/tabeli
                      (domyślnie 2 * max_chars). Chroni przed obcięciem przez model embeddingów.
        """
        self.max_chars, self.max_prose, self.head_repeat = max_chars, max_prose, head_repeat
        self.hard_max = hard_max or 2 * max_chars
        kind_words = kind_words or DEFAULT_KIND_WORDS
        self._word2kind = {w.lower(): k for k, ws in kind_words.items() for w in ws}

        def alt(words):  # dłuższe najpierw, żeby "Lemma" nie przegrało z "Lem..."
            return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))

        all_w = alt(self._word2kind)
        non_proof = alt(w for w, k in self._word2kind.items() if k != "proof")
        proof = alt(w for w, k in self._word2kind.items() if k == "proof")
        # rdzenie słów do odwołań w tekście: "Definicji 2.1", "Lematu 3", "Theorems 2.4"
        self._stems = sorted({self._stem(w) for w, k in self._word2kind.items() if k != "proof"},
                             key=len, reverse=True)
        ref_w = "|".join(re.escape(s) + r"\w*" for s in self._stems)

        # "2.4 Theorem." / "2.3 Example (Nerve data)."
        self._num_first = re.compile(
            rf"^\W*(\d+(?:\.\d+)+)\s+({all_w})\b\s*(?:\(([^)]*)\))?\s*([.:])?", re.I)
        # "(3) Theorem." - numer w nawiasie, liczony od nowa w każdej sekcji (Grimmett-Stirzaker)
        self._paren_first = re.compile(
            rf"^\W*\((\d{{1,3}})\)\s+({all_w})\b\s*(?:\(([^)]*)\))?\s*([.:])?", re.I)
        # "Theorem 2.4." / "THEOREM A (Title):" - po etykiecie MUSI być kropka lub dwukropek
        self._word_first = re.compile(
            rf"^\W*({all_w})\s+{LABEL}\s*(?:\(([^)]*)\))?\s*[.:](?=\s|$)", re.I)
        # "Corollary." / "Uwaga:" - bez numeru
        self._unnumbered = re.compile(
            rf"^\W*({non_proof})\s*(?:\(([^)]*)\))?\s*[.:](?=\s|$)", re.I)
        # "Proof." / "Dowód:" / "Proof of Theorem 2.4" / "Dowód twierdzenia 2.4"
        self._proof = re.compile(
            rf"^\W*({proof})\b(?=\s*[.:—–-]|\s+of\b|\s+(?:{ref_w})\s+{LABEL})", re.I)
        self._proof_of = re.compile(
            rf"^\W*(?:{proof})\s+(?:(?:of|the)\s+)*(?:({ref_w})\s+)?{LABEL}", re.I)
        self._ref = re.compile(rf"\b({ref_w})\s+\(?{LABEL}", re.I)    # też "Theorem (1.3.3)"
        # sam nagłówek bez kropki: "## Theorem 2.4" / "### Lemat 3 (Fatou)"
        self._bare = re.compile(rf"^\W*({non_proof})\s+{LABEL}\s*(?:\(([^)]*)\))?\W*$", re.I)

    # ------------------------------------------------------------------ API
    def chunk(self, md: str, book: str, book_id: int | str = 0) -> list[dict]:
        """Markdown jednej książki -> lista chunków (dicty gotowe do JSON-a)."""
        paras = self._paragraphs(self._clean(md))
        nested = self._uses_qed(paras)
        units = []  # (ścieżka sekcji, jednostka)
        for path, section_paras in self._sections(paras):
            units += [(path, u) for u in self._units(section_paras, nested, path)]
        return self._build(units, book, book_id)

    def chunk_many(self, books) -> list[dict]:
        """books: iterowalne (book_id, tytuł, markdown). Pomija książki bez tekstu."""
        out = []
        for book_id, title, md in books:
            if md:
                out += self.chunk(md, title, book_id)
        return out

    @staticmethod
    def save(chunks: list[dict], path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(chunks, f, ensure_ascii=False, indent=2)

    @staticmethod
    def load(path: str) -> list[dict]:
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    # ------------------------------------------------------ 1. czyszczenie
    @staticmethod
    def _clean(md: str) -> str:
        """Usuwa obrazki, linki, tagi HTML i encje. Wzory $...$ / $$...$$ są chronione,
        żeby '<' albo '&' w LaTeX-u nie zostały potraktowane jak HTML."""
        store = []

        def keep(m):
            store.append(m.group(0))
            return f"\x00{len(store) - 1}\x00"

        md = md.replace("\r\n", "\n").replace("\r", "\n")
        md = re.sub(r"\$\$.*?\$\$", keep, md, flags=re.S)
        md = re.sub(r"(?<![\\$])\$(?!\s)[^$\n]+?(?<![\\\s])\$(?!\$)", keep, md)
        md = MathChunker._strip_running_heads(md)                       # nagłówki stron
        md = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", md)                     # obrazki
        md = re.sub(r"(?<!!)\[([^\]]+)\]\([^)]*\)", r"\1", md)           # linki -> sam tekst
        md = re.sub(r"(?m)^[ \t]*<sup>\s*([^<]*?)\s*</sup>\s*", r"[^\1]: ", md, flags=re.I)  # treść przypisu
        md = re.sub(r"<sup>\s*([^<]*?)\s*</sup>", r"[^\1]", md, flags=re.I)  # odnośnik¹ -> [^1]
        md = re.sub(r"(?m)^[ \t]*(?:-{3,}|\*{3,}|_{3,})[ \t]*$", "", md)      # linie poziome ---
        md = re.sub(r"</?(?:span|a|sub|div|p|b|i|u|em|strong|small|font)\b[^>]*>", "", md, flags=re.I)
        md = re.sub(r"<br\s*/?>", " ", md, flags=re.I)
        md = html.unescape(md)
        md = re.sub(r"[ \t]+\n", "\n", md)
        md = re.sub(r"\n{3,}", "\n\n", md)
        return re.sub(r"\x00(\d+)\x00", lambda m: store[int(m.group(1))], md)

    @staticmethod
    def _strip_running_heads(md: str) -> str:
        """Usuwa żywą paginę (powtarzający się nagłówek/stopkę strony) i numery stron.
        Pagina = linia, której litery powtarzają się >= 3 razy w dokumencie. Usuwana jest
        też, gdy Marker przykleił ją do początku akapitu ("110*F. Author/Journal...*Remark")."""
        def letters(t):
            return "".join(ch for ch in t.lower() if ch.isalpha())

        lines = md.split("\n")
        counts = Counter(letters(l) for l in lines
                         if l.strip() and len(l) < 200 and "\x00" not in l and not l.lstrip().startswith("|"))
        # pagina: krótka linia powtarzana co stronę; max 10 najczęstszych kandydatów
        heads = [k for k, n in counts.most_common(10) if n >= 3 and 12 <= len(k) <= 150]
        if not heads:
            return "\n".join(l for l in lines if not PAGE_NUMBER.match(l))

        def similar(a, b):
            return a[:2] == b[:2] and SequenceMatcher(None, a, b).ratio() >= 0.85

        out = []
        for line in lines:
            if PAGE_NUMBER.match(line):
                continue
            L = letters(line)
            if any(similar(L, h) for h in heads):              # sama pagina w linii
                continue
            for h in heads:                                     # pagina przyklejona na początku
                if L[:2] != h[:2]:
                    continue
                best = max(range(max(1, len(h) - 3), len(h) + 4),
                           key=lambda k: SequenceMatcher(None, L[:k], h).ratio())
                if len(L) > best and similar(L[:best], h):
                    seen, cut = 0, 0
                    for i, ch in enumerate(line):
                        if ch.isalpha():
                            seen += 1
                            if seen == best:
                                cut = i + 1
                                break
                    rest = re.sub(r"^[\s\d.,()\-–—/]*", "", line[cut:])
                    stars = len(rest) - len(rest.lstrip("*_"))
                    line = rest[1:] if stars % 2 else rest        # domknięcie kursywy paginy
                    break
            out.append(line)
        return "\n".join(out)

    # -------------------------------------------------------- 2. akapity
    def _paragraphs(self, md: str) -> list[Para]:
        """Pusta linia kończy akapit - ale nie wewnątrz $$...$$ ani bloku kodu ```."""
        paras, buf, page = [], [], None
        in_math = in_code = False

        def flush():
            text = "\n".join(buf).strip()
            buf.clear()
            if not text:
                return
            m = EMPH_TITLE.match(text)
            if JUNK.match(text):                          # resztki: "i", "54", "---"
                return
            if FOOTNOTE.match(text):
                paras.append(Para("footnote", text, page))
            elif m and "\n" not in text and not self._classify(text)[0]:
                paras.append(Para("header", m.group(2).strip(), page, 0))   # "**4. Tytuł**"
            elif text.startswith("$$") and text.endswith("$$"):
                paras.append(Para("equation", text, page))
            elif text.startswith("|"):
                paras.extend(Para("table", t, page) for t in self._split_table(text, self.max_prose))
            elif len(text) > self.max_prose and not text.startswith("```"):
                paras.extend(Para("text", t, page) for t in self._split_sentences(text, self.max_prose))
            else:
                paras.append(Para("text", text, page))

        for line in md.split("\n"):
            if not in_math and not in_code:
                if m := PAGE_MARK.match(line):
                    flush()
                    page = int(m.group(1)) + 1
                    continue
                if m := HEADER.match(line):
                    flush()
                    title = EMPHASIS.sub("", m.group(2)).strip()
                    if title:
                        paras.append(Para("header", title, page, len(m.group(1))))
                    continue
                if not line.strip():
                    flush()
                    continue
            buf.append(line)
            if line.lstrip().startswith("```"):
                in_code = not in_code
            elif not in_code and line.count("$$") % 2:
                in_math = not in_math
        flush()
        # akapit przerwany końcem strony (często z przypisami pomiędzy): poprzedni bez kropki,
        # następny od małej litery (ew. z przyklejonym numerem strony "22in") -> sklej.
        # Przypisy idą za sklejony akapit; "embed-" + "ding" -> "embedding".
        joined, held, prev = [], [], None
        for p in paras:
            if p.kind == "footnote":
                held.append(p)
                continue
            text = GLUED_PAGE.sub("", p.text) if p.kind == "text" else p.text
            if (prev and prev.kind == p.kind == "text" and text[:1].islower()
                    and not prev.text.rstrip().endswith(SENTENCE_END)):
                if re.search(r"[a-z]-$", prev.text):
                    prev.text = prev.text[:-1] + text
                else:
                    prev.text = prev.text.rstrip() + " " + text
                joined += held
            else:
                joined += held
                joined.append(p)
                prev = p
            held = []
        return joined + held

    @staticmethod
    def _split_sentences(text: str, limit: int) -> list[str]:
        """Ogromny akapit (np. zepsuty OCR) -> kawałki <= limit, cięte na końcu zdania,
        nigdy w środku wzoru $...$."""
        cuts = [m.end() for m in re.finditer(r"[.!?]\s+(?=[A-ZĄĆĘŁŃÓŚŹŻ])", text)
                if text.count("$", 0, m.end()) % 2 == 0]
        parts, start, last = [], 0, 0
        for c in cuts:
            if c - start > limit and last > start:
                parts.append(text[start:last].strip())
                start = last
            last = c
        if len(text) - start > limit and last > start:
            parts.append(text[start:last].strip())
            start = last
        parts.append(text[start:].strip())
        out = []
        for p in parts:                       # bez kropek (indeks, lista): tnij po liniach, potem po spacjach
            out += MathChunker._pack(p.split("\n"), "\n", limit) if len(p) > limit else [p]
        out = [q for p in out for q in (MathChunker._pack(p.split(" "), " ", limit) if len(p) > limit else [p])]
        return [p for p in out if p.strip()]

    @staticmethod
    def _pack(pieces: list[str], sep: str, limit: int) -> list[str]:
        """Skleja kawałki w grupy <= limit (pojedynczy za duży kawałek zostaje sam)."""
        groups, cur = [], ""
        for piece in pieces:
            if cur and len(cur) + len(sep) + len(piece) > limit:
                groups.append(cur)
                cur = piece
            else:
                cur = cur + sep + piece if cur else piece
        return groups + ([cur] if cur else [])

    @staticmethod
    def _split_table(text: str, limit: int) -> list[str]:
        """Tabela Markdown: usuwa spacje wypełniające komórki i dzieli długą tabelę
        na kawałki po wierszach - każdy kawałek zaczyna się od nagłówka tabeli."""
        lines = [re.sub(r"-{3,}", "---", re.sub(r" {2,}", " ", l.strip())) for l in text.split("\n")]
        if len("\n".join(lines)) <= limit:
            return ["\n".join(lines)]
        has_sep = len(lines) > 1 and re.fullmatch(r"[|\s:-]+", lines[1])
        head, rows = (lines[:2], lines[2:]) if has_sep else ([], lines)
        size = limit - len("\n".join(head)) - 1
        return ["\n".join(head + chunk.split("\n")) for chunk in MathChunker._pack(rows, "\n", max(size, 200))]

    # --------------------------------------------------------- 3. sekcje
    def _sections(self, paras: list[Para]) -> list[tuple[list[str], list[Para]]]:
        """Grupuje akapity pod nagłówkami. Nagłówek typu '## Theorem 2.4.' to początek
        jednostki, nie sekcja - zamieniany jest na zwykły akapit."""
        sections, stack, cur = [], [], []
        # poziom z numeracji ("3.1." -> głębokość 2), bo Marker myli liczbę '#'
        offsets = [p.level - len(m.group(1).split(".")) for p in paras
                   if p.kind == "header" and p.level and (m := NUMBERED.match(p.text))]
        base = Counter(offsets).most_common(1)[0][0] if offsets else 0   # typowe przesunięcie
        for p in paras:
            if p.kind == "header" and (m := NUMBERED.match(p.text)):
                p.level = max(1, base + len(m.group(1).split(".")))
            elif p.kind == "header" and not p.level:
                p.level = 1
            if p.kind == "header":
                kind, _, _, rest = self._classify(p.text)
                if kind and (kind == "proof" or not rest.strip() or rest.lstrip()[:1] in ".:"):
                    cur.append(Para("text", p.text, p.page))
                    continue
                if self._bare.match(p.text):          # "Theorem 2.4" bez kropki -> dopisz ją
                    cur.append(Para("text", p.text.rstrip() + ".", p.page))
                    continue
                if cur:
                    sections.append(([t for _, t in stack], cur))
                    cur = []
                while stack and stack[-1][0] >= p.level:
                    stack.pop()
                stack.append((p.level, p.text))
                continue
            cur.append(p)
        if cur:
            sections.append(([t for _, t in stack], cur))
        return sections

    # ---------------------------------------------- 4. jednostki matematyczne
    def _classify(self, text: str):
        """(kind, number, title, rest) - rest to tekst po nagłówku jednostki.
        'Theorem 2.41 is only useful...' (odwołanie w zdaniu) NIE jest nagłówkiem."""
        head = EMPHASIS.sub("", text[:300])   # "**Theorem 2.4.**" -> "Theorem 2.4."
        if m := self._num_first.match(head):
            rest = (m.group(4) or "") + head[m.end():]
            return self._word2kind[m.group(2).lower()], m.group(1), m.group(3), rest
        if m := self._paren_first.match(head):
            rest = (m.group(4) or "") + head[m.end():]
            return self._word2kind[m.group(2).lower()], f"({m.group(1)})", m.group(3), rest
        if m := self._proof.match(head):
            return "proof", None, None, head[m.end():]
        if m := self._word_first.match(head):
            return self._word2kind[m.group(1).lower()], m.group(2), m.group(3), head[m.end() - 1:]
        if m := self._unnumbered.match(head):
            return self._word2kind[m.group(1).lower()], None, m.group(2), head[m.end() - 1:]
        return None, None, None, ""

    def _header_word(self, text: str) -> str | None:
        """Słowo z nagłówka jednostki, sprowadzone do rdzenia: 'Lematu' -> 'lemat'."""
        m = re.match(r"^\W*(?:\(?\d+(?:\.\d+)*\)?\s+)?(\w+)", EMPHASIS.sub("", text[:100]))
        return self._canon(m.group(1)) if m else None

    def _uses_qed(self, paras: list[Para]) -> bool:
        """Czy książka konsekwentnie kończy dowody znakiem ∎ / □ / QED?
        Wtedy dowód trwa aż do tego znaku, nawet gdy w środku jest lemat albo uwaga."""
        starts = sum(1 for p in paras if p.kind == "text" and self._classify(p.text)[0] == "proof")
        ends = sum(1 for p in paras if p.kind != "header" and END_PROOF.search(p.text.rstrip()))
        return starts > 0 and ends >= 0.8 * starts

    def _units(self, paras: list[Para], nested: bool = False, path: list[str] | None = None) -> list[Unit]:
        units, cur, last_thm = [], None, None
        # numer sekcji do numerów w nawiasie: "(3) Theorem" w sekcji "1.3" -> "1.3.3"
        sec_no = next((m.group(1) for t in reversed(path or []) if (m := NUMBERED.match(t))), None)

        def qualify(num):
            if num and num.startswith("("):
                return f"{sec_no}.{num[1:-1]}" if sec_no else num[1:-1]
            return num

        def close():
            nonlocal cur
            if cur and cur.paras:
                units.append(cur)
            cur = None

        for p in paras:
            if p.kind == "footnote":                    # przypis zostaje w bieżącej jednostce
                if cur is None:
                    cur = Unit()
                cur.paras.append(p)
                continue
            kind, num, title, _ = self._classify(p.text) if p.kind == "text" else (None,) * 4
            num = qualify(num)
            if nested and kind and cur and cur.in_proof:
                # lemat / uwaga / dowód WEWNĄTRZ dowodu - zostaje w nim aż do ∎
                if kind == "proof":
                    cur.depth += 1
                elif num:
                    cur.inner.append((self._header_word(p.text), num))
                cur.paras.append(p)
                if END_PROOF.search(p.text.rstrip()):
                    if cur.depth:
                        cur.depth -= 1
                    else:
                        close()
                continue
            if kind == "proof":
                m = self._proof_of.match(EMPHASIS.sub("", p.text[:300]))
                target = (self._canon(m.group(1)) if m.group(1) else None, m.group(2)) if m else None
                if cur and cur.kind == "theorem" and not cur.in_proof and (
                        target is None or target[1] == cur.number):
                    cur.has_proof = cur.in_proof = True        # dowód bieżącego twierdzenia
                else:
                    close()
                    if target is None and last_thm and not last_thm.has_proof:
                        target = (last_thm.word, last_thm.number) if last_thm.number else None
                    cur = Unit("proof", proves=target, in_proof=True)
            elif kind:
                close()
                cur = Unit(kind, num, title, word=self._header_word(p.text))
                last_thm = cur if kind == "theorem" else None
            elif cur and cur.kind in STATEMENT_KINDS and not cur.in_proof and not self._continues(cur, p):
                close()                                         # koniec wypowiedzi twierdzenia
            if cur is None:
                cur = Unit()
            cur.paras.append(p)
            if cur.in_proof and END_PROOF.search(p.text.rstrip()):
                if cur.depth:
                    cur.depth -= 1
                else:
                    close()                                     # ∎ zamyka dowód
            elif cur and cur.kind in ("example", "remark", "exercise") and END_EXAMPLE.search(p.text.rstrip()):
                close()                                         # ● zamyka przykład
        close()
        return units

    def _continues(self, unit: Unit, p: Para) -> bool:
        """Czy akapit p to dalszy ciąg wypowiedzi twierdzenia/definicji?
        Tak, jeśli: to wzór/tabela/lista, zaczyna się małą literą, poprzedni akapit
        nie skończył zdania (brak kropki, np. ':' albo wzór bez kropki), albo jednostka
        ma na razie tylko sam nagłówek ("Theorem 2.4." w osobnej linii)."""
        if p.kind in ("equation", "table") or LIST_START.match(p.text):
            return True
        if EMPHASIS.sub("", p.text).lstrip(" $")[:1].islower():
            return True
        if ITALIC_PARA.match(p.text):                   # cały akapit kursywą = treść twierdzenia
            return True
        body = [q for q in unit.paras if q.kind != "footnote"]
        if len(body) == 1 and not self._classify(body[0].text)[3].strip(" .:—–-"):
            return True
        tail = EQ_TAIL.sub("", body[-1].text) if body else ""     # bez "$$", "\tag{16}", "\quad (9)"...
        if not tail.endswith((".", "!", "?")):
            return True
        # poprzedni akapit skończył zdanie, nowy zaczyna się wielką literą. Zamknij jednostkę
        # tylko, gdy nowy akapit to pełne zdanie - urwany przed wzorem ("Let ... such that")
        # to wciąż treść twierdzenia.
        return not EQ_TAIL.sub("", p.text).endswith((".", "!", "?", ":", ";"))

    # --------------------------------------------------- 5. cięcie długich
    def _split_long(self, unit: Unit) -> list[tuple[str, int | None]]:
        """Tnie tylko między akapitami; nie przy wzorze/tabeli i nie po ':' ','.
        Kolejne części twierdzenia zaczynają się od jego nagłówka. -> [(tekst, strona)]"""
        prose = unit.kind == "prose"
        limit = self.max_prose if prose else self.max_chars
        head = unit.paras[0].text[: self.head_repeat] + " (…)"
        parts, buf, size, page, notes = [], [], 0, None, []
        prev = None

        def flush():
            text = "\n\n".join(buf)
            if notes:
                text += ("\n\n" if text else "") + "[Przypisy]\n" + "\n".join(notes)
            parts.append((text, page))

        for p in unit.paras:
            if p.kind == "footnote":
                notes.append(p.text)
                continue
            # nie tnij: przy wzorze, tuż po tabeli, po ':' ','; przed tabelą tylko gdy nie ma podpisu
            can_split = (buf and p.kind != "equation"
                         and prev.kind not in ("equation", "table")
                         and not prev.text.rstrip().endswith((":", ","))
                         and (p.kind != "table" or len(prev.text) > 200))
            force = buf and size + len(p.text) > self.hard_max   # twardy limit: tnij mimo wszystko
            if size + len(p.text) > limit and (can_split or force):
                flush()
                buf, size, page, notes = ([] if prose else [head]), 0, None, []
            page = page if page is not None else p.page
            buf.append(p.text)
            size += len(p.text)
            prev = p
        flush()
        return parts

    # ------------------------------------------------------ 6. budowa chunków
    def _build(self, units: list[tuple[list[str], Unit]], book: str, book_id) -> list[dict]:
        chunks, by_word, by_num = [], {}, {}
        for ui, (path, u) in enumerate(units):
            section = " > ".join(path)
            kind = u.kind
            if kind == "prose":
                for name, rx in BACKMATTER.items():
                    if any(rx.search(t) for t in path):
                        kind = name
            unit_id = f"{book_id}-u{ui}"
            label = " ".join(x for x in (kind, u.number, u.title) if x)
            parts = self._split_long(u)
            for pi, (text, page) in enumerate(parts):
                cid = f"{book_id}-{len(chunks)}"
                chunks.append({
                    "id": cid, "book_id": book_id, "chunk_index": len(chunks),
                    "unit_id": unit_id, "part": pi + 1, "parts": len(parts),
                    "book": book, "section": section, "page": page,
                    "kind": kind, "number": u.number, "title": u.title,
                    "has_proof": u.has_proof,
                    "contains": [n for _, n in u.inner],
                    "proves": u.proves[1] if u.proves else None,
                    "text": text,
                    "embed_text": f"Książka: {book} | {section} | {label}\n{text}",
                    "_proves": u.proves,
                })
            first = chunks[-len(parts)]["id"]
            labels = ([(u.word, u.number)] if u.number and kind != "proof" else []) + u.inner
            for w, n in labels:                  # numer -> pierwszy chunk jednostki
                by_word.setdefault((w, n), first)
                by_num.setdefault(n, []).append(first)

        by_id = {c["id"]: c for c in chunks}
        by_unit = {}
        for c in chunks:
            by_unit.setdefault(c["unit_id"], []).append(c)

        def resolve(word, number):
            if (word, number) in by_word:
                return by_word[(word, number)]
            ids = by_num.get(number, [])
            return ids[0] if len(ids) == 1 else None     # niejednoznaczny numer -> brak linku

        for i, c in enumerate(chunks):
            refs = []
            for w, n in self._ref.findall(c["text"]):
                target = resolve(self._canon(w), n)
                if target and by_id[target]["unit_id"] != c["unit_id"] and target not in refs:
                    refs.append(target)
            proves = c.pop("_proves")
            if proves and (target := resolve(*proves)):
                if target in refs:
                    refs.remove(target)
                refs.insert(0, target)
                for d in by_unit[by_id[target]["unit_id"]]:   # twierdzenie wie, że ma dowód
                    d["has_proof"] = True
            c["refs"] = refs
            c["prev_id"] = chunks[i - 1]["id"] if i else None
            c["next_id"] = chunks[i + 1]["id"] if i + 1 < len(chunks) else None
        return chunks

    def _stem(self, word: str) -> str:
        w = word.lower()
        return w[:-2] if len(w) >= 6 else w     # krótkich nie skracamy: "fact" != "factor"

    def _canon(self, word: str) -> str | None:
        """Dowolna forma słowa -> rdzeń: 'Lematu' / 'Lemma' -> 'lem', 'Twierdzenia' -> 'twierdzeni'."""
        w = word.lower()
        return next((s for s in self._stems if w.startswith(s)), None)

    # ---------------------------------------------------- raport kontrolny
    @staticmethod
    def report(chunks: list[dict], max_chars: int = 6000) -> str:
        """Krótki raport jakości dla chunków jednej lub wielu książek."""
        if not chunks:
            return "RAPORT: brak chunków - pusty tekst?"
        lines = []
        for book_id in dict.fromkeys(c["book_id"] for c in chunks):
            cs = [c for c in chunks if c["book_id"] == book_id]
            kinds = Counter(c["kind"] for c in cs)
            lens = sorted(len(c["text"]) for c in cs)
            thm = [c for c in cs if c["kind"] == "theorem" and c["part"] == 1]
            lines.append(
                f"[{book_id}] {cs[0]['book']}: {len(cs)} chunków, {len({c['unit_id'] for c in cs})} jednostek\n"
                f"  typy: {dict(kinds)}\n"
                f"  znaki: min {lens[0]} / mediana {lens[len(lens) // 2]} / max {lens[-1]}; "
                f"> {int(max_chars * 1.3)}: {sum(L > max_chars * 1.3 for L in lens)}; "
                f"< 150: {sum(L < 150 for L in lens)}")
            if thm:
                lines.append(f"  twierdzenia: {len(thm)}, z dowodem: {sum(c['has_proof'] for c in thm)}")
            if all(k in ("prose", "references", "index") for k in kinds):
                lines.append("  UWAGA: nie rozpoznano żadnych twierdzeń/definicji - inny styl nagłówków?")
        return "\n".join(lines)