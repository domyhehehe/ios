# coding: utf-8
import re
import csv
import os
import sys
import io
from bs4 import BeautifulSoup, NavigableString, Tag
import pasteboard

# =====================
# Settings
# =====================
ENABLE_CSV_EXPORT = True
COPY_SUBJECT_PK_TO_CLIPBOARD = True  # 主役PrimaryKeyだけをコピー
CSV_FILE_ENCODING = "cp932"          # blood.csv はExcel互換を優先
BLOOD_CSV_NAME = "blood.csv"

# =====================
# URL normalize
# =====================
PEDIGREEQUERY_BASE = "https://www.pedigreequery.com"
NETKEIBA_BASE = "https://db.netkeiba.com"
NETKEIBA_SP_BASE = "https://db.sp.netkeiba.com"


def _abs_pedigreequery_url(href: str) -> str:
    if not href:
        return ""
    href = href.strip()
    if not href:
        return ""
    low = href.lower()
    if low.startswith("javascript:") or href == "/":
        return ""
    if low.startswith("http://") or low.startswith("https://"):
        return href
    if href.startswith("/"):
        return PEDIGREEQUERY_BASE + href
    return PEDIGREEQUERY_BASE + "/" + href.lstrip("/")


def _abs_netkeiba_url(href: str) -> str:
    if not href:
        return ""
    href = href.strip()
    if not href:
        return ""
    low = href.lower()
    if low.startswith("javascript:") or href == "/":
        return ""
    if low.startswith("http://") or low.startswith("https://"):
        return href
    if href.startswith("/"):
        return NETKEIBA_SP_BASE + href
    return NETKEIBA_SP_BASE + "/" + href.lstrip("/")


def _normalize_netkeiba_subject_href(href: str) -> str:
    """
    /horse/ped/ID/ -> /horse/ID/
    絶対URLも許容してパスだけに落とす
    """
    if not href:
        return ""
    s = href.strip()
    if not s:
        return ""
    s = re.sub(r"^https?://[^/]+", "", s, flags=re.I).strip()

    m = re.search(r"/horse/ped/([0-9a-zA-Z]+)/", s)
    if m:
        return f"/horse/{m.group(1)}/"

    if re.match(r"^/horse/[0-9a-zA-Z]+$", s):
        s += "/"
    return s


def _extract_netkeiba_subject_href(soup_obj):
    a = soup_obj.select_one("div.NameBox a[href*='/horse/']")
    if a and a.get("href"):
        return _normalize_netkeiba_subject_href(a["href"])

    link = soup_obj.find("link", rel=lambda v: v and "canonical" in v.lower())
    if link and link.get("href"):
        return _normalize_netkeiba_subject_href(link["href"])

    og = soup_obj.find("meta", property="og:url")
    if og and og.get("content"):
        return _normalize_netkeiba_subject_href(og["content"])

    return ""


# =====================
# Common utils
# =====================
def clean_horse_name(name: str) -> str:
    """
    表示用（CSVの Horse Name など）: 大文字化しない。
    """
    if not name:
        return ""
    return (
        str(name)
        .replace("　", " ")
        .replace("\u00A0", " ")
        .replace("\n", " ")
        .replace("\r", " ")
        .replace("\t", " ")
        .strip()
    )


def normalize_horse_key_name(name: str) -> str:
    """
    PK生成用（NAME/NAMEYEAR）: 大文字化して揺れを潰す。
    """
    return clean_horse_name(name).upper() if name else ""


YEAR_4DIGIT_RE = re.compile(r"(\d{4})")


def _year_digits(y: str) -> str:
    if not y:
        return ""
    m = YEAR_4DIGIT_RE.search(str(y))
    return m.group(1) if m else ""


CSV_HEADER = ["PrimaryKey", "Sire", "Dam", "Sex", "Color", "Year", "Details", "URL", "Horse Name"]

# ---------------------
# pedigreequery country suffix helpers
# ---------------------
COUNTRY_IN_TEXT_RE = re.compile(r"\(\s*([A-Za-z]{2,4})\s*\)")


