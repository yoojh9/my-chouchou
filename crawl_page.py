"""i54.co.kr 임의 목록 페이지(카테고리/검색결과 등) 크롤러 → my-shushu convert_excel.py 입력용 엑셀 생성

Usage:
  python3 crawl_page.py <목록페이지URL> [--start-page N] [--end-page N] [--since YYYY-MM-DD] [출력파일명]

  --start-page N : 시작 페이지 (기본: URL의 page 값, 없으면 1)
  --end-page N   : 끝 페이지 (기본: --start-page와 동일, 즉 한 페이지만)
  --since YYYY-MM-DD : 해당 날짜 이후(포함)에 제조된 상품만 수집

브랜드는 상품명의 '브랜드명.상품명' 표기에서 자동으로 추출한다.

결과: my-shushu/data/<출력파일명 또는 page_crawl>_<오늘날짜>.xlsx (없으면 새로 생성, 있으면 이어서 추가)
이후 my-shushu 디렉터리에서 `python3 convert_excel.py <파일명>.xlsx` 실행하면
public/data/i54/brands/<브랜드명>.json 으로 반영된다.
"""
import sys
import re
import json
import time
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode, urljoin

import requests
import openpyxl
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"
OUT_DIR = ROOT / "my-shushu" / "data"

BASE_URL = "https://www.i54.co.kr"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}

REQUEST_DELAY = 1.0
PRICE_UNREADABLE_MIN = 5   # 가격(또는 옵션)을 못 읽은 상품이 이 수 이하면 비율과 상관없이 저장한다
REQUEST_TIMEOUT = (10, 30)  # (연결, 응답 대기) 초. 응답이 없으면 무한정 기다리지 않고 실패로 본다
RETRY_WAITS = [5, 15, 30, 60]  # 실패할 때마다 이만큼(초) 기다렸다가 다시 시도. 다 쓰면 오류로 중단


def load_env(path):
    env = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()
    return env


def login(session, member_id, member_passwd):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context()
        page = ctx.new_page()
        page.goto(f"{BASE_URL}/member/login.html")
        page.fill('input[name="member_id"]', member_id)
        page.fill('input[name="member_passwd"]', member_passwd)
        page.keyboard.press("Enter")
        try:
            page.wait_for_function("document.body.innerText.includes('로그아웃')", timeout=15000)
        except Exception:
            pass
        if "로그아웃" not in page.content():
            raise RuntimeError("로그인 실패: 아이디/비밀번호를 확인해주세요.")
        for c in ctx.cookies():
            session.cookies.set(c["name"], c["value"], domain=c.get("domain", "").lstrip("."))
        browser.close()


def with_page(url, page):
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    query["page"] = str(page)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def default_page(url):
    """주소에 적힌 page 값 (없으면 "1"). 숫자인지는 부르는 쪽에서 검사한다."""
    query = dict(parse_qsl(urlsplit(url).query))
    return query.get("page", "1")


def is_real_date(text):
    """YYYY-MM-DD 형식이고 실제로 있는 날짜인지. ("2026-13-99"는 형식만 맞고 날짜가 아니다)"""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return False
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return False
    return True


def fetch(session, url, **kwargs):
    """GET 요청. 잠깐의 장애(연결 끊김·시간 초과·서버 오류)는 기다렸다가 다시 시도한다.

    없는 페이지(404)처럼 다시 해도 결과가 같은 오류는 바로 올리고,
    재시도를 다 써도 실패하면 마지막 오류를 그대로 올린다.
    """
    for attempt in range(len(RETRY_WAITS) + 1):
        try:
            r = session.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT, **kwargs)
        except requests.RequestException as e:
            error, reason = e, type(e).__name__
        else:
            if r.status_code < 500 and r.status_code not in (408, 429):
                r.raise_for_status()
                return r
            reason = f"HTTP {r.status_code}"
            error = requests.HTTPError(f"{reason}: {r.url}", response=r)
        if attempt == len(RETRY_WAITS):
            raise error
        wait = RETRY_WAITS[attempt]
        print(f"  요청 실패 ({reason}) → {wait}초 뒤 다시 시도 ({attempt + 1}/{len(RETRY_WAITS)})")
        time.sleep(wait)


