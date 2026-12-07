// 상품의 색상·사이즈 옵션: 선택 칩, 장바구니에 적는 표기, 장바구니 줄 만들기.
// 상세 페이지(담기)와 장바구니의 옵션 변경 창이 같은 규칙을 쓰도록 여기 한곳에 둔다
import { relabelCartSizes } from './cart.js'
import { escapeHtml } from './escape.js'

function addPriceBadge(option) {
  return option.add_price > 0
    ? `<span class="option-chip__badge">+${Math.round(option.add_price * 1.6).toLocaleString()}원</span>`
    : ''
}

export function colorTagsHTML(colors) {
  if (!colors || !colors.length) return ''
  const tags = colors
    .map(c => `<button class="product-detail__color-tag" data-color="${escapeHtml(c.name)}" data-add-price="${Number(c.add_price) || 0}"><span class="option-chip__name">${escapeHtml(c.name)}</span>${addPriceBadge(c)}</button>`)
    .join('')
  return `
    <div class="product-detail__option-block product-detail__colors-section">
      <div class="product-detail__option-label"><span>색상</span></div>
      <div class="product-detail__option-chips">${tags}</div>
    </div>`
}

// 장바구니·주문서에 적는 사이즈 표기. 보통은 사이즈 이름 그대로다.
// 한 상품에 같은 이름의 사이즈가 추가금만 다르게 두 번 있으면(예: "5"와 "5 +4,800원") 이름만으로는
// 장바구니에서 한 줄로 합쳐져 가격이 틀어지므로, 추가금이 붙은 쪽에 "5 (+4,800원)"처럼 금액을 붙여 구분한다.
// (validate_price.py의 size_options와 같은 규칙)
export function cartSizeLabel(s, sizes) {
  const duplicated = sizes.filter(o => o.name === s.name).length > 1
  if (!duplicated || !(s.add_price > 0)) return s.name
  return `${s.name} (+${Math.round(s.add_price * 1.6).toLocaleString('ko-KR')}원)`
}

export function sizeTagsHTML(sizes) {
  if (!sizes || !sizes.length) return ''
  const tags = sizes
    .map(s => {
      const extraClass = s.add_price > 0 ? ' product-detail__size-tag--extra' : ''
      return `<button class="product-detail__size-tag${extraClass}" data-size="${escapeHtml(cartSizeLabel(s, sizes))}" data-add-price="${Number(s.add_price) || 0}"><span class="option-chip__name">${escapeHtml(s.name)}</span>${addPriceBadge(s)}</button>`
    })
    .join('')
  return `
    <div class="product-detail__option-block">
      <div class="product-detail__option-label"><span>사이즈</span></div>
      <div class="product-detail__option-chips">${tags}</div>
    </div>`
}

// cartSizeLabel이 생기기 전에 담아 둔 장바구니 줄의 사이즈 표기를 바로잡는 함수를 돌려준다.
// 그때는 추가금이 붙은 "5"도 그냥 "5"로 적혀 있어, 이제 추가금 없는 "5"를 담으면 그 줄에 합쳐진다.
// 담긴 줄의 추가금으로 어느 "5"였는지 가려 표기를 돌려준다(가릴 수 없으면 null).
// 담긴 색상이 데이터에서 사라졌으면 가리지 않는다 — 색상 추가금을 모르는 채로 빼면, 색상에 붙어 있던 추가금이
// 사이즈 것으로 계산돼 추가금 없는 "5"를 추가금 붙은 "5"로 고쳐 적는다.
// 같은 이름 사이즈가 없는 보통 상품은 고칠 것이 없으므로 함수 대신 null
export function legacySizeFix(product) {
  const sizes = product.sizes || []
  if (new Set(sizes.map(s => s.name)).size === sizes.length) return null
  const colors = product.colors || []
  return item => {
    const color = colors.find(c => c.name === item.selectedColor)
    if (!color && item.selectedColor) return null
    const sizeAdd = (item.addPrice || 0) - ((color && color.add_price) || 0)
    const match = sizes.find(s => s.name === item.size && (s.add_price || 0) === sizeAdd)
    return match ? cartSizeLabel(match, sizes) : null
  }
}

export function relabelLegacyCartSizes(product) {
  const fix = legacySizeFix(product)
  if (fix) relabelCartSizes(String(product.id), fix)
}

// 장바구니에 담는 한 줄. color·size 는 칩에 적힌 값(색상 이름, cartSizeLabel 표기), addPrice 는 둘의 추가금 합(원본값)
export function toCartItem(product, brandId, { color, size, addPrice, quantity }) {
  return {
    id: String(product.id),
    brand: brandId,
    name: product.name.replace('.', ' '),
    selectedColor: color || '',
    size: size || 'FREE',
    addPrice,
    basePrice: product.price_sale,
    quantity,
    thumbnail_url: product.thumbnail_url || '',
  }
}