def _country_token_after(tag):
    """
    pedigreequery: <a>NAME</a> の“後”に出る (USA) を拾う。
    next_sibling 1発ではなく「後続要素を走査」する。
    """
    if not tag:
        return ""

    start = tag
    if isinstance(tag.parent, Tag) and tag.parent.name == "b":
        start = tag.parent

    for el in start.next_elements:
        if el is start:
            continue
        if isinstance(el, Tag):
            continue
        if isinstance(el, NavigableString):
            s = str(el).strip()
            if not s:
                continue
            m = COUNTRY_IN_TEXT_RE.search(s)
            if m:
                return m.group(1).strip().upper()
    return ""


def _display_name_with_country(a_tag):
    base = clean_horse_name(a_tag.get_text(strip=True)) if a_tag else ""
    c = _country_token_after(a_tag) if a_tag else ""
    return f"{base} ({c})" if (base and c) else base


# ---------------------
# PK utils
# ---------------------
def _normalize_href_for_pk(href: str) -> str:
    if not href:
        return ""
    s = href.strip()
    if s.upper().startswith("HREF:"):
        s = s.split(":", 1)[1].strip()
    s = re.sub(r"^https?://[^/]+", "", s, flags=re.I).strip().lower()
    if s.startswith("javascript:") or s == "/":
        return ""
    return s.lstrip("/")


def _pk_from_key_tuple(key_tuple):
    if not key_tuple:
        return ""
    t = key_tuple[0]
    if t == "HREF":
        href = (key_tuple[1] or "")
        return _normalize_href_for_pk(href)
    if t == "NAMEYEAR":
        nm, yy = key_tuple[1]
        nm = normalize_horse_key_name(nm)
        yy = _year_digits((yy or "").strip())
        return f"{nm}:{yy}" if nm and yy else (f"N:{nm}" if nm else "")
    if t == "NAME":
        nm = normalize_horse_key_name(key_tuple[1])
        return f"{nm}" if nm else ""
    return str(key_tuple)


def upsert_row(rows_by_pk, row):
    pk = row.get("PrimaryKey", "")
    if pk is None or pk == "":
        return
    if pk not in rows_by_pk:
        rows_by_pk[pk] = row
        return
    cur = rows_by_pk[pk]
    for k, v in row.items():
        if (cur.get(k) in (None, "", "不明")) and v not in (None, "", "不明"):
            cur[k] = v


def dump_rows_as_csv(rows_by_pk):
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(CSV_HEADER)
    for pk in sorted(rows_by_pk.keys()):
        r = rows_by_pk[pk]
        w.writerow([r.get(h, "") for h in CSV_HEADER])
    return out.getvalue()


def _ensure_founder(rows_by_pk):
    # PrimaryKey が空だと upsert_row が何もしないので、直に入れる
    if "" not in rows_by_pk:
        rows_by_pk[""] = {
            "PrimaryKey": "",
            "Sire": "",
            "Dam": "",
            "Sex": "",
            "Color": "",
            "Year": "",
            "Details": "",
            "URL": "",
            "Horse Name": "",
        }


# =====================
# blood.csv upsert (PK unique) + 主役PKは常に最新化
# =====================
def append_unique_csv(csv_text: str, filepath: str, subject_pk: str):
    """
    - PK重複は作らない（常に1件）
    - ただし「主役PK(subject_pk)」は、既に存在していても行を最新で上書きする
    - それ以外の既存PKは触らず、新規PKのみ追加する
    """
    if not csv_text.strip():
        return

    src = io.StringIO(csv_text)
    r = csv.reader(src)
    rows = list(r)
    if not rows:
        return

    header = rows[0]
    new_rows = rows[1:]

    # 既存CSVをPK->rowでロード
    rows_by_pk = {}
    if os.path.exists(filepath):
        with open(filepath, "r", encoding=CSV_FILE_ENCODING, errors="replace", newline="") as f:
            rr = csv.reader(f)
            for i, row in enumerate(rr):
                if i == 0:
                    continue
                if not row:
                    continue
                pk = (row[0] or "").strip()
                if pk:
                    rows_by_pk[pk] = row

    # 新CSVを反映
    for row in new_rows:
        if not row:
            continue
        pk = (row[0] or "").strip()
        if not pk:
            continue

        if subject_pk and pk == subject_pk:
            # ★主役PKは常に最新化（上書き）
            rows_by_pk[pk] = row
        elif pk not in rows_by_pk:
            # ★それ以外は新規のみ追加
            rows_by_pk[pk] = row
        # 既存PK（主役以外）は無視

    # 書き戻し（PKは一意のまま）
    with open(filepath, "w", encoding=CSV_FILE_ENCODING, errors="replace", newline="") as f:
        ww = csv.writer(f, lineterminator="\n")
        ww.writerow(header)
        for pk in sorted(rows_by_pk.keys()):
            ww.writerow(rows_by_pk[pk])