def collect_product_nos(session, url, start_page, end_page):
    """목록 페이지에서 page 범위만큼 product_no 목록을 수집."""
    product_nos = []
    for page in range(start_page, end_page + 1):
        html = fetch(session, with_page(url, page)).text
        items = re.findall(r'<li id="anchorBoxId_(\d+)".*?</li>', html, re.S)
        if not items:
            # 범위 안의 빈 페이지가 정말 끝인지, 다음 페이지를 한 번 더 받아 확인한다. 다음 페이지에 상품이 있으면
            # 이 페이지는 잠깐의 오류로 비어 온 것이다. 그대로 끝내면 뒤쪽 페이지 상품이 빠진 엑셀을 저장하고
            # 정상 종료해, run.sh 가 모르고 다음 단계로 넘어간다
            if page < end_page:
                time.sleep(REQUEST_DELAY)
                next_html = fetch(session, with_page(url, page + 1)).text
                if re.findall(r'<li id="anchorBoxId_(\d+)".*?</li>', next_html, re.S):
                    print(f"오류: page {page} 에는 상품이 없는데 page {page + 1} 에는 있습니다. 목록 페이지가 잠깐 비어 온 것으로 보입니다. "
                          "저장하지 않았습니다. 잠시 뒤 다시 실행하세요.")
                    sys.exit(1)
            print(f"  page {page}: 상품 없음 (중단)")
            break
        print(f"  page {page}: {len(items)}개")
        product_nos.extend(items)
        time.sleep(REQUEST_DELAY)
    return product_nos


def absolute_image_url(u):
    """상세 이미지 주소를 완전한 주소로 만든다.

    원본 사이트는 주소를 '//서버/경로'(https: 생략)나 '/web/upload/...'(서버 이름까지 생략)로도 적는다.
    뒤쪽은 원본 사이트 안에서만 열리는 표기라, 원본 사이트 주소를 붙여 줘야 다른 곳에서도 열린다.
    """
    if u.startswith("http"):
        return u
    if u.startswith("//"):
        return f"https:{u}"
    return urljoin(f"{BASE_URL}/product/detail.html", u)


# 상세 페이지에서 상품명을 읽지 못했다는 표시
UNREADABLE = "unreadable"
# 상품명을 읽지 못한 상품이 이만큼 연속으로 나오면 로그인이 풀렸거나 페이지 구조가 바뀐 것으로 보고 멈춘다
UNREADABLE_LIMIT = 10


def parse_detail(session, product_no):
    """상품 상세에서 정보를 수집. 브랜드는 상품명의 '브랜드.상품명' 표기에서 자동 추출.

    상품명에 '.'이 없으면(브랜드를 식별할 수 없으면) None을,
    상품명 자체를 읽지 못했으면(로그인이 풀렸거나 페이지 구조가 바뀐 경우) UNREADABLE 을 반환한다.
    """
    html = fetch(session, f"{BASE_URL}/product/detail.html", params={"product_no": product_no}).text

    m = re.search(r'<th scope="row"><span[^>]*>상품명</span></th>\s*<td><span[^>]*>(.*?)</span>', html, re.S)
    raw_name = m.group(1) if m else ""
    name = re.split(r"<br\s*/?>", raw_name)[0].strip()
    name = re.sub(r"<[^>]+>", "", name).strip()

    if not name:
        return UNREADABLE
    brand, sep, rest = name.partition(".")
    if not sep:
        return None
    brand = brand.strip()
    name = rest.strip()

    m = re.search(r'id="span_product_price_text">([\d,]+)원', html)
    sale_price = int(m.group(1).replace(",", "")) if m else 0

    # 사이트에 올리는 가격은 취소선이 그어진 정가다. 정가가 안 보이는 상품에 도매가(판매가)를 대신 넣으면
    # 사이트에 도매가로 올라가고, 변환 때 이미 있는 상품의 가격까지 도매가로 덮어쓴다.
    # 0으로 적어 두면 convert_excel.py 가 "가격을 읽지 못한 상품"으로 알리고 건너뛴다
    m = re.search(r'id="span_product_price_custom"><strike>([\d,]+)원', html)
    price_sale = int(m.group(1).replace(",", "")) if m else 0
    # 옵션 추가금은 "옵션 가격 - 판매가"로 구한다. 판매가를 못 읽으면 추가금이 옵션 가격 전체로 잡히므로,
    # 이 상품도 가격을 읽지 못한 것으로 적는다 (변환 때 건너뛴다)
    if not sale_price:
        price_sale = 0

    m = re.search(r'<meta property="og:image" content="([^"]+)"', html)
    thumbnail_url = m.group(1) if m else ""

    detail_images = re.findall(r'ec-data-src="([^"]+)"', html)
    detail_images = [absolute_image_url(u) for u in detail_images]
    detail_images = [u for u in detail_images if not re.search(r"(washingtip|kc)\.jpg", u, re.I)]

    m = re.search(r'<th scope="row"><span[^>]*>제조일자</span></th>\s*<td><span[^>]*>(.*?)</span>', html, re.S)
    mfg_date = re.sub(r"<[^>]+>", "", m.group(1)).strip()[:10] if m else ""

    colors, sizes = parse_options(html, sale_price)

    return {
        "brand": brand,
        "name": f"{brand}.{name}",
        "price_sale": price_sale,
        "thumbnail_url": thumbnail_url,
        "detail_images": detail_images,
        "colors": colors,
        "sizes": sizes,
        "mfg_date": mfg_date,
    }


