// 브랜드명으로 쓸 수 있는 값인지. 브랜드명은 곧 데이터 파일 이름이라 경로 글자("/", "\\")나 ".", ".."일 수 없다.
// 주소에 "태그/../실제브랜드"처럼 적으면 서버가 "/../"를 풀어 실제 브랜드 데이터를 내주므로, 화면에는 진짜 상품이 뜨면서
// 주소에 적힌 태그가 브랜드명으로 쓰이게 된다 (convert_excel.py의 is_safe_brand와 같은 규칙)
export function isBrandId(id) {
  // "A.full" 의 목록 파일(A.full.json)은 "A" 의 상세 파일과 이름이 같아, A 의 상품이 "A.full" 이라는 이름으로 뜬다
  return typeof id === 'string' && id !== '' && id !== '.' && id !== '..' && !/[\/\\\u0000]/.test(id) && !/\.full$/i.test(id)
}

// 주소(해시)나 데이터에서 온 글자를 HTML 안에 끼워 넣을 때 쓴다.
// 그대로 넣으면 `#/brand/<img onerror=...>` 같은 링크 하나로 사이트 안에서 스크립트가 실행된다
export function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]))
}
