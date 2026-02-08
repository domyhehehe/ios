import argparse
import csv
import math
import os
import re
import textwrap


# ====== 日本語フォント同梱対応（Pyto向け）======
def clear_matplotlib_font_cache():
    """Pytoではmatplotlibのフォントキャッシュが邪魔することがあるので、必要なら消す。"""
    try:
        import glob
        import matplotlib as mpl

        cache_dir = mpl.get_cachedir()
        for p in glob.glob(os.path.join(cache_dir, "fontlist-*.json")):
            try:
                os.remove(p)
                print("Deleted font cache:", p)
            except OSError:
                pass
    except Exception:
        pass


def setup_matplotlib_japanese_font():
    """
    Pyto(iOS)では日本語フォントが見えないことが多いので、
    ./src 配下に置いたフォントを addfont して強制指定する。
    """
    try:
        import matplotlib as mpl
        from matplotlib import font_manager
    except Exception:
        return False

    base_dir = os.path.dirname(__file__) if "__file__" in globals() else os.getcwd()

    candidates = [
        os.path.join(base_dir, "src", "ipaexg.ttf"),
        os.path.join(base_dir, "src", "ipaexm.ttf"),
        os.path.join(base_dir, "src", "NotoSansCJKjp-Regular.otf"),
        os.path.join(base_dir, "src", "NotoSansJP-Regular.ttf"),
    ]

    font_path = next((p for p in candidates if os.path.exists(p)), None)
    if not font_path:
        print("ERROR: Japanese font file not found.")
        print("Put a Japanese font under ./src/ (e.g. ipaexg.ttf)")
        print("Tried:")
        for p in candidates:
            print(" -", p)
        return False

    font_manager.fontManager.addfont(font_path)
    prop = font_manager.FontProperties(fname=font_path)
    font_name = prop.get_name()

    mpl.rcParams["font.family"] = font_name
    mpl.rcParams["axes.unicode_minus"] = False

    print("Using Japanese font:", font_name)
    print("Font file:", font_path)
    return True


clear_matplotlib_font_cache()
setup_matplotlib_japanese_font()
# ====== /日本語フォント同梱対応 ======


def safe_filename(name: str, default: str = "output", max_len: int = 120) -> str:
    name = (name or "").strip()
    if not name:
        name = default
    name = re.sub(r'[\\/:*?"<>|]', "_", name)
    name = re.sub(r"[\x00-\x1f\x7f]", "", name)
    name = name.strip(" .")
    if not name:
        name = default
    return name[:max_len]


def load_rows(csv_path):
    encodings = ["cp932", "utf-8-sig", "utf-8"]
    last_exc = None
    rows = None
    for enc in encodings:
        try:
            with open(csv_path, "r", encoding=enc, newline="") as f:
                reader = csv.DictReader(f)
                rows = list(reader)
            break
        except UnicodeDecodeError as exc:
            last_exc = exc
    if rows is None:
        raise last_exc

    by_pk = {}
    for row in rows:
        pk = (row.get("PrimaryKey") or "").strip()
        if not pk:
            continue
        by_pk[pk] = row
    return by_pk


def compute_max_depth(pk, by_pk):
    memo = {}
    visiting = set()

    def depth_for(node_pk):
        if node_pk in memo:
            return memo[node_pk]
        if node_pk in visiting:
            return 0
        visiting.add(node_pk)
        data = by_pk.get(node_pk)
        if data is None:
            memo[node_pk] = 0
            visiting.remove(node_pk)
            return 0
        sire = (data.get("Sire") or "").strip()
        dam = (data.get("Dam") or "").strip()
        depths = [0]
        if sire:
            depths.append(1 + depth_for(sire))
        if dam:
            depths.append(1 + depth_for(dam))
        max_depth = max(depths)
        memo[node_pk] = max_depth
        visiting.remove(node_pk)
        return max_depth

    return depth_for(pk)


def clamp_depth(pk, by_pk, requested_depth):
    max_depth = compute_max_depth(pk, by_pk)
    if requested_depth is None:
        return max_depth
    return max(0, min(max_depth, requested_depth))


