import './style.css'
import { renderHome, resetHomeState } from './pages/home.js'
import { renderBrand } from './pages/brand.js'
import { renderProduct } from './pages/product.js'
import { renderCart } from './pages/cart.js'
import { renderAdmin } from './pages/admin.js'
import { renderOrder } from './pages/order.js'
import { updateCartBadge, saveSourceFromUrl, getSource } from './cart.js'
import { CAN_USE_HISTORY, backOr } from './overlay.js'
import { isBrandId } from './escape.js'

saveSourceFromUrl()

const app = document.getElementById('app')

// Floating cart button
const fab = document.createElement('div')
fab.className = 'cart-fab'
fab.innerHTML = `
  <button class="cart-fab__btn" id="cart-fab-btn" aria-label="장바구니">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <circle cx="9" cy="21" r="1"/><circle cx="20" cy="21" r="1"/>
      <path d="M1 1h4l2.68 13.39a2 2 0 0 0 2 1.61h9.72a2 2 0 0 0 2-1.61L23 6H6"/>
    </svg>
    <span class="cart-fab__count cart-fab__count--hidden" id="cart-count">0</span>
  </button>`
document.body.appendChild(fab)

document.getElementById('cart-fab-btn').addEventListener('click', () => {
  if (!getSource()) return
  location.hash = '#/cart'
})

updateCartBadge()

// 스크롤 위치는 화면을 그린 뒤 직접 맞춘다. 브라우저가 뒤로·앞으로가기 때 알아서 옮기게 두면
// 떠나는 화면의 위치를 적기도 전에 스크롤이 먼저 바뀌어, 엉뚱한 위치가 저장된다
if ('scrollRestoration' in history) history.scrollRestoration = 'manual'

let homeScrollY = 0
let restoreHomeScroll = false
const brandScrollY = {}
const brandShownCount = {}
let restoreBrandScroll = null
let currentBrandGetShown = null
// 장바구니에서 상품을 눌러 상세로 들어간 경우에만 상세의 뒤로가기를 장바구니로 돌린다
let cartItemClicked = false
let productFromCart = false
let cartScrollY = 0
let restoreCartScroll = false

function openProductFromCart(href) {
  cartItemClicked = true
  const before = location.href
  const scrollY = window.scrollY
  location.hash = href
  // 이 상세가 장바구니에서 열렸다는 표시를 방문 기록 칸에 남긴다.
  // 브라우저 뒤로·앞으로가기나 새로고침으로 이 칸에 다시 와도 뒤로가기 버튼이 장바구니를 가리키게 된다.
  // 보던 장바구니 위치도 같이 적어, 상세에서 새로고침한 뒤 돌아가도 그 위치로 간다
  if (location.href !== before) {
    try { history.replaceState({ fromCart: true, cartScrollY: scrollY }, '') } catch { /* 표시를 못 남겨도 방금 누른 이동은 cartItemClicked로 처리된다 */ }
  }
}

function isFromCartEntry() {
  return !!(history.state && history.state.fromCart)
}

// 상세의 뒤로가기 버튼이 돌아갈 목록을, 그 상세의 방문 기록 칸에 적어 둔다.
// 상세에 처음 들어올 때 한 번 적고(fallback = 방금 떠나온 목록), 브라우저 뒤로·앞으로가기나 새로고침으로
// 그 칸에 다시 오면 적어 둔 값을 쓴다. 적어 두지 않으면 다른 화면을 돌아다니다 이 상세로 돌아왔을 때
// 버튼이 '마지막으로 떠난 목록'을 가리켜, 버튼 글자(브랜드명)와 다른 곳으로 간다.
// 목록이 아닌 화면에서 들어왔으면(주소를 직접 입력한 경우 등) fallback이 비어, 그 상품의 브랜드 목록으로 보낸다
let productBackList = null

function resolveProductBackList(fallback, afterLoad) {
  const st = history.state && typeof history.state === 'object' ? history.state : null
  const known = !!st && 'backList' in st
  let backList = known ? st.backList : fallback
  // 새로고침하면 홈의 검색 결과가 사라지므로, 홈(검색 결과)으로 돌아가게 적어 둔 값은 버리고 브랜드 목록으로 보낸다
  if (afterLoad && backList === '#/') backList = null
  if (!known || st.backList !== backList) {
    try { history.replaceState({ ...st, backList }, '') } catch { /* 못 적으면 이번 화면에서만 fallback을 쓴다 */ }
  }
  return backList
}

