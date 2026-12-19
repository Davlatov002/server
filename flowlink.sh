#!/usr/bin/env bash
# ==========================================================================
# FlowLink RTU capture server — Docker boshqaruv skripti.
#
#   sudo bash flowlink.sh up                 o'rnatish / yangilash
#   sudo bash flowlink.sh status             holat va port
#   sudo bash flowlink.sh logs [app|nginx]   loglar (chiqish: Ctrl+C)
#   sudo bash flowlink.sh manage <buyruq>    manage.py, masalan: manage createsuperuser
#   sudo bash flowlink.sh backup             baza + xom fayllar -> ./backups/
#   sudo bash flowlink.sh restart            qayta ishga tushirish
#   sudo bash flowlink.sh down               to'xtatish (ma'lumotlar saqlanadi)
#
# Faqat "flowlink" compose loyihasini boshqaradi: boshqa konteynerlar,
# hostdagi nginx, systemd va firewall'ga tegmaydi.
# ==========================================================================
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

DEFAULT_PORT=18088
PORT_SCAN_LIMIT=100
CMD="${1:-help}"

say() { printf '\n==> %s\n' "$*"; }
die() { printf '\nXATO: %s\n' "$*" >&2; exit 1; }
# Loyiha nomi va fayl qat'iy belgilangan: muhitdagi COMPOSE_PROJECT_NAME /
# COMPOSE_FILE boshqa loyihani ko'rsatib qolsa ham, faqat FlowLink boshqariladi.
compose() { docker compose -p flowlink -f docker-compose.yml "$@"; }

require_docker() {
    command -v docker >/dev/null 2>&1 \
        || die "Docker topilmadi. O'rnatish: https://docs.docker.com/engine/install/"
    docker compose version >/dev/null 2>&1 \
        || die "Docker Compose v2 (\"docker compose\") topilmadi. Ubuntu: sudo apt install docker-compose-v2"
    docker info >/dev/null 2>&1 \
        || die "Docker'ga ulanib bo'lmadi. sudo bilan ishga tushiring: sudo bash flowlink.sh $CMD"
}

# .env dan bitta qiymatni o'qish.
env_get() {
    [ -f .env ] || return 0
    sed -n "s/^$1=//p" .env | tail -n 1 | tr -d '\r' \
        | sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'$/\1/"
}

# Port hostda band-mi (boshqa dastur yoki boshqa konteyner).
port_in_use() {
    local p=$1 ports
    if command -v ss >/dev/null 2>&1; then
        [ "$(ss -ltn "sport = :$p" 2>/dev/null | awk 'NR > 1' | wc -l)" -gt 0 ] && return 0
    elif (exec 3<>"/dev/tcp/127.0.0.1/$p") 2>/dev/null; then
        return 0
    fi
    # Docker userland-proxy o'chirilgan bo'lsa, konteyner portlari ss da ko'rinmaydi.
    ports="$(docker ps --format '{{.Ports}}' 2>/dev/null || true)"
    case "$ports" in *":$p->"*) return 0 ;; esac
    return 1
}

# FlowLink nginx konteyneri hozir egallab turgan host porti (bo'lmasa bo'sh).
our_port() {
    compose port nginx 8080 2>/dev/null | awk -F: 'NR == 1 { print $NF }' || true
}

pick_free_port() {
    local p=$DEFAULT_PORT last=$((DEFAULT_PORT + PORT_SCAN_LIMIT))
    while [ "$p" -le "$last" ]; do
        if ! port_in_use "$p"; then
            echo "$p"
            return 0
        fi
        p=$((p + 1))
    done
    return 1
}