def strip_country(name):
    return re.sub(r"\s*\([^)]*\)\s*$", "", name).strip()


def format_horse_label(pk, by_pk, include_year, strip_country_tag, single_line=False):
    data = by_pk.get(pk)
    if data is None:
        return pk

    raw_name = (data.get("Horse Name") or "").strip() or pk

    if strip_country_tag:
        name = strip_country(raw_name)
        country = ""
    else:
        if "(" in raw_name:
            head, tail = raw_name.split("(", 1)
            name = head.strip()
            country = f"({tail}".strip()
        else:
            name = raw_name
            country = ""

    year = (data.get("Year") or "").strip()
    color = (data.get("Color") or "").strip()

    if include_year and year:
        ycol = f"{year} {color}".strip() if color else year
        second = f"{country} {ycol}".strip() if country else ycol

        if single_line:
            return f"{name} {second}".strip()
        return f"{name}\n{second}" if second else f"{name}\n{ycol}"

    if country:
        return f"{name} {country}".strip() if single_line else f"{name}\n{country}"
    return name


def collect_inbreeding(pk, by_pk, max_depth):
    occurrences = {}

    def walk(node_pk, gen, path, visiting, side):
        if gen > max_depth:
            return
        if node_pk in visiting:
            return
        visiting.add(node_pk)
        new_path = path + [node_pk]
        occurrences.setdefault(node_pk, []).append(
            {"gen": gen, "path": new_path, "side": side}
        )
        data = by_pk.get(node_pk)
        if data is None:
            visiting.remove(node_pk)
            return
        sire = (data.get("Sire") or "").strip()
        dam = (data.get("Dam") or "").strip()
        if gen < max_depth:
            if sire:
                walk(sire, gen + 1, new_path, visiting, side)
            if dam:
                walk(dam, gen + 1, new_path, visiting, side)
        visiting.remove(node_pk)

    data = by_pk.get(pk)
    if data:
        sire = (data.get("Sire") or "").strip()
        dam = (data.get("Dam") or "").strip()
        if sire:
            walk(sire, 1, [], set(), "Sire")
        if dam:
            walk(dam, 1, [], set(), "Dam")

    inbred = {}
    inbred_types = {}
    for ancestor, occs in occurrences.items():
        if len(occs) < 2:
            continue
        gens = [occ["gen"] for occ in occs]
        percentage = sum((0.5**g) for g in gens) * 100.0
        gens_sorted = sorted(gens, reverse=True)
        paths = [occ["path"] for occ in occs]
        sides = {occ["side"] for occ in occs}
        inbred[ancestor] = {"gens": gens_sorted, "percentage": percentage, "paths": paths}
        if sides == {"Sire"}:
            inbred_types[ancestor] = "sire"
        elif sides == {"Dam"}:
            inbred_types[ancestor] = "dam"
        else:
            inbred_types[ancestor] = "both"

    subsumed = set()
    candidates = list(inbred.keys())
    for ancestor in candidates:
        for other in candidates:
            if ancestor == other:
                continue
            all_contained = True
            for path in inbred[ancestor]["paths"]:
                if other not in path:
                    all_contained = False
                    break
                if path.index(other) > path.index(ancestor):
                    all_contained = False
                    break
            if all_contained:
                subsumed.add(ancestor)
                break

    return inbred, subsumed, inbred_types


