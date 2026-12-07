#!/usr/bin/env python3
"""
썸네일이 깨진 상품을 찾아 자동 삭제합니다.

삭제 기준 (기본: --mode all):
  --mode all        썸네일 + 상세이미지 전부 깨진 경우만 삭제 (기본값)
  --mode thumbnail  썸네일만 깨져도 바로 삭제

"깨졌다"는 서버가 그 이미지는 없다(404/410)고 답했거나 주소 자체가 잘못된 경우만 뜻합니다.
인터넷 끊김·시간 초과·서버 오류(5xx)·차단(403)처럼 확인하지 못한 경우는 깨진 것으로 보지 않고,
그런 이미지가 하나라도 있는 상품은 지우지 않습니다 (다음 실행 때 다시 검사).

사용법:
  python3 check_broken_thumbnails.py
  python3 check_broken_thumbnails.py --mode thumbnail
  python3 check_broken_thumbnails.py --workers 20   # 동시 요청 수 조정 (기본 10)
  python3 check_broken_thumbnails.py --dry-run      # 삭제 없이 결과만 출력
  python3 check_broken_thumbnails.py --force        # 지울 상품이 너무 많아 멈췄을 때, 그래도 지우기

지울 상품이 전체의 10%를 넘거나, 어느 한 이미지 서버의 썸네일이 절반 넘게 "없음"으로 확인되면
(각각 20개 이하는 제외) 아무것도 지우지 않고 멈춥니다.
이미지 서버가 잠깐 전부 "없음(404)"으로 답하는 장애일 수 있기 때문입니다.
"""

import json
import glob
import sys
import urllib.request
import urllib.error
from collections import Counter
from urllib.parse import urlsplit
from concurrent.futures import ThreadPoolExecutor, as_completed

from convert_excel import rebuild_indexes, clean_soldout, write_json

DATA_DIR = 'public/data/i54/brands'
DEFAULT_WORKERS = 10
TIMEOUT = 10

# 이미지 한 장의 검사 결과
OK = 'ok'            # 이미지가 정상으로 열림
GONE = 'gone'        # 서버가 없다고 답함(또는 주소가 잘못됨) → 삭제 판단에 쓰는 유일한 근거
UNKNOWN = 'unknown'  # 확인하지 못함(네트워크 장애 등) → 삭제하지 않음
GONE_STATUS = (404, 410)

# 한 번에 이보다 많이 지워지게 되면 멈춘다 (--force 로 넘긴다): 전체의 10% 초과이면서 20개 초과
MASS_DELETE_RATIO = 0.1
MASS_DELETE_MIN = 20
# 이미지 서버 한 곳만 장애여도 멈춘다: 그 서버의 썸네일 중 "없음"으로 확인된 것이 절반 초과이면서 20개 초과.
# 전체 비율만 보면, 상품이 전체의 10%가 안 되는 서버는 통째로 "없음"이라고 답해도 걸리지 않는다
HOST_DELETE_RATIO = 0.5


def thumbnail_host(product):
    """썸네일이 있는 서버 이름(소문자, 포트 제외). 주소가 없거나 서버를 알 수 없는 주소면 None."""
    try:
        return urlsplit(product.get('thumbnail_url') or '').hostname or None
    except ValueError:  # 'https://[bad/x.jpg' 처럼 주소로 읽을 수 없는 값
        return None


def mass_delete_reasons(to_delete, all_products, gone_thumbnails=None):
    """지울 상품이 서버 장애를 의심할 만큼 많으면 그 이유(문장 목록)를 돌려준다. 괜찮으면 빈 목록.

    서버별로는 "지울 상품 수"가 아니라 "썸네일이 없음으로 확인된 상품 수"(gone_thumbnails)를 센다.
    기본 모드는 상세 이미지까지 전부 없어야 지우므로, 썸네일 서버가 통째로 장애여도 지울 상품은 몇 개뿐일 수 있다
    (상세 이미지가 같은 서버에 있는 상품만). 지울 수로 세면 그 몇 개가 장애 때문에 지워진다.
    주소가 없거나 서버를 알 수 없는 썸네일은 서버 장애와 무관하므로 서버별 검사에서 뺀다.
    """
    if gone_thumbnails is None:
        gone_thumbnails = to_delete
    reasons = []
    total = len(all_products)
    if len(to_delete) > MASS_DELETE_MIN and len(to_delete) > total * MASS_DELETE_RATIO:
        reasons.append(f'지울 상품이 전체 {total}개 중 {len(to_delete)}개({len(to_delete) * 100 // total}%)')
    host_total = Counter(thumbnail_host(p) for p in all_products)
    host_gone = Counter(thumbnail_host(p) for p in gone_thumbnails)
    for host, gone in sorted(host_gone.items(), key=lambda item: -item[1]):
        if host is not None and gone > MASS_DELETE_MIN and gone > host_total[host] * HOST_DELETE_RATIO:
            reasons.append(f'{host} 서버의 썸네일 {host_total[host]}개 중 {gone}개({gone * 100 // host_total[host]}%)가 "없음"')
    return reasons


