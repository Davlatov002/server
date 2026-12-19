#!/usr/bin/env bash
# ==========================================================================
# FlowLink RTU capture server — Docker boshqaruv skripti.
#
#   sudo bash flowlink.sh up                 o'rnatish / yangilash (+ domen, agar .env da
#                                            FLOWLINK_DOMAIN yozilgan bo'lsa)
#   sudo bash flowlink.sh status             holat va port
#   sudo bash flowlink.sh logs [app|nginx]   loglar (chiqish: Ctrl+C)
#   sudo bash flowlink.sh manage <buyruq>    manage.py, masalan: manage createsuperuser
#   sudo bash flowlink.sh backup             baza + xom fayllar -> ./backups/
#   sudo bash flowlink.sh restart            qayta ishga tushirish
#   sudo bash flowlink.sh down               to'xtatish (ma'lumotlar saqlanadi)
#   sudo bash flowlink.sh domain <domen>     https://domen orqali ochish (pastda "Domen")
#   sudo bash flowlink.sh domain-remove      domenni olib tashlash
#
# Faqat "flowlink" compose loyihasini boshqaradi: boshqa konteynerlar,
# hostdagi nginx, systemd va firewall'ga tegmaydi. Yagona istisno — "domain":
# 80/443 ni egallagan nginx konteyneriga bitta fayl va bitta papka qo'shadi.
# ==========================================================================
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

DEFAULT_PORT=18088
PORT_SCAN_LIMIT=100
# Qurilma firmware'ida qattiq yozilgan portlar (docker-compose.yml dagi bilan bir xil):
# 2052 — vaqt/vazifalar, 2082 — sarfo'lchagich ma'lumotlari, 8880 — yangilanish.
DEVICE_PORTS="2052 2082 8880"
CMD="${1:-help}"
# Keyingi buyruqlarni ko'rsatish uchun: istalgan papkadan ishlaydigan to'liq yo'l.
SELF="bash $(printf '%q' "$(pwd)/flowlink.sh")"
if [ -n "${SUDO_USER:-}" ]; then SELF="sudo $SELF"; fi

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
        || die "Docker'ga ulanib bo'lmadi. sudo bilan ishga tushiring: sudo bash $(printf '%q' "$(pwd)/flowlink.sh") $CMD"
}