# =====================
# netkeiba pedigree -> CSV
# =====================
def _extract_year_near_br(td_tag) -> str:
    """
    netkeiba血統表: <a>NAME<br/>YYYY</a> の YYYY を頑丈に拾う。
    """
    br = td_tag.find("br") if td_tag else None
    if not br:
        return ""
    cur = br.next_sibling
    for _ in range(10):
        if cur is None:
            break
        if isinstance(cur, NavigableString):
            s = str(cur).strip()
            y = _year_digits(s)
            if y:
                return y
        elif isinstance(cur, Tag):
            s = cur.get_text(" ", strip=True)
            y = _year_digits(s)
            if y:
                return y
        cur = cur.next_sibling
    return ""


def _extract_year_from_td_text(td_tag) -> str:
    """
    改行位置に依存せず、td全体テキストから生年(4桁)を拾う。
    """
    if not td_tag:
        return ""
    txt = td_tag.get_text(" ", strip=True)
    m = re.search(r"\b(18|19|20)\d{2}\b", txt)
    return m.group(0) if m else ""


NETKEIBA_COLOR_RE = re.compile(r"(青鹿毛|黒鹿毛|鹿毛|栗毛|芦毛|青毛|白毛)")


def _extract_color_from_td_text(td_tag) -> str:
    if not td_tag:
        return ""
    txt = td_tag.get_text(" ", strip=True)
    m = NETKEIBA_COLOR_RE.search(txt)
    return m.group(1) if m else ""


def _horse_id_from_any_href(href: str) -> str:
    if not href:
        return ""
    s = href.strip()
    if not s:
        return ""
    s = re.sub(r"^https?://[^/]+", "", s, flags=re.I).strip()
    m = re.search(r"/horse/(?:ped/)?([0-9a-zA-Z]+)/", s)
    return m.group(1) if m else ""


def _build_netkeiba_mareline_details_map(soup_obj):
    details_by_id = {}

    blocks = soup_obj.select("div.MarelineChild01, div.MarelineChild_Horse, div.MarelineChild_Horse.PointBoba")
    for block in blocks:
        a = block.select_one("a.Name[href*='/horse/']")
        if not a or not a.get("href"):
            continue
        hid = _horse_id_from_any_href(a["href"])
        if not hid:
            continue

        jp_name = a.get_text(" ", strip=True)

        sex = ""
        year = ""
        color = ""
        hist = block.select_one("div.History")
        if hist:
            sspan = hist.select_one("span.BobaColor") or hist.select_one("span.HinbaColor")
            if sspan:
                sex = sspan.get_text(" ", strip=True)

            txt = hist.get_text(" ", strip=True)
            m = re.search(r"\b(18|19|20)\d{2}\b", txt)
            if m:
                year = m.group(0)

            m2 = re.search(r"(青鹿毛|黒鹿毛|鹿毛|栗毛|芦毛|青毛|白毛)", txt)
            if m2:
                color = m2.group(1)

        en_country = ""
        full_txt = block.get_text("\n", strip=True)
        for line in [x.strip() for x in full_txt.splitlines() if x.strip()]:
            if re.search(r"[A-Za-z].*\(.{1,3}\)", line):
                if re.search(r"\b(18|19|20)\d{2}\b", line):
                    continue
                if re.fullmatch(r"[ぁ-んァ-ン一-龥0-9\s（）()・\-]+", line):
                    continue
                en_country = line
                break

        cur = details_by_id.get(hid, {})
        if jp_name and not cur.get("jp_name"):
            cur["jp_name"] = jp_name
        if sex and not cur.get("sex"):
            cur["sex"] = sex
        if year and not cur.get("year"):
            cur["year"] = year
        if color and not cur.get("color"):
            cur["color"] = color
        if en_country and not cur.get("en_country"):
            cur["en_country"] = en_country

        details_by_id[hid] = cur

    return details_by_id


