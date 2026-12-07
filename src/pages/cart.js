import { getCart, removeFromCart, updateCartItemQty, updateCartBadge, clearCart, getSource, itemPrice } from '../cart.js'
import { openOptionSheet } from '../optionSheet.js'
import { escapeHtml, isBrandId } from '../escape.js'
import { backOr } from '../overlay.js'

const BACK_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 18 9 12 15 6"></polyline></svg>`

const FORM_URL = 'https://docs.google.com/forms/d/e/1FAIpQLSeZizFGM2RLkzbSWi9j0Utn-QgwbI2DowSWwC9FMoHO4nRGlg/viewform'
const ENTRY_PRODUCTS = 'entry.212051867'

// 품절 상품 ID. 장바구니에 들어올 때마다 새로 받아 오고, 받기 전에는 직전 값을 쓴다
let soldoutIds = new Set()

function isSoldout(item) {
  return soldoutIds.has(String(item.id))
}

// 지금 화면에 그려진 품절 표시 상태 (담긴 순서대로 1/0). 품절 목록을 받은 뒤 다시 그릴지 판단하는 데 쓴다
let renderedSoldoutKey = ''

function soldoutKey(cart) {
  return cart.map(item => (isSoldout(item) ? 1 : 0)).join('')
}

function formatPrice(n) {
  return Number(n).toLocaleString('ko-KR') + '원'
}

function buildFormUrl(items) {
  const lines = items.map(item => {
    const price = itemPrice(item)
    const qty = item.quantity || 1
    const colorPart = item.selectedColor ? ` / ${item.selectedColor}` : ''
    return `${item.name}${colorPart} / ${item.size} / ${qty}개 / ${formatPrice(price * qty)}`
  })
  const source = getSource()
  if (source) lines.push(`from ${source}`)
  return `${FORM_URL}?usp=pp_url&${ENTRY_PRODUCTS}=${encodeURIComponent(lines.join('\n'))}`
}

function renderContent(app) {
  const cart = getCart()
  const content = document.getElementById('cart-content')
  renderedSoldoutKey = soldoutKey(cart)

  if (cart.length === 0) {
    content.innerHTML = `<div class="state-empty">장바구니가 비어 있어요</div>`
    return
  }

  const totalPrice = cart.reduce((sum, item) => sum + itemPrice(item) * (item.quantity || 1), 0)
  const totalQty = cart.reduce((sum, item) => sum + (item.quantity || 1), 0)

  const itemsHTML = cart.map(item => {
    const price = itemPrice(item)
    const qty = item.quantity || 1
    // 장바구니 값은 브라우저 저장소에서 온다. 화면에 넣기 전에 전부 글자로만 보이게 바꾼다
    const meta = escapeHtml([item.selectedColor, item.size].filter(Boolean).join(' / '))
    const color = escapeHtml(item.selectedColor || '')
    const id = escapeHtml(item.id)
    const size = escapeHtml(item.size)
    // 브랜드명일 수 없는 값이 저장돼 있으면 상세로 가는 링크를 걸지 않는다 (눌러도 홈으로 튕길 뿐이다)
    const href = isBrandId(item.brand) && item.id ? `#/product/${encodeURIComponent(item.brand)}/${encodeURIComponent(item.id)}` : ''
    const soldout = isSoldout(item)
    // 상세 페이지와 같이 품절이면 SALE 대신 품절을 보여준다
    const tag = soldout ? ' <span class="soldout-tag">품절</span>' : item.name.includes('(세일)') ? ' <span class="sale-tag">SALE</span>' : ''
    return `
      <div class="cart-item${soldout ? ' cart-item--soldout' : ''}"${href ? ` data-href="${escapeHtml(href)}"` : ''}>
        ${item.thumbnail_url ? `<img class="cart-item__thumb" src="${escapeHtml(item.thumbnail_url)}" alt="${escapeHtml(item.name)}" onerror="this.style.display='none'">` : ''}
        <div class="cart-item__info">
          <div class="cart-item__brand">${escapeHtml(item.brand)}</div>
          <div class="cart-item__name">${escapeHtml(item.name.replace('(세일) ', ''))}${tag}</div>
          ${meta || href ? `<div class="cart-item__options">
            <div class="cart-item__meta">${meta}</div>
            ${href ? `<button class="cart-item__edit" data-id="${id}" data-size="${size}" data-color="${color}">옵션 변경</button>` : ''}
          </div>` : ''}
          <div class="cart-item__bottom">
            <div class="qty-stepper qty-stepper--sm">
              <button class="qty-stepper__btn" data-id="${id}" data-size="${size}" data-color="${color}" data-delta="-1">−</button>
              <span class="qty-stepper__num">${qty}</span>
              <button class="qty-stepper__btn" data-id="${id}" data-size="${size}" data-color="${color}" data-delta="1">+</button>
            </div>
            <div class="cart-item__price">${formatPrice(price * qty)}</div>
          </div>
        </div>
        <button class="cart-item__remove" data-id="${id}" data-size="${size}" data-color="${color}" aria-label="삭제">✕</button>
      </div>`
  }).join('')

  content.innerHTML = `
    <div class="cart-list">${itemsHTML}</div>
    <div class="cart-summary">
      <span class="cart-summary__label">총 ${totalQty}개</span>
      <span class="cart-summary__total">${formatPrice(totalPrice)}</span>
    </div>
    <div class="cart-actions">
      <button class="cart-order-btn" id="order-btn">주문서 작성하기</button>
      <button class="cart-clear-btn" id="clear-btn">장바구니 비우기</button>
    </div>`
}

