const CART_KEY = 'mychouchou_cart'
const SOURCE_KEY = 'mychouchou_source'

// 브라우저가 저장소를 막아 두면(쿠키 전체 차단 등) 읽기·쓰기가 오류를 낸다. 그대로 두면 사이트를 여는 첫 줄에서 멈춰
// 화면이 하얗게 남는다. 저장하지 못한 값은 이 탭이 열려 있는 동안만 기억해, 담기와 주문서 작성까지는 되게 한다
// (새로고침하면 사라진다)
const unsaved = new Map()
const local = () => localStorage
const session = () => sessionStorage

function readStore(store, key) {
  if (unsaved.has(key)) return unsaved.get(key)
  try {
    return store().getItem(key)
  } catch {
    return null
  }
}

// value 가 null 이면 지운다
function writeStore(store, key, value) {
  try {
    if (value === null) store().removeItem(key)
    else store().setItem(key, value)
    unsaved.delete(key)
  } catch {
    unsaved.set(key, value)
  }
}

export function saveSourceFromUrl() {
  const params = new URLSearchParams(location.search)
  const from = params.get('from')
  if (from) {
    writeStore(session, SOURCE_KEY, from)
    params.delete('from')
    const newSearch = params.toString()
    const newUrl = location.pathname + (newSearch ? '?' + newSearch : '') + location.hash
    if (unsaved.has(SOURCE_KEY)) {
      // 저장하지 못했으면(저장소 차단) 유입경로는 이 페이지의 기억에만 있다. 주소에서 지우면 새로고침할 때 사라져
      // 장바구니가 열리지 않으므로 주소를 그대로 둔다
    } else if (/KAKAOTALK/i.test(navigator.userAgent)) {
      // 카카오 인앱브라우저는 replaceState가 URL 바에 반영되지 않으므로 location.replace 사용
      location.replace(newUrl)
    } else {
      history.replaceState(null, '', newUrl)
    }
  }
}

export function getSource() {
  return readStore(session, SOURCE_KEY) || ''
}

// 저장된 값이 장바구니 모양이 아니면(null, 객체, 필드가 빠진 줄 등) 화면 전체가 오류로 멈춘다.
// 목록이 아니면 빈 장바구니로 보고, 상품으로 볼 수 없는 줄은 뺀다
function isCartItem(item) {
  return !!item && typeof item === 'object' && (typeof item.id === 'string' || typeof item.id === 'number') && typeof item.name === 'string' &&
    Number.isFinite(item.basePrice) && Number.isFinite(item.addPrice ?? 0)
}

export function getCart() {
  try {
    const cart = JSON.parse(readStore(local, CART_KEY) || '[]')
    if (!Array.isArray(cart)) return []
    return cart.filter(isCartItem).map(item => ({
      ...item,
      id: String(item.id),
      brand: typeof item.brand === 'string' ? item.brand : '',
      size: typeof item.size === 'string' ? item.size : 'FREE',
      selectedColor: typeof item.selectedColor === 'string' ? item.selectedColor : '',
      addPrice: item.addPrice ?? 0,
      quantity: Number.isInteger(item.quantity) && item.quantity > 0 ? item.quantity : 1,
      thumbnail_url: typeof item.thumbnail_url === 'string' ? item.thumbnail_url : '',
    }))
  } catch {
    return []
  }
}

function saveCart(cart) {
  writeStore(local, CART_KEY, JSON.stringify(cart))
}

export function addToCart(item) {
  const cart = getCart()
  const existing = cart.find(c => c.id === item.id && c.size === item.size && c.selectedColor === item.selectedColor)
  if (existing) {
    existing.quantity = (existing.quantity || 1) + (item.quantity || 1)
    saveCart(cart)
    return 'updated'
  }
  cart.push(item)
  saveCart(cart)
  return 'added'
}

// 장바구니에 담긴 한 상품(id)의 사이즈 표기를 고친다. fix(item)이 새 표기를 돌려주면 그것으로 바꾸고,
// 바꾼 결과 같은 줄(id·사이즈·색상)이 둘이 되면 수량을 합쳐 한 줄로 만든다. 바꾼 것이 있으면 true
export function relabelCartSizes(id, fix) {
  const cart = getCart()
  let changed = false
  for (const item of cart) {
    if (item.id !== id) continue
    const size = fix(item)
    if (size && size !== item.size) {
      item.size = size
      changed = true
    }
  }
  if (!changed) return false
  const merged = []
  for (const item of cart) {
    const same = merged.find(c => c.id === item.id && c.size === item.size && c.selectedColor === item.selectedColor)
    if (same) same.quantity = (same.quantity || 1) + (item.quantity || 1)
    else merged.push(item)
  }
  saveCart(merged)
  return true
}

export function removeFromCart(id, size, color) {
  saveCart(getCart().filter(c => !(c.id === id && c.size === size && c.selectedColor === (color ?? c.selectedColor))))
}

export function clearCart() {
  writeStore(local, CART_KEY, null)
}

export function updateCartItemQty(id, size, color, qty) {
  const cart = getCart()
  const item = cart.find(c => c.id === id && c.size === size && c.selectedColor === color)
  if (!item) return
  if (qty < 1) {
    removeFromCart(id, size, color)
  } else {
    item.quantity = qty
    saveCart(cart)
  }
}

// 장바구니 한 줄(id·사이즈·색상)을 next 로 바꾼다 (옵션 변경). 수량과 자리는 그대로 둔다.
// 바꾼 결과가 이미 담긴 다른 줄과 같으면 그 줄을 없애고 수량을 이 줄에 합친다.
// 바꿀 줄이 없으면(다른 탭에서 지운 경우 등) 아무것도 하지 않고 false
export function replaceCartItem(id, size, color, next) {
  const cart = getCart()
  const index = cart.findIndex(c => c.id === id && c.size === size && c.selectedColor === color)
  if (index === -1) return false
  const replaced = { ...next, quantity: cart[index].quantity }
  const result = []
  cart.forEach((c, i) => {
    if (i === index) result.push(replaced)
    else if (c.id === replaced.id && c.size === replaced.size && c.selectedColor === replaced.selectedColor) replaced.quantity += c.quantity
    else result.push(c)
  })
  saveCart(result)
  return true
}

// 한 개 값: 추가금에는 1.6배를 곱한다
export function itemPrice(item) {
  return item.basePrice + Math.round(item.addPrice * 1.6)
}

export function getCartCount() {
  return getCart().length
}

export function updateCartBadge() {
  const badge = document.getElementById('cart-count')
  if (!badge) return
  const count = getCartCount()
  badge.textContent = count
  badge.classList.toggle('cart-fab__count--hidden', count === 0)
}