create_env() {
    [ -f .env.example ] || die ".env.example topilmadi"
    local port secret
    port="$(pick_free_port)" \
        || die "$DEFAULT_PORT-$((DEFAULT_PORT + PORT_SCAN_LIMIT)) oralig'ida bo'sh port yo'q. .env da FLOWLINK_PORT ni qo'lda yozing."
    secret="$(head -c 48 /dev/urandom | od -An -tx1 | tr -d ' \n')"
    sed -e "s|^FLOWLINK_PORT=.*|FLOWLINK_PORT=${port}|" \
        -e "s|^DJANGO_SECRET_KEY=.*|DJANGO_SECRET_KEY=${secret}|" \
        -e "s|^DJANGO_DEBUG=.*|DJANGO_DEBUG=0|" \
        -e "s|^DJANGO_BEHIND_PROXY=.*|DJANGO_BEHIND_PROXY=1|" \
        .env.example | tr -d '\r' > .env
    chmod 600 .env
    if [ "$port" != "$DEFAULT_PORT" ]; then
        echo "    $DEFAULT_PORT band — keyingi bo'sh port tanlandi: $port"
    fi
    echo "    .env yaratildi: SECRET_KEY generatsiya qilindi, FLOWLINK_PORT=$port"
}

# http://127.0.0.1:PORT/__health__/ "ok" qaytaradimi.
http_ok() {
    local url="http://127.0.0.1:$1/__health__/" body=""
    if command -v curl >/dev/null 2>&1; then
        body="$(curl -fsS --max-time 4 "$url" 2>/dev/null || true)"
    elif command -v wget >/dev/null 2>&1; then
        body="$(wget -q -T 4 -O - "$url" 2>/dev/null || true)"
    else
        body="$( (exec 3<>"/dev/tcp/127.0.0.1/$1" \
                  && printf 'GET /__health__/ HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n' >&3 \
                  && timeout 4 cat <&3) 2>/dev/null | tail -n 1 || true)"
    fi
    [ "$body" = "ok" ]
}

wait_ready() {
    local port=$1 i
    for i in $(seq 1 45); do
        if http_ok "$port"; then
            echo "    http://127.0.0.1:$port/__health__/  ->  ok"
            return 0
        fi
        sleep 2
    done
    compose ps || true
    compose logs --tail=80 app nginx || true
    die "http://127.0.0.1:$port/__health__/ javob bermadi — yuqoridagi loglarni ko'ring."
}

summary() {
    local port=$1 ip
    ip="$(hostname -I 2>/dev/null | awk '{ print $1 }' || true)"
    ip="${ip:-SERVER_IP}"
    cat <<EOF

==========================================================================
 FlowLink ishlayapti. Hostda faqat bitta port band qilindi: $port

 Qurilma (Rtu.Config.exe -> Host):   http://$ip:$port
   Bulutli serverda bu ichki IP bo'lishi mumkin — serverning public IP sini
   yozing. Provayder firewall'ida (security group) $port/tcp ni oching.

 Admin yaratish (bir marta):  sudo bash flowlink.sh manage createsuperuser
 Dashboard:                   http://$ip:$port/__viewer__/
 Admin:                       http://$ip:$port/admin/
 Loglar:                      sudo bash flowlink.sh logs
 Zaxira:                      sudo bash flowlink.sh backup
==========================================================================
EOF
}