def _parse_netkeiba_td_struct(td_tag, mareline_map=None):
    if not td_tag:
        return {"name_disp": "", "name_key": "", "year": "", "sex": "", "color": "", "href": "", "key": None, "hid": ""}
    name_tag = td_tag.find("a")
    if not name_tag:
        return {"name_disp": "", "name_key": "", "year": "", "sex": "", "color": "", "href": "", "key": None, "hid": ""}

    if name_tag.find("br"):
        name_parts = [text.strip() for text in name_tag.stripped_strings]
        name_disp = name_parts[0] if name_parts else ""
    else:
        name_disp = name_tag.get_text(strip=True)

    year = _extract_year_from_td_text(td_tag) or _extract_year_near_br(td_tag)

    href = ""
    if name_tag.has_attr("href"):
        href = (name_tag["href"] or "").strip()
        low = href.lower()
        if low.startswith("javascript:") or href == "/":
            href = ""

    hid = _horse_id_from_any_href(href) if href else ""

    sex = ""
    td_classes = td_tag.get("class") or []
    if "Male" in td_classes:
        sex = "牡"
    elif "Female" in td_classes:
        sex = "牝"

    color = _extract_color_from_td_text(td_tag)

    if mareline_map and hid and hid in mareline_map:
        d = mareline_map[hid]
        if d.get("year"):
            year = d["year"]
        if d.get("sex"):
            sex = d["sex"]
        if d.get("color"):
            color = d["color"]

    name_key = normalize_horse_key_name(name_disp)
    if href:
        key = ("HREF", href.lower())
    elif name_key and year:
        key = ("NAMEYEAR", (name_key, year))
    elif name_key:
        key = ("NAME", name_key)
    else:
        key = None

    return {
        "name_disp": clean_horse_name(name_disp),
        "name_key": name_key,
        "year": _year_digits(year),
        "sex": sex,
        "color": color,
        "href": href,
        "key": key,
        "hid": hid,
    }


def _build_netkeiba_tree_recursive_struct(cell_iterator, mareline_map=None, max_depth=5, cur_gen=1):
    try:
        cell = next(cell_iterator)
        meta = _parse_netkeiba_td_struct(cell, mareline_map=mareline_map)
        node = {"meta": meta, "gen": cur_gen}
        if max_depth > 1:
            node["sire"] = _build_netkeiba_tree_recursive_struct(
                cell_iterator, mareline_map=mareline_map, max_depth=max_depth - 1, cur_gen=cur_gen + 1
            )
            node["dam"] = _build_netkeiba_tree_recursive_struct(
                cell_iterator, mareline_map=mareline_map, max_depth=max_depth - 1, cur_gen=cur_gen + 1
            )
        return node
    except StopIteration:
        return None


def _extract_netkeiba_main_year(soup_obj, subj_href: str = "", mareline_map=None) -> str:
    hid = _horse_id_from_any_href(subj_href)
    if mareline_map and hid and hid in mareline_map and mareline_map[hid].get("year"):
        return mareline_map[hid]["year"]

    hist = soup_obj.select_one("div.NameBox div.History") or soup_obj.select_one("div.History")
    if not hist:
        return ""
    txt = hist.get_text(" ", strip=True)
    m = re.search(r"\b(18|19|20)\d{2}\b", txt)
    return m.group(0) if m else ""