# ===== 変更点：F値計算を「世代制限(fgen)」付きにする =====
def build_inbreeding_calculator(by_pk, max_gen=None):
    """
    近交係数Fを計算する関数 get_inbreeding(pk) を返す。

    max_gen:
      - None: 制限なし（従来通り）
      - int : その世代数まで（例: 9, 100）
    """
    f_cache = {}
    kin_cache = {}
    f_stack = set()
    kin_stack = set()

    def is_unknown(pk):
        return not pk

    def has_known_parents(pk):
        if is_unknown(pk):
            return False
        data = by_pk.get(pk)
        if data is None:
            return False
        sire = (data.get("Sire") or "").strip()
        dam = (data.get("Dam") or "").strip()
        if not sire or not dam:
            return False
        if sire == pk or dam == pk:
            return False
        if sire not in by_pk or dam not in by_pk:
            return False
        return True

    def _lim(x):
        if max_gen is None:
            return None
        return max(0, int(x))

    def get_inbreeding(pk, rem=None):
        rem = _lim(rem if rem is not None else max_gen)
        key = (pk, rem)
        if key in f_cache:
            return f_cache[key]

        guard = f"{pk}|F|{rem}"
        if guard in f_stack:
            return 0.0
        f_stack.add(guard)

        if rem is not None and rem <= 0:
            res = 0.0
        elif not has_known_parents(pk):
            res = 0.0
        else:
            data = by_pk[pk]
            sire = (data.get("Sire") or "").strip()
            dam = (data.get("Dam") or "").strip()
            next_rem = None if rem is None else rem - 1
            res = get_kinship(sire, dam, next_rem, next_rem)

        f_stack.remove(guard)
        f_cache[key] = res
        return res

    def get_kinship(a, b, rem_a=None, rem_b=None):
        if is_unknown(a) or is_unknown(b):
            return 0.0
        if a not in by_pk or b not in by_pk:
            return 0.0

        rem_a = _lim(rem_a if rem_a is not None else max_gen)
        rem_b = _lim(rem_b if rem_b is not None else max_gen)

        # 正規化キー（a<=b に寄せつつ remも揃える）
        if a <= b:
            key = (a, b, rem_a, rem_b)
        else:
            key = (b, a, rem_b, rem_a)

        if key in kin_cache:
            return kin_cache[key]

        guard = f"{key[0]}|{key[1]}|K|{key[2]}|{key[3]}"
        if guard in kin_stack:
            return 0.0
        kin_stack.add(guard)

        def can_expand(x, rx):
            if rx is not None and rx <= 0:
                return False
            return has_known_parents(x)

        # 両方掘れない
        if (rem_a is not None and rem_a <= 0) and (rem_b is not None and rem_b <= 0):
            res = 0.5 if a == b else 0.0
        elif a == b:
            # kin(a,a)=0.5*(1+F(a))
            if rem_a is not None and rem_a <= 0:
                res = 0.5
            else:
                res = 0.5 * (1.0 + get_inbreeding(a, rem_a))
        else:
            u, v = a, b
            ru, rv = rem_a, rem_b

            if not can_expand(u, ru) and can_expand(v, rv):
                u, v = v, u
                ru, rv = rv, ru

            if not can_expand(u, ru):
                res = 0.0
            else:
                data_u = by_pk[u]
                sire_u = (data_u.get("Sire") or "").strip()
                dam_u = (data_u.get("Dam") or "").strip()
                next_ru = None if ru is None else ru - 1
                res = 0.5 * (
                    get_kinship(sire_u, v, next_ru, rv)
                    + get_kinship(dam_u, v, next_ru, rv)
                )

        kin_stack.remove(guard)
        kin_cache[key] = res
        return res

    def get_inbreeding_public(pk):
        return get_inbreeding(pk, max_gen)

    return get_inbreeding_public


def build_blood_fraction_calculator(by_pk, ancestor_pk):
    memo = {}
    visiting = set()

    def blood_fraction(pk):
        if not pk or pk not in by_pk:
            return 0.0
        if pk == ancestor_pk:
            return 1.0
        if pk in memo:
            return memo[pk]
        if pk in visiting:
            return 0.0
        visiting.add(pk)
        data = by_pk.get(pk)
        if data is None:
            visiting.remove(pk)
            memo[pk] = 0.0
            return 0.0
        sire = (data.get("Sire") or "").strip()
        dam = (data.get("Dam") or "").strip()
        if not sire and not dam:
            visiting.remove(pk)
            memo[pk] = 0.0
            return 0.0
        if sire == pk:
            sire = ""
        if dam == pk:
            dam = ""
        frac = 0.5 * (blood_fraction(sire) + blood_fraction(dam))
        visiting.remove(pk)
        memo[pk] = frac
        return frac

    return blood_fraction