cmd_up() {
    require_docker

    say "1/4  Sozlamalar (.env)"
    if [ -f .env ]; then
        sed -i 's/\r$//' .env
        echo "    mavjud .env ishlatiladi"
    else
        create_env
    fi

    local port secret free hint
    port="$(env_get FLOWLINK_PORT)"
    port="${port:-$DEFAULT_PORT}"
    case "$port" in '' | *[!0-9]*) die "FLOWLINK_PORT noto'g'ri: '$port'" ;; esac
    if [ "$port" -lt 1024 ] || [ "$port" -gt 65535 ]; then
        die "FLOWLINK_PORT 1024-65535 oralig'ida bo'lishi kerak (hozir: $port)"
    fi
    secret="$(env_get DJANGO_SECRET_KEY)"
    if [ -z "$secret" ] || [ "$secret" = "change-me" ]; then
        die ".env da DJANGO_SECRET_KEY o'rnatilmagan"
    fi
    case "$(env_get DJANGO_DEBUG)" in
        1 | [Tt]rue | [Yy]es | [Oo]n)
            echo "    DIQQAT: .env da DJANGO_DEBUG yoqilgan — serverda DJANGO_DEBUG=0 bo'lishi kerak!" ;;
    esac

    say "2/4  Port tekshiruvi: $port"
    if [ "$(our_port)" = "$port" ]; then
        echo "    port $port — FlowLink'ning o'zi ishlatyapti"
    elif port_in_use "$port"; then
        free="$(pick_free_port || true)"
        hint=""
        if [ -n "$free" ]; then hint=" (bo'sh port: $free)"; fi
        die "Port $port boshqa dastur/loyiha tomonidan band. .env da FLOWLINK_PORT ni o'zgartiring$hint va qayta ishga tushiring."
    else
        echo "    port $port bo'sh"
    fi

    say "3/4  Image'larni yig'ish va konteynerlarni ishga tushirish"
    if ! compose up -d --build --remove-orphans; then
        compose ps || true
        compose logs --tail=80 app nginx || true
        die "Ishga tushmadi — yuqoridagi loglarni ko'ring."
    fi

    say "4/4  Tekshiruv"
    wait_ready "$port"
    # Faqat FlowLink'ning eski (dangling) image'lari tozalanadi — boshqa loyihalarniki emas.
    docker image prune -f --filter "label=uz.flowlink.project=flowlink" >/dev/null 2>&1 || true
    summary "$port"
}

cmd_status() {
    require_docker
    compose ps
    local port
    port="$(our_port)"
    if [ -n "$port" ]; then
        echo
        echo "Port: $port   (qurilma: http://SERVER_IP:$port)"
    fi
}

cmd_manage() {
    require_docker
    [ $# -gt 0 ] || die "Buyruq bering, masalan: sudo bash flowlink.sh manage createsuperuser"
    if [ -t 0 ] && [ -t 1 ]; then
        compose exec app python manage.py "$@"
    else
        compose exec -T app python manage.py "$@"
    fi
}

cmd_backup() {
    require_docker
    local dir=backups ts
    ts="$(date +%Y%m%d_%H%M%S)"
    mkdir -p "$dir"
    say "Baza zaxirasi (ishlab turgan bazadan xavfsiz nusxa)"
    compose exec -T app python -c "import sqlite3; s = sqlite3.connect('/data/db.sqlite3'); d = sqlite3.connect('/tmp/flowlink_backup.sqlite3'); s.backup(d); d.close(); s.close()"
    compose exec -T app cat /tmp/flowlink_backup.sqlite3 > "$dir/db_$ts.sqlite3"
    compose exec -T app rm -f /tmp/flowlink_backup.sqlite3
    say "Xom fayllar (captures) zaxirasi"
    compose exec -T app tar -czf - -C /data captures > "$dir/captures_$ts.tar.gz"
    chmod 600 "$dir/db_$ts.sqlite3" "$dir/captures_$ts.tar.gz"
    ls -lh "$dir/db_$ts.sqlite3" "$dir/captures_$ts.tar.gz"
}

usage() {
    cat <<'EOF'
FlowLink RTU capture server — Docker boshqaruvi

  sudo bash flowlink.sh up                 o'rnatish / yangilash
  sudo bash flowlink.sh status             holat va port
  sudo bash flowlink.sh logs [app|nginx]   loglar (chiqish: Ctrl+C)
  sudo bash flowlink.sh manage <buyruq>    manage.py, masalan: manage createsuperuser
  sudo bash flowlink.sh backup             baza + xom fayllar -> ./backups/
  sudo bash flowlink.sh restart            qayta ishga tushirish
  sudo bash flowlink.sh down               to'xtatish (ma'lumotlar saqlanadi)
EOF
}

shift || true
case "$CMD" in
    up | install | update) cmd_up ;;
    status | ps)           cmd_status ;;
    logs)                  require_docker; compose logs -f --tail=200 "$@" ;;
    manage)                cmd_manage "$@" ;;
    backup)                cmd_backup ;;
    restart)               require_docker; compose restart ;;
    down | stop)           require_docker; compose down ;;
    *)                     usage ;;
esac