def parse_options(html, price_sale):
    m = re.search(r"var option_stock_data = '(.*?)';", html, re.S)
    if not m:
        return [], []
    try:
        # 페이지 내 JS 문자열 리터럴 안에 JSON이 이중 escape되어 있음
        raw = m.group(1).replace('\\"', '"')
        raw = raw.encode("utf-8").decode("unicode_escape").encode("latin-1").decode("utf-8")
        data = json.loads(raw)
    except (json.JSONDecodeError, UnicodeError):
        return [], []

    dims = {}  # dim_name -> {value: add_price}
    for combo in data.values():
        names = combo.get("option_name_original") or []
        values = combo.get("option_value_orginal") or []
        add_price = (combo.get("option_price") or 0) - price_sale
        for dim_name, value in zip(names, values):
            bucket = dims.setdefault(dim_name, {})
            if value not in bucket:
                bucket[value] = add_price
            else:
                bucket[value] = min(bucket[value], add_price)

    colors = [{"name": clean_option_name(v), "add_price": p} for v, p in dims.get("색상", {}).items()]
    sizes = [{"name": clean_option_name(v), "add_price": p} for v, p in dims.get("사이즈", {}).items()]
    return colors, sizes


def clean_option_name(value):
    """옵션값에 포함된 '(+3000)' 같은 추가금 표기를 제거.
    부호 없이 숫자만 든 괄호('90(7)'의 '(7)')도 함께 지워진다. 이미 그렇게 저장된 상품이 많아(앙뜨제이 등),
    규칙을 바꾸면 그 상품들이 다른 상품으로 보여 한꺼번에 중복 추가되므로 그대로 둔다.

    옵션값 안의 쉼표는 가운뎃점으로 바꾼다. 엑셀에는 옵션값을 쉼표로 이어 적으므로, 쉼표가 든 값("1,2호")을 그대로 적으면
    변환 때 두 옵션으로 쪼개지고 추가금이 옆 옵션으로 밀린다."""
    value = re.sub(r"\(\s*[+-]\s*\d{1,3}(?:,\d{3})+\s*\)", "", value)   # 천 단위 쉼표가 든 추가금 표기 "(+2,000)"
    value = re.sub(r"\(\s*[+-]?\s*\d+\s*\)", "", value)
    return re.sub(r"\s*,\s*", "·", value).strip()