def pair_with_full(products, full_products):
    """목록용 상품마다 짝이 되는 상세용 상품을 찾아 {id(목록 상품): 상세 상품}으로 돌려준다.

    ID만으로 짝지으면, 같은 ID가 두 상품에 붙어 있을 때(같은 날 엑셀을 다시 만들어 변환한 경우 등)
    남의 이미지로 검사하거나 멀쩡한 상품의 상세 데이터를 같이 지우게 된다. ID와 이름이 모두 같은 것끼리,
    같은 것이 여럿이면 적힌 순서대로 짝짓는다.
    """
    pool = {}
    for f in full_products:
        pool.setdefault((f.get('id'), f.get('name')), []).append(f)
    pairs = {}
    for p in products:
        candidates = pool.get((p.get('id'), p.get('name')))
        if candidates:
            pairs[id(p)] = candidates.pop(0)
    return pairs


def load_all_products():
    """브랜드별 목록용·상세용 상품과 파일 경로를 함께 반환"""
    brand_data = {}  # brand_name -> {path, full_path, products, full_products, full_of}
    for path in sorted(glob.glob(f'{DATA_DIR}/*.json')):
        if path.endswith('.full.json'):
            continue
        full_path = path[:-len('.json')] + '.full.json'
        with open(path, encoding='utf-8') as f:
            products = json.load(f)
        try:
            with open(full_path, encoding='utf-8') as f:
                full_products = json.load(f)
            has_full = True
        except FileNotFoundError:
            full_products = []
            has_full = False  # 분리 저장 이전 형식의 브랜드: 상세용 파일이 없다

        brand_name = products[0]['brand'] if products else path
        brand_data[brand_name] = {
            'path': path,
            'full_path': full_path,
            'has_full': has_full,
            'had_products': bool(products),
            'products': products,
            'full_products': full_products,
            'full_of': pair_with_full(products, full_products),
        }
    return brand_data


def check_url(url):
    """이미지 주소 하나를 검사해 (상태, 확인 못 한 이유)를 돌려준다. 이유는 UNKNOWN일 때만 채운다."""
    if not url:
        return GONE, ''
    try:
        has_host = bool(urlsplit(url).netloc)
    except ValueError:
        has_host = False
    if not has_host:
        return GONE, ''  # 'https:/web/...'처럼 서버 이름이 빠진 주소는 어디서도 열리지 않는다
    try:
        req = urllib.request.Request(url, method='HEAD')
        req.add_header('User-Agent', 'Mozilla/5.0')
        with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
            content_type = res.headers.get('Content-Type', '')
            if res.status == 200 and 'image' in content_type:
                return OK, ''
            # 점검 안내·차단 페이지일 수 있으므로 없는 이미지로 단정하지 않는다
            return UNKNOWN, f'이미지가 아닌 응답 (HTTP {res.status})'
    except urllib.error.HTTPError as e:
        if e.code in GONE_STATUS:
            return GONE, ''
        return UNKNOWN, f'HTTP {e.code}'
    except Exception as e:
        reason = getattr(e, 'reason', e)
        if isinstance(reason, TimeoutError) or 'timed out' in str(reason):
            return UNKNOWN, '시간 초과'
        return UNKNOWN, f'연결 실패 ({type(reason).__name__})'


def check_thumbnail(product):
    status, reason = check_url(product.get('thumbnail_url', ''))
    return product, status, reason