def build_csv_from_netkeiba_pedigree(soup, register_depth=4, parse_depth=5):
    ped_table = soup.find("table", summary="5代血統表")
    if not ped_table:
        return "", ""

    mareline_map = _build_netkeiba_mareline_details_map(soup)

    subj_href = _extract_netkeiba_subject_href(soup)
    main_h1 = soup.select_one("div.NameBox h1")
    main_name_raw = main_h1.get_text(strip=True) if main_h1 else "（馬名不明）"

    main_hid = _horse_id_from_any_href(subj_href)
    main_year = _year_digits(_extract_netkeiba_main_year(soup, subj_href=subj_href, mareline_map=mareline_map))

    main_sex = ""
    main_color = ""
    main_en = ""
    if main_hid and main_hid in mareline_map:
        d = mareline_map[main_hid]
        main_sex = d.get("sex", "") or ""
        main_color = d.get("color", "") or ""
        main_en = d.get("en_country", "") or ""

    rows_by_pk = {}
    _ensure_founder(rows_by_pk)

    subj_pk = _pk_from_key_tuple(("HREF", (subj_href or "").lower())) if subj_href else ""
    if not subj_pk:
        main_key = normalize_horse_key_name(main_name_raw)
        subj_pk = f"NK:MAIN:{main_key}" if main_key else "NK:MAIN:UNKNOWN"

    details_main = "netkeiba_MAIN"
    if main_en:
        details_main += f"|EN:{main_en}"

    upsert_row(
        rows_by_pk,
        {
            "PrimaryKey": subj_pk,
            "Sire": "",
            "Dam": "",
            "Sex": main_sex,
            "Color": main_color,
            "Year": main_year,
            "Details": details_main,
            "URL": (NETKEIBA_BASE + subj_href) if (subj_href or "").startswith("/") else (subj_href or ""),
            "Horse Name": main_name_raw,
        },
    )

    cells = ped_table.find_all("td", class_=["Male", "Female"])
    if len(cells) < 62:
        return dump_rows_as_csv(rows_by_pk), subj_pk

    max_depth = max(parse_depth, 1)
    sire_tree = _build_netkeiba_tree_recursive_struct(iter(cells[0:31]), mareline_map=mareline_map, max_depth=max_depth, cur_gen=1)
    dam_tree = _build_netkeiba_tree_recursive_struct(iter(cells[31:62]), mareline_map=mareline_map, max_depth=max_depth, cur_gen=1)

    def node_pk(node):
        if not node or "meta" not in node:
            return ""
        meta = node["meta"]
        pk = _pk_from_key_tuple(meta.get("key"))
        if not pk:
            nm = meta.get("name_key", "")
            pk = f"N:{nm}" if nm else ""
        return pk

    def add_node_if_needed(node):
        if not node or "meta" not in node:
            return ""
        meta = node["meta"]
        pk = node_pk(node)
        if not pk:
            return ""

        gen = int(node.get("gen", 0) or 0)
        if gen <= register_depth:
            abs_url = _abs_netkeiba_url(meta.get("href", ""))

            en = ""
            hid = meta.get("hid", "")
            if hid and hid in mareline_map:
                en = mareline_map[hid].get("en_country", "") or ""

            details = "netkeiba"
            if en:
                details += f"|EN:{en}"

            upsert_row(
                rows_by_pk,
                {
                    "PrimaryKey": pk,
                    "Sire": "",
                    "Dam": "",
                    "Sex": meta.get("sex", "") or "",
                    "Color": meta.get("color", "") or "",
                    "Year": _year_digits(meta.get("year", "")),
                    "Details": details,
                    "URL": abs_url,
                    "Horse Name": meta.get("name_disp", ""),
                },
            )
        return pk

    def link_tree(node):
        if not node:
            return ""
        pk = add_node_if_needed(node)
        sire_pk = link_tree(node.get("sire"))
        dam_pk = link_tree(node.get("dam"))

        gen = int(node.get("gen", 0) or 0)
        if pk and (gen <= register_depth) and pk in rows_by_pk:
            rows_by_pk[pk]["Sire"] = sire_pk or ""
            rows_by_pk[pk]["Dam"] = dam_pk or ""
        return pk

    sire_pk = link_tree(sire_tree)
    dam_pk = link_tree(dam_tree)

    rows_by_pk[subj_pk]["Sire"] = sire_pk or ""
    rows_by_pk[subj_pk]["Dam"] = dam_pk or ""

    return dump_rows_as_csv(rows_by_pk), subj_pk


# =====================
# pedigreequery -> CSV
# =====================
PLACEHOLDER_YEAR_RE = re.compile(r"[~〜]\s*\d{4}")
YEAR_RE = re.compile(r"(?<![~〜])\b(\d{4}c?)\b")

# 色トークン（揺れ対応）
PQ_COLOR_RE = re.compile(
    r"\b("
    r"blk\.?|black|"
    r"b\.?|bay|"
    r"br\.?|brown|"
    r"ch\.?|chestnut|"
    r"gr\.?|grey|gray|"
    r"dkb/br\.?|dkb/br|"
    r"roan|rn\.?"
    r")\b",
    re.I
)