// 링크가 중간에 잘려 %가 깨진 주소는 decodeURIComponent가 오류를 내 화면이 하얗게 남는다.
// 그때는 null을 돌려주고, 부른 쪽에서 홈(주문 조회는 빈 조회 화면)으로 보낸다
function safeDecode(s) {
  try {
    return decodeURIComponent(s)
  } catch {
    return null
  }
}

// 주소의 브랜드 자리를 읽는다. 깨졌거나 브랜드명일 수 없는 값이면 null
function decodeBrandId(s) {
  const id = safeDecode(s)
  return isBrandId(id) ? id : null
}

// 깨진 주소를 홈으로 바꾼다. 뒤로가기로 깨진 주소에 다시 걸리지 않게 기록을 남기지 않고 바꾼다
function goHome() {
  location.replace('#/')
}

// 라우터가 홈으로 돌려보내는 주소인지: 모르는 주소, %가 깨진 주소, 이름이 잘려 나간 주소
function isUnknownHash(hash) {
  if (hash === '#/' || hash === '#' || hash === '' || hash === '#/cart' || hash === '#/admin') return false
  if (hash === '#/order' || hash.startsWith('#/order/')) return false
  if (hash.startsWith('#/brand/')) return !decodeBrandId(hash.slice('#/brand/'.length))
  if (hash.startsWith('#/product/')) {
    const rest = hash.slice('#/product/'.length)
    const slashIdx = rest.indexOf('/')
    return slashIdx === -1 || !decodeBrandId(rest.slice(0, slashIdx)) || !safeDecode(rest.slice(slashIdx + 1))
  }
  return true
}

// 장바구니에서 연 상세의 "장바구니" 버튼. 주소를 새로 쌓으면(location.hash = '#/cart') 장바구니의 "뒤로"가
// 다시 이 상세로 와서 두 버튼만으로는 끝없이 오간다. 이 칸은 장바구니에서 바로 넘어와 생긴 칸이므로 한 칸 물러나면 그 장바구니다.
// (iOS 카카오톡 웹뷰는 history.back()이 웹뷰를 닫으므로 이 길을 쓰지 않는다)
function backToCartEntry() {
  backOr('#/cart')
}

// 화면을 그리는 동안 다른 곳으로 또 이동하면, 먼저 시작한 쪽은 끝난 뒤 스크롤·상태를 건드리지 않는다
let navSeq = 0
// 지금 다 그려져 있는 목록(홈·브랜드)의 주소. 데이터를 받는 중인 화면(뼈대만 보이는 상태)을 떠날 때
// 그 스크롤 위치(0)를 "보던 위치"로 적으면, 전에 기억해 둔 위치가 지워진다
let renderedList = null

async function router() {
  const hash = location.hash || '#/'
  const nav = ++navSeq
  renderedList = null

  // 관리 페이지에는 하단 바가 있어 플로팅 장바구니 버튼과 겹치므로 숨긴다. 주문 조회는 쇼핑 흐름이 아니라 숨긴다
  fab.style.display = hash === '#/admin' || hash.startsWith('#/order') ? 'none' : ''

  if (hash === '#/' || hash === '#') {
    const settled = await renderHome(app)
    if (nav !== navSeq) return
    if (restoreHomeScroll) {
      // 검색 결과를 기다리는 사이 사용자가 검색을 나갔거나 검색어를 바꿨으면(settled === false),
      // 지금 보고 있는 화면의 스크롤을 예전 위치로 옮기지 않는다
      if (settled !== false) window.scrollTo(0, homeScrollY)
      restoreHomeScroll = false
    }
    renderedList = hash
  } else if (hash === '#/cart') {
    if (!getSource()) { location.hash = '#/'; return }
    renderCart(app, openProductFromCart)
    window.scrollTo(0, restoreCartScroll ? cartScrollY : 0)
    restoreCartScroll = false
  } else if (hash === '#/admin') {
    await renderAdmin(app)
    if (nav !== navSeq) return
    window.scrollTo(0, 0)
  } else if (hash === '#/order' || hash.startsWith('#/order/')) {
    // 주문번호가 깨진 링크면 번호를 비운 조회 화면을 보여준다
    renderOrder(app, safeDecode(hash.slice('#/order/'.length)) ?? '')
    window.scrollTo(0, 0)
  } else if (hash.startsWith('#/brand/')) {
    const brandId = decodeBrandId(hash.slice('#/brand/'.length))
    if (!brandId) { goHome(); return }  // 깨진 주소, 이름이 잘려 나간 '#/brand/', 브랜드명일 수 없는 값
    const getShown = await renderBrand(app, brandId, brandShownCount[brandId] || 0)
    if (nav !== navSeq) return
    currentBrandGetShown = getShown
    if (restoreBrandScroll === brandId) {
      window.scrollTo(0, brandScrollY[brandId] || 0)
    } else {
      window.scrollTo(0, 0)
    }
    restoreBrandScroll = null
    renderedList = hash
  } else if (hash.startsWith('#/product/')) {
    const rest = hash.slice('#/product/'.length)
    const slashIdx = rest.indexOf('/')
    // 상품 번호가 잘려 나간 주소(#/product/브랜드)도 깨진 주소로 본다
    const brandId = slashIdx === -1 ? null : decodeBrandId(rest.slice(0, slashIdx))
    const productId = slashIdx === -1 ? null : safeDecode(rest.slice(slashIdx + 1))
    if (!brandId || !productId) { goHome(); return }
    // 장바구니에서 연 칸(바로 앞 칸이 그 장바구니)이면 버튼은 새 칸을 쌓지 않고 한 칸 물러난다
    const onBack = productFromCart && CAN_USE_HISTORY && isFromCartEntry() ? backToCartEntry : null
    await renderProduct(app, brandId, productId, productFromCart ? '#/cart' : productBackList, onBack)
    if (nav !== navSeq) return
    window.scrollTo(0, 0)
  } else {
    // '#/brand', '#/product'처럼 잘린 주소. 홈 화면만 그리고 주소를 그대로 두면 홈으로 취급되지 않아
    // 스크롤 위치를 기억하지 못하므로, 깨진 주소와 같이 주소까지 홈으로 바꾼다
    goHome()
  }
}

