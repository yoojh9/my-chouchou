// 장바구니의 "옵션 변경" 창. 장바구니를 떠나지 않고 화면 아래에서 올라와, 담긴 한 줄의 색상·사이즈를 바꾼다.
// 수량은 장바구니 줄에서 바꾸므로 여기서는 다루지 않는다
import { getCart, relabelCartSizes, replaceCartItem, itemPrice } from './cart.js'
import { escapeHtml } from './escape.js'
import { openOverlay, closeOverlay } from './overlay.js'
import { colorTagsHTML, sizeTagsHTML, legacySizeFix, toCartItem } from './productOptions.js'

// "옵션 변경"을 두 번 연달아 누르면 둘째 탭이 방금 뜬 창에 닿아 창이 바로 닫히거나 옵션이 눌린다.
// 방금 열었으면 창 안의 탭을 잠깐 무시한다. 시각은 탭이 일어난 때(e.timeStamp)로 잰다
const OPEN_TAP_GUARD_MS = 350

// 반대로 "변경하기"나 창 바깥을 두 번 연달아 누르면, 둘째 탭이 창이 사라진 자리에 있던 것에 닿는다
// (장바구니의 삭제·수량·주문서 버튼, 머리글의 뒤로가기·로고, 플로팅 장바구니 버튼).
// 창을 탭으로 닫은 직후의 탭은 어디에 닿든 맨 앞(window)에서 삼킨다. document 에 걸면 main.js 의 뒤로가기 버튼
// 더블탭 보호가 먼저 받아, 삼킨 탭까지 "방금 누른 뒤로가기"로 세고 그 뒤에 제대로 누른 뒤로가기를 무시한다.
// 탭인지는 일어난 시각으로 가리고, 리스너는 처리가 밀려 늦게 오는 탭까지 받도록 넉넉히 둔 뒤 뗀다
const CLOSE_TAP_GUARD_MS = 350

function swallowTapsAfter(closedAt) {
  const swallow = e => {
    if ((e.timeStamp || performance.now()) - closedAt >= CLOSE_TAP_GUARD_MS) return
    e.stopImmediatePropagation()
    e.preventDefault()
  }
  window.addEventListener('click', swallow, true)
  setTimeout(() => window.removeEventListener('click', swallow, true), CLOSE_TAP_GUARD_MS * 3)
}

function formatPrice(n) {
  return Number(n).toLocaleString('ko-KR') + '원'
}

function findLine(cart, id, size, color) {
  return cart.find(c => c.id === id && c.size === size && c.selectedColor === color)
}

// 옵션은 목록용 파일에 다 들어 있다 (상세 이미지가 든 .full.json 은 받지 않아도 된다).
// 그 브랜드나 상품이 데이터에서 빠졌으면 null, 받지 못했으면 오류
async function loadProduct(brand, id) {
  const res = await fetch(`data/i54/brands/${encodeURIComponent(brand)}.json`)
  if (res.status === 404) return null
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  const products = await res.json()
  return products.find(p => String(p.id) === id) || null
}