def _extract_pq_color_token(text: str) -> str:
    if not text:
        return ""
    m = PQ_COLOR_RE.search(text)
    if not m:
        return ""
    tok = m.group(1).lower().strip().replace(".", "")
    if tok in ("black", "blk"):
        return "blk"
    if tok in ("bay", "b"):
        return "b"
    if tok in ("brown", "br"):
        return "br"
    if tok in ("chestnut", "ch"):
        return "ch"
    if tok in ("grey", "gray", "gr"):
        return "gr"
    if tok in ("dkb/br", "dkbbr"):
        return "dkb/br"
    if tok in ("roan", "rn"):
        return "rn"
    return tok

# ★pedigreequery 性別：td class m/f から確定
def _sex_from_pq_td(td: Tag) -> str:
    if not td:
        return ""
    classes = td.get("class") or []
    classes = [c.lower() for c in classes]
    if "m" in classes:
        return "H"  # colt/horse (male)
    if "f" in classes:
        return "M"  # filly/mare (female)
    return ""

def _cell_text_with_neighbors(td):
    def ok(n):
        if not n or n.has_attr("data-g"):
            return False
        classes = n.get("class") or []
        return not any(cls in ("w", "w2") for cls in classes)

    parts = [td.get_text(" ", strip=True)]
    nxt = td.find_next_sibling("td")
    if ok(nxt):
        parts.append(nxt.get_text(" ", strip=True))
        nxt2 = nxt.find_next_sibling("td")
        if ok(nxt2):
            parts.append(nxt2.get_text(" ", strip=True))

    text = " ".join(parts)
    text = PLACEHOLDER_YEAR_RE.sub("", text)
    return text


def extract_family_data_map(soup_obj):
    horse_to_family_map = {}
    summary = next((t for t in soup_obj.find_all("font") if "Family Summary:" in t.get_text()), None)
    if not summary:
        return horse_to_family_map

    for link in summary.find_all("a"):
        raw_label = link.get_text(strip=True)
        fam_label = re.sub(r"\s*\(\d+\)$", "", raw_label).strip() or ""

        onmouseover = link.get("onmouseover")
        if not onmouseover:
            continue

        m = re.search(r"changeFloat\('(.*?)',\s*event\)", onmouseover)
        if not m:
            continue

        horse_list_raw = m.group(1)
        for horse_chunk in [x.strip() for x in horse_list_raw.split(",")]:
            m2 = re.match(r"(.+?)\s*\(([^)]*)\)\s*$", horse_chunk)
            if m2:
                base_name = m2.group(1).strip()
                yearpart = m2.group(2).strip()
            else:
                base_name = horse_chunk.strip()
                yearpart = ""

            cname_key = normalize_horse_key_name(base_name)
            if cname_key and cname_key != "#":
                horse_to_family_map[(cname_key, yearpart)] = fam_label

    return horse_to_family_map


def _canonical_ancestor_id(cell):
    tag = cell.find("a", class_="horseName")

    name_disp = _display_name_with_country(tag) if tag else ""
    name_key = normalize_horse_key_name(re.sub(r"\s*\([A-Z]{2,4}\)\s*$", "", name_disp or ""))

    combo = _cell_text_with_neighbors(cell)

    m_year = YEAR_RE.search(combo)
    raw_year_token = m_year.group(1) if m_year else ""
    raw_year = _year_digits(raw_year_token)

    color = _extract_pq_color_token(combo)
    sex = _sex_from_pq_td(cell)  # ★ここが主役：td class m/f

    href = ""
    if tag and tag.has_attr("href"):
        href = (tag["href"] or "").strip()
        href_low = href.lower()
        if href_low.startswith("javascript:") or href == "/":
            href = ""

    if href:
        key = ("HREF", href.lower())
    elif name_key:
        key = ("NAMEYEAR", (name_key, raw_year)) if raw_year else ("NAME", name_key)
    else:
        key = None

    g = int(cell.get("data-g", "0"))
    return {
        "name_disp": name_disp,
        "name_key": name_key,
        "year_token": raw_year_token,
        "year": raw_year,
        "color": color,
        "sex": sex,
        "href": href,
        "key": key,
        "gen": g,
    }