// 장바구니를 먼저 그린 뒤 품절 목록을 받아 와서, 담긴 상품의 품절 여부가 달라졌으면 다시 그린다.
// 품절 상품도 담기와 주문서 작성은 그대로 되고, 표시만 한다
async function refreshSoldout(app) {
  let ids
  try {
    const res = await fetch('data/soldout.json')
    ids = new Set((res.ok ? await res.json() : []).map(String))
  } catch {
    return
  }
  soldoutIds = ids
  // 받는 사이 장바구니를 나갔다 다시 들어왔을 수도 있으므로, 처음 그린 화면이 아니라
  // 지금 떠 있는 장바구니를 기준으로 표시가 달라져야 할 때만 다시 그린다
  if (document.getElementById('cart-content') && soldoutKey(getCart()) !== renderedSoldoutKey) renderContent(app)
}

function handleClick(app, onOpenProduct) {
  return e => {
    const editBtn = e.target.closest('.cart-item__edit')
    if (editBtn) {
      const { id, size, color } = editBtn.dataset
      openOptionSheet({ id, size, color }, {
        tappedAt: e.timeStamp || performance.now(),
        // 창이 장바구니를 바꿨을 때 (옵션 변경, 옛 사이즈 표기 정리, 다른 탭에서 지워진 줄)
        onChange: changed => {
          const content = document.getElementById('cart-content')
          if (!content) return
          updateCartBadge()
          renderContent(app)
          // 다시 그리면 눌렀던 "옵션 변경" 버튼이 사라져 키보드 초점이 페이지 맨 위로 돌아간다. 바뀐 줄의 버튼으로 옮긴다
          if (!changed) return
          const btn = [...content.querySelectorAll('.cart-item__edit')]
            .find(b => b.dataset.id === changed.id && b.dataset.size === changed.size && b.dataset.color === changed.color)
          if (btn) btn.focus({ preventScroll: true })
        },
      })
      return
    }

    const removeBtn = e.target.closest('.cart-item__remove')
    if (removeBtn) {
      removeFromCart(removeBtn.dataset.id, removeBtn.dataset.size, removeBtn.dataset.color)
      updateCartBadge()
      renderContent(app)
      return
    }

    const stepBtn = e.target.closest('.qty-stepper__btn[data-delta]')
    if (stepBtn) {
      const { id, size, color, delta } = stepBtn.dataset
      const cart = getCart()
      const item = cart.find(c => c.id === id && c.size === size && c.selectedColor === color)
      if (!item) return
      const newQty = (item.quantity || 1) + Number(delta)
      updateCartItemQty(id, size, color, newQty)
      updateCartBadge()
      renderContent(app)
      return
    }

    // 상품의 썸네일·브랜드·이름·옵션 글자를 누르면 상세 페이지로 이동.
    // 카드 여백과 수량·가격 줄은 수량 버튼·삭제 버튼을 누르려다 잘못 눌리기 쉬워 제외
    const link = e.target.closest('.cart-item__thumb, .cart-item__brand, .cart-item__name, .cart-item__meta')
    const cartItem = link && link.closest('.cart-item[data-href]')
    if (cartItem) {
      if (onOpenProduct) onOpenProduct(cartItem.dataset.href)
      else location.hash = cartItem.dataset.href
      return
    }

    if (e.target.id === 'order-btn') {
      const currentCart = getCart()
      if (currentCart.length === 0) return
      window.open(buildFormUrl(currentCart), '_blank')
      return
    }

    if (e.target.id === 'clear-btn') {
      if (!confirm('장바구니를 비울까요?')) return
      clearCart()
      updateCartBadge()
      renderContent(app)
    }
  }
}

export function renderCart(app, onOpenProduct) {
  app.innerHTML = `
    <div class="header">
      <button class="header__logo" aria-label="홈으로">마이슈슈</button>
      <div class="header__nav">
        <button class="header__back" id="back-btn" aria-label="뒤로가기">
          ${BACK_SVG}뒤로
        </button>
        <span class="header__title">장바구니</span>
      </div>
    </div>
    <div id="cart-content" style="padding-bottom:100px"></div>`

  document.getElementById('back-btn').addEventListener('click', () => {
    if (history.length > 1) {
      // 방문 기록이 있어도 이 칸이 맨 앞이면(장바구니 주소로 바로 들어온 탭 등) 뒤로 갈 곳이 없어 아무 일도 일어나지 않는다.
      // 그때는 홈으로 보낸다
      backOr('#/')
    } else {
      location.hash = '#/'
    }
  })

  document.getElementById('cart-content').addEventListener('click', handleClick(app, onOpenProduct))

  renderContent(app)
  refreshSoldout(app)
}