def format_trunc_percent(value, decimals):
    if decimals < 0:
        decimals = 0
    factor = 10 ** decimals
    truncated = math.floor(value * factor) / factor
    return f"{truncated:.{decimals}f}%"


def polar_to_xy(radius, angle_rad):
    return radius * math.cos(angle_rad), radius * math.sin(angle_rad)


def place_wedge_text(ax, text, r_inner, r_outer, angle_start, angle_end, base_size, gen):
    if not text:
        return
    angle_mid = (angle_start + angle_end) / 2
    angle_deg = math.degrees(angle_mid) % 360
    angle_range = abs(angle_end - angle_start)
    radius_mid = (r_inner + r_outer) / 2

    if gen >= 5:
        rotation = angle_deg
    else:
        rotation = angle_deg - 90

    ring_thickness = max(r_outer - r_inner, 0.001)
    arc_length = max(angle_range * radius_mid, 0.001)
    char_width = max(len(text), 1) * 0.06
    scale_arc = arc_length / char_width
    scale_rad = ring_thickness / 0.08
    scale = min(1.0, scale_arc, scale_rad)
    font_size = max(4, base_size * scale)
    left_half = 90 < angle_deg < 270
    if gen >= 5 and left_half:
        angle_mid -= 0.004
    x, y = polar_to_xy(radius_mid, angle_mid)
    ax.text(
        x,
        y,
        text,
        ha="center",
        va="center",
        rotation=rotation,
        rotation_mode="anchor",
        fontsize=font_size,
    )