// line: 바꿀 줄의 { id, size, color }
// tappedAt: 창을 연 탭의 시각
// onChange(changed): 장바구니 내용이 바뀌었을 때. "변경하기"로 바꿨으면 changed 는 바뀐 줄의 { id, size, color }
export async function openOptionSheet(line, { tappedAt, onChange }) {
  let item = findLine(getCart(), line.id, line.size, line.color)
  if (!item) {
    onChange()
    return
  }

  const sheet = document.createElement('div')
  sheet.className = 'option-sheet'
  sheet.setAttribute('role', 'dialog')
  sheet.setAttribute('aria-modal', 'true')
  sheet.setAttribute('aria-label', '옵션 변경')
  sheet.innerHTML = `
    <div class="option-sheet__panel" tabindex="-1">
      <div class="option-sheet__head">
        <span class="option-sheet__title">옵션 변경</span>
        <button class="option-sheet__close" aria-label="닫기">✕</button>
      </div>
      <div class="option-sheet__brand">${escapeHtml(item.brand)}</div>
      <div class="option-sheet__name">${escapeHtml(item.name.replace('(세일) ', ''))}</div>
      <div class="option-sheet__body">
        <div class="option-sheet__status">불러오는 중...</div>
      </div>
    </div>`
  const body = sheet.querySelector('.option-sheet__body')

  // 탭으로 닫을 때 (at: 그 탭의 시각)
  function close(at) {
    closeOverlay()
    swallowTapsAfter(at)
  }

  // 옵션을 받은 뒤 아래에서 채운다
  let onBodyClick = null

  // 창 안에서 누른 채 바깥으로 끌어다 놓아도 브라우저는 창 바깥을 누른 것으로 알려 준다(누른 곳과 뗀 곳의 공통 부모).
  // 누르기 시작한 곳도 바깥일 때만 바깥을 누른 것으로 본다
  let pressedOn = null
  sheet.addEventListener('pointerdown', e => { pressedOn = e.target })

  sheet.addEventListener('click', e => {
    const at = e.timeStamp || performance.now()
    if (at - tappedAt < OPEN_TAP_GUARD_MS) return
    // 창 바깥(어두운 부분)이나 닫기 버튼
    if ((e.target === sheet && pressedOn === sheet) || e.target.closest('.option-sheet__close')) {
      close(at)
      return
    }
    if (onBodyClick) onBodyClick(e, at)
  })

  openOverlay(sheet, { closeOnEscape: true })
  // 키보드 초점을 창 안으로 옮긴다. 밑에 깔린 "옵션 변경" 버튼에 남아 있으면 Enter 가 그 버튼을 다시 누른다
  sheet.querySelector('.option-sheet__panel').focus({ preventScroll: true })

  let product
  try {
    product = await loadProduct(item.brand, item.id)
  } catch {
    if (sheet.isConnected) body.innerHTML = `<div class="option-sheet__status">상품 정보를 불러오지 못했어요.<br>잠시 후 다시 시도해 주세요.</div>`
    return
  }
  // 받는 동안 창을 닫았으면 그만둔다
  if (!sheet.isConnected) return
  if (!product) {
    body.innerHTML = `<div class="option-sheet__status">지금은 판매하지 않는 상품이라<br>옵션을 바꿀 수 없어요.</div>`
    return
  }

  // 옛 표기로 담긴 사이즈("5 (+4,800원)"이어야 할 "5")는 먼저 바로잡는다. 그대로 두면 추가금 없는 "5"가
  // 선택된 것으로 보이고, 색상만 바꿔도 추가금이 빠진 값으로 바뀐다.
  // 이 줄만이 아니라 같은 상품의 다른 줄도 고친다 — 옛 표기인 줄이 남아 있으면 추가금 없는 "5"로 바꿀 때
  // 그 줄(실제로는 추가금 붙은 "5")과 같은 줄로 보고 합쳐, 추가금이 사라진다
  const fix = legacySizeFix(product)
  if (fix) {
    const fixedSize = fix(item)
    if (relabelCartSizes(item.id, fix)) onChange()
    if (fixedSize) line = { ...line, size: fixedSize }
  }
  // 받는 동안 다른 탭에서 수량이 바뀌었거나 줄이 지워졌을 수 있으므로 다시 읽는다
  const cart = getCart()
  item = findLine(cart, line.id, line.size, line.color)
  if (!item) {
    closeOverlay()
    onChange()
    return
  }
  // 같은 상품의 다른 줄: 바꾼 옵션이 이 가운데 하나와 같으면 수량이 합쳐진다
  const siblings = cart.filter(c => c !== item && c.id === item.id)

  const colors = product.colors || []
  const sizes = product.sizes || []

  body.innerHTML = `
    ${colorTagsHTML(colors)}
    ${sizeTagsHTML(sizes)}
    <div class="option-sheet__note" hidden></div>
    <div class="option-sheet__total">
      <span class="option-sheet__qty"></span>
      <span class="option-sheet__price"></span>
    </div>
    <button class="product-detail__cart-btn option-sheet__apply" disabled></button>`

  const colorTags = [...body.querySelectorAll('.product-detail__color-tag')]
  const sizeTags = [...body.querySelectorAll('.product-detail__size-tag')]
  const note = body.querySelector('.option-sheet__note')
  const applyBtn = body.querySelector('.option-sheet__apply')

  // 지금 담긴 옵션을 고른 채로 시작한다. 색상이 하나뿐이면 상세 페이지처럼 그것을 고른다.
  // 담긴 옵션이 데이터에서 사라졌으면 아무것도 고르지 않은 채로 둔다
  let colorTag = colors.length === 1 ? colorTags[0] : colorTags.find(b => b.dataset.color === item.selectedColor)
  let sizeTag = sizeTags.find(b => b.dataset.size === item.size)

  const addPriceOf = tag => (tag ? Number(tag.dataset.addPrice) || 0 : 0)

  // 담긴 사이즈가 같은 이름이 여럿인 이름 그대로("5")인데 담긴 추가금이 고른 옵션의 추가금과 다르면,
  // 어느 쪽 "5"였는지 알 수 없다 (옛 표기로 담긴 뒤 추가금이 바뀌어 legacySizeFix 가 가리지 못한 줄).
  // 추가금 없는 쪽을 골라 둔 채로 두면 색상만 바꿔도 추가금이 빠지므로, 사이즈를 비워 직접 고르게 한다.
  // 이때는 표기가 같은 사이즈를 골라도 바꿀 수 있다. 이름이 하나뿐인 사이즈("4")나 "5 (+4,800원)"은 표기만으로
  // 알 수 있으므로, 추가금이 달라졌어도(가격 변동) 고른 채로 둔다
  const sameNameSizes = sizes.filter(s => s.name === item.size).length > 1
  const unsureSize = sameNameSizes && !!sizeTag && addPriceOf(colorTag) + addPriceOf(sizeTag) !== item.addPrice
  if (unsureSize) sizeTag = undefined

  function selected() {
    return toCartItem(product, item.brand, {
      color: colorTag && colorTag.dataset.color,
      size: sizeTag && sizeTag.dataset.size,
      addPrice: addPriceOf(colorTag) + addPriceOf(sizeTag),
      quantity: item.quantity,
    })
  }

  function update() {
    colorTags.forEach(b => b.classList.toggle('is-selected', b === colorTag))
    sizeTags.forEach(b => b.classList.toggle('is-selected', b === sizeTag))

    const next = selected()
    const needColor = colors.length > 1 && !colorTag
    const needSize = sizes.length > 0 && !sizeTag
    const unchanged = !unsureSize && next.selectedColor === item.selectedColor && next.size === item.size
    const ready = !needColor && !needSize && !unchanged
    const sameLine = ready ? findLine(siblings, next.id, next.size, next.selectedColor) : null
    // 같은 옵션으로 담긴 줄이 같은 이름이 여럿인 사이즈 이름 그대로("5")인데 추가금이 고른 옵션과 다르면,
    // 그 줄은 어느 쪽 "5"인지 알 수 없는 옛 줄이다(위의 unsureSize 와 같은 경우). 합치면 그 줄의 추가금이
    // 사라질 수 있으므로 바꾸지 못하게 하고, 그 줄부터 고르게 안내한다
    const unsureMerge = !!sameLine && sizes.filter(s => s.name === sameLine.size).length > 1 && sameLine.addPrice !== next.addPrice
    const canApply = ready && !unsureMerge
    const merging = canApply ? sameLine : null

    applyBtn.disabled = !canApply
    if (needColor) applyBtn.textContent = '색상을 선택해주세요'
    else if (needSize) applyBtn.textContent = '사이즈를 선택해주세요'
    else if (unsureMerge) applyBtn.textContent = '이미 담긴 옵션이에요'
    else if (!unchanged) applyBtn.textContent = '변경하기'
    else applyBtn.textContent = colors.length > 1 || sizes.length > 1 ? '지금 담긴 옵션이에요' : '바꿀 수 있는 옵션이 없어요'

    // 아래 수량·가격은 "변경하기"를 누른 뒤 장바구니 줄에 보일 값이다. 바꿀 수 없는 상태면 지금 줄 그대로
    const shown = canApply ? next : item
    const quantity = item.quantity + (merging ? merging.quantity : 0)
    note.hidden = !merging && !unsureMerge
    if (merging) note.textContent = `이미 담긴 옵션이에요. 변경하면 수량이 합쳐져요 (${item.quantity}개 + ${merging.quantity}개)`
    else if (unsureMerge) note.textContent = '이 옵션으로 담긴 줄이 이미 있는데, 사이즈를 다시 확인해야 해요. 그 줄의 옵션 변경에서 사이즈를 먼저 골라 주세요.'
    else note.textContent = ''
    body.querySelector('.option-sheet__qty').textContent = `수량 ${quantity}개`
    body.querySelector('.option-sheet__price').textContent = formatPrice(itemPrice(shown) * quantity)
  }

  update()

  onBodyClick = (e, at) => {
    const color = e.target.closest('.product-detail__color-tag')
    const size = e.target.closest('.product-detail__size-tag')
    if (color || size) {
      if (color) colorTag = color
      else sizeTag = size
      update()
      return
    }

    if (e.target === applyBtn && !applyBtn.disabled) {
      const next = selected()
      replaceCartItem(item.id, item.size, item.selectedColor, next)
      close(at)
      onChange({ id: next.id, size: next.size, color: next.selectedColor })
    }
  }
}
