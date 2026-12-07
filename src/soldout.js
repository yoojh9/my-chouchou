// 품절 상품 ID 목록(data/soldout.json)을 읽는다.
// 손으로 고치는 파일이라 쉼표 하나만 잘못 남아도 읽지 못한다. 그때 같이 받은 상품 데이터까지 버리면
// 모든 브랜드 목록과 상세가 "불러오지 못했습니다"가 되므로, 읽지 못하면 빈 목록(품절 표시 없음)을 돌려준다.
// ok 는 파일을 제대로 읽었는지다 (파일이 아예 없으면 품절 상품이 없는 것으로 보고 true).
// fresh: 브라우저에 남아 있는 사본을 쓰지 않고 서버에서 새로 받는다 (관리자 화면용. 방금 올린 품절이 빠진
// 옛 목록으로 시작하면, 거기서 내보낸 파일이 그 품절을 지운다)
export async function loadSoldoutIds({ fresh = false } = {}) {
  try {
    const res = await fetch('data/soldout.json', fresh ? { cache: 'no-store' } : undefined)
    if (res.status === 404) return { ids: new Set(), ok: true }
    const list = res.ok ? await res.json() : null
    if (!Array.isArray(list)) return { ids: new Set(), ok: false }
    return { ids: new Set(list.map(String)), ok: true }
  } catch {
    return { ids: new Set(), ok: false }
  }
}
