"""Excel → i54 브랜드별 JSON 누적 변환 스크립트

브랜드별로 두 파일을 생성한다:
  {brand}.json      — 목록용 (detail_images 제외, 빠른 로드)
  {brand}.full.json — 상세용 (전체 필드)

Usage:
  python3 convert_excel.py data/2026-05-27.xlsx   # 새 엑셀 누적
  python3 convert_excel.py                         # data/ 목록에서 선택
  python3 convert_excel.py --no-thumbnails         # 썸네일 다운로드 생략
  python3 convert_excel.py --clean-thumbnails      # thumbnails/ 초기화 후 전체 재다운로드
  python3 convert_excel.py --duplicate always      # 중복 시 무조건 새 데이터로 갱신
  python3 convert_excel.py --duplicate never       # 중복 시 무조건 스킵 (기존 유지)
  python3 convert_excel.py --duplicate newer       # 중복 시 mfg_date 최신 데이터 유지 (기본값)
  python3 convert_excel.py --duplicate refresh     # 중복 시 기존 상품(ID·이미지)은 두고, 원본 제조일자가 더 최신이면 제조일자·가격만 맞춤
  python3 convert_excel.py --rebuild               # .full.json 기준으로 목록용 .json·brands.json·검색 색인 재생성
  python3 convert_excel.py --purge 2026-05-21      # 해당 날짜 이하 상품 전체 삭제 (절반 넘게 지워지면 멈춤. 그래도 지우려면 끝에 --force)
  python3 convert_excel.py --delete "러빈.브리즈줄팬츠" "슈크림.소다팝줄티"  # 특정 상품 삭제 (이후 엑셀에 다시 들어와도 추가하지 않음)
  python3 convert_excel.py --undelete "러빈.브리즈줄팬츠"   # 삭제 기억을 지워, 다음 변환부터 다시 추가되게 함
  python3 convert_excel.py --sale 26072410193 2608020438   # 특정 상품(id)을 (세일) 상품으로 변경
"""
import sys
import openpyxl
import json
import re
import os
import shutil
import unicodedata
import urllib.request
from datetime import date
from pathlib import Path
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

THUMBNAILS_DIR = "thumbnails"

BRANDS_DIR = "public/data/i54/brands"
BRANDS_JSON = "public/data/brands.json"
SOLDOUT_JSON = "public/data/soldout.json"
SEARCH_INDEX_JSON = "public/data/search_index.json"
# --delete 로 지운 상품의 기억. 원본에 남아 있는 상품이 다음 변환 때 다시 추가되지 않게 한다 (형식은 load_deleted)
DELETED_JSON = "deleted_products.json"
ITEMS_DIR = "data"

LISTING_FIELDS = {"id", "brand", "name", "price_sale", "thumbnail_url", "colors", "sizes", "mfg_date"}

SALE_PREFIX = "(세일) "


def get_id_prefix(xlsx_path: str) -> str:
    """파일명에서 ID 접두어(날짜 6자리 + 소스 flag 1자리) 추출.

    같은 날짜에 두 소스의 엑셀이 들어오므로(예: 2026-06-30.xlsx 와
    page_crawl_2026-06-30.xlsx) 날짜만으로는 id가 겹친다. 소스 flag를 붙여
    구분한다. (기존 10자리 id와 길이가 달라 과거 데이터와도 충돌하지 않음)
      - page_crawl_* : flag '2'
      - 그 외         : flag '1'

    2026-05.xlsx               → '2605001'
    2026-05-27.xlsx            → '2605271'
    page_crawl_2026-06-30.xlsx → '2606302'
    """
    stem = Path(xlsx_path).stem
    flag = "2" if stem.startswith("page_crawl") else "1"
    m = re.search(r'(\d{4})-(\d{2})-(\d{2})', stem)
    if m:
        return f"{m.group(1)[2:]}{m.group(2)}{m.group(3)}{flag}"
    m = re.search(r'(\d{4})-(\d{2})', stem)
    if m:
        return f"{m.group(1)[2:]}{m.group(2)}00{flag}"
    return re.sub(r"\D", "", stem)[:6] + flag


def load_brand(brand: str) -> list:
    """.full.json 우선 로드, 없으면 .json (마이그레이션 대응)."""
    for suffix in (".full.json", ".json"):
        path = os.path.join(BRANDS_DIR, f"{brand}{suffix}")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return json.load(f)
    return []


def write_json(path: str, data, end: str = "") -> None:
    """임시 파일에 다 쓴 뒤 원래 이름으로 바꿔치기한다.
    제자리에 바로 쓰면, 쓰는 도중 멈췄을 때(Ctrl-C, 디스크 부족) 반쯤 쓰인 파일이 남아 이후 모든 명령이 읽다가 멈춘다."""
    tmp = f"{path}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write(end)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def load_listing(path: str) -> list:
    """목록용 .json 을 읽는다. 깨져 있으면 고치는 방법을 알리고 멈춘다."""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except ValueError as e:
        fail(f"{path} 을 읽을 수 없습니다 ({e}).\n"
             "  목록 파일은 'python3 convert_excel.py --rebuild' 로 다시 만들 수 있습니다. 다시 만든 뒤 하던 명령을 한 번 더 실행하세요.")


def save_brand(brand: str, products: list) -> None:
    """전체 데이터는 .full.json, 목록용은 .json 으로 분리 저장.

    목록용을 먼저, 전체 데이터를 마지막에 쓴다. 모든 명령은 전체 데이터를 보고 할 일을 정한다. 그래서 두 파일 사이에서
    멈췄을 때 전체 데이터가 아직 옛 내용이어야, 같은 명령을 다시 실행하면 그 브랜드를 다시 처리해 두 파일이 맞춰진다.
    (전체 데이터를 먼저 쓰면 다시 실행해도 "이미 처리됨"으로 보고 넘어가, 목록·검색에만 옛 내용이 남는다.)

    전체 데이터 파일이 아직 없으면(새 브랜드, 분리 저장 이전 형식) 전체 데이터부터 쓴다.
    목록용만 있는 채로 멈추면 load_brand 가 그것을 전체 데이터로 읽어 상세 이미지가 사라진다.
    """
    full_path = os.path.join(BRANDS_DIR, f"{brand}.full.json")
    listing_path = os.path.join(BRANDS_DIR, f"{brand}.json")
    listing = [{k: v for k, v in p.items() if k in LISTING_FIELDS} for p in products]
    if os.path.exists(full_path):
        write_json(listing_path, listing)
        write_json(full_path, products)
    else:
        write_json(full_path, products)
        write_json(listing_path, listing)


def regroup_thousands(parts: list, count: int):
    """옵션가 칸을 쉼표로 나눈 조각(parts)이 옵션 개수(count)와 안 맞을 때, "0,3,000"처럼 천 단위 쉼표가
    섞인 것으로 보고 count개의 숫자로 다시 묶는다. 묶는 방법이 딱 하나일 때만 돌려주고, 아니면 None.

    조각 수가 옵션 수와 같고 "000" 같은 조각이 없으면 손대지 않는다(None).
    묶은 숫자는 "3,000"·"12,500"처럼 1~2자리 + 3자리 한 조각만 인정한다(옵션 추가금은 10만원을 넘지 않는다).
    그러지 않으면 "0,500,500"(값이 하나 더 적힌 칸)을 0원과 500,500원으로 읽게 된다.
    """
    looks_grouped = any(re.fullmatch(r"0\d\d", p) for p in parts[1:])
    if (len(parts) <= count and not looks_grouped) or not all(re.fullmatch(r"-?\d+", p) for p in parts):
        return None

    solutions = []

    def walk(i, acc):
        if len(solutions) > 1 or len(acc) > count:
            return
        if i == len(parts):
            if len(acc) == count:
                solutions.append(acc)
            return
        head = parts[i]
        # 혼자서 숫자인 조각: "0" 이거나 0으로 시작하지 않는 수 ("000"·"050"은 혼자서는 숫자가 될 수 없다)
        if re.fullmatch(r"-?(0|[1-9]\d*)", head):
            walk(i + 1, acc + [head])
        # 천 단위 쉼표로 나뉜 숫자: 1~2자리 조각 + 3자리 조각
        if re.fullmatch(r"-?[1-9]\d?", head) and i + 1 < len(parts) and re.fullmatch(r"\d{3}", parts[i + 1]):
            walk(i + 2, acc + [head + parts[i + 1]])

    walk(0, [])
    return solutions[0] if len(solutions) == 1 else None