// 뒤로가기 버튼을 빠르게 두 번 누르면(더블탭), 화면이 바뀌며 같은 자리에 새로 생긴 뒤로가기 버튼까지 눌린다
// (상세 → 브랜드 목록에서 멈춰야 하는데 홈까지 간다). 뒤로가기 버튼을 누른 직후의 뒤로가기 탭은 무시한다
const BACK_TAP_GUARD_MS = 350
let lastBackTapAt = -Infinity

document.addEventListener('click', e => {
  if (!(e.target instanceof Element) || !e.target.closest('.header__back')) return
  // 탭한 시각으로 잰다. 처리한 시각(performance.now())으로 재면, 화면을 그리느라 처리가 밀린 만큼
  // 간격이 길게 재져 느린 기기에서 두 번째 탭이 통과한다
  const now = e.timeStamp || performance.now()
  if (now - lastBackTapAt < BACK_TAP_GUARD_MS) {
    e.stopPropagation()
    e.preventDefault()
    return
  }
  lastBackTapAt = now
}, true)

window.addEventListener('hashchange', (e) => {
  const oldHash = new URL(e.oldURL).hash || '#/'
  const newHash = new URL(e.newURL).hash || '#/'

  // 장바구니에서 연 상세에서 장바구니로 돌아올 때만 보던 위치를 복원한다
  restoreCartScroll = productFromCart && oldHash.startsWith('#/product/') && newHash === '#/cart'
  productFromCart = newHash.startsWith('#/product/') && ((cartItemClicked && oldHash === '#/cart') || isFromCartEntry())
  cartItemClicked = false
  // 장바구니에서 곧바로 넘어온 경우에만 보던 위치를 적어 둔다. 다른 화면을 거쳐 돌아온 상세라면 장바구니는 맨 위에서 연다
  if (productFromCart) {
    cartScrollY = oldHash === '#/cart' ? window.scrollY : 0
    // 이 칸에 적어 둔 위치도 맞춰 둔다. 처음 열 때 값만 남겨 두면, 여기서 새로고침했을 때 옛 위치로 돌아간다
    if (isFromCartEntry() && history.state.cartScrollY !== cartScrollY) {
      try { history.replaceState({ ...history.state, cartScrollY }, '') } catch { /* 못 적으면 새로고침 때만 옛 값을 쓴다 */ }
    }
  }

  // 방금 떠나온 화면이 목록(홈 또는 브랜드)이면 그 주소. 상세에 처음 들어올 때 뒤로가기 버튼의 목적지가 된다
  let leftList = null
  // 떠나는 목록이 다 그려진 상태였을 때만 보던 위치를 적는다 (받는 중이었으면 전에 적어 둔 위치를 그대로 둔다)
  // 홈은 브랜드 목록을 받는 중에도 검색할 수 있다. 그때 검색 결과가 화면에 떠 있으면 홈이 "다 그려진" 것으로 본다
  // (안 그러면 받는 중에 검색해서 연 상세에서 돌아올 때, 검색 결과의 보던 자리가 아니라 예전 위치로 간다)
  const homeSearchShown = (oldHash === '#/' || oldHash === '#') && !!document.querySelector('#brand-list.page--search .product-card')
  const oldRendered = renderedList === oldHash || homeSearchShown
  if (oldHash === '#/' || oldHash === '#') {
    if (oldRendered) homeScrollY = window.scrollY
    leftList = '#/'
  } else if (oldHash.startsWith('#/brand/')) {
    const brandId = safeDecode(oldHash.slice('#/brand/'.length))
    if (brandId !== null) {
      if (oldRendered) {
        brandScrollY[brandId] = window.scrollY
        if (currentBrandGetShown) brandShownCount[brandId] = currentBrandGetShown()
      }
      leftList = oldHash
    }
    currentBrandGetShown = null
  }

  // 홈에서 잘못된 주소로 넘어온 경우: 주소만 홈으로 바꾸면 같은 홈이 두 칸이 돼 뒤로가기가 한 번 헛돈다.
  // 원래 있던 홈 칸으로 되돌아간다 (iOS 카카오톡 웹뷰는 history.back()이 웹뷰를 닫으므로 주소만 바꾼다)
  if (leftList === '#/' && CAN_USE_HISTORY && isUnknownHash(newHash)) {
    history.back()
    return
  }

  if (newHash.startsWith('#/product/')) productBackList = resolveProductBackList(leftList, false)

  if (newHash === '#/' || newHash === '#') {
    restoreHomeScroll = true
  } else if (newHash.startsWith('#/brand/')) {
    const newBrandId = safeDecode(newHash.slice('#/brand/'.length))
    if (oldHash.startsWith('#/product/') || oldHash === '#/cart') {
      // 상품 상세나 장바구니에서 뒤로 왔을 때만 스크롤/로드 상태 복원
      restoreBrandScroll = newBrandId
    } else {
      // 홈 등 다른 곳에서 새로 진입하면 처음부터 보여준다
      delete brandScrollY[newBrandId]
      delete brandShownCount[newBrandId]
    }
  }

  router()
})