def check_all_images(product, full):
    """썸네일 + 모든 상세이미지가 없다고 확인될 때만 GONE. full 은 이 상품의 상세용 데이터(없으면 None).
    하나라도 살아 있으면 OK, 하나라도 확인하지 못했으면 UNKNOWN (둘 다 삭제하지 않는다)."""
    # 상세용 파일이 없는 옛 형식 브랜드는 목록 파일의 상품이 상세 이미지까지 갖고 있다
    full = full or product
    urls = [product.get('thumbnail_url', '')] + list(full.get('detail_images') or [])
    for url in urls:
        status, reason = check_url(url)
        if status != GONE:
            return status, reason
    return GONE, ''


def print_unknown(unknown):
    """확인하지 못해 삭제에서 뺀 상품을 이유별로 알린다. unknown: [(상품, 이유)]"""
    if not unknown:
        return
    print(f'\n⚠️  이미지를 확인하지 못한 상품 {len(unknown)}개 — 삭제하지 않고 그대로 둡니다 (다음 실행 때 다시 검사)')
    for reason, count in Counter(r for _, r in unknown).most_common():
        print(f'    {reason}: {count}개')
    if len(unknown) <= 20:
        for p, _ in sorted(unknown, key=lambda x: (x[0]['brand'], x[0]['name'])):
            print(f"    [{p['brand']}] {p['name']}  (ID: {p['id']})")


def save_json(path, data):
    write_json(path, data)  # convert_excel.py 와 같은 방식(같은 들여쓰기, 임시 파일에 쓴 뒤 바꿔치기)


def parse_args(argv):
    """(mode, workers, dry_run, force). 모르는 옵션은 오류로 멈춘다:
    못 본 척 넘기면 --dryrun 같은 오타가 실제 삭제로 실행된다."""
    def fail(message):
        print(f'오류: {message}')
        sys.exit(1)

    mode, workers, dry_run, force = 'all', DEFAULT_WORKERS, False, False
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == '--dry-run':
            dry_run = True
        elif arg == '--force':
            force = True
        elif arg in ('--mode', '--workers'):
            i += 1
            if i >= len(argv):
                fail(f'{arg} 다음에 값을 지정하세요.')
            if arg == '--mode':
                mode = argv[i]
                if mode not in ('all', 'thumbnail'):
                    fail('--mode 값은 all 또는 thumbnail 이어야 합니다.')
            else:
                if not argv[i].isdigit() or int(argv[i]) < 1:
                    fail('--workers 값은 1 이상의 숫자여야 합니다.')
                workers = int(argv[i])
        else:
            fail(f'알 수 없는 옵션입니다: {arg} (사용할 수 있는 옵션: --mode all|thumbnail, --workers N, --dry-run, --force)')
        i += 1
    return mode, workers, dry_run, force