def parse_options(opt_name, opt_val, opt_price, mismatched=None):
    """옵션명·옵션값·옵션가 칸을 색상·사이즈 목록으로 읽는다.

    옵션값은 쉼표로 나눈다. 값 자체에 쉼표가 있으면("1,2호") 둘로 쪼개지고 추가금이 옆 옵션으로 밀리는데,
    칸만 봐서는 알 수 없다. 옵션가가 적혀 있는데 개수가 옵션값과 다르면 mismatched 에 그 옵션명을 담아 알린다.
    """
    colors, sizes = [], []
    if not opt_name or not opt_val:
        return colors, sizes

    names = [n.strip() for n in re.split(r"\r?\n", str(opt_name)) if n.strip()]
    vals_parts = re.split(r"\r?\n", str(opt_val))
    price_parts = re.split(r"\r?\n", str(opt_price)) if opt_price else []

    for i, name in enumerate(names):
        name = nfc(name)
        used = "색상" in name or "사이즈" in name   # 그 밖의 옵션명(선택 등)은 버리므로 알리지도 않는다
        raw_vals = vals_parts[i] if i < len(vals_parts) else ""
        vals = [nfc(v.strip()) for v in raw_vals.split(",") if v.strip()]

        prices = []
        suspicious = False
        if i < len(price_parts) and price_parts[i].strip():
            parts = [p.strip() for p in price_parts[i].split(",") if p.strip()]
            parts = regroup_thousands(parts, len(vals)) or parts
            try:
                prices = [int(float(p)) for p in parts]
            except (ValueError, OverflowError):
                pass
            suspicious = len(prices) != len(vals)
        # 옵션가 칸이 비어 있으면 개수로는 알 수 없다. "4컬러세트(카키,핑크)"처럼 괄호 안에서 쪼개진 값은 괄호 짝이 안 맞는다
        if any(v.count("(") != v.count(")") for v in vals):
            suspicious = True
        if mismatched is not None and used and suspicious:
            mismatched.append(name)
        while len(prices) < len(vals):
            prices.append(0)

        options = [{"name": v, "add_price": prices[j]} for j, v in enumerate(vals)]
        if "색상" in name:
            colors = options
        elif "사이즈" in name:
            sizes = options

    return colors, sizes


def strip_kvdl(url: str) -> str:
    """kidsvillage 이미지 URL의 kvdl=xls_... 트래픽 태그 쿼리 파라미터 제거.

    이 토큰은 접근 제어가 아닌 계정 트래픽 태그로, 제거해도 이미지는 정상 로드된다.
    붙은 채로 두면 뷰어에서 이미지가 뜰 때마다 계정 트래픽으로 집계된다.

    쿼리 파라미터 단위로 제거하므로 kvdl이 첫 번째든 중간이든 처리되고,
    경로에 우연히 'kvdl=' 문자열이 있거나 'mykvdl'·'kvdl2' 처럼 이름이 비슷한
    다른 파라미터는 건드리지 않는다.
    """
    if not url or "?" not in url:
        return url
    base, query = url.split("?", 1)
    kept = [p for p in query.split("&") if p and not p.startswith("kvdl=")]
    return base + "?" + "&".join(kept) if kept else base


def extract_detail_images(html) -> list:
    if not html:
        return []
    urls = re.findall(r"""<img[^>]+src=['"]([^'"]+)['"]""", str(html))
    return [strip_kvdl(u) for u in urls]


def download_thumbnails(new_by_brand: dict, clean: bool = False) -> None:
    """이번 엑셀에 등장한 모든 상품(중복 스킵 포함)의 썸네일을 로컬에 저장.
    파일명: {brand}_{상품명}{확장자}
    저장 위치: thumbnails/
    clean=True 이면 기존 디렉토리를 삭제 후 전체 재다운로드, False 이면 이미 있는 파일은 스킵.
    """
    out_dir = Path(THUMBNAILS_DIR)
    if clean and out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    tasks = []
    skipped = 0
    sale_skipped = 0
    for brand, products in new_by_brand.items():
        for p in products:
            if "(세일)" in p.get("name", ""):
                sale_skipped += 1
                continue
            url = p.get("thumbnail_url")
            if not url:
                continue
            safe_brand = re.sub(r'[\\/:*?"<>|.]', "_", brand)
            safe_name = re.sub(r'[\\/:*?"<>|.]', "_", p["name"])
            ext = os.path.splitext(url.split("?")[0])[1] or ".jpg"
            brand_dir = out_dir / safe_brand
            brand_dir.mkdir(parents=True, exist_ok=True)
            dest = brand_dir / f"{safe_name}{ext}"
            if not clean and dest.exists():
                skipped += 1
                continue
            tasks.append((url, dest))

    def fetch(task):
        url, dest = task
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=10) as resp, open(dest, "wb") as f:
                f.write(resp.read())
            return None
        except Exception as e:
            return f"{dest.name}: {e}"

    skip_msg = f", {skipped}개 이미 존재(스킵)" if skipped else ""
    sale_skip_msg = f", (세일){sale_skipped}개 건너뜀" if sale_skipped else ""
    print(f"썸네일 다운로드 중... ({len(tasks)}개{skip_msg}{sale_skip_msg} → {out_dir})")
    errors = []
    with ThreadPoolExecutor(max_workers=10) as executor:
        for result in executor.map(fetch, tasks):
            if result:
                errors.append(result)

    print(f"썸네일 저장 완료: {len(tasks) - len(errors)}개")
    if errors:
        print(f"  실패 {len(errors)}개:")
        for e in errors[:10]:
            print(f"    {e}")


def pick_xlsx(items_dir: str) -> str:
    files = sorted(Path(items_dir).glob("*.xlsx"))
    if not files:
        print(f"오류: {items_dir} 에 xlsx 파일이 없습니다.")
        sys.exit(1)
    if len(files) == 1:
        print(f"자동 선택: {files[0]}")
        return str(files[0])
    print("변환할 파일을 선택하세요:")
    for i, f in enumerate(files, 1):
        print(f"  {i}. {f.name}")
    while True:
        try:
            n = int(input("번호 입력: "))
            if 1 <= n <= len(files):
                return str(files[n - 1])
        except (ValueError, KeyboardInterrupt):
            sys.exit(0)


def rebuild_brands_json() -> None:
    """listing .json 파일들을 읽어 brands.json 재생성."""
    brands_json = []
    for fname in sorted(os.listdir(BRANDS_DIR)):
        if fname.endswith(".full.json") or not fname.endswith(".json"):
            continue
        brand = fname[:-5]
        products = load_listing(os.path.join(BRANDS_DIR, fname))
        if not products:
            continue
        sorted_products = sorted(reversed(products), key=lambda p: p.get("mfg_date", ""), reverse=True)
        thumbs = [p["thumbnail_url"] for p in sorted_products if p.get("thumbnail_url")][:3]
        dates = [p["mfg_date"] for p in products if p.get("mfg_date")]
        brands_json.append({
            "id": brand,
            "name": brand,
            "total": len(products),
            "preview_thumbnails": thumbs,
            "latest_mfg_date": max(dates) if dates else "",
        })
    write_json(BRANDS_JSON, brands_json)
    print(f"brands.json 갱신: {len(brands_json)}개 브랜드")


def rebuild_search_index() -> None:
    """listing .json 파일들을 모아 검색용 search_index.json 생성."""
    index = []
    for fname in sorted(os.listdir(BRANDS_DIR)):
        if fname.endswith(".full.json") or not fname.endswith(".json"):
            continue
        brand = fname[:-5]
        products = load_listing(os.path.join(BRANDS_DIR, fname))
        for p in reversed(products):
            index.append({
                "id": p["id"],
                "brand": brand,
                "name": p.get("name", ""),
                "price_sale": p.get("price_sale", 0),
                "thumbnail_url": p.get("thumbnail_url", ""),
                "mfg_date": p.get("mfg_date", ""),
                "colors": p.get("colors", []),
                "sizes": p.get("sizes", []),
            })
    write_json(SEARCH_INDEX_JSON, index)
    print(f"search_index.json 갱신: {len(index)}개 상품")


def rebuild_indexes() -> None:
    """brands.json 과 검색 색인을 다시 만든다. 브랜드 파일을 쓴 명령은 끝에서(중간에 멈췄어도) 이것을 부른다.

    만드는 도중에 Ctrl-C 가 오면 한 번은 끝까지 다시 만든 뒤에 멈춘다. 브랜드 파일은 이미 다 썼으므로, 여기서 그냥 멈추면
    같은 명령을 다시 실행해도 "할 일 없음"으로 끝나 색인만 옛 내용으로 남는다."""
    try:
        rebuild_brands_json()
        rebuild_search_index()
    except KeyboardInterrupt:
        print("\n멈추기 전에 brands.json·검색 색인을 마저 만듭니다...")
        rebuild_brands_json()
        rebuild_search_index()
        raise


SALE_MARK = "(세일)"