# Bir vaqtda bitta up/down/domain; cron'dagi "domain-link" kutmaydi (keyingi daqiqada).
LOCK_FILE=.flowlink.lock
LOCK_HELD="${FLOWLINK_LOCK_HELD:-}"   # "up" ichidan chaqirilgan "domain": qulf ota jarayonda
lock_usable() {
    command -v flock >/dev/null 2>&1 || return 1
    if [ -e "$LOCK_FILE" ]; then [ -w "$LOCK_FILE" ]; else [ -w . ]; fi
}
take_lock() {
    [ -z "$LOCK_HELD" ] || return 0
    lock_usable || return 0
    exec 9>"$LOCK_FILE"
    if ! flock -n 9; then
        echo "Boshqa flowlink.sh buyrug'i ishlayapti — tugashini kutyapman..." >&2
        flock 9
    fi
    LOCK_HELD=1
}
try_lock() {
    lock_usable || return 0
    exec 9>"$LOCK_FILE"
    flock -n 9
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

# Host porti FlowLink konteynerlariga tegishlimi.
ours_publishes() {
    docker ps --filter "label=com.docker.compose.project=flowlink" --format '{{.Ports}}' 2>/dev/null \
        | grep -q ":$1->"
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

# Tasodifiy hex satr: $1 bayt (natija 2*$1 belgi).
gen_token() { head -c "$1" /dev/urandom | od -An -tx1 | tr -d ' \n'; }

# .env da KEY=VALUE ni almashtirish (bo'lmasa qo'shish).
set_env() {
    if grep -q "^$1=" .env; then
        sed -i "s|^$1=.*|$1=$2|" .env
    else
        printf '%s=%s\n' "$1" "$2" >> .env
    fi
}

# FlowLink bu serverda hali hech qachon ishga tushmaganmi (ma'lumot volume'i yo'q).
is_first_install() { ! docker volume inspect flowlink_data >/dev/null 2>&1; }

create_env() {
    [ -f .env.example ] || die ".env.example topilmadi"
    local port
    port="$(pick_free_port)" \
        || die "$DEFAULT_PORT-$((DEFAULT_PORT + PORT_SCAN_LIMIT)) oralig'ida bo'sh port yo'q. .env da FLOWLINK_PORT ni qo'lda yozing."
    sed -e "s|^FLOWLINK_PORT=.*|FLOWLINK_PORT=${port}|" \
        -e "s|^DJANGO_SECRET_KEY=.*|DJANGO_SECRET_KEY=$(gen_token 48)|" \
        -e "s|^DJANGO_SUPERUSER_PASSWORD=$|DJANGO_SUPERUSER_PASSWORD=$(gen_token 12)|" \
        -e "s|^DJANGO_DEBUG=.*|DJANGO_DEBUG=0|" \
        -e "s|^DJANGO_BEHIND_PROXY=.*|DJANGO_BEHIND_PROXY=1|" \
        .env.example | tr -d '\r' > .env
    chmod 600 .env
    if [ "$port" != "$DEFAULT_PORT" ]; then
        echo "    $DEFAULT_PORT band — keyingi bo'sh port tanlandi: $port"
    fi
    echo "    .env yaratildi: SECRET_KEY va admin paroli generatsiya qilindi, FLOWLINK_PORT=$port"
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

# ---------------------------------------------------------------------------
# flowlink_proxy tarmog'i: domen uchun boshqa loyihaning nginx konteyneri unga ulanadi.
# ---------------------------------------------------------------------------
PROXY_NETWORK=flowlink_proxy        # docker-compose.yml: networks.proxy
DOMAIN_CRON=/etc/cron.d/flowlink-domain
DOMAIN_LOG=/var/log/flowlink-domain.log

in_proxy_network() {   # $1 = konteyner: flowlink_proxy da-mi
    local nets
    nets="$(docker inspect "$1" --format '{{range $n, $_ := .NetworkSettings.Networks}} {{$n}} {{end}}' 2>/dev/null || true)"
    case " $nets " in *" $PROXY_NETWORK "*) return 0 ;; esac
    return 1
}

# 443-portni (host tomonida) egallagan, FlowLink'niki bo'lmagan konteyner;
# yoki .env dagi FLOWLINK_PROXY_CONTAINER.
proxy_container() {
    local name
    name="$(env_get FLOWLINK_PROXY_CONTAINER)"
    if [ -z "$name" ]; then
        name="$(docker ps --format '{{.Names}} {{.Ports}}' 2>/dev/null \
                | awk '$1 !~ /^flowlink-/ && /:443->/ { print $1; exit }' || true)"
    fi
    printf '%s' "$name"
}

link_proxy() {   # $1 = konteyner -> flowlink_proxy (bo'lmasa ulaydi)
    docker network inspect "$PROXY_NETWORK" >/dev/null 2>&1 || return 0
    in_proxy_network "$1" && return 0
    docker network connect "$PROXY_NETWORK" "$1"
    echo "$(date '+%F %T') $1 -> $PROXY_NETWORK tarmog'iga ulandi"
}

# Docker ishlatilayotgan tarmoqni o'chirmaydi va qayta yarata olmaydi: compose ishidan
# oldin boshqa loyihalarning konteynerlari vaqtincha uziladi, keyin qaytariladi.
PROXY_GUESTS=()
leave_proxy_network() {
    local name owner
    for name in $(docker network inspect -f '{{range .Containers}}{{.Name}} {{end}}' "$PROXY_NETWORK" 2>/dev/null || true); do
        owner="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$name" 2>/dev/null || true)"
        [ "$owner" = flowlink ] && continue
        if docker network disconnect "$PROXY_NETWORK" "$name" >/dev/null 2>&1; then
            PROXY_GUESTS+=("$name")
            echo "    $name vaqtincha $PROXY_NETWORK tarmog'idan uzildi"
        fi
    done
}

back_to_proxy_network() {
    local name
    for name in ${PROXY_GUESTS[@]+"${PROXY_GUESTS[@]}"}; do
        if docker network connect "$PROXY_NETWORK" "$name" >/dev/null 2>&1; then
            echo "    $name yana $PROXY_NETWORK tarmog'ida"
        fi
    done
    PROXY_GUESTS=()
}

# Domen sozlangan bo'lsa (cron fayli bor), o'sha nginx tarmoqda bo'lsin.
relink_domain() {
    local proxy
    [ -f "$DOMAIN_CRON" ] && [ -n "$(env_get FLOWLINK_DOMAIN)" ] || return 0
    proxy="$(proxy_container)"
    [ -n "$proxy" ] || return 0
    link_proxy "$proxy" >/dev/null 2>&1 || true
}

domain_ready() { [ -f "$DOMAIN_CRON" ] && [ -n "$(env_get FLOWLINK_DOMAIN)" ]; }

summary() {
    local port=$1 old_port=$2 ip admin_user admin_info domain_info=""
    ip="$(hostname -I 2>/dev/null | awk '{ print $1 }' || true)"
    ip="${ip:-SERVER_IP}"
    admin_user="$(env_get DJANGO_SUPERUSER_USERNAME)"
    if [ -n "$admin_user" ] && [ -n "$(env_get DJANGO_SUPERUSER_PASSWORD)" ]; then
        admin_info="login: $admin_user, parol: .env dagi DJANGO_SUPERUSER_PASSWORD
              (ko'rish: grep SUPERUSER_PASSWORD $(printf '%q' "$(pwd)/.env"))"
    else
        admin_info="yaratish: $SELF manage createsuperuser"
    fi
    local domain=""
    if domain_ready; then
        domain="$(env_get FLOWLINK_DOMAIN)"
        domain_info="
 Domen:       http://$domain/__viewer__/  (https ham ishlaydi)"
    fi
    cat <<EOF

==========================================================================
 FlowLink ishlayapti. Hostdagi portlari: $port (dashboard), ${DEVICE_PORTS// /, } (qurilma)

 Qurilma (Rtu.Config.exe -> Host):   $ip${domain:+  yoki  $domain}
   Faqat IP yoki domen — http:// va portsiz: firmware manzilni o'zi quradi
   (http://HOST:2052/task/..., :2082, :8880). Bulutli serverda bu ichki IP
   bo'lishi mumkin — public IP ni yozing. Provayder firewall'ida (security
   group) $port, ${DEVICE_PORTS// /, }/tcp ochiq bo'lsin.

 Dashboard:   http://$ip:$port/__viewer__/$domain_info
 Admin:       $admin_info
 Loglar:      $SELF logs
 Zaxira:      $SELF backup
==========================================================================
EOF
    if [ "$port" != "$old_port" ]; then
        cat <<EOF

 !!! DIQQAT: $old_port band edi, shuning uchun port $port ga o'zgartirildi.
 !!! Kompyuteringizdagi .env faylida ham FLOWLINK_PORT=$port qiling —
 !!! aks holda papkani qayta yuklaganda eski port qaytib qoladi.
EOF
    fi
}

cmd_up() {
    require_docker
    take_lock

    say "1/4  Sozlamalar (.env)"
    if [ -f .env ]; then
        sed -i 's/\r$//' .env
        echo "    mavjud .env ishlatiladi"
    else
        create_env
    fi
    # Maxfiy kalit va parol: faqat egasi o'qiy oladi (scp bilan yuklanganda 644 bo'lib qoladi).
    chmod 600 .env

    local port old_port secret free hint ours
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
    old_port="$port"
    ours="$(our_port)"
    if [ "$ours" = "$port" ]; then
        echo "    port $port — FlowLink'ning o'zi ishlatyapti"
    elif port_in_use "$port"; then
        free="$(pick_free_port || true)"
        if [ -z "$ours" ] && [ -n "$free" ] && is_first_install; then
            # Birinchi o'rnatish: qurilma hali sozlanmagan — bo'sh portni o'zimiz tanlaymiz.
            set_env FLOWLINK_PORT "$free"
            port="$free"
            echo "    port $old_port band — bo'sh port tanlandi va .env ga yozildi: $port"
        else
            # Qurilma eski portga sozlangan bo'lishi mumkin — o'zboshimchalik bilan o'zgartirmaymiz.
            hint=""
            if [ -n "$ours" ]; then
                hint=" FlowLink hozir $ours portida ishlayapti: .env da FLOWLINK_PORT=$ours qiling."
            elif [ -n "$free" ]; then
                hint=" Bo'sh port: $free (.env da FLOWLINK_PORT=$free qiling, qurilma Host'ini ham yangilang)."
            fi
            die "Port $port boshqa dastur/loyiha tomonidan band.$hint Keyin qayta ishga tushiring."
        fi
    else
        echo "    port $port bo'sh"
    fi
    local dp
    for dp in $DEVICE_PORTS; do
        if port_in_use "$dp" && ! ours_publishes "$dp"; then
            die "Qurilma porti $dp boshqa dastur/loyiha tomonidan band (ko'rish: ss -ltnp | grep :$dp). Qurilma firmware'i faqat ${DEVICE_PORTS// /, } portlariga ulanadi — o'sha dasturni boshqa portga o'tkazing. FlowLink o'zgartirilmadi."
        fi
    done
    echo "    qurilma portlari ${DEVICE_PORTS// /, } — bo'sh (yoki FlowLink'niki)"

    say "3/4  Image'larni yig'ish va konteynerlarni ishga tushirish"
    # Let's Encrypt tekshiruvi papkasi (nginx'ga mount qilinadi; domen bo'lmasa bo'sh turadi).
    mkdir -p certbot/www
    chmod 755 certbot certbot/www 2>/dev/null || true
    compose build || die "Image yig'ilmadi — yuqoridagi xatoni ko'ring."
    leave_proxy_network
    if ! compose up -d --remove-orphans; then
        back_to_proxy_network
        compose ps || true
        compose logs --tail=80 app nginx || true
        die "Ishga tushmadi — yuqoridagi loglarni ko'ring."
    fi
    back_to_proxy_network

    say "4/4  Tekshiruv"
    wait_ready "$port"
    for dp in $DEVICE_PORTS; do
        http_ok "$dp" || die "Qurilma porti $dp javob bermadi: $SELF logs nginx"
    done
    echo "    qurilma portlari ${DEVICE_PORTS// /, }  ->  ok"
    relink_domain
    # Faqat FlowLink'ning eski (dangling) image'lari tozalanadi — boshqa loyihalarniki emas.
    docker image prune -f --filter "label=uz.flowlink.project=flowlink" >/dev/null 2>&1 || true

    # .env da FLOWLINK_DOMAIN bo'lsa — domen ham (har safar: faqat to'g'ri bo'lmagani tuzatiladi).
    # Domen qadami muvaffaqiyatsiz bo'lsa ham FlowLink http://IP:PORT da ishlayveradi.
    local domain domain_failed=""
    domain="$(env_get FLOWLINK_DOMAIN)"
    if [ -n "$domain" ]; then
        say "Domen: $domain"
        # Alohida jarayon: "set -e" unda ham to'liq ishlaydi (|| ichidagi subshell'da o'chadi).
        FLOWLINK_LOCK_HELD=1 bash "$(pwd)/flowlink.sh" domain "$domain" || domain_failed=1
    fi
    summary "$port" "$old_port"
    if [ -n "$domain_failed" ]; then
        cat <<EOF

 !!! Domen ($domain) hali sozlanmadi — sababi yuqorida "XATO:" qatorida.
 !!! FlowLink baribir ishlayapti: http://SERVER_IP:$port
 !!! Tuzatgach (masalan, DNS A yozuvi qo'shilgach) qayta: $SELF up
EOF
    fi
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
    if domain_ready; then
        echo "Domen: https://$(env_get FLOWLINK_DOMAIN)/__viewer__/"
    fi
}

cmd_down() {
    require_docker
    take_lock
    # Domen uchun ulangan boshqa loyihaning nginx'i uziladi, aks holda tarmoq o'chmaydi.
    # Keyingi "up" (yoki cron, bir daqiqada) uni qayta ulaydi.
    leave_proxy_network
    compose down
}

cmd_manage() {
    require_docker
    [ $# -gt 0 ] || die "Buyruq bering, masalan: $SELF manage createsuperuser"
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

# ==========================================================================
# Domen: https://DOMEN -> 80/443 ni egallagan boshqa loyihaning nginx konteyneri -> FlowLink
#
#   bash flowlink.sh domain flowlink.example.uz   sozlash (qayta ishga tushirish xavfsiz)
#   bash flowlink.sh domain-remove                hammasini qaytarish
#   cron: domain-renew (sertifikat, kuniga 2 marta), domain-link (tarmoq, har daqiqa)
#
# O'sha loyihada o'zgaradigani — boshqa hech narsasiga (compose fayllari, volume'lari,
# sertifikatlari, certbot'i) tegilmaydi, konteyneri qayta ishga tushirilmaydi:
#   1. Uning nginx konteyneri FlowLink'ning ichki tarmog'i flowlink_proxy ga ulanadi
#      ("docker network connect"). Tarmoq internal: marshrut, port va nomlari o'zgarmaydi.
#      Konteyner qayta yaratilsa tarmoqdan chiqadi — cron bir daqiqada qayta ulaydi.
#   2. Nginx sozlamalari papkasiga (templates yoki conf.d) bitta fayl zz-flowlink.conf
#      (.template) va bitta papka flowlink/ (https qismi va sertifikat).
#   3. "nginx -s reload" (to'xtatmasdan), doim "nginx -t" dan keyin. Tekshiruv o'tmasa
#      yoki o'sha nginx'dagi saytlarning javob kodlari o'zgarsa — hamma fayl avvalgi
#      holatiga qaytariladi.
# Bu fayllar o'sha nginx ishga tushishiga to'sqinlik qilmaydi: FlowLink nomi so'rov
# vaqtida aniqlanadi, https qismi wildcard include bilan o'qiladi (papka yo'q bo'lsa ham).
# Sertifikat: Let's Encrypt (certbot Docker image'i), FlowLink'ning ./certbot papkasida.
# ==========================================================================
PROXY_UPSTREAM=http://flowlink-gateway:8081   # FlowLink nginx: flowlink_proxy dagi nomi, ichki port
CONF_NAME=zz-flowlink.conf
CERTBOT_IMAGE="${FLOWLINK_CERTBOT_IMAGE:-certbot/certbot:latest}"
DOMAIN_RE='^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}$'

proxy_env() {   # $1 = nom, $2 = standart: nginx konteynerining muhit o'zgaruvchisi
    local value
    value="$(grep -E "^$1=" <<< "$PROXY_ENV" | tail -n 1 | cut -d= -f2- || true)"
    printf '%s' "${value:-$2}"
}

# O'sha nginx sozlamalarini qayerdan o'qiydi -> MAIN_CONF (server fayli), LIVE_CONF
# (templates rejimida ishlayotgan konteynerdagi nusxa), READ_DIR, OWN_DIR, OWN_DIR_IN_NGINX.
detect_proxy_layout() {
    local tdir tsuffix odir confd="" etcn="" tmpl="" src dst name
    PROXY_ENV="$(docker inspect "$PROXY" --format '{{range .Config.Env}}{{println .}}{{end}}')"
    tdir="$(proxy_env NGINX_ENVSUBST_TEMPLATE_DIR /etc/nginx/templates)"
    tsuffix="$(proxy_env NGINX_ENVSUBST_TEMPLATE_SUFFIX .template)"
    odir="$(proxy_env NGINX_ENVSUBST_OUTPUT_DIR /etc/nginx/conf.d)"
    while IFS='|' read -r src dst; do
        { [ -n "$dst" ] && [ -d "$src" ]; } || continue
        case "$dst" in
            /etc/nginx/conf.d) confd="$src" ;;
            /etc/nginx) etcn="$src" ;;
            "$tdir") tmpl="$src" ;;
        esac
    done < <(docker inspect "$PROXY" --format '{{range .Mounts}}{{.Source}}|{{.Destination}}{{println}}{{end}}')
    if [ -z "$confd" ] && [ -n "$etcn" ] && [ -d "$etcn/conf.d" ]; then confd="$etcn/conf.d"; fi

    # "zz-": nginx conf.d/*.conf ni nom tartibida o'qiydi va har port uchun birinchi
    # server standart (noma'lum nomlar, IP orqali so'rovlar) bo'ladi. Biznikini oxirida.
    if [ -n "$confd" ]; then
        MAIN_CONF="$confd/$CONF_NAME"
        LIVE_CONF=""
        READ_DIR=/etc/nginx/conf.d
        OWN_DIR="$confd/flowlink"
        OWN_DIR_IN_NGINX=/etc/nginx/conf.d/flowlink
    elif [ -n "$tmpl" ] && docker exec "$PROXY" test -f /docker-entrypoint.d/20-envsubst-on-templates.sh; then
        # Rasmiy nginx image'i har ishga tushishda templates dan conf.d yasaydi; o'sha fayl
        # hozir ishlayotgan konteynerning conf.d siga ham yoziladi.
        MAIN_CONF="$tmpl/$CONF_NAME$tsuffix"
        LIVE_CONF="$odir/$CONF_NAME"
        READ_DIR="$odir"
        OWN_DIR="$tmpl/flowlink"
        OWN_DIR_IN_NGINX="$tdir/flowlink"
        # envsubst konteynerdagi o'zgaruvchilarni almashtiradi: ularning birortasi
        # faylimizdagi nginx o'zgaruvchisi bilan bir xil nomda bo'lmasin.
        for name in host remote_addr scheme request_uri flowlink_upstream; do
            if grep -q "^$name=" <<< "$PROXY_ENV"; then
                die "$PROXY konteynerida '$name' muhit o'zgaruvchisi bor — envsubst uni FlowLink fayliga qo'yib yuboradi. Hech narsa o'zgartirilmadi."
            fi
        done
    else
        echo "$PROXY da /etc/nginx/conf.d ham, templates ham server papkasi emas — konteyner ichiga" >&2
        echo "yozilgan fayl keyingi ishga tushishda yo'qoladi. Uning mount'lari:" >&2
        docker inspect "$PROXY" --format '{{range .Mounts}}    {{.Source}} -> {{.Destination}}{{println}}{{end}}' >&2
        die "Hech narsa o'zgartirilmadi."
    fi
}

# nginx -T: nom ($1, standart DOMAIN) FlowLink'niki bo'lmagan server_name da bormi.
name_taken() {
    awk -v d="${1:-$DOMAIN}" -v ours="$READ_DIR/$CONF_NAME" -v own="$OWN_DIR_IN_NGINX/" '
        /^# configuration file / { f = $4; sub(/:$/, "", f); next }
        $1 == "server_name" && f != ours && index(f, own) != 1 {
            for (i = 2; i <= NF; i++) {
                t = $i; stop = (t ~ /;/); sub(/;.*/, "", t)
                if (t == d) found = 1
                if (stop) break
            }
        }
        END { exit !found }' <<< "$PROXY_CONFIG"
}

# nginx -T: o'sha nginx'dagi saytlar nomlari (FlowLink fayllaridagilarsiz, "_", localhost va
# wildcard'larsiz), 8 tagacha.
site_names() {
    awk -v d="$DOMAIN" -v ours="$READ_DIR/$CONF_NAME" -v own="$OWN_DIR_IN_NGINX/" '
        /^# configuration file / { f = $4; sub(/:$/, "", f); next }
        $1 == "server_name" && f != ours && index(f, own) != 1 {
            for (i = 2; i <= NF; i++) {
                t = $i; stop = (t ~ /;/); sub(/;.*/, "", t)
                if (t != d && t != "localhost" && t ~ /^[A-Za-z0-9.-]+\.[A-Za-z0-9-]+$/ && !seen[t]++) {
                    print t
                    if (++n == 8) exit
                }
                if (stop) break
            }
        }' <<< "$PROXY_CONFIG"
}

domain_ipv4() {   # $1 = domen -> uning IPv4 manzillari (bo'sh joy bilan)
    # ahostsv4 — glibc (Ubuntu/Debian); boshqa tizimlarda oddiy "hosts" (IPv6 manzillarsiz).
    { getent ahostsv4 "$1" 2>/dev/null || getent hosts "$1" 2>/dev/null || true; } \
        | awk '$1 !~ /:/ { print $1 }' | sort -u | tr '\n' ' ' | sed 's/ *$//'
}

# 80-portga "Host: IP" bilan kelgan so'rovlar ham FlowLink'ga (Rtu.Config.exe da Host maydoniga
# portsiz faqat IP yozilganda). .env FLOWLINK_PORT80_IP: bo'sh = domenning IPv4 lari,
# off = o'chirilgan, yoki IP lar ro'yxati.
port80_ip_list() {   # $1 = domenning IP lari -> tanlangan IPv4 lar
    local want ip out=""
    local -a list=()
    want="$(env_get FLOWLINK_PORT80_IP)"
    case "$want" in
        off|OFF|Off|no|0) return 0 ;;
        "") want="$1" ;;
    esac
    read -r -a list <<< "${want//,/ }"
    for ip in ${list[@]+"${list[@]}"}; do
        if ! [[ "$ip" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; then
            echo " DIQQAT: FLOWLINK_PORT80_IP dagi \"$ip\" IPv4 manzil emas — o'tkazib yuborildi." >&2
            continue
        fi
        case "$ip" in 127.*|0.*) continue ;; esac
        case " $out " in *" $ip "*) ;; *) out="${out:+$out }$ip" ;; esac
    done
    printf '%s' "$out"
}

http_code() {   # $1 = URL, $2 = host:port (127.0.0.1 ga)
    local code
    code="$(curl -sk -o /dev/null -w '%{http_code}' --max-time 8 --resolve "$2:127.0.0.1" "$1" 2>/dev/null || true)"
    printf '%s' "${code:-000}"
}

# O'sha nginx'dagi saytlarning javob kodlari: har o'zgarishdan oldin va keyin solishtiriladi.
# Noma'lum nom faqat http da (u standart serverni ko'rsatadi; https da o'sha loyihaning
# ilovasiga borib xato yozdirmasin).
sites_snapshot() {
    local name
    printf '(boshqa nom) http=%s\n' "$(http_code http://flowlink-check.invalid/ flowlink-check.invalid:80)"
    for name in $SITE_NAMES; do
        printf '%s http=%s https=%s\n' "$name" \
            "$(http_code "http://$name/" "$name:80")" "$(http_code "https://$name/" "$name:443")"
    done
}

verify_sites() {
    local now attempt
    for attempt in 1 2 3; do
        now="$(sites_snapshot)"
        [ "$now" = "$SITES_BEFORE" ] && return 0
        sleep 3
    done
    echo "    $PROXY dagi saytlar javobi o'zgardi (avval / hozir):" >&2
    printf '%s\n' "$SITES_BEFORE" | sed 's/^/      avval: /' >&2
    printf '%s\n' "$now" | sed 's/^/      hozir: /' >&2
    return 1
}

proxy_nginx_check() { docker exec "$PROXY" nginx -t >/dev/null 2>&1; }

RELOADED=""
proxy_nginx_reload() {   # faqat signal: yangi worker'lar ishga tushadi, eskilari so'rovlarini tugatadi
    docker exec "$PROXY" nginx -s reload >/dev/null 2>&1
    RELOADED=1
    sleep 3
}

# templates rejimi: ishlayotgan konteynerga ham shablon bilan bir xil fayl (unda
# konteyner o'zgaruvchilari yo'q, envsubst ham aynan shu faylni yasaydi).
sync_live_conf() {
    [ -n "$LIVE_CONF" ] || return 0
    if [ -f "$MAIN_CONF" ]; then
        docker exec -i "$PROXY" sh -c 'cat > "$1"' sh "$LIVE_CONF" < "$MAIN_CONF"
    else
        docker exec "$PROXY" rm -f "$LIVE_CONF"
    fi
}

# Juft argumentlar: server fayli va yangi mazmuni (fayl) yoki "-" (o'chirish). Hammasi
# joyiga qo'yiladi, keyin nginx -t -> reload -> saytlar tekshiruvi. Biror qadam o'tmasa,
# hamma fayl avvalgi holatiga qaytariladi va skript to'xtaydi.
replace_files() {
    local backup index=0 dest new mode
    local -a pairs=("$@")
    backup="$(mktemp -d)"
    while [ "$index" -lt "${#pairs[@]}" ]; do
        dest="${pairs[$index]}"
        if [ -e "$dest" ]; then cp -p "$dest" "$backup/$index"; fi
        index=$((index + 2))
    done
    index=0
    while [ "$index" -lt "${#pairs[@]}" ]; do
        dest="${pairs[$index]}"
        new="${pairs[$((index + 1))]}"
        if [ "$new" = "-" ]; then
            rm -f "$dest"
        else
            mode=644
            case "$dest" in *.pem) mode=600 ;; esac
            install -m "$mode" "$new" "$dest"
        fi
        index=$((index + 2))
    done
    sync_live_conf

    local problem=""
    if ! proxy_nginx_check; then
        docker exec "$PROXY" nginx -t >&2 || true
        problem="nginx FlowLink fayllarini qabul qilmadi (nginx -t); nginx qayta yuklanmadi"
    else
        proxy_nginx_reload
        verify_sites || problem="$PROXY dagi saytlar javobi o'zgardi"
    fi
    if [ -z "$problem" ]; then
        rm -rf "$backup"
        return 0
    fi

    index=0
    while [ "$index" -lt "${#pairs[@]}" ]; do
        dest="${pairs[$index]}"
        if [ -e "$backup/$index" ]; then cp -p "$backup/$index" "$dest"; else rm -f "$dest"; fi
        index=$((index + 2))
    done
    sync_live_conf
    rm -rf "$backup"
    if [ -n "$RELOADED" ] && proxy_nginx_check; then proxy_nginx_reload; fi
    die "$problem. Hamma fayl avvalgi holatiga qaytarildi."
}

render() {   # stdin -> stdout, o'rinbosarlar to'ldiriladi
    sed -e "s|__DOMAIN__|$DOMAIN|g" -e "s|__OWN_DIR__|$OWN_DIR_IN_NGINX|g" \
        -e "s|__UPSTREAM__|$PROXY_UPSTREAM|g" -e "s|^__HTTP2__$|$HTTP2_LINE|"
}

# 80-port server bloki (qurilma, Let's Encrypt tekshiruvi, admin); $1 = server_name qiymati.
http_server_text() {
    render <<'NGINX' | sed "s|__NAMES__|$1|g"
server {
    listen 80;
    server_name __NAMES__;

    resolver 127.0.0.11 valid=10s ipv6=off;
    set $flowlink_upstream __UPSTREAM__;

    client_max_body_size 50m;
    underscores_in_headers on;
    ignore_invalid_headers off;

    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_read_timeout 120s;

    # Hammasi oddiy HTTP da, redirect'siz: qurilma (2G modem TLS gapirmaydi), dashboard,
    # Let's Encrypt tekshiruvi. https://__DOMAIN__ qo'shimcha, majburiy emas.
    location / {
        proxy_pass $flowlink_upstream;
    }
}
NGINX
}

# Asosiy fayl: domenning (va PORT80_IPS bo'lsa, IP ning) 80-port bloki va https qismining include'i.
main_conf_text() {
    render <<'NGINX'
# FlowLink (__DOMAIN__) — FlowLink loyihasining flowlink.sh skripti yozgan (u qayta yozishi
# mumkin); "bash flowlink.sh domain-remove" olib tashlaydi. FlowLink o'z Docker
# konteynerlarida ishlaydi; bu nginx faqat uning domenini (va 80-portda "Host: server IP"
# so'rovlarini) __UPSTREAM__ ga (Docker tarmog'i flowlink_proxy orqali) uzatadi.
# Bu fayl nginx ishga tushishiga to'sqinlik qilmaydi: nom so'rov vaqtida aniqlanadi,
# https qismi esa wildcard include bilan o'qiladi (papka bo'sh yoki yo'q bo'lsa ham bo'ladi).
NGINX
    echo
    http_server_text "$DOMAIN"
    if [ -n "${PORT80_IPS:-}" ]; then
        cat <<'NGINX'

# Qurilma uchun (80-port): Host maydonida faqat IP bo'lgan so'rovlar va Host sarlavhasiz
# (HTTP/1.0) so'rovlar ham FlowLink'ga — '""' Host'siz so'rovni bildiradi. Boshqa nomlar
# avvalgidek shu nginx'ning standart serverida qoladi.
NGINX
        http_server_text "$PORT80_IPS${HOSTLESS:+ \"\"}"
    fi
    render <<'NGINX'

# https: sertifikat olingach yoziladi, uning yonida.
include __OWN_DIR__/*.conf;
NGINX
}

https_conf_text() {
    render <<'NGINX'
# FlowLink (__DOMAIN__) https orqali — flowlink.sh yozgan; sertifikat shu papkada, u yangilab turadi.

server {
    listen 443 ssl;
__HTTP2__
    server_name __DOMAIN__;

    ssl_certificate     __OWN_DIR__/fullchain.pem;
    ssl_certificate_key __OWN_DIR__/privkey.pem;

    resolver 127.0.0.11 valid=10s ipv6=off;
    set $flowlink_upstream __UPSTREAM__;

    client_max_body_size 50m;
    underscores_in_headers on;
    ignore_invalid_headers off;

    location / {
        proxy_pass $flowlink_upstream;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 120s;
    }
}
NGINX
}

# Bizning papkamiz (https qismi va sertifikat). O'sha loyiha papkasi git'da bo'lishi
# mumkin — ichidagi hamma narsa u yerda e'tiborsiz qoladi.
make_own_dir() {
    mkdir -p "$OWN_DIR"
    chmod 700 "$OWN_DIR"
    printf '*\n' > "$OWN_DIR/.gitignore"
}

run_certbot() {
    mkdir -p certbot/conf certbot/www
    chmod 700 certbot/conf
    chmod 755 certbot certbot/www
    docker run --rm \
        -v "$(pwd)/certbot/conf:/etc/letsencrypt" \
        -v "$(pwd)/certbot/www:/var/www/certbot" \
        "$CERTBOT_IMAGE" "$@"
}

# Sertifikat va https qismi bizning papkaga — biror narsa farq qilsa (eski versiyaning
# https-redirect.inc fayli olib tashlanadi: 80-portda redirect yo'q).
# Hech narsa o'zgarmasa 1 qaytaradi.
install_https() {
    local live="certbot/conf/live/$DOMAIN" https_new pairs=()
    if ! cmp -s "$live/fullchain.pem" "$OWN_DIR/fullchain.pem" || ! cmp -s "$live/privkey.pem" "$OWN_DIR/privkey.pem"; then
        pairs+=("$OWN_DIR/fullchain.pem" "$live/fullchain.pem" "$OWN_DIR/privkey.pem" "$live/privkey.pem")
    fi
    https_new="$(mktemp)"
    https_conf_text > "$https_new"
    cmp -s "$https_new" "$OWN_DIR/https.conf" || pairs+=("$OWN_DIR/https.conf" "$https_new")
    [ ! -e "$OWN_DIR/https-redirect.inc" ] || pairs+=("$OWN_DIR/https-redirect.inc" -)
    if [ "${#pairs[@]}" -eq 0 ]; then
        rm -f "$https_new"
        return 1
    fi
    replace_files "${pairs[@]}"
    rm -f "$https_new"
}

# $1 = setup | renew | remove, $2 = domen (bo'sh bo'lsa .env dagi FLOWLINK_DOMAIN).
domain_prepare() {
    [ "$(id -u)" = 0 ] || die "root kerak (boshqa loyihaning nginx papkasiga va /etc/cron.d ga yoziladi): sudo $SELF $CMD"
    require_docker
    [ -f .env ] || die ".env yo'q — avval: $SELF up"
    command -v curl >/dev/null 2>&1 || die "curl kerak: apt-get install -y curl"
    DOMAIN="${2:-$(env_get FLOWLINK_DOMAIN)}"
    DOMAIN="$(printf '%s' "$DOMAIN" | tr 'A-Z' 'a-z')"
    if [ "$1" != remove ]; then
        [ -n "$DOMAIN" ] || die "Domenni yozing, masalan: $SELF domain flowlink.example.uz"
        [[ "$DOMAIN" =~ $DOMAIN_RE ]] \
            || die "Domen noto'g'ri: '$DOMAIN' (masalan: flowlink.example.uz — http:// va / siz)"
    fi

    PROXY="$(proxy_container)"
    if [ -z "$PROXY" ]; then
        [ "$1" = remove ] && return 0
        die "443-portni hech bir Docker konteyneri egallamagan. 80/443 dagi nginx konteyneri nomini .env dagi FLOWLINK_PROXY_CONTAINER ga yozing."
    fi
    docker exec "$PROXY" nginx -v >/dev/null 2>&1 \
        || die "'$PROXY' nginx konteyneri emas. Domenni o'sha proxy'ning o'zida FlowLink portiga yo'naltiring (README: Domen)."
    detect_proxy_layout
    if ! PROXY_CONFIG="$(docker exec "$PROXY" nginx -T 2>/dev/null)"; then
        docker exec "$PROXY" nginx -t >&2 || true
        die "$PROXY dagi nginx sozlamasida hozirning o'zida xato bor (yuqorida) — avval o'sha loyihada tuzatilsin. Hech narsa o'zgartirilmadi."
    fi
    grep -Fq "include $READ_DIR/*.conf" <<< "$PROXY_CONFIG" \
        || die "$PROXY dagi nginx $READ_DIR/*.conf ni o'qimaydi. Hech narsa o'zgartirilmadi."

    # "http2 on;" nginx 1.25.1 dan beri bor; eskisida https usiz.
    NGINX_VERSION="$(docker exec "$PROXY" nginx -v 2>&1 | sed -n 's|.*nginx/\([0-9.]*\).*|\1|p')"
    HTTP2_LINE="    http2 on;"
    if [ -z "$NGINX_VERSION" ] || [ "$(printf '%s\n' 1.25.1 "$NGINX_VERSION" | sort -V | head -n 1)" != 1.25.1 ]; then
        HTTP2_LINE=""
    fi
    SITE_NAMES="$(site_names | tr '\n' ' ')"
    SITES_BEFORE="$(sites_snapshot)"
}

cmd_domain() {
    take_lock
    domain_prepare setup "${1:-}"
    [ -d /etc/cron.d ] || die "Serverda cron yo'q (sertifikatni yangilash uchun kerak): apt-get install -y cron"
    case "$(pwd)" in *[%\"\\]*) die "Loyiha papkasi yo'lida % \" yoki \\ bo'lmasin (cron uchun): $(pwd)" ;; esac

    local port gw ips local_ips server_ip ip match="" main_new probe email attempt body pub port80_info
    local -a account=()
    port="$(our_port)"
    { [ -n "$port" ] && http_ok "$port"; } || die "FlowLink ishlamayapti. Avval: $SELF up"
    gw="$(compose ps -q nginx 2>/dev/null || true)"
    { [ -n "$gw" ] && in_proxy_network "$gw"; } \
        || die "Serverda FlowLink'ning eski versiyasi (flowlink_proxy tarmog'i yo'q). Avval yangi fayllarni yuklab: $SELF up"
    if name_taken; then
        die "$DOMAIN $PROXY da boshqa sayt sifatida allaqachon sozlangan — yangi subdomen tanlang. Hech narsa o'zgartirilmadi."
    fi

    ips="$(domain_ipv4 "$DOMAIN")"
    local_ips=" $(hostname -I 2>/dev/null || true) "
    server_ip="$(printf '%s' "$local_ips" | awk '{ print $1 }')"
    [ -n "${ips// /}" ] || die "$DOMAIN DNS da hali yo'q. Domen panelida A yozuvi qo'shing: ${DOMAIN%%.*} -> ${server_ip:-SERVER_IP}; 5-10 daqiqadan keyin qayta ishga tushiring. Hech narsa o'zgartirilmadi."
    for ip in $ips; do
        case "$local_ips" in *" $ip "*) match=1 ;; esac
    done
    PORT80_IPS=""
    HOSTLESS=1   # IP bloki bo'lsa, unga Host'siz so'rovlar ham (server_name "")
    for ip in $(port80_ip_list "$ips"); do
        if name_taken "$ip"; then
            echo " DIQQAT: $ip $PROXY da boshqa sayt nomi sifatida sozlangan — 80-portdagi IP yo'naltirish unga qo'shilmadi." >&2
        else
            PORT80_IPS="${PORT80_IPS:+$PORT80_IPS }$ip"
        fi
    done

    if [ -n "$PORT80_IPS" ]; then
        port80_info="$PORT80_IPS  (http://IP/... ham FlowLink'ga)"
    else
        port80_info="qo'shilmaydi (FLOWLINK_PORT80_IP)"
    fi
    cat <<EOF

 Domen:          $DOMAIN  (DNS: $ips)
 80-port, IP:    $port80_info
 80/443 nginx:   $PROXY (nginx ${NGINX_VERSION:-?})
 Unga qo'shiladi: $MAIN_CONF${LIVE_CONF:+
                  (va ishlayotgan konteynerda $LIVE_CONF)}
                  $OWN_DIR/  (https qismi + sertifikat)
 Tekshiriladigan saytlar: ${SITE_NAMES:-(nomlar topilmadi)}
EOF
    if [ -z "$match" ]; then
        echo " DIQQAT: $DOMAIN -> $ips, bu serverning IP lari:${local_ips% }. Tekshiruv baribir sinab ko'radi."
    fi

    say "1/6  $PROXY -> $PROXY_NETWORK tarmog'i"
    link_proxy "$PROXY"
    in_proxy_network "$PROXY" || die "$PROXY ni $PROXY_NETWORK tarmog'iga ulab bo'lmadi."
    echo "    ulangan"

    say "2/6  http://$DOMAIN${PORT80_IPS:+ va http://${PORT80_IPS// / http://}} (80-port) -> $PROXY -> FlowLink"
    make_own_dir   # include'lari uchun papka (bo'sh bo'lsa ham bo'ladi)
    main_new="$(mktemp)"
    main_conf_text > "$main_new"
    if cmp -s "$main_new" "$MAIN_CONF" && { [ -z "$LIVE_CONF" ] || docker exec "$PROXY" test -f "$LIVE_CONF"; }; then
        echo "    o'z joyida"
    else
        replace_files "$MAIN_CONF" "$main_new"
        echo "    yozildi, tekshirildi (nginx -t, saytlar javobi) va qayta yuklandi"
    fi
    # Host'siz so'rovlarni o'sha nginx'ning boshqa serveri allaqachon olsa (server_name yo'q
    # blok), bizniki e'tiborsiz qolardi va nginx har safar ogohlantirardi — unda olib tashlanadi.
    if [ -n "$HOSTLESS" ] && docker exec "$PROXY" nginx -t 2>&1 | grep -q 'conflicting server name "" on [^ ]*:80'; then
        HOSTLESS=""
        main_conf_text > "$main_new"
        replace_files "$MAIN_CONF" "$main_new"
        echo "    DIQQAT: Host'siz so'rovlarni $PROXY ning boshqa serveri oladi — ular FlowLink'ga yo'naltirilmadi"
    fi
    rm -f "$main_new"

    say "3/6  Let's Encrypt tekshiruvi yo'li: http://$DOMAIN/.well-known/acme-challenge/"
    mkdir -p certbot/www/.well-known/acme-challenge
    chmod 755 certbot certbot/www certbot/www/.well-known certbot/www/.well-known/acme-challenge
    probe="flowlink-probe-$(gen_token 8)"
    printf '%s' "$probe" > "certbot/www/.well-known/acme-challenge/$probe"
    chmod 644 "certbot/www/.well-known/acme-challenge/$probe"
    body=""
    for attempt in 1 2 3 4 5; do
        body="$(curl -s --max-time 10 "http://$DOMAIN/.well-known/acme-challenge/$probe" 2>/dev/null || true)"
        [ "$body" = "$probe" ] && break
        sleep 2
    done
    rm -f "certbot/www/.well-known/acme-challenge/$probe"
    if [ "$body" != "$probe" ]; then
        echo "    http://$DOMAIN/.well-known/acme-challenge/ FlowLink'ga yetib kelmadi." >&2
        echo "    $DOMAIN ning A yozuvi shu serverga qaraganini tekshiring: nslookup $DOMAIN" >&2
        die "Sertifikat so'ralmadi (Let's Encrypt limitlari sarflanmadi). http://$DOMAIN sozlamasi qoldi; DNS tuzalgach qayta: $SELF domain $DOMAIN"
    fi
    echo "    ishlayapti"

    say "4/6  Let's Encrypt sertifikati: $DOMAIN"
    email="$(env_get CERTBOT_EMAIL)"
    if [ -n "$email" ]; then account=(--email "$email" --no-eff-email); else account=(--register-unsafely-without-email); fi
    run_certbot certonly --webroot -w /var/www/certbot -d "$DOMAIN" --cert-name "$DOMAIN" \
        --keep-until-expiring --agree-tos --non-interactive "${account[@]}" \
        || die "Let's Encrypt sertifikat bermadi — yuqoridagi xabarni ko'ring. http://$DOMAIN ishlashda davom etadi."
    [ -f "certbot/conf/live/$DOMAIN/fullchain.pem" ] || die "certbot certbot/conf/live/$DOMAIN da sertifikat yaratmadi."

    say "5/6  https://$DOMAIN -> $PROXY -> FlowLink"
    make_own_dir
    if install_https; then
        echo "    yozildi, tekshirildi (nginx -t, saytlar javobi) va qayta yuklandi"
    else
        echo "    o'z joyida"
        if [ -z "$RELOADED" ]; then
            # Fayllar to'g'ri edi, lekin ishlayotgan nginx ularsiz ishga tushgan bo'lishi mumkin.
            proxy_nginx_check || { docker exec "$PROXY" nginx -t >&2 || true; die "nginx -t xato; qayta yuklanmadi."; }
            proxy_nginx_reload
            verify_sites || die "$PROXY dagi saytlar javobi o'zgardi — tekshiring: docker logs --tail 50 $PROXY"
        fi
    fi

    say "6/6  .env, cron va tekshiruv"
    set_env FLOWLINK_DOMAIN "$DOMAIN"
    # .env o'zgargan bo'lsa app qayta yaratiladi (Django https://$DOMAIN ga ishonadi); aks holda hech narsa qilmaydi.
    compose up -d app || die "app qayta ishga tushmadi: $SELF logs app"
    wait_ready "$port"
    cat > "$DOMAIN_CRON" <<CRON
# FlowLink ($DOMAIN) — $PROXY orqali ($(pwd)/flowlink.sh). Hammasini olib tashlash:
#   bash $(pwd)/flowlink.sh domain-remove
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
23 3,15 * * * root bash "$(pwd)/flowlink.sh" domain-renew >> $DOMAIN_LOG 2>&1
* * * * * root bash "$(pwd)/flowlink.sh" domain-link >> $DOMAIN_LOG 2>&1
CRON
    chmod 644 "$DOMAIN_CRON"
    echo "    cron: $DOMAIN_CRON (sertifikat kuniga 2 marta, tarmoq har daqiqa; log: $DOMAIN_LOG)"

    # Sertifikat haqiqatan tekshiriladi (faqat avtomatik sinovda soxta sertifikat qabul qilinadi).
    local -a tls=()
    [ -z "${FLOWLINK_INSECURE_TLS_FOR_TESTS:-}" ] || tls=(-k)
    body=""
    for attempt in 1 2 3 4 5; do
        body="$(curl -fsS ${tls[@]+"${tls[@]}"} --max-time 10 "https://$DOMAIN/__health__/" 2>/dev/null || true)"
        [ "$body" = ok ] && break
        sleep 2
    done
    if [ "$body" != ok ]; then
        curl -fsS --max-time 10 -o /dev/null "https://$DOMAIN/__health__/" || true
        die "https://$DOMAIN javob bermadi: $SELF logs nginx; docker logs --tail 50 $PROXY"
    fi
    pub="${PORT80_IPS%% *}"
    pub="${pub:-${ips%% *}}"
    cat <<EOF

==========================================================================
 https://$DOMAIN ishlayapti.

 Dashboard:  https://$DOMAIN/__viewer__/
 Admin:      https://$DOMAIN/admin/   (login va parol o'sha-o'sha)
 Qurilma (Rtu.Config.exe -> Host):  $DOMAIN  yoki  $pub   (http:// va portsiz;
   firmware o'zi :2052 / :2082 / :8880 ga ulanadi — ular to'g'ridan-to'g'ri FlowLink'da)
 Brauzer: http://$DOMAIN/__viewer__/ (80-port, redirect'siz) yoki https://

 $PROXY da o'zgargani: $PROXY_NETWORK tarmog'i, $MAIN_CONF, $OWN_DIR/
 Sertifikat o'zi yangilanadi (cron). Hammasini qaytarish: $SELF domain-remove
==========================================================================
EOF
}

cmd_domain_renew() {
    take_lock
    domain_ready || exit 0
    domain_prepare renew
    if [ ! -f "$OWN_DIR/https.conf" ]; then
        echo "$(date '+%F %T') $PROXY da FlowLink fayllari yo'q (o'sha loyiha papkasi almashganmi?). Qayta: $SELF domain $DOMAIN" >&2
        exit 0
    fi
    run_certbot renew --webroot -w /var/www/certbot --quiet
    if install_https; then
        echo "$(date '+%F %T') $DOMAIN sertifikati yangilandi"
    fi
}

cmd_domain_link() {
    try_lock || exit 0
    command -v docker >/dev/null 2>&1 || exit 0
    relink_domain_verbose
}

relink_domain_verbose() {
    local proxy
    domain_ready || return 0
    proxy="$(proxy_container)"
    [ -n "$proxy" ] || return 0
    link_proxy "$proxy" || true
}

cmd_domain_remove() {
    take_lock
    domain_prepare remove
    local file pairs=()
    if [ -n "$PROXY" ]; then
        say "$PROXY sozlamalaridagi FlowLink fayllari"
        pairs=("$MAIN_CONF" -)
        for file in https.conf https-redirect.inc fullchain.pem privkey.pem; do
            pairs+=("$OWN_DIR/$file" -)
        done
        replace_files "${pairs[@]}"
        rm -f "$OWN_DIR/.gitignore"
        rmdir "$OWN_DIR" 2>/dev/null || true
        echo "    o'chirildi: $MAIN_CONF, $OWN_DIR/"
        if in_proxy_network "$PROXY"; then
            docker network disconnect "$PROXY_NETWORK" "$PROXY"
            echo "    uzildi: $PROXY <- $PROXY_NETWORK"
        fi
    else
        echo "    443-portdagi nginx konteyneri topilmadi — uning fayllariga tegilmadi."
    fi
    rm -f "$DOMAIN_CRON"
    echo "    o'chirildi: $DOMAIN_CRON"
    # Aks holda keyingi "up" domenni qaytadan sozlaydi.
    if [ -n "$(env_get FLOWLINK_DOMAIN)" ]; then
        set_env FLOWLINK_DOMAIN ""
        echo "    .env: FLOWLINK_DOMAIN bo'shatildi"
    fi
    echo
    echo "Domen olib tashlandi. Sertifikat FlowLink'ning ./certbot papkasida qoldi."
    echo "FlowLink http://SERVER_IP:$(our_port) da ishlashda davom etadi."
    echo "Kompyuteringizdagi .env da ham FLOWLINK_DOMAIN ni bo'shating — aks holda papkani"
    echo "qayta yuklab \"up\" qilganda domen qaytib sozlanadi."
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
  sudo bash flowlink.sh domain <domen>     https://domen (80/443 boshqa loyiha nginx'ida bo'lsa)
  sudo bash flowlink.sh domain-remove      domenni olib tashlash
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
    down | stop)           cmd_down ;;
    domain)                cmd_domain "${1:-}" ;;
    domain-renew)          cmd_domain_renew ;;
    domain-link)           cmd_domain_link ;;
    domain-remove)         cmd_domain_remove ;;
    *)                     usage ;;
esac