def draw_chart(pk, by_pk, max_depth, out_path, blood_pks=None, fgen=9):
    try:
        import matplotlib.pyplot as plt
        from matplotlib.patches import Wedge
    except ImportError as exc:
        raise SystemExit(
            "matplotlib is required. Install with: pip install -r requirements.txt"
        ) from exc

    if max_depth <= 0:
        raise SystemExit("Generations must be at least 1 for the circular chart.")

    inbred, subsumed, inbred_types = collect_inbreeding(pk, by_pk, max_depth)
    inbred_pks = set(inbred.keys()) - subsumed

    fig_size = max(8, 2 + max_depth * 1.3)
    fig, ax = plt.subplots(figsize=(fig_size * 0.9, fig_size * 1.2))
    ax.set_aspect("equal")
    ax.axis("off")

    sire_fill = "#DDEBF7"
    dam_fill = "#FCE4EC"
    unknown_fill = "#F2F2F2"

    edge_default = "#FFFFFF"
    edge_inbred_dam = "#FF0000"
    edge_inbred_sire = "#1F4E9E"
    edge_inbred_both = "#800080"

    extra_per_gen = 0.012
    max_extra = extra_per_gen * max(0, max_depth - 7)
    radial_gamma = 1.3 / (1.0 + max_extra)

    def ring_outer(gen):
        base = (gen / max_depth) ** radial_gamma
        if gen >= 8:
            return base + extra_per_gen * (gen - 7)
        return base

    def ring_inner(gen):
        base = ((gen - 1) / max_depth) ** radial_gamma
        if gen >= 8:
            return base + extra_per_gen * (gen - 8)
        return base

    def draw_wedge(node_pk, gen, angle_start, angle_end, role):
        data = by_pk.get(node_pk)

        if role == "sire":
            face = sire_fill
        elif role == "dam":
            face = dam_fill
        else:
            face = unknown_fill

        r_inner = ring_inner(gen)
        r_outer = ring_outer(gen)
        wedge = Wedge(
            center=(0.0, 0.0),
            r=r_outer,
            theta1=math.degrees(angle_start),
            theta2=math.degrees(angle_end),
            width=r_outer - r_inner,
            facecolor=face,
            edgecolor=edge_default,
            linewidth=0.5,
        )
        ax.add_patch(wedge)

        if node_pk in inbred_pks:
            inbred_type = inbred_types.get(node_pk)
            if inbred_type == "sire":
                wedge.set_edgecolor(edge_inbred_sire)
            elif inbred_type == "dam":
                wedge.set_edgecolor(edge_inbred_dam)
            else:
                wedge.set_edgecolor(edge_inbred_both)
            wedge.set_linewidth(1.2)

        if gen >= 8:
            label = format_horse_label(
                node_pk,
                by_pk,
                include_year=False,
                strip_country_tag=True,
                single_line=True,
            )
        else:
            label = format_horse_label(
                node_pk,
                by_pk,
                include_year=True,
                strip_country_tag=False,
                single_line=False,
            )

        font_size = max(0.3, 11 / (2 ** (gen - 1)))
        place_wedge_text(ax, label, r_inner, r_outer, angle_start, angle_end, font_size, gen)

        if gen >= max_depth:
            return
        if data is None:
            return

        sire = (data.get("Sire") or "").strip()
        dam = (data.get("Dam") or "").strip()
        if not sire and not dam:
            return

        mid = (angle_start + angle_end) / 2

        if angle_start > 0 and angle_end > 0:
            sire_range = (mid, angle_end)
            dam_range = (angle_start, mid)
        else:
            sire_range = (mid, angle_end)
            dam_range = (angle_start, mid)

        if sire:
            draw_wedge(sire, gen + 1, sire_range[0], sire_range[1], "sire")
        if dam:
            draw_wedge(dam, gen + 1, dam_range[0], dam_range[1], "dam")

    data = by_pk.get(pk)
    if data is None:
        raise SystemExit(f"PrimaryKey not found in CSV: {pk}")

    sire = (data.get("Sire") or "").strip()
    dam = (data.get("Dam") or "").strip()

    sire_start, sire_end = math.radians(90), math.radians(270)
    dam_start, dam_end = math.radians(-90), math.radians(90)

    if sire:
        draw_wedge(sire, 1, sire_start, sire_end, "sire")
    if dam:
        draw_wedge(dam, 1, dam_start, dam_end, "dam")

    data = by_pk.get(pk) or {}
    raw_name = (data.get("Horse Name") or "").strip() or pk
    year = (data.get("Year") or "").strip()

    # ===== 変更点：F計算は fgen で制限（デフォルト9、100も可） =====
    get_inbreeding = build_inbreeding_calculator(by_pk, max_gen=fgen)
    coef = get_inbreeding(pk)
    coef_text = f"F(<= {fgen})={coef * 100:.2f}%"

    label_parts = [raw_name, year, coef_text]
    for ancestor_pk in (blood_pks or []):
        if ancestor_pk not in by_pk:
            continue
        get_blood = build_blood_fraction_calculator(by_pk, ancestor_pk)
        blood_value = get_blood(pk) * 100.0
        blood_text = f"{ancestor_pk}={format_trunc_percent(blood_value, 4)}"
        label_parts.append(blood_text)

    center_label = " ".join(part for part in label_parts if part).strip()
    ax.text(
        0,
        1.14,
        center_label,
        ha="center",
        va="bottom",
        fontsize=12,
        weight="bold",
    )

    if inbred_pks:
        summary_parts = []
        for ancestor_pk in sorted(inbred_pks, key=lambda k: inbred[k]["percentage"], reverse=True):
            d = by_pk.get(ancestor_pk)
            if d:
                name = strip_country((d.get("Horse Name") or "").strip())
            else:
                name = ancestor_pk
            gens_text = " x ".join(str(g) for g in sorted(inbred[ancestor_pk]["gens"]))
            summary_parts.append(f"{name} {inbred[ancestor_pk]['percentage']:.2f}% {gens_text}")
        summary = " / ".join(summary_parts)
    else:
        summary = "No inbreeding detected within selected generations."

    fig_width_in = fig.get_size_inches()[0]
    max_chars = max(60, int(fig_width_in * 10))
    parts = summary.split(" / ")
    lines = []
    current = ""
    for part in parts:
        candidate = part if not current else f"{current} / {part}"
        if len(candidate) > max_chars and current:
            lines.append(current)
            current = part
        else:
            current = candidate
    if current:
        lines.append(current)

    forced_lines = []
    for line in lines:
        if len(line) <= max_chars:
            forced_lines.append(line)
            continue
        forced_lines.extend(
            textwrap.wrap(
                line,
                width=max_chars,
                break_long_words=True,
                break_on_hyphens=False,
            )
        )

    summary_wrapped = "\n".join(forced_lines)
    ax.text(0, -1.12, summary_wrapped, ha="center", va="top", fontsize=10)

    radius_limit = 1.05 + max_extra
    ax.set_xlim(-radius_limit, radius_limit)
    ax.set_ylim(-1.4 - max_extra, 1.35 + max_extra)

    fig.savefig(out_path, dpi=200, bbox_inches="tight")
    plt.close(fig)