def normalize_sale_name(name: str) -> str:
    """상품명(브랜드 제외)의 세일 표기를 '(세일) 상품명' 한 가지로 통일한다.

    원본 쇼핑몰은 '상품명(세일)', '(세일)상품명'처럼도 적는데, 사이트와 가격 보정은
    '(세일) 상품명'(괄호 뒤 공백 한 칸)을 기준으로 한다. 세일 표기가 없으면 그대로 돌려준다.
    """
    if SALE_MARK not in name:
        return name
    # 세일 표기와 그 양옆 공백만 걷어낸다. 이름의 다른 공백은 그대로 둬야 일반 상품 이름과 글자 그대로 맞는다
    parts = name.split(SALE_MARK)
    rest = parts[0]
    for part in parts[1:]:
        spaced = rest[-1:].isspace() or part[:1].isspace()
        left, right = rest.rstrip(), part.lstrip()
        rest = f"{left} {right}" if left and right and spaced else left + right
    # 세일 표기뿐인 이름은 이름이 없는 행으로 본다 (빈 이름의 상품을 만들지 않는다)
    return f"{SALE_PREFIX}{rest.strip()}" if rest.strip() else ""


def option_names(p, field) -> list:
    return [o["name"] for o in p.get(field, [])]


def copy_add_prices(target, source, field) -> bool:
    """source 의 옵션 추가금을 target 의 같은 이름 옵션에 옮긴다. 바뀐 것이 있으면 True.

    한 상품에 같은 이름의 옵션이 추가금만 다르게 여러 번 있으면(제니베이직 일부) 이름만으로는
    어느 것이 어느 것인지 알 수 없다. 그때는 추가금이 싼 쪽끼리, 비싼 쪽끼리 짝짓는다
    (추가금 없는 "5"는 계속 추가금 없는 "5"로 남는다).
    """
    source_prices = defaultdict(list)
    for o in source.get(field, []):
        source_prices[o["name"]].append(o["add_price"])
    groups = defaultdict(list)
    for o in target.get(field, []):
        groups[o["name"]].append(o)

    changed = False
    for name, options in groups.items():
        prices = source_prices.get(name, [])
        if len(prices) != len(options):
            continue
        if len(options) > 1:
            options = sorted(options, key=lambda o: o["add_price"])
            prices = sorted(prices)
        for o, price in zip(options, prices):
            if o["add_price"] != price:
                o["add_price"] = price
                changed = True
    return changed