# ★主役（ヘッダ行）から「毛色・性別・年」を確実に拾う
# 例: "(USA)  blk. H, 1986" / "(USA) blk. H, 1986"
PQ_HEADER_INFO_RE = re.compile(
    r"\)\s*"
    r"(?P<color>blk\.?|black|b\.?|bay|br\.?|brown|ch\.?|chestnut|gr\.?|grey|gray|dkb/br\.?|dkb/br|roan|rn\.?)"
    r"\s*,?\s*(?P<sex>[A-Z])\s*,?\s*(?P<year>(18|19|20)\d{2})\b",
    re.I
)

def _extract_subject_from_header(soup_obj, by_bits=None):
    by_bits = by_bits or {}

    subj_href = ""
    for a in soup_obj.select("div#menu_queries a[href^='/']"):
        if a.get_text(strip=True).lower() == "pedigree":
            subj_href = a.get("href", "")
            break
    subject_pk = subj_href.lstrip("/").strip() if subj_href else ""

    subject_display = ""
    top_a = soup_obj.select_one("center b a.nounderline")
    if top_a:
        base = clean_horse_name(top_a.get_text(strip=True))
        c = _country_token_after(top_a)
        subject_display = f"{base} ({c})" if (base and c) else base

    if not subject_display:
        title = soup_obj.title.get_text(strip=True) if soup_obj.title else ""
        horse_name = title.replace(" Horse Pedigree", "").strip() if title else ""
        subject_display = clean_horse_name(horse_name)

    if not subject_pk:
        subject_pk = f"PQ:MAIN:{normalize_horse_key_name(subject_display)}" if subject_display else "PQ:MAIN:UNKNOWN"

    # center（tbody内の1行）を優先
    header_text = ""
    center = soup_obj.find("center")
    if center:
        header_text = center.get_text(" ", strip=True)

    year = ""
    sex = ""
    color = ""
    fam = ""

    m = PQ_HEADER_INFO_RE.search(header_text or "")
    if m:
        color = _extract_pq_color_token(m.group("color") or "")
        sex = (m.group("sex") or "").strip().upper()
        year = m.group("year") or ""
    else:
        # フォールバック（年だけ）
        mm = re.search(r"\b(18\d{2}|19\d{2}|20\d{2})\b", header_text)
        if mm:
            year = mm.group(1)
        color = _extract_pq_color_token(header_text)
        # sexが取れない場合は空のまま（変に拾わない）

    m2 = re.search(r"\{([^}]+)\}", header_text)
    if m2:
        fam = m2.group(1).strip()

    details = "pedigreequery"
    if fam:
        details += f"|FAM:{fam}"

    url = _abs_pedigreequery_url(subj_href) if subj_href else ""

    return {
        "PrimaryKey": subject_pk,
        "Sire": by_bits.get("0", "") or "",
        "Dam": by_bits.get("1", "") or "",
        "Horse Name": subject_display,
        "Year": _year_digits(year),
        "Sex": sex,
        "Color": color,
        "Details": details,
        "URL": url,
    }