def write_xlsx(products, out_path):
    if out_path.exists():
        wb = openpyxl.load_workbook(out_path)
        ws = wb.active
        start_row = ws.max_row + 1
    else:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws["A1"] = "상품 기본정보"
        headers = {3: "상품명", 5: "판매가", 14: "옵션명", 15: "옵션값", 16: "옵션가",
                   23: "대표이미지", 25: "상세설명", 26: "브랜드", 28: "제조일자"}
        for col, label in headers.items():
            ws.cell(row=2, column=col, value=label)
        start_row = 3

    for i, p in enumerate(products):
        row = start_row + i

        opt_names, opt_vals, opt_prices = [], [], []
        if p["colors"]:
            opt_names.append("색상")
            opt_vals.append(",".join(c["name"] for c in p["colors"]))
            opt_prices.append(",".join(str(c["add_price"]) for c in p["colors"]))
        if p["sizes"]:
            opt_names.append("사이즈")
            opt_vals.append(",".join(s["name"] for s in p["sizes"]))
            opt_prices.append(",".join(str(s["add_price"]) for s in p["sizes"]))

        ws.cell(row=row, column=3, value=p["name"].split(".", 1)[-1])
        ws.cell(row=row, column=5, value=p["price_sale"])
        if opt_names:
            ws.cell(row=row, column=14, value="\n".join(opt_names))
            ws.cell(row=row, column=15, value="\n".join(opt_vals))
            ws.cell(row=row, column=16, value="\n".join(opt_prices))
        ws.cell(row=row, column=23, value=p["thumbnail_url"])
        ws.cell(row=row, column=25, value="".join(f"<img src='{u}'>" for u in p["detail_images"]))
        ws.cell(row=row, column=26, value=p["brand"])
        ws.cell(row=row, column=28, value=p["mfg_date"])

    wb.save(out_path)


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    url = sys.argv[1]
    args = sys.argv[2:]

    def fail(message):
        print(f"오류: {message}")
        sys.exit(1)

    if not url.startswith(("http://", "https://")):
        fail(f"첫 번째 값은 목록 페이지 주소여야 합니다: {url}")

    def pop_flag(name, default=None):
        if name in args:
            i = args.index(name)
            if i + 1 >= len(args):
                fail(f"{name} 다음에 값을 지정하세요.")
            val = args[i + 1]
            del args[i:i + 2]
            return val
        return default

    def pop_page(name, default):
        val = pop_flag(name, default)
        if not (str(val).isascii() and str(val).isdigit()) or int(val) < 1:
            fail(f"{name} 값은 1 이상의 숫자여야 합니다: {val}")
        return int(val)

    since = pop_flag("--since")
    if since is not None and not is_real_date(since):
        fail(f"--since 값은 YYYY-MM-DD 형식의 실제 날짜여야 합니다: {since}")
    if "--start-page" not in args and not (default_page(url).isascii() and default_page(url).isdigit() and int(default_page(url)) >= 1):
        fail(f"주소의 page 값은 1 이상의 숫자여야 합니다: {default_page(url)}")
    start_page = pop_page("--start-page", default_page(url))
    end_page = pop_page("--end-page", start_page)
    if end_page < start_page:
        fail(f"--end-page({end_page})가 --start-page({start_page})보다 앞입니다.")
    # 모르는 옵션(--endpage 등 오타)을 출력 파일명으로 받아들이면 엉뚱한 범위를 엉뚱한 파일에 수집한다
    unknown = [a for a in args if a.startswith("--")]
    if unknown:
        fail(f"알 수 없는 옵션입니다: {' '.join(unknown)}")
    if len(args) > 1:
        fail(f"출력 파일명은 하나만 지정하세요: {' '.join(args)}")
    out_name = args[0] if args else None
    # 출력 파일명은 data/ 아래 파일 이름의 앞부분이 된다. "/"가 있으면 다 수집한 뒤 저장에서 실패한다
    if out_name is not None and (not out_name.strip() or any(ch in out_name for ch in '/\\\0')):
        fail(f"출력 파일명에는 / 나 \\ 를 쓸 수 없습니다: {out_name}")

    env = load_env(ENV_PATH)
    session = requests.Session()
    login(session, env["I54_ID"], env["I54_PW"])
    print(f"로그인 성공. {url} 의 {start_page}~{end_page}페이지 수집 중...")

    product_nos = collect_product_nos(session, url, start_page, end_page)
    print(f"총 {len(product_nos)}개 상품 발견")
    if not product_nos:
        # 빈 엑셀을 저장하고 정상 종료하면 run.sh 가 "새 상품 없음"으로 알고 다음 단계로 넘어간다
        fail("목록에서 상품을 하나도 찾지 못했습니다. 로그인·주소·페이지 범위를 확인하세요. 저장하지 않았습니다.")

    CONSECUTIVE_OLD_LIMIT = 30

    products = []
    no_brand = 0
    no_price = 0
    no_options = 0
    unreadable = 0
    consecutive_unreadable = 0
    checked = 0
    consecutive_old = 0
    for i, pno in enumerate(product_nos, 1):
        p = parse_detail(session, pno)
        checked += 1
        if p == UNREADABLE:
            # "브랜드 식별 불가"로 뭉뚱그리면 로그인이 풀려 한 개도 못 읽은 날에도 정상 종료처럼 보인다
            unreadable += 1
            consecutive_unreadable += 1
            print(f"  [{i}/{len(product_nos)}] product_no={pno} - ⚠ 상품명을 읽지 못함 (제외)")
            if consecutive_unreadable >= UNREADABLE_LIMIT:
                fail(f"상품명을 읽지 못한 상품이 {UNREADABLE_LIMIT}개 연속으로 나왔습니다. 로그인이 풀렸거나 페이지 구조가 바뀐 것 같습니다. 저장하지 않았습니다.")
            time.sleep(REQUEST_DELAY)
            continue
        consecutive_unreadable = 0
        if p is None:
            no_brand += 1
            print(f"  [{i}/{len(product_nos)}] product_no={pno} - 상품명에 '.'이 없어 브랜드 식별 불가 (제외)")
            time.sleep(REQUEST_DELAY)
            continue
        if since and p["mfg_date"] and p["mfg_date"] < since:
            consecutive_old += 1
            print(f"  [{i}/{len(product_nos)}] {p['name']} - 제조일자 {p['mfg_date']} → {since} 이전 ({consecutive_old}/{CONSECUTIVE_OLD_LIMIT} 연속, 제외)")
            if consecutive_old >= CONSECUTIVE_OLD_LIMIT:
                print(f"  {since} 이전 상품이 {CONSECUTIVE_OLD_LIMIT}개 연속으로 나와 중단")
                break
            time.sleep(REQUEST_DELAY)
            continue
        consecutive_old = 0
        # 색상도 사이즈도 읽지 못한 상품은 적지 않는다. 원본의 모든 상품에는 옵션이 있으므로, 비어 있으면 읽지 못한 것이다
        # (옵션 데이터가 빠졌거나 형식이 바뀐 페이지). 그대로 적으면 변환이 "옵션 없는 다른 상품"으로 보고, 이미 있는
        # 상품 옆에 색상·사이즈를 고를 수 없는 같은 이름의 상품을 하나 더 올린다
        if not p["colors"] and not p["sizes"]:
            no_options += 1
            print(f"  [{i}/{len(product_nos)}] {p['name']} - ⚠ 옵션(색상·사이즈)을 읽지 못함 (제외)")
            time.sleep(REQUEST_DELAY)
            continue
        products.append(p)
        if p["price_sale"] > 0:
            print(f"  [{i}/{len(product_nos)}] {p['name']} - {p['price_sale']}원 (제조일자 {p['mfg_date']})")
        else:
            no_price += 1
            print(f"  [{i}/{len(product_nos)}] {p['name']} - ⚠ 가격을 읽지 못함 (제조일자 {p['mfg_date']})")
        time.sleep(REQUEST_DELAY)

    if no_brand:
        print(f"\n브랜드 식별 불가 상품 {no_brand}개 제외")
    if unreadable:
        print(f"\n⚠ 상품명을 읽지 못한 상품 {unreadable}개 제외")
        if unreadable * 2 > checked:
            fail(f"확인한 {checked}개 중 절반 넘게 상품명을 읽지 못했습니다. 로그인이 풀렸거나 페이지 구조가 바뀐 것 같습니다. 저장하지 않았습니다.")
    if no_options:
        print(f"\n⚠ 옵션(색상·사이즈)을 읽지 못한 상품 {no_options}개 제외")
        # 가격과 같은 기준: 몇 개 안 되면 그 상품만 빼고 저장하고, 여러 개면 로그인·구조 문제로 보고 멈춘다
        if no_options > PRICE_UNREADABLE_MIN and no_options * 2 > len(products) + no_options:
            fail(f"수집한 {len(products) + no_options}개 중 절반 넘게 옵션(색상·사이즈)을 읽지 못했습니다. 페이지 구조가 바뀐 것 같습니다. 저장하지 않았습니다.")
    if no_price:
        print(f"\n⚠ 가격을 읽지 못한 상품 {no_price}개 (가격 0원으로 기록 → 변환 때 건너뜁니다)")
        # 몇 개 안 되는 날(--since 로 걸러 새 상품이 한두 개뿐인 날)에 한 개만 못 읽어도 "절반 넘게"가 된다.
        # 그 정도는 저장하고(변환 때 건너뛰며 알린다), 여러 개를 못 읽었을 때만 로그인·구조 문제로 본다
        if no_price > PRICE_UNREADABLE_MIN and no_price * 2 > len(products):
            fail(f"수집한 {len(products)}개 중 절반 넘게 가격을 읽지 못했습니다. 로그인이 풀렸거나 페이지 구조가 바뀐 것 같습니다. 저장하지 않았습니다.")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUT_DIR / f"{out_name or 'page_crawl'}_{date.today().isoformat()}.xlsx"
    write_xlsx(list(reversed(products)), out_path)
    print(f"\n완료: {out_path} 에 {len(products)}개 상품 저장")


if __name__ == "__main__":
    main()