def has_date(value) -> bool:
    """YYYY-MM-DD 형식의 실제 날짜인지."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def is_valid_date(value) -> bool:
    """믿을 수 있는 제조일자인지: 형식이 맞고 오늘보다 뒤가 아니다.
    원본이 연도를 잘못 적은 날짜(예: 2062-12-01)를 그대로 받으면 정렬 맨 위에 박히고 --purge 로도 지워지지 않는다."""
    return has_date(value) and value <= date.today().isoformat()


def is_newer_date(new_date, old_date) -> bool:
    """원본 날짜(new_date)로 기존 날짜(old_date)를 바꿔도 되는지.
    원본 날짜가 믿을 수 없으면(없거나 미래) 안 된다. 기존 날짜가 그런 값이면 원본의 정상 날짜로 (더 이르더라도) 바로잡는다."""
    return is_valid_date(new_date) and (not is_valid_date(old_date) or new_date > old_date)


def date_rank(p) -> tuple:
    """한 파일 안에 같은 상품이 여러 번 있을 때 어느 행을 쓸지 정하는 순위: 믿을 수 있는 날짜가 먼저, 그다음 최신 날짜."""
    d = p.get("mfg_date", "")
    return (is_valid_date(d), d)


def apply_normal_price_to_sale(new_products, all_products: list) -> tuple[int, int]:
    normal_map: dict[str, list] = {}
    for p in all_products:
        if SALE_MARK not in p.get("name", ""):
            normal_map.setdefault(p["name"], []).append(p)

    replaced = inflated = 0
    for p in new_products:
        if SALE_PREFIX not in p.get("name", ""):
            continue
        base_name = p["name"].replace(SALE_PREFIX, "")

        # 옵션 구성이 같은 일반 상품을 찾는다 (적힌 순서는 달라도 같은 구성으로 본다)
        normal = None
        for candidate in normal_map.get(base_name, []):
            if all(sorted(option_names(candidate, f)) == sorted(option_names(p, f)) for f in ("colors", "sizes")):
                normal = candidate
                break

        if normal:
            p["price_sale"] = normal["price_sale"]
            for field in ("colors", "sizes"):
                copy_add_prices(p, normal, field)
            replaced += 1
        else:
            p["price_sale"] = round(p["price_sale"] * 1.25)
            for c in p.get("colors", []):
                if c["add_price"]:
                    c["add_price"] = round(c["add_price"] * 1.25)
            for s in p.get("sizes", []):
                if s["add_price"]:
                    s["add_price"] = round(s["add_price"] * 1.25)
            inflated += 1
    return replaced, inflated


def follow_normal_price(repriced, all_products: list, handled) -> int:
    """이번 변환에서 새로 들어오거나 바뀐 일반 상품(repriced)과 짝인 기존 (세일) 상품의 가격을 일반가에 맞춘다.

    (세일) 상품은 같은 옵션의 일반 상품 가격을 따르는데(apply_normal_price_to_sale), 그 보정은 (세일) 상품이
    엑셀에 들어올 때만 한다. 일반 상품이 나중에 추가되거나 가격이 바뀌면 둘이 어긋나므로 여기서 맞춘다.
    handled(이번 엑셀로 들어와 이미 보정된 상품)와 --sale 로 직접 바꾼 상품은 건드리지 않는다.
    """
    handled_ids = {id(p) for p in handled}
    followed = 0
    for normal in repriced:
        if SALE_MARK in normal.get("name", ""):
            continue
        sale_key = (to_sale_name(normal["name"], normal.get("brand", "")),) + product_key(normal)[1:]
        for p in all_products:
            if id(p) in handled_ids or p.get("manual_sale") or product_key(p) != sale_key:
                continue
            changed = p.get("price_sale") != normal["price_sale"]
            p["price_sale"] = normal["price_sale"]
            for field in ("colors", "sizes"):
                changed = copy_add_prices(p, normal, field) or changed
            followed += changed
    return followed


def product_key(p) -> tuple:
    """중복 판정 키: 이름 + 색상 구성 + 사이즈 구성.

    옵션은 적힌 순서와 무관하게 구성만 본다. 원본 쇼핑몰이 같은 상품을 색상 순서만 바꿔
    다시 올리는 일이 있어, 순서까지 따지면 같은 상품이 둘로 등록된다.
    """
    colors = tuple(sorted(option_names(p, "colors")))
    sizes = tuple(sorted(option_names(p, "sizes")))
    return (p["name"], colors, sizes)


def refresh_product(old, new) -> tuple[bool, bool]:
    """--duplicate refresh: 이미 있는 상품(old)을 그대로 두고 제조일자·가격만 원본(new)에 맞춘다.

    원본 제조일자가 더 최신일 때만 손댄다(쇼핑몰이 상품을 다시 올리며 날짜·가격을 바꾼 경우).
    원본 날짜가 없거나 미래면 믿을 수 없으므로 손대지 않고, 기존 날짜가 그런 값이면 원본의 정상 날짜로 바로잡는다.
    ID·이름·이미지·옵션 구성은 건드리지 않으므로 품절 목록과 장바구니가 어긋나지 않는다.
    (세일) 상품은 여기서 날짜만 맞추고, 가격은 부른 쪽이 (세일) 규칙(일반가 대체 또는 25% 인상)으로 따로 맞춘다.
    돌려주는 값: (날짜가 바뀌었는지, 가격이 바뀌었는지)
    """
    new_date = new.get("mfg_date", "")
    if not is_newer_date(new_date, old.get("mfg_date", "")):
        return False, False
    old["mfg_date"] = new_date

    price_changed = False
    if SALE_MARK not in old.get("name", "") and new.get("price_sale", 0) > 0:
        if old.get("price_sale") != new["price_sale"]:
            old["price_sale"] = new["price_sale"]
            price_changed = True
        for field in ("colors", "sizes"):
            price_changed = copy_add_prices(old, new, field) or price_changed
    return True, price_changed


def to_sale_name(name: str, brand: str = "") -> str:
    """'브랜드.상품명' → '브랜드.(세일) 상품명' (원본 쇼핑몰의 세일 표기와 같은 형식).
    브랜드명에 "."이 들어 있을 수 있으므로, 브랜드를 알면 그 길이만큼을 브랜드로 본다."""
    if brand and name.startswith(f"{brand}."):
        return f"{brand}.{SALE_PREFIX}{name[len(brand) + 1:]}"
    brand, sep, rest = name.partition(".")
    return f"{brand}{sep}{SALE_PREFIX}{rest}" if sep else f"{SALE_PREFIX}{name}"


def load_deleted() -> dict:
    """--delete 가 남긴 삭제 기억: {"names": 지운 상품명, "sale_originals": --sale 로 바꾼 상품을 지웠을 때 그 원래 상품}.

    names 는 이름 전체를 막는다. sale_originals 는 원본에 원래 이름으로 남아 있는 그 상품 하나(이름 + 옵션 구성)만
    막는다. 이름만 적어 두면 같은 이름의 다른 옵션 상품이 남아 있을 때 "데이터에 있는 이름"으로 보여 막지 못한다.
    products 는 지운 상품 하나하나의 이름 + 옵션 구성이다. 지운 그 상품을 원본이 (세일)로 다시 올린 행을 알아보는 데 쓴다
    (이름만으로 보면 같은 이름의 다른 (세일) 상품까지 막거나, 같은 이름의 (세일) 상품이 있다고 풀어 버린다).
    """
    if not os.path.exists(DELETED_JSON):
        return {"names": set(), "sale_originals": [], "products": []}
    # 손으로 고치다 쉼표가 잘못 남거나 git 충돌 표시가 들어가면 읽지 못한다. 알 수 없는 오류 대신 무엇을 고칠지 알린다.
    # 부르는 쪽은 데이터를 바꾸기 전에 이 함수를 부른다 (여기서 멈추면 아무것도 바뀌지 않은 상태다)
    try:
        with open(DELETED_JSON, encoding="utf-8") as f:
            data = json.load(f)
    except (ValueError, OSError) as e:
        fail(f"{DELETED_JSON} 을 읽을 수 없습니다 ({e}). 파일을 고친 뒤 다시 실행하세요. 아무것도 바꾸지 않았습니다.")
    if isinstance(data, list):  # 이름만 적던 예전 형식
        data = {"names": data}
    names = data.get("names", []) if isinstance(data, dict) else None
    originals = data.get("sale_originals", []) if isinstance(data, dict) else None
    products = data.get("products", []) if isinstance(data, dict) else None

    def is_entry(o, keys):
        return (isinstance(o, dict) and all(isinstance(o.get(k), str) for k in keys)
                and all(isinstance(o.get(k), list) and all(isinstance(v, str) for v in o[k]) for k in ("colors", "sizes")))

    if not (isinstance(names, list) and all(isinstance(n, str) for n in names)
            and isinstance(originals, list) and all(is_entry(o, ("name", "sale_name")) for o in originals)
            and isinstance(products, list) and all(is_entry(o, ("name",)) for o in products)):
        fail(f"{DELETED_JSON} 의 형식이 올바르지 않습니다. "
             '{"names": [상품명], "sale_originals": [{"name", "colors", "sizes", "sale_name"}], "products": [{"name", "colors", "sizes"}]} '
             "형식으로 고친 뒤 다시 실행하세요. 아무것도 바꾸지 않았습니다.")
    # 손으로 적은 항목도 도구가 적는 모양(합친 한글, 옵션은 정렬된 순서)으로 맞춘다. 비교는 이 모양으로 하므로,
    # ["S", "M"] 처럼 보이는 순서대로 적은 항목은 그대로 두면 아무 상품과도 맞지 않아 조용히 무시된다
    def tidy(o):
        return {**{k: nfc(v) for k, v in o.items() if isinstance(v, str)},
                "colors": sorted(nfc(v) for v in o["colors"]), "sizes": sorted(nfc(v) for v in o["sizes"])}

    return {"names": {nfc(n) for n in names}, "sale_originals": [tidy(o) for o in originals],
            "products": [tidy(o) for o in products]}


def save_deleted(deleted: dict) -> None:
    originals = sorted(deleted["sale_originals"], key=lambda o: (o["name"], o["colors"], o["sizes"], o["sale_name"]))
    products = sorted(deleted.get("products", []), key=lambda o: (o["name"], o["colors"], o["sizes"]))
    write_json(DELETED_JSON, {"names": sorted(deleted["names"]), "sale_originals": originals, "products": products}, end="\n")


def sale_original_key(o) -> tuple:
    """삭제 기억의 sale_originals 항목을 product_key 와 같은 모양으로."""
    return (o["name"], tuple(o["colors"]), tuple(o["sizes"]))


def clean_soldout(delete_ids: set, remaining_ids: set = None) -> None:
    """삭제된 상품 ID를 soldout.json에서 제거. 같은 ID를 쓰는 다른 상품이 남아 있으면 그대로 둔다.
    remaining_ids: 남아 있는 상품의 ID (주지 않으면 지금 데이터 파일에서 읽는다)."""
    if not delete_ids or not os.path.exists(SOLDOUT_JSON):
        return
    # 손으로 고치는 파일이라 쉼표 하나로도 읽지 못하게 된다. 여기서 오류로 멈추면 상품은 이미 지워졌는데
    # 뒤에 남은 일(삭제 기억 저장, run.sh 의 다음 단계)이 실행되지 않는다. 알리고 품절 목록만 그대로 둔다
    try:
        with open(SOLDOUT_JSON, encoding="utf-8") as f:
            soldout = json.load(f)
    except (ValueError, OSError) as e:
        soldout = None
        reason = str(e)
    else:
        reason = "상품 ID 목록이 아닙니다"
    if not isinstance(soldout, list):
        print(f"⚠ {SOLDOUT_JSON} 을 읽지 못해 품절 목록은 정리하지 못했습니다 ({reason}). 파일을 고친 뒤 지운 상품의 ID를 직접 빼 주세요:")
        print(f"    {' '.join(sorted(str(i) for i in delete_ids))}")
        return
    remaining = all_product_ids() if remaining_ids is None else remaining_ids
    # ID를 숫자로 적어 둔 목록([26050001])도 같은 것으로 본다 (사이트도 글자로 바꿔 비교한다)
    gone = {str(i) for i in delete_ids} - {str(i) for i in remaining}
    cleaned = [sid for sid in soldout if str(sid) not in gone]
    if len(cleaned) != len(soldout):
        write_json(SOLDOUT_JSON, cleaned)
        print(f"soldout.json: {len(soldout) - len(cleaned)}개 제거")


def rebuild_split() -> None:
    """브랜드별 전체 데이터(.full.json)에서 목록용 .json 을 다시 만들고 brands.json·검색 색인을 재생성.

    .full.json 이 없는 브랜드만(분리 저장 이전 형식) .json 을 전체 데이터로 보고 둘로 나눈다.
    목록용 .json 에는 상세 이미지가 없으므로, 그것을 기준으로 삼으면 상세 이미지가 전부 지워진다.
    """
    print("기존 브랜드 파일 분리 재생성 중...")
    brands = set()
    for fname in os.listdir(BRANDS_DIR):
        if fname.endswith(".full.json"):
            brands.add(fname[:-10])
        elif fname.endswith(".json"):
            brands.add(fname[:-5])
    count = 0
    for brand in sorted(brands):
        products = load_brand(brand)
        save_brand(brand, products)
        print(f"  {brand}: {len(products)}개")
        count += 1
    rebuild_brands_json()
    rebuild_search_index()
    print(f"\n완료: {count}개 브랜드 분리 완료")


def delete_items(names: list) -> None:
    """지정한 name 값을 가진 상품을 모든 브랜드 파일에서 제거.
    지운 이름은 deleted_products.json 에 적어 두어, 원본에 남아 있는 상품이 다음 변환 때 다시 추가되지 않게 한다.
    python3 convert_excel.py --delete "러빈.브리즈줄팬츠" "슈크림.소다팝줄티"
    """
    # 삭제 기억은 상품을 지우기 전에 읽고, 지우기 전에 저장한다 (아래). 지운 뒤에 읽거나 저장하면, 그 사이에 멈췄을 때
    # (기억 파일이 깨져 있음, Ctrl-C, 다른 브랜드 파일이 깨져 색인을 못 만듦) 상품은 지워졌는데 기억이 남지 않아
    # 다음 변환 때 되살아난다. 다시 --delete 해도 이미 지워진 상품은 찾지 못해 기억할 수 없다
    deleted = load_deleted()
    # 맥의 파일 이름에서 복사한 이름은 자모가 풀려 있다(NFD). 저장된 이름은 합친 형태라 그대로는 찾지 못한다
    target = {nfc(n) for n in names}
    removed_total = 0
    not_found = set(target)
    delete_ids = set()
    remembered = set()        # 삭제 기억에 적을 이름
    sale_originals = []       # --sale 로 바꾼 상품을 지울 때, 원본에 원래 이름으로 남아 있는 그 상품
    deleted_products = []     # 지운 상품의 이름 + 옵션 구성
    plan = []                 # (브랜드, 남길 상품, 지울 상품 수). 먼저 전부 읽어 계획만 세운다

    for fname in sorted(os.listdir(BRANDS_DIR)):
        if not fname.endswith(".full.json"):
            continue
        brand = fname[:-10]
        path = os.path.join(BRANDS_DIR, fname)
        with open(path, encoding="utf-8") as f:
            products = json.load(f)

        kept = [p for p in products if p.get("name") not in target]
        removed = len(products) - len(kept)

        if removed > 0:
            plan.append((brand, kept, removed))
            kept_keys = {product_key(p) for p in kept if p.get("name")}
            found = [p for p in products if p.get("name") in target]
            for p in found:
                not_found.discard(p["name"])
                delete_ids.add(p["id"])
                remembered.add(p["name"])
                key = product_key(p)
                deleted_products.append({"name": key[0], "colors": list(key[1]), "sizes": list(key[2])})
                # --sale 로 바꾼 상품은 원본에 원래 이름으로 남아 있다. 그 상품(이름 + 옵션 구성)도 막아야 다시 들어오지 않는다.
                # 원본이 올린 (세일) 상품도 같다: 원본이 세일 표시만 떼고 다시 올리면 이름만 다른 같은 상품이 들어온다.
                # 다만 같은 옵션의 일반 상품을 남겨 두고 (세일) 쪽만 지운 경우에는 적지 않는다 (남긴 상품은 지운 것이 아니다)
                normal_key = (p["name"].replace(SALE_PREFIX, "", 1),) + key[1:]
                if p.get("manual_sale") or (SALE_PREFIX in p["name"] and normal_key not in kept_keys):
                    sale_originals.append({
                        "name": p["name"].replace(SALE_PREFIX, "", 1),
                        "colors": list(key[1]),
                        "sizes": list(key[2]),
                        "sale_name": p["name"],
                    })
            removed_total += removed

    if not_found:
        for n in sorted(not_found):
            print(f"  경고: '{n}' 를 찾지 못했습니다.")

    if removed_total:
        # 찾은 이름만 기억한다 (오타로 못 찾은 이름까지 적으면 엉뚱한 상품이 막힌다).
        # 기억을 먼저 저장하고 그다음에 지운다. 기억만 남고 상품이 아직 있는 채로 멈춰도 해가 없다:
        # 데이터에 있는 상품은 변환이 평소대로 다루고, --delete 를 다시 실행하면 마저 지운다
        deleted["names"] |= remembered
        known_products = {sale_original_key(o) for o in deleted["products"]}
        for o in deleted_products:
            if sale_original_key(o) not in known_products:
                known_products.add(sale_original_key(o))
                deleted["products"].append(o)
        known = {sale_original_key(o) + (o["sale_name"],) for o in deleted["sale_originals"]}
        for o in sale_originals:
            if sale_original_key(o) + (o["sale_name"],) not in known:
                known.add(sale_original_key(o) + (o["sale_name"],))
                deleted["sale_originals"].append(o)
        save_deleted(deleted)
        try:
            for brand, kept, removed in plan:
                save_brand(brand, kept)
                print(f"  {brand}: -{removed}개 제거")
        finally:
            # 중간에 멈춰도(Ctrl-C), 이미 저장한 브랜드 파일과 브랜드 목록·검색 색인이 어긋난 채로 남지 않게 한다
            rebuild_indexes()
        clean_soldout(delete_ids)
    print(f"\n완료: {removed_total}개 제거")
    if removed_total:
        print(f"  아래 이름은 {DELETED_JSON} 에 기억해, 이후 엑셀에 다시 들어와도 추가하지 않습니다 (되돌리기: --undelete)")
        for n in sorted(remembered):
            print(f"    {n}")
        for o in sale_originals:
            print(f"    {o['name']} ({o['sale_name']} 에서 (세일)을 뺀 이름. 옵션이 같은 그 상품만 막습니다)")


def undelete_items(names: list) -> None:
    """--delete 가 기억한 상품명을 지워, 다음 변환부터 다시 추가되게 한다 (지운 상품을 되살리지는 않는다).
    python3 convert_excel.py --undelete "러빈.브리즈줄팬츠"
    """
    deleted = load_deleted()
    removed = 0
    for n in (nfc(n) for n in names):
        # (세일) 상품을 지울 때 같이 적어 둔 원래 상품도 함께 푼다 (그 (세일) 이름으로 지운 것만.
        # 원래 이름을 따로 --delete 한 기억은 그 이름으로 --undelete 해야 풀린다)
        paired = [o for o in deleted["sale_originals"] if n in (o["sale_name"], o["name"])]
        # 파일을 손으로 고쳐 names 에서만 이름을 빼면 products 에 그 상품이 남아 (세일) 행을 계속 막는다. 그것도 여기서 푼다
        in_products = any(o["name"] == n for o in deleted["products"])
        if n not in deleted["names"] and not paired and not in_products:
            print(f"  경고: '{n}' 는 삭제 기억에 없습니다.")
            continue
        if n in deleted["names"] or in_products:
            deleted["names"].discard(n)
            deleted["products"] = [o for o in deleted["products"] if o["name"] != n]
            print(f"  기억에서 뺌: {n}")
            removed += 1
        for o in paired:
            deleted["sale_originals"].remove(o)
            print(f"  기억에서 뺌: {o['name']} ({o['sale_name']} 의 원래 상품)")
            removed += 1
    if removed:
        save_deleted(deleted)
    print(f"\n완료: {removed}개를 삭제 기억에서 뺐습니다 (다음 엑셀 변환부터 다시 추가됩니다)")


def mark_sale(ids: list) -> None:
    """지정한 id 를 가진 상품의 이름에 (세일)을 붙이고 mfg_date를 오늘로 바꾼다.
    가격은 그대로 둔다. manual_sale 표시를 남겨, 이후 엑셀에 원래 이름으로 다시
    들어와도 중복 추가되지 않게 한다.
    id 가 같은 상품이 여러 개면 모두 바뀌므로, 바뀐 상품명을 하나씩 출력한다.
    python3 convert_excel.py --sale 26072410193 2608020438
    """
    target = {str(i) for i in ids}
    not_found = set(target)
    today = date.today().isoformat()
    changed_total = 0
    plan = []   # (브랜드, 바꾼 상품 목록). 먼저 전부 읽어 계획만 세운다

    for fname in sorted(os.listdir(BRANDS_DIR)):
        if not fname.endswith(".full.json"):
            continue
        brand = fname[:-10]
        path = os.path.join(BRANDS_DIR, fname)
        with open(path, encoding="utf-8") as f:
            products = json.load(f)

        keys = {product_key(p) for p in products}
        changed = 0
        for p in products:
            pid = str(p.get("id"))
            if pid not in target:
                continue
            not_found.discard(pid)
            if "(세일)" in p["name"]:
                print(f"  건너뜀: {pid} '{p['name']}' 는 이미 세일 상품입니다.")
                continue
            sale_name = to_sale_name(p["name"], p.get("brand", ""))
            # 원본 쇼핑몰이 올린 같은 옵션의 (세일) 상품이 이미 있으면 똑같은 상품이 둘이 된다
            if (sale_name,) + product_key(p)[1:] in keys:
                print(f"  건너뜀: {pid} '{p['name']}' 는 같은 옵션의 (세일) 상품이 이미 있습니다.")
                continue
            print(f"  {pid} {p['name']} → {sale_name}")
            p["name"] = sale_name
            p["mfg_date"] = today
            p["manual_sale"] = True
            changed += 1

        if changed:
            plan.append((brand, products))
            changed_total += changed

    if not_found:
        for i in sorted(not_found):
            print(f"  경고: id '{i}' 를 찾지 못했습니다.")

    if changed_total:
        try:
            for brand, products in plan:
                save_brand(brand, products)
        finally:
            # 중간에 멈춰도(Ctrl-C), 이미 저장한 브랜드 파일과 브랜드 목록·검색 색인이 어긋난 채로 남지 않게 한다
            rebuild_indexes()
    print(f"\n완료: {changed_total}개 (세일) 변경 (mfg_date → {today})")


PURGE_GUARD_RATIO = 0.5


def purge_before(cutoff_date: str, force: bool = False) -> None:
    """cutoff_date 이하 mfg_date 를 가진 상품을 모든 브랜드 파일에서 제거.
    python3 convert_excel.py --purge 2026-05-21
    전체 상품의 절반 넘게 지워지는 날짜면(오늘 날짜·월 오타 등) 지우지 않고 멈춘다. 정말 지우려면 --force 를 붙인다.
    """
    if not has_date(cutoff_date):
        print(f"오류: '{cutoff_date}' 는 올바른 날짜가 아닙니다 (예: 2026-05-21)")
        sys.exit(1)
    if cutoff_date > date.today().isoformat():
        # 오늘보다 뒤인 날짜를 기준으로 지우면 전체 상품이 지워진다 (연도·월 오타)
        print(f"오류: '{cutoff_date}' 는 오늘보다 뒤입니다. 이 날짜로 지우면 모든 상품이 삭제됩니다.")
        sys.exit(1)

    today = date.today().isoformat()
    plan = []  # (브랜드, 남길 상품, 지울 상품)
    for fname in sorted(os.listdir(BRANDS_DIR)):
        if not fname.endswith(".full.json"):
            continue
        with open(os.path.join(BRANDS_DIR, fname), encoding="utf-8") as f:
            products = json.load(f)

        # 제조일자가 비었거나 날짜가 아닌 상품은 언제 것인지 알 수 없으므로 지우지 않는다.
        # (빈 값은 어떤 날짜보다도 작아, 그대로 비교하면 방금 추가된 상품이 바로 지워진다)
        removed_products = [p for p in products if has_date(p.get("mfg_date")) and p["mfg_date"] <= cutoff_date]
        removed_ids = {id(p) for p in removed_products}
        kept = [p for p in products if id(p) not in removed_ids]
        plan.append((fname[:-10], kept, removed_products))

    total = sum(len(kept) + len(removed) for _, kept, removed in plan)
    removed_total = sum(len(removed) for _, _, removed in plan)
    if not force and removed_total > total * PURGE_GUARD_RATIO:
        # 어제·오늘 날짜를 적거나 월을 잘못 적으면 거의 모든 상품이 조용히 지워진다
        print(f"오류: '{cutoff_date}' 이하를 지우면 전체 {total}개 중 {removed_total}개({removed_total * 100 // total}%)가 삭제됩니다.")
        print("  날짜를 다시 확인하세요. 아무것도 지우지 않았습니다. 정말 지우려면 끝에 --force 를 붙이세요:")
        print(f"    python3 convert_excel.py --purge {cutoff_date} --force")
        sys.exit(1)

    print(f"{cutoff_date} 이하 상품 제거 중...")
    kept_total = affected = undated = future = 0
    delete_ids = set()
    try:
        for brand, kept, removed_products in plan:
            undated += sum(1 for p in kept if not has_date(p.get("mfg_date")))
            future += sum(1 for p in kept if has_date(p.get("mfg_date")) and p["mfg_date"] > today)
            if removed_products:
                save_brand(brand, kept)
                delete_ids.update(p["id"] for p in removed_products)
                print(f"  {brand}: -{len(removed_products)}개 제거 (잔여 {len(kept)}개)")
                affected += 1
            kept_total += len(kept)
    finally:
        # 중간에 멈춰도(Ctrl-C), 이미 저장한 브랜드 파일과 브랜드 목록·검색 색인이 어긋난 채로 남지 않게 한다
        rebuild_indexes()
    clean_soldout(delete_ids)
    print(f"\n완료: {affected}개 브랜드에서 {removed_total}개 제거, {kept_total}개 유지")
    if undated:
        print(f"  ⚠ 제조일자가 없는(날짜가 아닌) 상품 {undated}개는 날짜를 알 수 없어 지우지 않았습니다")
    if future:
        print(f"  ⚠ 제조일자가 오늘보다 뒤인 상품 {future}개가 있습니다. 원본에 정상 날짜가 다시 올 때까지 지워지지 않습니다")


COMMANDS = ("--rebuild", "--purge", "--delete", "--undelete", "--sale")


def fail(message: str) -> None:
    print(f"오류: {message}")
    sys.exit(1)


def cell_text(value) -> str:
    """엑셀 칸 값을 글자로. 숫자로만 된 상품명·브랜드명은 엑셀이 숫자로 돌려준다."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def nfc(text: str) -> str:
    """한글을 합친 형태(NFC)로 맞춘다. 자모가 풀린 형태(NFD)로 적힌 이름은 눈에는 같아도 다른 글자라,
    같은 브랜드·상품으로 보지 못해 따로 추가되고, 배포 서버에서는 파일 이름과 맞지 않아 열리지 않는다."""
    return unicodedata.normalize("NFC", text)


