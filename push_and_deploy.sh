#!/bin/bash
# push_and_deploy.sh
# 수정한 파일 전부 커밋·푸시하고 GitHub Pages 배포 완료까지 확인한 뒤, 라이브 사이트 반영까지 검증한다.
#   - 커밋 메시지의 날짜는 run.sh의 page_crawl_YYYY-MM-DD.xlsx 에서 자동 추출
#   - 변경사항이 없으면 커밋을 건너뛰고 현재 HEAD의 배포 상태만 확인 (라이브 검증은 직전 커밋 기준)
#   - 지난 실행에서 커밋만 되고 푸시가 실패해 원격에 없는 커밋이 남아 있으면, 그것부터 푸시한다
#   - 배포 성공 뒤 verify_live.py로 바뀐 public/ 파일을 라이브와 비교하고 브랜드 증감을 보여준다
#   - GITHUB_TOKEN 환경변수가 있으면 인증 요청(API rate limit 완화)
#   - 커밋 서명(Co-Authored-By)은 CO_AUTHOR 환경변수로 변경 가능 (기본: Claude Opus 5)
set -eo pipefail
cd "$(dirname "$0")"

REMOTE="origin"
BRANCH="main"
REPO="yoojh9/my-chouchou"
CO_AUTHOR="${CO_AUTHOR:-Claude Opus 5 <noreply@anthropic.com>}"
POLL_INTERVAL=20   # 초
MAX_TRIES=30       # 20초 * 30 = 최대 10분 대기

# --- 0. 브랜치 확인 (main에서만 실행) ---
CUR_BRANCH=$(git rev-parse --abbrev-ref HEAD)
if [ "$CUR_BRANCH" != "$BRANCH" ]; then
  echo "❌ 현재 브랜치가 '$CUR_BRANCH' 입니다. '$BRANCH'에서만 실행하세요."
  exit 1
fi

# --- 1. run.sh에서 크롤 날짜 추출 (주석 줄 제외) ---
CRAWL_DATE=$(grep -vE '^[[:space:]]*#' run.sh \
  | grep -oE 'page_crawl_[0-9]{4}-[0-9]{2}-[0-9]{2}' \
  | head -1 | grep -oE '[0-9]{4}-[0-9]{2}-[0-9]{2}' || true)
if [ -z "$CRAWL_DATE" ]; then
  echo "❌ run.sh에서 크롤 날짜(page_crawl_YYYY-MM-DD)를 찾지 못했습니다."
  exit 1
fi

# --- 1.5. soldout.json 형식 검사 ---
# 손으로 고치는 파일이다. 쉼표 하나만 잘못 남아도 사이트가 품절 목록을 읽지 못하므로, 올리기 전에 막는다
if ! python3 - <<'PY'
import json, sys
try:
    ids = json.load(open("public/data/soldout.json", encoding="utf-8"))
except FileNotFoundError:
    sys.exit(0)
except Exception as e:
    print(f"❌ public/data/soldout.json 을 읽을 수 없습니다: {e}")
    sys.exit(1)
if not isinstance(ids, list) or not all(isinstance(i, (str, int)) and not isinstance(i, bool) for i in ids):
    print('❌ public/data/soldout.json 은 상품 ID 목록이어야 합니다. 예: ["26050001", "26050002"]')
    sys.exit(1)
PY
then
  echo "   파일을 고친 뒤 다시 실행하세요. 아무것도 커밋하지 않았습니다."
  exit 1
fi

# --- 2. 커밋 & 푸시 ---
PREV=$(git rev-parse HEAD)

# 원격에 아직 없는 커밋 수 (마지막으로 푸시에 성공한 지점 기준).
# 커밋은 됐는데 푸시가 실패한 채로 끝났으면 여기에 남는다
REMOTE_SHA=$(git rev-parse -q --verify "refs/remotes/${REMOTE}/${BRANCH}" || true)
UNPUSHED=0
if [ -n "$REMOTE_SHA" ]; then
  UNPUSHED=$(git rev-list --count "${REMOTE_SHA}..HEAD")
