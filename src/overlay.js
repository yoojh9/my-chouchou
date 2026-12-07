// 화면 전체를 덮는 창(이미지 크게 보기, 사이즈표)을 열고 닫는다.
// 창이 열린 상태에서 뒤로가기를 누르면 페이지가 넘어가는 대신 창만 닫히게 한다.
//
// 창을 열 때 같은 주소로 방문 기록을 한 칸 심어 두고, 뒤로가기로 그 칸이 빠지면(popstate) 창을 닫는다.
// 사용자가 창을 직접 닫으면 심어 둔 칸을 history.back()으로 되돌린다.
// iOS 카카오톡 웹뷰는 history.back()이 웹뷰 자체를 닫으므로 기록을 심지 않고,
// 화면이 넘어갈 때 창이 남지 않게 치우기만 한다.
const ua = navigator.userAgent
export const CAN_USE_HISTORY = !(/KAKAOTALK/i.test(ua) && !/Android/i.test(ua))

// 한 칸 물러난다. 물러날 칸이 없어 아무 일도 일어나지 않으면(이 칸이 그 탭의 첫 화면인 경우 등) fallbackHash로 보낸다.
// 실제로 물러났는지는 popstate로 확인한다. "잠시 뒤에도 주소가 그대로인가"로 판단하면, 물러난 직후 사용자가
// 같은 화면으로 다시 들어왔을 때 물러나지 못한 것으로 잘못 보고 엉뚱한 곳으로 보낸다
export function backOr(fallbackHash) {
  let moved = false
  const onMove = () => { moved = true }
  window.addEventListener('popstate', onMove, { once: true })
  // 물러난 곳이 다른 사이트면 이 페이지는 떠난다. 브라우저가 페이지를 그대로 보관했다가(앞으로가기) 되살리면
  // 멈춰 있던 타이머가 이어져, 돌아온 화면을 fallbackHash로 보내 버린다. 페이지를 떠날 때 타이머를 없앤다
  let timer = 0
  const cancel = () => clearTimeout(timer)
  window.addEventListener('pagehide', cancel, { once: true })
  history.back()
  timer = setTimeout(() => {
    window.removeEventListener('popstate', onMove)
    window.removeEventListener('pagehide', cancel)
    if (!moved) location.hash = fallbackHash
  }, 400)
}

let current = null // { el, pushed, closeOnEscape }

// 창을 연 채 새로고침하면 창은 사라지고 심어 둔 기록 칸만 남아, 뒤로가기 한 번이 아무 반응 없이 지나간다.
// 심어 둔 칸에서 페이지가 새로 시작됐으면 바로 한 칸 물러나 원래 칸으로 돌아간다 (주소가 같아 화면은 그대로)
if (CAN_USE_HISTORY && history.length > 1 && history.state && history.state.overlay) history.back()

export function openOverlay(el, { closeOnEscape = false } = {}) {
  let pushed = false
  if (current) {
    // 이미 열린 창이 있으면 그 창이 심어 둔 기록을 이어 쓴다
    current.el.remove()
    pushed = current.pushed
  } else if (CAN_USE_HISTORY) {
    history.pushState({ ...history.state, overlay: true }, '')
    pushed = true
  }
  document.body.appendChild(el)
  current = { el, pushed, closeOnEscape }
  lockScroll(true)
}

// 창이 떠 있는 동안 뒤에 깔린 화면이 휠·드래그로 움직이지 않게 한다
function lockScroll(on) {
  document.documentElement.style.overflow = on ? 'hidden' : ''
}

// 사용자가 창을 직접 닫을 때 (창 누르기, 닫기 버튼, Esc)
export function closeOverlay() {
  if (!current) return
  const { el, pushed } = current
  current = null
  el.remove()
  lockScroll(false)
  if (pushed) history.back()
}

// 뒤로가기로 심어 둔 기록이 빠졌거나 다른 화면으로 넘어간 경우: 기록은 건드리지 않고 창만 치운다
function dismiss() {
  if (!current) return
  current.el.remove()
  current = null
  lockScroll(false)
}

window.addEventListener('popstate', () => {
  if (current) {
    dismiss()
  } else if (CAN_USE_HISTORY && history.state && history.state.overlay) {
    // 창을 닫은 뒤에도 심어 둔 칸은 '앞으로' 쪽에 남는다. 앞으로가기(또는 다른 화면에서 뒤로가기)로 그 칸에 오면
    // 창 없이 주소만 같은 칸이라 다음 뒤로가기가 헛돈다. 바로 한 칸 물러나 원래 칸에 머문다
    history.back()
  }
})
window.addEventListener('hashchange', dismiss)
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && current && current.closeOnEscape) closeOverlay()
})