// 스크롤을 직접 맞추면, 장바구니에서 새로고침하거나 다른 사이트에 다녀왔을 때 브라우저가 해 주던 위치 복원이 사라진다
// (장바구니는 주문서 버튼이 맨 아래에 있어 이 복원이 쓰인다. 다른 화면은 원래도 맨 위에서 다시 시작했다).
// 페이지를 떠나는 순간 장바구니를 보고 있었으면 그 위치를 적어 두고, 다시 장바구니로 시작할 때 되돌린다
const CART_SCROLL_KEY = 'mychouchou_cart_scroll'

function saveCartScroll() {
  try {
    if (location.hash === '#/cart') sessionStorage.setItem(CART_SCROLL_KEY, String(window.scrollY))
    else sessionStorage.removeItem(CART_SCROLL_KEY)
  } catch { /* 저장을 못 하면 맨 위에서 시작할 뿐이다 */ }
}

window.addEventListener('pagehide', saveCartScroll)
// 휴대폰은 뒤에 있는 탭을 pagehide 없이 버리기도 한다(주문서를 다른 탭에 열어 둔 사이 등).
// 탭이 가려지는 순간에도 적어 두어야, 돌아왔을 때 새로 시작된 장바구니가 보던 위치로 간다
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'hidden') saveCartScroll()
})

// 글꼴 같은 바깥 자원까지 다 받기를 기다리지 않고(load), 문서가 준비되면 바로 첫 화면을 그린다
function start() {
  // 장바구니에서 연 상세에서 새로고침한 경우. 보던 장바구니 위치는 그 칸에 적어 둔 값을 쓴다
  productFromCart = location.hash.startsWith('#/product/') && isFromCartEntry()
  if (productFromCart) cartScrollY = Number(history.state.cartScrollY) || 0
  if (location.hash.startsWith('#/product/')) productBackList = resolveProductBackList(null, true)
  try {
    const savedCartScroll = Number(sessionStorage.getItem(CART_SCROLL_KEY))
    sessionStorage.removeItem(CART_SCROLL_KEY)
    if (location.hash === '#/cart' && savedCartScroll > 0) {
      cartScrollY = savedCartScroll
      restoreCartScroll = true
    }
  } catch { /* 위와 같음 */ }
  router()
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start)
else start()

app.addEventListener('click', e => {
  if (!e.target.closest('.header__logo, .home-header__logo')) return
  resetHomeState()
  homeScrollY = 0
  restoreHomeScroll = false
  if (location.hash === '#/' || location.hash === '#' || !location.hash) {
    renderHome(app)
    window.scrollTo(0, 0)
  } else {
    location.hash = '#/'
  }
})