def parse_args():
    parser = argparse.ArgumentParser(
        description="Create a circular pedigree image from blood.csv"
    )
    parser.add_argument("pk", nargs="?", help="PrimaryKey")
    parser.add_argument(
        "--csv",
        default="blood.csv",
        help="Path to input CSV (default: blood.csv)",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Output image path (default: <PrimaryKey>.png in current directory)",
    )
    parser.add_argument(
        "--gen",
        type=int,
        default=None,
        help="Max generations for chart (default: prompt, fallback to 9)",
    )
    # ===== 追加：F値の世代数 =====
    parser.add_argument(
        "--fgen",
        type=int,
        default=None,
        help="Max generations for F coefficient (default: prompt, fallback to 9; e.g. 100 for deep)",
    )
    parser.add_argument(
        "--blood",
        default="",
        help="Comma-separated PrimaryKey list for blood fraction (e.g. herod,eclipse)",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    pk = (args.pk or "").strip()
    if not pk:
        pk = input("Enter PrimaryKey: ").strip()
    if not pk:
        raise SystemExit("PrimaryKey is required.")

    csv_path = args.csv
    if not os.path.exists(csv_path):
        raise SystemExit(f"CSV not found: {csv_path}")

    by_pk = load_rows(csv_path)

    # --- 図の世代数 ---
    gen = args.gen
    if gen is None:
        gen_input = input("Enter chart generations (default 9): ").strip()
        if gen_input:
            try:
                gen = int(gen_input)
            except ValueError as exc:
                raise SystemExit("Generations must be an integer.") from exc
        else:
            gen = 9
    if gen < 1:
        raise SystemExit("Generations must be >= 1.")
    max_depth = clamp_depth(pk, by_pk, gen)

    # --- ★追加：F値の世代数（新仕様） ---
    fgen = args.fgen
    if fgen is None:
        fgen_input = input("Enter F generations (default 9; e.g. 100 for deep): ").strip()
        if fgen_input:
            try:
                fgen = int(fgen_input)
            except ValueError as exc:
                raise SystemExit("F generations must be an integer.") from exc
        else:
            fgen = 9
    if fgen < 1:
        raise SystemExit("F generations must be >= 1.")

    # --- blood指定 ---
    blood_pks = []
    blood_input = (args.blood or "").strip()
    if not blood_input:
        blood_input = input(
            "Enter blood PKs (comma-separated, default herod,lexington; 'none' to disable): "
        ).strip()

    if not blood_input:
        blood_input = "herod,lexington"

    if blood_input.lower() in ("none", "null", "no", "off"):
        blood_input = ""
    if blood_input:
        seen = set()
        for raw in blood_input.split(","):
            token = raw.strip()
            if not token:
                continue
            if token in seen:
                continue
            seen.add(token)
            blood_pks.append(token)

    default_out = safe_filename(pk, default="output") + ".png"
    out_path = args.out or default_out

    draw_chart(pk, by_pk, max_depth, out_path, blood_pks=blood_pks, fgen=fgen)
    print(f"Wrote: {out_path}")


if __name__ == "__main__":
    main()
