#!/bin/sh
# 피클 미니앱 전용 서버를 올린다. 두 번 실행해도 괜찮다.
# 처음 한 번만, 돌고 있는 zegan-alerts 에서 열쇠 5개와 https 설정을 읽어 .env 를 만든다. zegan-alerts 는 읽기만 하고 바꾸지 않는다.
set -eu
cd "$(dirname "$0")"
if [ ! -f .env ]; then
  if ! all=$(docker inspect zegan-alerts --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null); then
    echo "zegan-alerts 를 찾지 못했어요. .env.example 을 .env 로 복사해 직접 채운 뒤 다시 실행해 주세요."; exit 1
  fi
  val() { printf '%s\n' "$all" | sed -n "s/^$1=//p" | head -n 1; }
  old=$(val DOMAIN)
  case "$old" in
    zegan-alerts.*) domain="zegan-pickle.${old#zegan-alerts.}" ;;
    *) echo "주소를 스스로 정하지 못했어요. .env.example 을 .env 로 복사해 DOMAIN 을 적고 다시 실행해 주세요."; exit 1 ;;
  esac
  umask 077
  {
    printf "DOMAIN='%s'\n" "$domain"
    for k in KAKAO_REST_API_KEY REAL_TIME_STATION_ARRIVAL GYEONGGI_ARR_INFO_BY SEOUL_ARR_INFO_BY ODSAY_API_KEY TRAEFIK_ENTRYPOINT TRAEFIK_CERTRESOLVER TRAEFIK_NETWORK; do
      v=$(val "$k"); [ -z "$v" ] || printf "%s='%s'\n" "$k" "$v"
    done
  } > .env.new
  mv .env.new .env
  echo "열쇠를 옮겨 .env 를 만들었어요(값은 화면에 보여 주지 않아요)."
fi
get() { sed -n "s/^$1=//p" .env | head -n 1 | tr -d "'\""; }
if [ -n "$(get TRAEFIK_NETWORK)" ]; then
  docker compose -f docker-compose.yml -f docker-compose.network.yml up -d --build
else
  docker compose up -d --build
fi
url="https://$(get DOMAIN)/api/live/health"
echo "주소가 열리기를 기다려요: $url"
i=0
while [ $i -lt 30 ]; do
  if out=$(curl -fsS --max-time 5 "$url" 2>/dev/null); then echo "됐어요! $out"; exit 0; fi
  i=$((i + 1)); sleep 4
done
echo "2분 안에 열리지 않았어요. 아래 내용을 그대로 알려 주세요."
docker compose ps
docker compose logs --tail 20
exit 1
