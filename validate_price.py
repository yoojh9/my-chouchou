#!/usr/bin/env python3
"""
사용법:
  order.md 파일 검증 (기본):
    python3 validate_price.py

  다른 md 파일 지정:
    python3 validate_price.py other.md
"""

import json
import glob
import sys
import re

DATA_DIR = 'public/data/i54/brands'
DEFAULT_ORDER_FILE = 'order.md'


def load_products():
    products = []
    for path in glob.glob(f'{DATA_DIR}/*.json'):
        if path.endswith('.full.json'):  # 상세용 파일 (브랜드명에 'full'이 들어간 목록 파일은 건너뛰지 않는다)
            continue
        with open(path, encoding='utf-8') as f:
            products.extend(json.load(f))
    return products


# 칸 구분은 공백이 붙은 "/" 다 (주문서가 " / "로 만든다). 상품명 안의 "/"(예: 스커트[버건디/네이비])는 나누지 않는다.
# 공백 없이 "상품/색상/사이즈"로 적은 줄은 구분할 방법이 없어 "/"마다 나눈다. (src/pages/order.js의 parseLine과 같은 규칙)
SPACED_SLASH = re.compile(r'\s+/\s*|\s*/\s+')


def parse_line(line):
    raw_parts = SPACED_SLASH.split(line) if SPACED_SLASH.search(line) else line.split('/')
    parts = [p.strip() for p in raw_parts]

    # 색상 없음: 상품명 / 사이즈 / N개 / 가격
    # 색상 있음: 상품명 / 색상 / 사이즈 / N개 / 가격
    if len(parts) == 4:
        name_part, size, qty_str, price_str = parts
        color = ''
    elif len(parts) == 5:
        name_part, color, size, qty_str, price_str = parts
    else:
        raise ValueError(f'파싱 실패 (슬래시 개수 오류): {line}')

    qty = int(re.sub(r'[^0-9]', '', qty_str))
    price = int(re.sub(r'[^0-9]', '', price_str))

    return name_part.strip(), color.strip(), size.strip(), qty, price


def find_candidates(products, name_part):
    """이름이 같은 상품 전부. 같은 이름으로 옵션·가격이 다른 상품이 여럿 있을 수 있다."""
    # 장바구니는 '브랜드.상품명'의 첫 번째 점만 공백으로 바꾼다 (상품명 안의 점은 그대로)
    return [p for p in products if p['name'].replace('.', ' ', 1) == name_part]


def size_options(product):
    """장바구니·주문서에 적히는 사이즈 표기 → 추가금.
    같은 이름의 사이즈가 추가금만 다르게 여러 번 있는 상품은, 상세 화면(product.js의 cartSizeLabel)이
    추가금이 붙은 쪽을 "5 (+4,800원)"처럼 적는다. 여기서도 같은 규칙으로 표기를 만든다."""
    sizes = product.get('sizes') or []
    names = [s['name'] for s in sizes]
    options = {}
    for s in sizes:
        add = s.get('add_price', 0)
        label = s['name']
        if names.count(label) > 1 and add > 0:
            label = f"{label} (+{round(add * 1.6):,}원)"
        options.setdefault(label, add)
    return options


def missing_options(product, color, size):
    """주문 줄에 적힌 색상·사이즈 중 이 상품에 없는 것.
    색상이 안 적힌 줄과, 사이즈가 없는 상품(장바구니가 FREE로 적는다)은 따지지 않는다."""
    colors = [c['name'] for c in (product.get('colors') or [])]
    sizes = size_options(product)
    missing = []
    if color and color not in colors:
        missing.append(f"색상 '{color}'")
    if sizes and size not in sizes:
        missing.append(f"사이즈 '{size}'")
    return missing


def calc_price(product, color, size, qty):
    color_add = 0
    size_add = 0

    for c in (product.get('colors') or []):
        if c['name'] == color:
            color_add = c.get('add_price', 0)
            break

    size_add = size_options(product).get(size, 0)

    unit_price = product['price_sale'] + round((color_add + size_add) * 1.6)
    return unit_price * qty


def validate_line(line, products):
    line = line.strip()
    if not line or line.startswith('#') or '/' not in line:
        return None, None

    try:
        name_part, color, size, qty, price = parse_line(line)
    except ValueError as e:
        print(f'  오류: {e}')
        return None, None

    candidates = find_candidates(products, name_part)
    if not candidates:
        print(f'  ❌ 상품 없음: {name_part}')
        return None, None

    if qty < 1:
        print(f'  ❌ {name_part} → 수량 오류: {qty}개')
        return None, None

    # 적힌 색상·사이즈가 실제로 있는 상품만 가격을 비교한다 (없는 옵션은 추가금 0원으로 계산돼 통과해 버린다)
    matched = [p for p in candidates if not missing_options(p, color, size)]
    if not matched:
        missing = ', '.join(missing_options(candidates[0], color, size))
        same_name = f' (같은 이름 상품 {len(candidates)}개 모두 해당 없음)' if len(candidates) > 1 else ''
        print(f'  ❌ {name_part} → 옵션 없음: {missing}{same_name}')
        return None, None

    # 이름·옵션이 같은 상품이 여럿이면 그중 가격이 맞는 것이 있는지 본다
    expecteds = [calc_price(p, color, size, qty) for p in matched]
    expected = price if price in expecteds else expecteds[0]

    if expected == price:
        print(f'  ✅ {name_part} → {price:,}원 일치')
    else:
        diff = price - expected
        sign = '+' if diff > 0 else ''
        print(f'  ❌ {name_part} → 입력 {price:,}원 / 계산 {expected:,}원 (차이 {sign}{diff:,}원)')

    return price, expected


def main():
    target = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_ORDER_FILE

    try:
        with open(target, encoding='utf-8') as f:
            lines = f.readlines()
    except FileNotFoundError:
        print(f'파일 없음: {target}')
        sys.exit(1)

    products = load_products()
    total_input = 0
    total_expected = 0

    for line in lines:
        price, expected = validate_line(line, products)
        if price is not None:
            total_input += price
            total_expected += expected

    if total_input or total_expected:
        print()
        print(f'  입력 합계: {total_input:,}원')
        if total_input != total_expected:
            diff = total_input - total_expected
            sign = '+' if diff > 0 else ''
            print(f'  계산 합계: {total_expected:,}원 (차이 {sign}{diff:,}원)')


if __name__ == '__main__':
    main()