fi

if [ -n "$(git status --porcelain)" ]; then
  COUNT=$(git status --porcelain | wc -l | tr -d ' ')
  echo "▶ 변경 파일 ${COUNT}개 커밋·푸시 (크롤 날짜: ${CRAWL_DATE})"
  git add -A
  git commit -q -m "chore: ${CRAWL_DATE} 크롤링 데이터 반영

Co-Authored-By: ${CO_AUTHOR}"
  if [ "$UNPUSHED" -gt 0 ]; then
    echo "   (푸시되지 않은 이전 커밋 ${UNPUSHED}개도 함께 푸시)"
    PREV="$REMOTE_SHA"   # 라이브 검증은 원격에 없던 커밋 전부를 대상으로 한다
  fi
  git push "$REMOTE" "$BRANCH"
elif [ "$UNPUSHED" -gt 0 ]; then
  echo "▶ 커밋할 변경사항은 없지만, 푸시되지 않은 커밋 ${UNPUSHED}개가 있어 푸시합니다."
  PREV="$REMOTE_SHA"
  git push "$REMOTE" "$BRANCH"
else
  echo "ℹ 커밋할 변경사항이 없습니다. 현재 HEAD의 배포 상태만 확인합니다."
  PREV=$(git rev-parse HEAD~1)
fi

SHA=$(git rev-parse HEAD)
echo "▶ 대상 커밋: ${SHA:0:7}"

# --- 3. GitHub Actions 배포 완료까지 폴링 ---
API="https://api.github.com/repos/${REPO}/actions/runs?head_sha=${SHA}&per_page=1"
echo "▶ GitHub Pages 배포 확인 중... (최대 $((POLL_INTERVAL * MAX_TRIES / 60))분)"

for i in $(seq 1 "$MAX_TRIES"); do
  if [ -n "${GITHUB_TOKEN:-}" ]; then
    RESP=$(curl -s -H "Authorization: Bearer $GITHUB_TOKEN" "$API") || RESP=""
  else
    RESP=$(curl -s "$API") || RESP=""
  fi

  # strict=False 로 커밋 메시지의 개행문자가 섞여도 안전하게 파싱
  RESULT=$(printf '%s' "$RESP" | python3 -c "
import sys, json
try:
    d = json.loads(sys.stdin.read(), strict=False)
except Exception as e:
    print('ERROR', 'parse:', e); sys.exit()
runs = d.get('workflow_runs')
if runs is None:
    print('ERROR', d.get('message', 'unknown'))
elif not runs:
    print('WAITING none')
else:
    w = runs[0]
    print(w['status'], w.get('conclusion') or '-', w['html_url'])
" 2>/dev/null) || RESULT="ERROR parse-failed"

  STATUS=$(printf '%s' "$RESULT" | awk '{print $1}')
  case "$STATUS" in
    completed)
      CONCLUSION=$(printf '%s' "$RESULT" | awk '{print $2}')
      URL=$(printf '%s' "$RESULT" | awk '{print $3}')
      if [ "$CONCLUSION" = "success" ]; then
        echo "✅ 배포 완료: success"
        echo "   $URL"
        # --- 4. 라이브 사이트 반영 검증 ---
        python3 verify_live.py "$PREV" "$SHA"
        exit $?
      else
        echo "⚠️  배포 종료: $CONCLUSION (실패)"
        echo "   $URL"
        exit 1
      fi
      ;;
    ERROR)
      echo "   [$i/$MAX_TRIES] API 오류: ${RESULT#ERROR }"
      ;;
    WAITING)
      echo "   [$i/$MAX_TRIES] 워크플로우 등록 대기 중..."
      ;;
    *)
      echo "   [$i/$MAX_TRIES] 진행 중... ($STATUS)"
      ;;
  esac
  sleep "$POLL_INTERVAL"
done

echo "⏱  ${MAX_TRIES}회 확인했지만 완료를 확인하지 못했습니다. 직접 확인하세요:"
echo "   https://github.com/${REPO}/actions"
exit 1