def main():
    mode, workers, dry_run, force = parse_args(sys.argv[1:])

    mode_desc = '썸네일만 깨져도 삭제' if mode == 'thumbnail' else '썸네일 + 상세이미지 전부 깨진 경우만 삭제'
    if dry_run:
        print(f'[dry-run 모드: 실제 삭제 없이 결과만 출력 / {mode_desc}]\n')
    else:
        print(f'[삭제 기준: {mode_desc}]\n')

    brand_data = load_all_products()
    all_products = [(brand, p) for brand, bd in brand_data.items() for p in bd['products']]
    total = len(all_products)
    print(f'총 {total}개 상품 썸네일 검사 중... (동시 요청 {workers}개)')

    # 1단계: 썸네일 검사
    broken_thumbnail = []
    unknown = []  # 확인하지 못한 (상품, 이유) — 삭제 대상에서 뺀다
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(check_thumbnail, p): brand for brand, p in all_products}
        for future in as_completed(futures):
            product, status, reason = future.result()
            done += 1
            if status == GONE:
                broken_thumbnail.append(product)
            elif status == UNKNOWN:
                unknown.append((product, reason))
            print(f'\r  1단계 진행: {done}/{total}', end='', flush=True)
    print()

    if not broken_thumbnail:
        if unknown:
            print('\n깨진 것으로 확인된 썸네일 없음 — 삭제 없음')
            print_unknown(unknown)
        else:
            print('\n✅ 모든 썸네일 정상')
        return

    if mode == 'thumbnail':
        to_delete = broken_thumbnail
    else:
        print(f'\n썸네일 깨진 상품 {len(broken_thumbnail)}개 → 상세이미지 추가 검사 중...')

        # 2단계: 상세이미지까지 검사
        to_delete = []
        done = 0
        full_of = {}
        for bd in brand_data.values():
            full_of.update(bd['full_of'])

        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {
                executor.submit(check_all_images, p, full_of.get(id(p))): p
                for p in broken_thumbnail
            }
            for future in as_completed(futures):
                product = futures[future]
                done += 1
                status, reason = future.result()
                if status == GONE:
                    to_delete.append(product)
                elif status == UNKNOWN:
                    unknown.append((product, reason))
                print(f'\r  2단계 진행: {done}/{len(broken_thumbnail)}', end='', flush=True)
        print()

        if not to_delete:
            print('\n✅ 이미지가 전부 깨진 것으로 확인된 상품 없음 — 삭제 없음')
            print_unknown(unknown)
            return

    deleted = {id(p) for p in to_delete}
    to_delete.sort(key=lambda p: (p['brand'], p['name']))

    what = '썸네일이 깨진 상품' if mode == 'thumbnail' else '전체 이미지 깨진 상품'
    print(f'\n{"[dry-run] " if dry_run else ""}🗑️  {what} {len(to_delete)}개 {"(삭제 예정)" if dry_run else "삭제"}:\n')
    for p in to_delete:
        print(f"  [{p['brand']}] {p['name']}  (ID: {p['id']})")

    print_unknown(unknown)

    reasons = mass_delete_reasons(to_delete, [p for _, p in all_products], broken_thumbnail)
    if reasons and not force:
        # 이미지 서버가 잠깐 전부 "없음"으로 답해도 여기까지 온다. 그대로 지우면 멀쩡한 상품이 한꺼번에 사라진다
        print('\n⚠️  "없음"으로 나온 이미지가 너무 많습니다. 이미지 서버 장애일 수 있어 아무것도 지우지 않았습니다.')
        for reason in reasons:
            print(f'    - {reason}')
        print('    잠시 뒤 다시 실행해 보고, 정말 지워야 하면 --force 를 붙이세요.')
        if dry_run:
            return
        sys.exit(1)

    if dry_run:
        return

    # 3단계: 브랜드별 .json / .full.json 삭제
    try:
        for brand, bd in brand_data.items():
            original_count = len(bd['products'])
            deleted_full = {id(bd['full_of'][id(p)]) for p in bd['products'] if id(p) in deleted and id(p) in bd['full_of']}
            bd['products'] = [p for p in bd['products'] if id(p) not in deleted]
            bd['full_products'] = [f for f in bd['full_products'] if id(f) not in deleted_full]

            if len(bd['products']) != original_count:
                # 상세용을 먼저, 목록 파일을 마지막에 쓴다. 이 스크립트는 목록 파일을 보고 검사하므로, 두 파일 사이에서 멈춰도
                # 다시 실행하면 그 상품을 다시 찾아 마저 지운다 (목록부터 쓰면 상세용에만 남아, 다음 변환 때 목록으로 되돌아온다)
                if bd['has_full']:
                    # 상세용 파일이 없던 브랜드에 빈 상세용 파일을 만들면, 그 뒤 변환이 빈 파일을 기준으로 삼아 남은 상품이 사라진다
                    save_json(bd['full_path'], bd['full_products'])
                save_json(bd['path'], bd['products'])
                print(f"  저장: {bd['path']} ({original_count} → {len(bd['products'])}개)")

        for brand, bd in brand_data.items():
            if not bd['products'] and bd['had_products']:
                print(f"  브랜드 삭제: {brand} (상품 0개)")
    finally:
        # 4·5단계: brands.json·search_index.json 갱신. 변환과 같은 함수로 다시 만든다
        # (여기서 따로 만들면 실행 순서에 따라 홈의 브랜드 미리보기 사진이 바뀐다).
        # 중간에 멈춰도(Ctrl-C) 만든다: 다시 실행하면 "깨진 썸네일 없음"으로 끝나 색인을 만들 기회가 없다
        rebuild_indexes()

    # 6단계: soldout.json 정리
    # 지운 상품의 ID만 품절 목록에서 뺀다. 같은 ID를 쓰는 다른 상품이 남아 있으면 그대로 둔다.
    # 변환 스크립트와 같은 함수를 쓴다 (파일을 읽지 못해도 멈추지 않고 알린다)
    remaining_ids = {p['id'] for bd in brand_data.values() for p in bd['products']}
    clean_soldout({p['id'] for p in to_delete}, remaining_ids)

    print(f'\n완료: {len(to_delete)}개 상품 삭제됨')


if __name__ == '__main__':
    main()