def is_safe_brand(brand: str) -> bool:
    """브랜드명을 그대로 파일 이름({brand}.json)으로 쓸 수 있는지."""
    if brand in (".", "..") or brand.lower().endswith(".full"):  # "A.full" 의 목록 파일은 "A" 의 상세 파일과 이름이 같다
        return False
    return not any(ch in brand for ch in '/\\\0')


def existing_brand_names() -> list:
    """지금 데이터에 파일이 있는 브랜드 이름."""
    if not os.path.isdir(BRANDS_DIR):
        return []
    return sorted({f[:-10] if f.endswith(".full.json") else f[:-5] for f in os.listdir(BRANDS_DIR) if f.endswith(".json")})


def all_product_ids() -> set:
    """지금 데이터에 있는 모든 상품 ID."""
    ids = set()
    brands = {f[:-10] if f.endswith(".full.json") else f[:-5] for f in os.listdir(BRANDS_DIR) if f.endswith(".json")}
    for brand in brands:
        ids.update(p["id"] for p in load_brand(brand))
    return ids


def main():
    args = sys.argv[1:]
    no_thumbnails = "--no-thumbnails" in args
    if no_thumbnails:
        args.remove("--no-thumbnails")

    clean_thumbnails = "--clean-thumbnails" in args
    if clean_thumbnails:
        args.remove("--clean-thumbnails")

    if no_thumbnails and clean_thumbnails:
        fail("--no-thumbnails 와 --clean-thumbnails 는 함께 사용할 수 없습니다.")

    duplicate_mode = "newer"
    if "--duplicate" in args:
        idx = args.index("--duplicate")
        if idx + 1 >= len(args):
            fail("--duplicate 다음에 모드를 지정하세요 (always|never|newer|refresh)")
        duplicate_mode = args[idx + 1]
        if duplicate_mode not in ("always", "never", "newer", "refresh"):
            fail("--duplicate 모드는 always, never, newer, refresh 중 하나여야 합니다.")
        args = args[:idx] + args[idx + 2:]

    # 모르는 옵션을 못 본 척 넘기면 엉뚱하게 실행된다
    # (--duplicate=refresh 가 기본 모드로 돌거나, --purge 날짜 --dry-run 이 실제로 지운다)
    command = args[0] if args and args[0] in COMMANDS else None
    force = command == "--purge" and "--force" in args[1:]
    if force:
        args = [args[0]] + [a for a in args[1:] if a != "--force"]
    unknown = [a for a in (args[1:] if command else args) if a.startswith("--")]
    if unknown:
        fail(f"알 수 없는 옵션입니다: {' '.join(unknown)}")

    if command == "--rebuild":
        if len(args) > 1:
            fail("--rebuild 에는 다른 값을 줄 수 없습니다.")
        rebuild_split()
        return

    if command and len(args) < 2:
        fail(f"{command} 다음에 값을 지정하세요.")

    if command == "--purge":
        if len(args) != 2:
            fail("--purge 에는 날짜 하나만 지정하세요 (예: --purge 2026-05-21)")
        purge_before(args[1], force)
        return

    if command == "--delete":
        delete_items(args[1:])
        return

    if command == "--undelete":
        undelete_items(args[1:])
        return

    if command == "--sale":
        mark_sale(args[1:])
        return

    if len(args) > 1:
        fail(f"엑셀 파일은 하나만 지정하세요: {' '.join(args)}")

    xlsx_path = args[0] if len(args) > 0 else pick_xlsx(ITEMS_DIR)

    if not os.path.exists(xlsx_path):
        fail(f"{xlsx_path} 파일을 찾을 수 없습니다.")

    id_prefix = get_id_prefix(xlsx_path)
    print(f"처리 중: {xlsx_path}  (ID 접두어: {id_prefix})")

    wb = openpyxl.load_workbook(xlsx_path)
    ws = wb.active

    os.makedirs(BRANDS_DIR, exist_ok=True)
    deleted = load_deleted()
    deleted_names = deleted["names"]
    # --sale 로 바꾼 뒤 지운 상품의 원래 모습(이름 + 옵션 구성) → 그때의 (세일) 이름
    deleted_sale_originals = {sale_original_key(o): o["sale_name"] for o in deleted["sale_originals"]}
    deleted_product_keys = {sale_original_key(o) for o in deleted["products"]}   # 지운 상품 하나하나 (이름 + 옵션 구성)
    # 옵션 구성을 적지 않던 때에 지운 이름. 이런 이름은 예전처럼 이름만으로 (세일) 행을 막는다
    deleted_names_without_options = deleted_names - {o["name"] for o in deleted["products"]}
    bad_brand_names = []      # 파일 이름으로 쓸 수 없는 브랜드명의 행
    no_price_names = []       # 가격을 읽지 못한 행 (0원)
    bad_date_names = []       # 제조일자가 없거나 미래인 행
    bad_option_names = []     # 옵션값과 옵션가의 개수가 다른 행
    deleted_skipped = []      # --delete 로 지운 이름이라 건너뛴 행
    deleted_but_present = []  # 삭제 기억에 있는데 데이터에 (다시) 있는 이름
    case_merged = {}          # 대소문자만 다른 브랜드명 → 맞춰 쓴 이름
    existing_names_cache = {}
    existing_keys_cache = {}

    def exists_in_data(brand, full_name):
        if brand not in existing_names_cache:
            existing_names_cache[brand] = {p.get("name") for p in load_brand(brand)}
        return full_name in existing_names_cache[brand]

    def key_in_data(brand, key):
        if brand not in existing_keys_cache:
            existing_keys_cache[brand] = {product_key(p) for p in load_brand(brand) if p.get("name")}
        return key in existing_keys_cache[brand]

    manual_keys_cache = {}

    def manual_sale_in_data(brand, key):
        if brand not in manual_keys_cache:
            manual_keys_cache[brand] = {product_key(p) for p in load_brand(brand) if p.get("manual_sale")}
        return key in manual_keys_cache[brand]

    # 맥의 파일 시스템은 대소문자를 구분하지 않아 "Abc"와 "ABC"가 같은 파일이 된다. 그대로 두면 한 파일에
    # 브랜드 표기가 섞이고, 대소문자를 구분하는 배포 서버에서는 한쪽 상품의 주소가 열리지 않는다.
    # 먼저 있던 표기 하나로 맞춘다
    brand_spelling = {b.casefold(): b for b in existing_brand_names()}

    # 브랜드(26번째)·제조일자(28번째) 열까지 있어야 읽을 수 있다. 열이 모자란 시트를 그대로 읽으면 알 수 없는 오류로 멈춘다
    if ws.max_column < 28:
        fail(f"{xlsx_path}: 열이 {ws.max_column}개뿐입니다. 브랜드(26번째)·제조일자(28번째) 열까지 있는 시트여야 합니다.")

    new_by_brand: dict[str, list] = defaultdict(list)
    for row_idx in range(3, ws.max_row + 1):
        row = ws[row_idx]
        brand = nfc(cell_text(row[25].value))
        name = normalize_sale_name(nfc(cell_text(row[2].value)))
        if not brand or not name:
            continue

        price_str = str(row[4].value or "0").strip()
        try:
            price_sale = int(float(price_str))
        except (ValueError, OverflowError):
            price_sale = 0

        option_mismatch = []
        colors, sizes = parse_options(row[13].value, row[14].value, row[15].value, option_mismatch)
        thumbnail_url = strip_kvdl(cell_text(row[22].value))
        detail_images = extract_detail_images(row[24].value)

        mfg_date = str(row[27].value or "").strip()[:10]

        if not is_safe_brand(brand):
            # 브랜드명이 곧 파일 이름이다. "/"가 들어 있으면 저장하다가 오류로 멈춰, 앞 브랜드만 반영된 채 끝난다
            bad_brand_names.append(f"{brand}.{name}")
            continue
        spelling = brand_spelling.setdefault(brand.casefold(), brand)
        if spelling != brand:
            case_merged[brand] = spelling
            brand = spelling
        full_name = f"{brand}.{name}"
        row_key = product_key({"name": full_name, "colors": colors, "sizes": sizes})
        if row_key in deleted_sale_originals:
            # --sale 로 바꾼 뒤 지운 상품이 원래 이름으로 다시 들어온 행. 같은 이름의 다른 옵션 상품이 남아 있어도 막는다.
            # 지운 것을 되돌려 놓아(git 등) 그 상품이 데이터에 있으면 평소대로 처리한다: 원래 모습으로든 (세일) 모습으로든,
            # 이름만이 아니라 옵션 구성까지 같은 그 상품이어야 한다 (같은 이름의 다른 옵션 상품이 (세일)이 됐다고 풀리면 안 된다)
            sale_key = (deleted_sale_originals[row_key],) + row_key[1:]
            if key_in_data(brand, row_key) or key_in_data(brand, sale_key):
                if full_name not in deleted_but_present:
                    deleted_but_present.append(full_name)
            else:
                deleted_skipped.append(full_name)
                continue
        if full_name in deleted_names:
            # 삭제 기억은 "다시 추가하지 않는다"는 뜻이다. 지운 것을 되돌려 놓아(git 등) 데이터에 그 상품이 있으면
            # 평소대로 처리한다. 계속 건너뛰면 날짜가 갱신되지 않아 멀쩡한 상품이 --purge 로 사라진다.
            # "그 상품"은 이름 + 옵션 구성이 같은 것이다. 이름만 보면, 같은 이름의 다른 옵션 상품이 데이터에 생겼을 때
            # (다른 색상 상품을 --sale 해서 (세일) 이름이 다시 생긴 경우 등) 지운 상품까지 풀려 되살아난다.
            # 옵션 구성을 적지 않던 때의 기억은 예전처럼 이름으로 본다
            if (exists_in_data(brand, full_name) if full_name in deleted_names_without_options
                    else key_in_data(brand, row_key)):
                if full_name not in deleted_but_present:
                    deleted_but_present.append(full_name)
            elif manual_sale_in_data(brand, (to_sale_name(full_name, brand),) + row_key[1:]):
                # --sale 로 바꿔 둔 상품의 원래 행이다 (지운 것은 같은 이름의 다른 옵션 상품). 건너뛰면 그 --sale 상품이
                # 원본 날짜를 따라가지 못해 --purge 로 사라진다. 아래에서 날짜만 따라가고, 새 상품으로 추가되지는 않는다
                pass
            else:
                deleted_skipped.append(full_name)
                continue
        if name.startswith(SALE_PREFIX):
            # 지운 상품을 원본이 (세일)로 다시 올린 행. 이름에 (세일)만 붙었을 뿐 같은 상품이므로 다시 추가하지 않는다.
            # 이름만이 아니라 옵션 구성까지 같은 그 상품이어야 한다: 같은 이름의 다른 (세일) 상품은 막지 않고,
            # 같은 이름의 (세일) 상품이 따로 있다고 풀리지도 않는다. 원래 모습으로든 (세일) 모습으로든 그 상품이 데이터에 있으면
            # (지운 것을 되돌려 놓은 경우) 평소대로 처리한다
            normal_name = f"{brand}.{name[len(SALE_PREFIX):]}"
            normal_key = (normal_name,) + row_key[1:]
            same_product_deleted = (normal_key in deleted_product_keys
                                    and not key_in_data(brand, normal_key) and not key_in_data(brand, row_key))
            old_memory = (normal_name in deleted_names_without_options
                          and not exists_in_data(brand, normal_name) and not exists_in_data(brand, full_name))
            if same_product_deleted or old_memory:
                deleted_skipped.append(f"{full_name}  (지운 이름: {normal_name})")
                continue
        if option_mismatch:
            bad_option_names.append(f"{full_name} ({', '.join(option_mismatch)})")
        if price_sale <= 0:
            # 0원으로 올리거나 기존 상품의 가격을 0원으로 덮어쓰지 않는다. 제조일자도 건드리지 않으므로,
            # 다음 엑셀에 제대로 된 가격이 오면 그때 추가·갱신된다
            no_price_names.append(full_name)
            continue
        if not is_valid_date(mfg_date):
            bad_date_names.append(f"{full_name} ({mfg_date or '없음'})")

        new_by_brand[brand].append({
            "id": f"{id_prefix}{row_idx - 2:04d}",
            "brand": brand,
            "name": full_name,
            "price_sale": price_sale,
            "thumbnail_url": thumbnail_url,
            "detail_images": detail_images,
            "colors": colors,
            "sizes": sizes,
            "mfg_date": mfg_date,
        })

    if no_thumbnails:
        print("썸네일 다운로드 스킵 (--no-thumbnails)")
    else:
        download_thumbnails(new_by_brand, clean=clean_thumbnails)

    # ID는 '접두어 + 행 번호'라, 같은 이름의 엑셀을 다시 만들어 변환하면 다른 상품이 이미 쓰는 번호와 겹칠 수 있다.
    # 겹치면 이 파일의 마지막 행 뒤 번호를 준다
    used_ids = all_product_ids()
    spare_no = ws.max_row - 1

    def claim_id(p):
        nonlocal spare_no
        while p["id"] in used_ids:
            p["id"] = f"{id_prefix}{spare_no:04d}"
            spare_no += 1
        used_ids.add(p["id"])

    added_total = updated_total = skipped_total = sale_replaced_total = sale_inflated_total = 0
    manual_sale_skipped_total = sale_followed_total = in_file_dup_total = 0
    refreshed_total = price_refreshed_total = 0

    try:
        for brand, new_products in new_by_brand.items():
            existing = load_brand(brand)
            result = list(existing)

            name_to_index = {product_key(p): i for i, p in enumerate(result)}
            # --sale 로 이름을 바꾼 상품. 원래 이름으로 다시 들어오면 추가하지 않는다
            manual_sale_by_key = {product_key(p): p for p in result if p.get("manual_sale")}

            # 파일 안에 같은 상품이 여러 번 있으면 한 행만 쓴다: 믿을 수 있는 날짜인 행, 그중 최신 날짜.
            # 날짜까지 같으면 뒤에 적힌 행을 쓴다 (크롤러는 같은 날 다시 돌리면 뒤에 덧붙이므로 뒤쪽이 더 새 정보다)
            latest_by_key = {}
            for p in new_products:
                key = product_key(p)
                prev = latest_by_key.get(key)
                if prev is not None:
                    in_file_dup_total += 1
                if prev is None or date_rank(p) >= date_rank(prev):
                    latest_by_key[key] = p

            added = updated = skipped = manual_sale_skipped = 0
            refreshed = price_refreshed = 0
            products_in_result = []
            repriced = []       # 이번에 새로 들어오거나 바뀐 기존 상품 (짝인 (세일) 상품의 가격을 다시 맞춘다)
            sale_refresh = []   # refresh 로 날짜가 갱신된 (세일) 상품: (기존 상품, 들어온 행)
            for key, p in latest_by_key.items():
                manual = manual_sale_by_key.get((to_sale_name(key[0], brand),) + key[1:])
                if manual is not None:
                    # 이름·가격은 --sale 때 그대로 둔다. 다만 refresh 에서는 원본이 날짜를 올리면 그 날짜를 따라간다.
                    # 그러지 않으면 --sale 한 날에 날짜가 멈춰, 원본에서 계속 팔리는 상품이 --purge 로 사라진다
                    if duplicate_mode == "refresh" and is_newer_date(p.get("mfg_date", ""), manual.get("mfg_date", "")):
                        manual["mfg_date"] = p["mfg_date"]
                        refreshed += 1
                    else:
                        manual_sale_skipped += 1
                elif key in name_to_index:
                    idx = name_to_index[key]
                    old = result[idx]
                    replace = False
                    if old.get("manual_sale") and duplicate_mode in ("always", "newer"):
                        # 원본이 올린 (세일) 행으로 통째로 바꾸면 ID가 바뀌고, --sale 때 그대로 둔 가격이 사라진다
                        manual_sale_skipped += 1
                    elif duplicate_mode == "always":
                        replace = True
                    elif duplicate_mode == "never":
                        skipped += 1
                    elif duplicate_mode == "refresh":
                        date_changed, price_changed = refresh_product(old, p)
                        if date_changed:
                            refreshed += 1
                            price_refreshed += price_changed
                            repriced.append(old)
                            if SALE_MARK in old.get("name", "") and not old.get("manual_sale"):
                                sale_refresh.append((old, p))
                        else:
                            skipped += 1
                    else:  # newer
                        if is_newer_date(p.get("mfg_date", ""), old.get("mfg_date", "")):
                            replace = True
                        else:
                            skipped += 1
                    if replace:
                        # 새 행의 번호를 다른 상품이 쓰고 있으면, 바뀌는 상품이 쓰던 번호를 그대로 쓴다
                        used_ids.discard(old["id"])
                        if p["id"] in used_ids:
                            p["id"] = old["id"]
                        used_ids.add(p["id"])
                        result[idx] = p
                        products_in_result.append(p)
                        repriced.append(p)
                        updated += 1
                else:
                    claim_id(p)
                    result.append(p)
                    products_in_result.append(p)
                    repriced.append(p)
                    name_to_index[key] = len(result) - 1
                    added += 1

            sale_replaced, sale_inflated = apply_normal_price_to_sale(products_in_result, result)

            # refresh 로 갱신된 (세일) 상품의 가격: 들어온 행을 평소 (세일) 규칙으로 보정한 값으로 맞춘다
            if sale_refresh:
                apply_normal_price_to_sale([p for _, p in sale_refresh], result)
                for old, p in sale_refresh:
                    changed = old.get("price_sale") != p["price_sale"]
                    old["price_sale"] = p["price_sale"]
                    for field in ("colors", "sizes"):
                        changed = copy_add_prices(old, p, field) or changed
                    price_refreshed += changed

            sale_followed = follow_normal_price(repriced, result, products_in_result)
            # 목록 파일이 없는 브랜드: 새 브랜드를 저장하다 멈춘 경우다. 바뀐 것이 없어도 다시 저장해야 사이트에 나온다
            listing_missing = bool(result) and not os.path.exists(os.path.join(BRANDS_DIR, f"{brand}.json"))
            if added or updated or refreshed or sale_replaced or sale_inflated or sale_followed or listing_missing:
                save_brand(brand, result)

            added_total += added
            updated_total += updated
            skipped_total += skipped
            manual_sale_skipped_total += manual_sale_skipped
            refreshed_total += refreshed
            price_refreshed_total += price_refreshed
            sale_replaced_total += sale_replaced
            sale_inflated_total += sale_inflated
            sale_followed_total += sale_followed
            status = f"+{added}개 추가"
            if updated:
                status += f", {updated}개 갱신"
            if refreshed:
                status += f", {refreshed}개 제조일자 갱신" + (f"(그중 {price_refreshed}개 가격도)" if price_refreshed else "")
            if skipped:
                skip_reason = {"never": "스킵(강제)", "refresh": "스킵(변동 없음)"}.get(duplicate_mode, "스킵(이전 데이터)")
                status += f", {skipped}개 {skip_reason}"
            if manual_sale_skipped:
                status += f", {manual_sale_skipped}개 스킵(수동 세일)"
            if sale_replaced:
                status += f", {sale_replaced}개 (세일)→일반가 대체"
            if sale_inflated:
                status += f", {sale_inflated}개 (세일) 25% 인상"
            if sale_followed:
                status += f", 기존 (세일) {sale_followed}개 일반가에 맞춤"
            print(f"  {brand}: {status}  (총 {len(result)}개)")
    finally:
        # 중간에 오류로 멈춰도, 이미 저장한 브랜드 파일과 브랜드 목록·검색 색인이 어긋난 채로 남지 않게 한다
        rebuild_indexes()

    summary = f"\n완료: +{added_total}개 추가, {updated_total}개 갱신, {skipped_total}개 스킵"
    if refreshed_total:
        summary += f", {refreshed_total}개 제조일자 갱신"
        if price_refreshed_total:
            summary += f"(그중 {price_refreshed_total}개 가격도)"
    if manual_sale_skipped_total:
        summary += f", {manual_sale_skipped_total}개 스킵(수동 세일)"
    if sale_replaced_total:
        summary += f", {sale_replaced_total}개 (세일)→일반가 대체"
    if sale_inflated_total:
        summary += f", {sale_inflated_total}개 (세일) 25% 인상"
    if sale_followed_total:
        summary += f", 기존 (세일) {sale_followed_total}개 일반가에 맞춤"
    if in_file_dup_total:
        summary += f", 파일 안 중복 {in_file_dup_total}행"
    if deleted_skipped:
        summary += f", {len(deleted_skipped)}개 스킵(삭제한 상품)"
    print(summary)

    def warn(title, names):
        if not names:
            return
        print(f"⚠ {title} {len(names)}개")
        for n in names[:20]:
            print(f"    {n}")
        if len(names) > 20:
            print(f"    … 외 {len(names) - 20}개")

    warn("브랜드명을 파일 이름으로 쓸 수 없어(/ 등) 건너뛴 상품:", bad_brand_names)
    warn("대소문자만 다른 브랜드명 — 먼저 있던 표기로 맞춰 넣음:", [f"{a} → {b}" for a, b in case_merged.items()])
    warn("가격을 읽지 못해(0원) 건너뛴 상품:", no_price_names)
    warn("제조일자가 없거나 미래인 행 (refresh·newer 는 이런 날짜로 기존 상품을 바꾸지 않습니다):", bad_date_names)
    warn("옵션값과 옵션가의 개수가 다른 행 (옵션값 안에 쉼표가 있으면 추가금이 옆 옵션으로 밀립니다. 엑셀을 확인하세요):", bad_option_names)
    warn("--delete 로 지운 이름이라 추가하지 않은 상품 (다시 받으려면 --undelete):", deleted_skipped)
    warn(f"삭제 기억({DELETED_JSON})에 있지만 데이터에 남아 있어 평소대로 처리한 상품 (기억을 지우려면 --undelete):", deleted_but_present)


if __name__ == "__main__":
    main()