def build_csv_from_pedigreequery(soup_obj, horse_family_map=None, register_depth=4, parse_depth=5):
    pedigree_table = soup_obj.find("table", class_="pedigreetable")
    if not pedigree_table:
        return "", ""

    rows_by_pk = {}
    _ensure_founder(rows_by_pk)

    by_bits = {}

    for g in range(1, parse_depth + 1):
        cells = pedigree_table.find_all("td", attrs={"data-g": str(g)})
        for i, cell in enumerate(cells):
            ident = _canonical_ancestor_id(cell)

            pk = _pk_from_key_tuple(ident.get("key"))
            if not pk:
                nm = ident.get("name_key", "")
                pk = f"N:{nm}" if nm else ""
            if not pk:
                continue

            bits = bin(i)[2:].zfill(g)
            by_bits[bits] = pk

            if g <= register_depth:
                horse_name_disp = ident.get("name_disp", "")
                raw_year_token = ident.get("year_token", "")
                raw_year = ident.get("year", "")

                details = "pedigreequery"
                if horse_family_map:
                    key_name = ident.get("name_key", "")
                    fam_label = (
                        horse_family_map.get((key_name, raw_year_token), "")
                        or horse_family_map.get((key_name, raw_year), "")
                        or horse_family_map.get((key_name, ""), "")
                    )
                    if fam_label:
                        details += f"|FAM:{fam_label}"

                abs_url = _abs_pedigreequery_url(ident.get("href", ""))

                upsert_row(
                    rows_by_pk,
                    {
                        "PrimaryKey": pk,
                        "Sire": "",
                        "Dam": "",
                        "Sex": ident.get("sex", "") or "",     # ★追加
                        "Color": ident.get("color", "") or "", # ★追加
                        "Year": raw_year or "",
                        "Details": details,
                        "URL": abs_url,
                        "Horse Name": horse_name_disp,
                    },
                )

    def get_pk(bits):
        return by_bits.get(bits, "")

    for bits, pk in list(by_bits.items()):
        g = len(bits)
        if g > register_depth:
            continue

        sire_pk = get_pk(bits + "0") or ""
        dam_pk = get_pk(bits + "1") or ""

        if pk in rows_by_pk:
            rows_by_pk[pk]["Sire"] = sire_pk
            rows_by_pk[pk]["Dam"] = dam_pk

    subject = _extract_subject_from_header(soup_obj, by_bits=by_bits)
    subject_pk = subject.get("PrimaryKey", "") or ""
    if subject_pk:
        upsert_row(
            rows_by_pk,
            {
                "PrimaryKey": subject_pk,
                "Sire": subject.get("Sire", ""),
                "Dam": subject.get("Dam", ""),
                "Sex": subject.get("Sex", ""),
                "Color": subject.get("Color", ""),
                "Year": _year_digits(subject.get("Year", "")),
                "Details": subject.get("Details", "pedigreequery"),
                "URL": subject.get("URL", ""),
                "Horse Name": subject.get("Horse Name", ""),
            },
        )

    return dump_rows_as_csv(rows_by_pk), subject_pk


# =====================
# Main
# =====================
def main():
    try:
        html_code = pasteboard.string()
    except Exception as e:
        print(f"エラー: クリップボード参照で例外: {e}")
        sys.exit(1)

    if not html_code:
        print("エラー: クリップボードにHTMLがありません。")
        sys.exit(1)

    try:
        soup = BeautifulSoup(html_code, "html.parser")
    except Exception as e:
        print(f"エラー: HTMLパース失敗: {e}")
        sys.exit(1)

    csv_text = ""
    subject_pk = ""

    if soup.find("table", summary="5代血統表"):
        csv_text, subject_pk = build_csv_from_netkeiba_pedigree(soup, register_depth=4, parse_depth=5)
    elif soup.find("table", class_="pedigreetable"):
        family_map = extract_family_data_map(soup)
        csv_text, subject_pk = build_csv_from_pedigreequery(soup, family_map, register_depth=4, parse_depth=5)
    else:
        print("エラー: 対応していないHTMLです（netkeiba血統 / pedigreequery Pedigree のみ対応）。")
        sys.exit(1)

    if not ENABLE_CSV_EXPORT:
        print("ENABLE_CSV_EXPORT=False です。")
        sys.exit(0)

    print(csv_text)

    out_path = os.path.join(os.getcwd(), BLOOD_CSV_NAME)
    # ★主役PKは最新化、それ以外はPK重複除外（新規のみ追加）
    append_unique_csv(csv_text, out_path, subject_pk)

    try:
        to_clip = subject_pk if (COPY_SUBJECT_PK_TO_CLIPBOARD and subject_pk) else csv_text
        pasteboard.set_string(to_clip)
        if COPY_SUBJECT_PK_TO_CLIPBOARD and subject_pk:
            print(f"\n[OK] 主役PrimaryKeyをクリップボードへコピー: {subject_pk}")
        else:
            print("\n[OK] CSVをクリップボードへコピー")
        print(f"[OK] blood.csv を更新（主役PKは上書き / その他PKは重複除外）: {out_path} (encoding={CSV_FILE_ENCODING})")
    except Exception as e:
        print(f"\n[WARN] クリップボードコピー失敗: {e}")


if __name__ == "__main__":
    main()
