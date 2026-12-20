# FlowLink RTU capture server (Django)

FLOWLINK ONLINE (RTU-GSM900) qurilmasidan kelgan **har qanday HTTP so'rovni
to'liq qabul qiladi, saqlaydi va 200 OK qaytaradi**. Qurilma aynan nima
yuborishini ko'rish va protokolni ochish uchun mo'ljallangan.

## Nima qiladi
- Qurilma yuborgan **har qanday yo'l** va **har qanday metod**ni (POST/GET/…) ushlaydi.
- Xom tanani (har bir bayt) bazaga **va** `captures/` papkasiga `.bin` fayl qilib saqlaydi.
- Barcha sarlavhalarni (Authorization, Content-Type, User-Agent, `_` li
  nostandart sarlavhalar ham) saqlaydi.
- Har bir so'rovni tahlil qiladi: hex dump, ichidagi matnlar, ehtimoliy vaqt belgilari.
- Doimo `200 OK` qaytaradi (javobni `rtu/protocol.py -> build_response()` da moslash mumkin).

## Arxitektura (Docker)
```
Qurilma (GSM) ──HTTP──> HOST:2052/2082/8880 ──> [flowlink-nginx] ──> [flowlink-app: gunicorn + Django]
                        (firmware'da qattiq)   katta/chunked tanani     │
Brauzer ──HTTP───> SERVER_IP:18088 ──────┘     buferlaydi, qurilma IP   │
                                               sini uzatadi             └─ volume "flowlink_data":
                                                                            db.sqlite3, captures/, logs/

Brauzer ──HTTPS──> flowlink.fimo.uz:443 ──> [boshqa loyihaning nginx'i] ──flowlink_proxy──> flowlink-nginx:8081
                   (ixtiyoriy domen)         (80/443 o'shaniki)           (ichki Docker tarmog'i)
```

| Yo'l | Vazifa |
|---|---|
| `/__viewer__/` | Dashboard — oxirgi 200 so'rov (login talab qiladi) |
| `/__viewer__/<id>/` | Bitta so'rov tahlili |
| `/__viewer__/<id>/raw/` | Xom tanani `.bin` qilib yuklab olish |
| `/admin/` | Admin: qidiruv, filtr, hex ko'rinish |
| `/__health__/` | Monitoring: `ok` (bazaga yozmaydi) |
| **qolgan hamma yo'l** | Qurilma so'rovi sifatida saqlanadi |

---

## A. Serverga o'rnatish (Docker)

### Boshqa loyihalarga xalaqit bermaslik
- Hostda band qilinadigan portlar: `FLOWLINK_PORT` (standart **18088**, dashboard) va qurilma
  firmware'idagi qattiq yozilgan **2052, 2082, 8880** (band bo'lsa, `up` ishga tushirmasdan aytadi).
  80, 443, 8080, 8000, 3000, 5432 kabi ko'p ishlatiladigan portlarga tegilmaydi.
- Birinchi o'rnatishda skript portni tekshiradi: 18088 band bo'lsa, keyingi
  bo'sh portni (18089, 18090, …) o'zi tanlab `.env` ga yozadi.
- gunicorn (8000) faqat ichki Docker tarmog'ida ishlaydi, tashqariga chiqarilmaydi.
- Barcha nomlar `flowlink` prefiksli (`flowlink-app-1`, `flowlink-nginx-1`,
  `flowlink_default` tarmog'i, `flowlink_data` volume'i), boshqa stack'lar bilan to'qnashmaydi.
- Hostdagi nginx/apache, systemd, firewall va boshqa konteynerlarga **tegilmaydi**.
  Skript faqat `flowlink` compose loyihasini boshqaradi.
- Yagona istisno — domen (ixtiyoriy, pastda): 80/443 ni egallagan nginx konteyneriga
  bitta fayl va bitta papka qo'shiladi, har o'zgarish `nginx -t` va o'sha saytlarning
  javoblari bilan tekshiriladi, xato bo'lsa avvalgi holatiga qaytariladi.
- Resurslar cheklangan: app 1 CPU / 768 MB, nginx 0.5 CPU / 128 MB. Docker loglari
  har bir konteynerga 3×10 MB dan oshmaydi.

### Talab
- Ubuntu/Debian (yoki boshqa Linux) server, oq (public) IP.
- **Docker + Docker Compose v2** (`docker compose version` ishlashi kerak).
  Serverda Docker allaqachon bo'lsa, qayta o'rnatmang. Yo'q bo'lsa:
  https://docs.docker.com/engine/install/ (Ubuntu'da oddiyroq yo'l:
  `sudo apt install docker.io docker-compose-v2`).

### Tayyor `.env`
Loyiha papkasida **tayyor `.env`** bor: tasodifiy `SECRET_KEY`, port `18088`,
admin login `admin` va tasodifiy parol (`DJANGO_SUPERUSER_PASSWORD`). Papka serverga
shu holicha yuklanadi. Admin foydalanuvchi konteyner birinchi ishga tushganda
**avtomatik** yaratiladi. `.env` GitHub'ga yuklanmaydi (`.gitignore`) va Docker
image ichiga ham kirmaydi (`.dockerignore`).

### 1. Loyihani serverga yuklash
Kompyuteringizdagi PowerShell'da:
```powershell
scp -r C:\Users\User\Desktop\flowlink_server root@SERVER_IP:/opt/
```
Natija: serverda `/opt/flowlink_server` (`.env` bilan birga).
> Serverga root bilan kira olmasangiz: `scp -r C:\Users\User\Desktop\flowlink_server ubuntu@SERVER_IP:~/`
> → serverda `~/flowlink_server` papkasi bo'ladi, quyidagi buyruqlarni `sudo` bilan bajaring.

Git orqali ham bo'ladi (`git clone`), lekin `.env` GitHub'da yo'q — uni skript
serverda o'zi yaratadi (yangi parol bilan, `grep SUPERUSER_PASSWORD .env` bilan ko'riladi).

### 2. Ishga tushirish
```bash
ssh root@SERVER_IP
cd /opt/flowlink_server
bash flowlink.sh up
```
Skript:
1. `.env` ni tekshiradi (yo'q bo'lsa yaratadi).
2. Portni tekshiradi. Birinchi o'rnatishda 18088 band bo'lsa, bo'sh portni o'zi tanlaydi.
3. Image'larni yig'adi va konteynerlarni ishga tushiradi (admin avtomatik yaratiladi).
4. `/__health__/` ni tekshiradi.
5. Qurilma uchun manzilni chiqaradi.

Birinchi marta 2–5 daqiqa ketadi (image'lar yuklanadi), keyingilari tezroq.

### 3. Portni ochish va kirish
- Provayder panelida (firewall / security group) skript chiqargan portni **TCP** uchun oching.
  Hostdagi `ufw` ga qoida kerak emas: Docker chiqarilgan portni o'zi ochadi.
- Brauzerda: `http://SERVER_IP:18088/__health__/` → `ok`
- Dashboard: `http://SERVER_IP:18088/__viewer__/` → login `admin`, parol — `.env` dagi
  `DJANGO_SUPERUSER_PASSWORD`.

### 4. Qurilmani serverga yo'naltirish
Firmware (`Rtu.Api`) manzilni o'zi quradi: `"http://" + Host + ":" + PORT + "/" + bo'lim + ...`,
va **PORT kodda qattiq yozilgan** — konfiguratordagi "Port" ishlatilmaydi:

| Port | Bo'lim | Misol |
|---|---|---|
| **2052** | vaqt, sarfo'lchagichlar ro'yxati, vazifalar | `/task/time/2`, `/task/dev/count/2`, `/task/2` |
| **2082** | sarfo'lchagich ma'lumotlari | `/archive/...`, `/alarm/...`, `/fm/...` |
| **8880** | dasturiy yangilanish | `/update/info/...` |

`flowlink.sh up` uchala portni ham FlowLink'ga ochadi (band bo'lsa, ishga tushirmasdan aytadi).
`Rtu.Config.exe` da **Host** maydoniga faqat IP yoki domen — `http://` va portsiz:
```
flowlink.fimo.uz        (yoki SERVER_IP)
```
→ **Save**. Qurilma so'rov yuborishi bilan dashboard'da paydo bo'ladi.
Jonli kuzatish: `bash flowlink.sh logs`.

### Kompyuterda oldindan sinash (ixtiyoriy, Docker Desktop)
```powershell
cd C:\Users\User\Desktop\flowlink_server
docker compose up -d --build
```
Brauzerda `http://127.0.0.1:18088/__viewer__/` (login `admin`, parol `.env` da).
To'xtatish: `docker compose down` (ma'lumotlarni ham o'chirish: `docker compose down -v`).

### Boshqaruv buyruqlari
Loyiha papkasida bajariladi (root bo'lmasangiz, boshiga `sudo` qo'shing):

| Buyruq | Vazifa |
|---|---|
| `bash flowlink.sh up` | O'rnatish / yangilash (ma'lumotlar saqlanadi) |
| `bash flowlink.sh status` | Holat va port |
| `bash flowlink.sh logs` | Jonli loglar (`logs app` yoki `logs nginx`) |
| `bash flowlink.sh manage <buyruq>` | Django `manage.py` (masalan `createsuperuser`, `shell`) |
| `bash flowlink.sh backup` | Baza + xom fayllar → `./backups/` |
| `bash flowlink.sh restart` | Qayta ishga tushirish |
| `bash flowlink.sh down` | To'xtatish (ma'lumotlar volume'da qoladi) |
| `bash flowlink.sh domain <domen>` | Faqat domenni sozlash / tekshirish (`up` ham buni qiladi) |
| `bash flowlink.sh domain-remove` | Domenni olib tashlash (boshqa loyiha nginx'i avvalgi holatiga) |

### Kodni yangilash
Papkani yana xuddi shu buyruq bilan yuklang (fayllar ustidan yoziladi), keyin `up`:
```powershell
scp -r C:\Users\User\Desktop\flowlink_server root@SERVER_IP:/opt/
```
```bash
cd /opt/flowlink_server && bash flowlink.sh up
```
Baza va xom fayllar Docker volume'ida — saqlanib qoladi. Git ishlatsangiz: `git pull` → `bash flowlink.sh up`.

### Sozlamalar (`.env`)
| O'zgaruvchi | Standart | Izoh |
|---|---|---|
| `FLOWLINK_PORT` | `18088` | Dashboard va admin porti (qurilma 2052/2082/8880 ga ulanadi) |
| `DJANGO_SECRET_KEY` | (generatsiya) | Majburiy |
| `DJANGO_DEBUG` | `0` | Serverda doim `0` |
| `DJANGO_ALLOWED_HOSTS` | `*` | Cheklasangiz qurilma ishlatadigan IP/domenni qo'shing, aks holda so'rovlari 400 bilan rad etiladi |
| `FLOWLINK_DOMAIN` | — | Domen, masalan `flowlink.fimo.uz`. Yozilsa `up` uni ham sozlaydi (pastda) |
| `CERTBOT_EMAIL` | — | Let's Encrypt uchun email (ixtiyoriy) |
| `FLOWLINK_PROXY_CONTAINER` | — | 80/443 dagi nginx konteyneri nomi — faqat avtomatik topilmasa |
| `FLOWLINK_PORT80_IP` | — (domen IP si) | 80-portga `Host: IP` bilan kelgan so'rovlar ham FlowLink'ga; `off` — o'chirish, yoki IP lar ro'yxati |
| `DJANGO_HTTPS` | `0` | `1` — cookie'lar Secure (keyin admin'ga faqat https domen orqali kiriladi) |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | — | Qo'shimcha https manzillar; `FLOWLINK_DOMAIN` niki avtomatik qo'shiladi |
| `DJANGO_SUPERUSER_USERNAME` | `admin` | Avtomatik yaratiladigan admin login |
| `DJANGO_SUPERUSER_PASSWORD` | (generatsiya) | Admin paroli. Faqat birinchi yaratishda ishlatiladi; keyin parolni admin panelda yoki `bash flowlink.sh manage changepassword admin` bilan almashtiring |
| `GUNICORN_WORKERS` | `3` | gunicorn worker soni |

O'zgartirgach: `bash flowlink.sh up`.

**Portni o'zgartirish:** `.env` da `FLOWLINK_PORT=...` ni o'zgartiring → `bash flowlink.sh up`
(skript yangi port bo'shligini tekshiradi). Keyin qurilma Host'ini ham yangilang.

### Domen + HTTPS (ixtiyoriy)
Serverda 80/443 portlarni boshqa loyihaning **nginx konteyneri** egallagan bo'lsa
(masalan, `fimo.uz` ni ochayotgan Universalboot), FlowLink unga subdomen bilan ulanadi:

1. Domen panelida (fimo.uz uchun — ahost.uz) **A yozuvi**: nom `flowlink`, qiymat — server IP si
   (`62.169.27.66`). Tekshirish: `nslookup flowlink.fimo.uz`.
2. `.env` da `FLOWLINK_DOMAIN=flowlink.fimo.uz` (tayyor `.env` da yozilgan).
3. `bash flowlink.sh up` — FlowLink'ni ishga tushiradi va domenni sozlaydi.
4. Dashboard: `https://flowlink.fimo.uz/__viewer__/`.

`up` (yoki `domain`) nima qiladi:
- o'sha nginx konteynerini FlowLink'ning ichki `flowlink_proxy` tarmog'iga ulaydi
  (internal tarmoq: konteynerning marshrut va portlari o'zgarmaydi);
- uning nginx sozlamalari papkasiga (`templates` yoki `conf.d`) `zz-flowlink.conf(.template)`
  faylini va `flowlink/` papkasini (https qismi + sertifikat) qo'shadi. Uning boshqa
  fayllari, volume'lari, certbot'i va konteyneriga tegilmaydi;
- 80-portda ikki nomni FlowLink'ga beradi: domenni va server IP sini (`http://62.169.27.66/...`
  — qurilmaning Host maydoniga portsiz faqat IP yozilganda). Ikkalasi ham **oddiy HTTP,
  redirect'siz** (qurilmaning 2G modemi TLS gapirmaydi); https qo'shimcha, majburiy emas.
  Host sarlavhasiz (HTTP/1.0) so'rovlar ham FlowLink'ga boradi (`server_name ""`).
  Boshqa nomlar (`fimo.uz` va h.k.) o'sha nginx'da avvalgidek qoladi. IP ni o'chirish: `.env` da
  `FLOWLINK_PORT80_IP=off`, keyin `bash flowlink.sh up`;
- har o'zgarishdan keyin `nginx -t` va o'sha nginx'dagi saytlar javobini tekshiradi:
  biror narsa o'zgarsa, hamma narsa avvalgi holatiga qaytariladi;
- Let's Encrypt sertifikatini oladi (FlowLink'ning `./certbot` papkasida);
- `/etc/cron.d/flowlink-domain`: sertifikatni kuniga 2 marta yangilaydi va o'sha nginx
  konteyneri qayta yaratilsa, bir daqiqada tarmoqqa qayta ulaydi (log: `/var/log/flowlink-domain.log`).

DNS hali tayyor bo'lmasa, `up` buni aytadi: FlowLink baribir `http://IP:PORT` da ishlaydi,
DNS tuzalgach `bash flowlink.sh up` ni qayta bajaring.

Qurilma domen bilan ham 2052/2082/8880 ga to'g'ridan-to'g'ri FlowLink'ga ulanadi (80/443 dagi
nginx orqali emas). 80-portdagi `http://flowlink.fimo.uz` va `http://SERVER_IP` — oddiy HTTP,
redirect'siz (brauzer va boshqa HTTP mijozlar uchun).

Brauzer `http://flowlink.fimo.uz` ni o'zi `https://` ga o'tkazadi: `fimo.uz` HSTS
(`includeSubDomains; preload`) yuboradi va bu uning hamma subdomenlariga tegishli. Bu faqat
brauzerda — qurilma HSTS bilmaydi. Brauzerda oddiy HTTP kerak bo'lsa: `http://SERVER_IP/__viewer__/`.

Olib tashlash: `bash flowlink.sh domain-remove` (va kompyuterdagi `.env` da `FLOWLINK_DOMAIN=` ni bo'shating).

80/443 ni hostdagi nginx (konteyner emas), Caddy yoki Traefik egallagan bo'lsa, `domain`
ishlamaydi — o'sha proxy'da domenni `http://127.0.0.1:18088` ga yo'naltiring va `.env` da
`DJANGO_CSRF_TRUSTED_ORIGINS=https://domen` yozing.

### Xizmat ko'rsatish
- **Zaxira**: `bash flowlink.sh backup` → `backups/db_*.sqlite3` va `backups/captures_*.tar.gz`.
- **Xom fayllar**: dashboard'dagi so'rov sahifasida **.bin yuklab olish** havolasi bor.
- **Disk**: har bir tana bazada ham, `captures/` da ham saqlanadi. 90 kundan eski fayllarni tozalash:
  ```bash
  sudo docker compose -p flowlink exec app find /data/captures -name '*.bin' -mtime +90 -delete
  ```
- **Bot shovqini**: ommaviy IP ga internet skanerlari ham so'rov yuboradi
  (`/wp-login.php`, `/.env` …) — ular ham saqlanadi. Admin'da IP bo'yicha qidiring.
- Admin login brute-force'dan himoyalangan: 1 IP dan daqiqasiga 10 ta so'rov (keyin 429).
- Maksimal tana hajmi 50 MB.

### Muammolar
| Belgi | Yechim |
|---|---|
| `Port ... band` | `.env` da `FLOWLINK_PORT` ni skript taklif qilgan bo'sh portga o'zgartiring |
| `Docker'ga ulanib bo'lmadi` | `sudo` bilan ishga tushiring |
| `$'\r': command not found` | Windows qator oxirlari: `sed -i 's/\r$//' flowlink.sh` |
| Qurilma ulanmayapti (10054) | 2052/2082/8880 ochiqmi: `ss -ltnp \| grep -E ':(2052\|2082\|8880)\b'`; qurilma urinayotganda `timeout 120 tcpdump -ni any 'tcp port 2052 or tcp port 2082 or tcp port 8880'`; `bash flowlink.sh logs nginx` |
| 80-portdagi so'rov dashboard'da yo'q | O'sha nginx logida qurilma IP si bormi: `docker logs --tail 100 <nginx konteyneri>`; 301 bo'lsa, qurilma boshqa `Host` yuboryapti yoki umuman yubormayapti — `:18088` ni ishlating |

---

## B. Lokal ishga tushirish (Docker'siz, sinov uchun)
```bash
pip install -r requirements.txt
```
Tayyor `.env` server uchun (DEBUG=0). Lokal sinovda uni o'zgartirmang — PowerShell'da
vaqtincha ustidan yozing (muhit o'zgaruvchilari `.env` dan ustun turadi):
```powershell
$env:DJANGO_DEBUG = "1"; $env:DJANGO_BEHIND_PROXY = "0"
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver 0.0.0.0:8080
```
Qurilma Host'i: `http://<KOMPYUTER_IP>:8080` (IP: `ipconfig`). Windows
brandmauerida 8080-portni oching. Dashboard: `http://127.0.0.1:8080/__viewer__/`.

Testlar: `python manage.py test rtu`

---

## RS-485 qurilmalari (OWEN ПР200)
Kontroller RS-485 ga nima ulanganini o'zi aniqlamaydi: ro'yxatni **faqat serverdan**, har
yoqilganda oladi (`GET /task/dev/count/2`, keyin `GET /task/dev/2/0`, `/task/dev/2/1` …).
Ro'yxat bazada saqlanadi va **admin panelda yoziladi**:

- `/admin/rtu/device/` (yoki `/__viewer__/` dagi **"+ qo'shish" / "tahrirlash"** tugmalari).
- Har bir qurilmada: turi (ПР200 uchun **255 — PS**), Modbus manzili, tezlik,
  ma'lumot bitlari / juftlik / stop bit, javob kutish vaqti (ms), server ID va bo'luvchi
  (P = registr / bo'luvchi; ПР200: 100). Bir liniyada bir nechta qurilma bo'lsa, har birini
  o'z manzili bilan alohida qo'shing.
- Admin noto'g'ri qiymatni saqlatmaydi: manzil 1..247 dan tashqarida, AddressEx = 33,
  bo'sh login/parol (firmware `Device.FromBytes` null satrda yiqiladi).
- Qurilma sahifasining pastida kontrollerga ketadigan javob baytlari (hex) ko'rinadi.
- Birinchi migratsiya hozirgi ПР200 ni qo'shadi (ID 1, manzil 1, 9600 8N1, 1000 ms).

**O'zgarish qanday kuchga kiradi:** ro'yxatni saqlang va kontrollerni **o'chirib-yoqing**
yoki **"3 — ro'yxatni qayta olish" vazifasini** yuboring (pastga qarang). Keyin viewer'da `GET /task/dev/count/2`, `GET /task/dev/2/0` ko'rinadi, taxminan bir daqiqadan
so'ng `POST /instant/2` keladi. Ro'yxat bo'sh bo'lsa, kontroller ishlaydi, lekin hech qaysi
qurilmani so'roq qilmaydi. Baza javob bermasa, server `503` qaytaradi va kontroller ro'yxatni
qayta so'raydi.

ПР200 da (OWEN Logic) RS-485: **Modbus RTU Slave**, manzil **1**, **9600 8N1**; registrlar:

| Registr | Qiymat |
|---|---|
| 2 | P1 × 100 (butun son, 16 bit) |
| 3 | P2 × 100 (butun son, 16 bit) |
| 5 | **16320** (tavsiya) — 4–5 registr float 1.5 bo'ladi: `AC=1`, `Fault=0` |
| 0, 1, 4 | 0 |

4–5 registr ixtiyoriy: ikkalasi 0 bo'lsa kontroller `AC=0, Fault=1` yuboradi, P1/P2 baribir
to'g'ri keladi. Lekin 5-registrda 16320 bo'lsa, "ПР200 javob bermadi" holatini
(`Voltage=-1.0, AC=0, Fault=1` — logda `JAVOB YO'Q`, P1/P2 bo'sh) oddiy o'lchovdan aniq
ajratish mumkin.

Kelgan qiymatlar: `/__viewer__/` dagi **"Oxirgi o'lchovlar"** jadvali va `/admin/rtu/reading/`;
logda `INSTANT dev=1 (ПР200) P1=.. P2=..` qatori (`bash flowlink.sh logs app`) va
`/data/readings.csv` (ko'rish: `docker exec flowlink-app-1 cat /data/readings.csv`; zaxiraga
ham kiradi).

## AutoPilot Pro (Thermo) — 2082-port
Firmware AutoPilot Pro ni o'zi so'roq qiladi (Thermo protokoli) va natijani **2082-portga**
yuboradi. Server javoblari firmware kodidan (`AutoPilotProDriver`) olingan; qurilmaga **hech
narsa yozilmaydi**, GET javoblari faqat "o'zgarganmi" solishtiruvi uchun.

**Ulash:** `/admin/rtu/device/add/` → turi **1 — AutoPilot Pro**, manzil = AutoPilot Pro dagi
manzil (1..255), tezlik/8N1 qurilmadagidek, server ID noyob. Login/parol (8 belgigacha) faqat
qurilmaga qiymat yozishda kerak — odatda `-`. GroupEx = 255 bo'lsa `fm/cfg` va `fm/gc`
yuborilmaydi. Keyin kontrollerni o'chirib-yoqing yoki "3 — ro'yxatni qayta olish" vazifasini
yuboring.

URL oxiridagi son — qurilmaning **server ID**si (kontroller manzili emas):

| So'rov | Tana | Davriylik | Server javobi |
|---|---|---|---|
| `POST /fm/instant/ID` | vaqt, P, DP, T, joriy sarf, bugungi/kechagi hajm, U (42 bayt) | 5 daqiqa | 200 |
| `GET /fm/cfg/ID`, `/fm/gc/ID`, `/pro/cfg/ID`, `/pro/eu/ID` | — | ishga tushganda | oxirgi kelgan tana yoki 404 |
| `POST` o'sha yo'llar | sozlama, gaz tarkibi, Pro sozlamasi, o'lchov birliklari | o'zgarganda (har 2 daq. tekshiradi) | 200 |
| `GET /archive/hap/ID` (`dap` — kunlik) | — | 10 daq. (kunlik — 1 soat) | oxirgi arxiv yozuvining xom baytlari, yo'q bo'lsa 404 |
| `POST /archive/ha/ID` (`da`) | vaqt, hajm, P, DP, T, sarf vaqti, Pointer | yangi yozuvlar | 200 |
| `POST /alarm/ID` | vaqt + tur (1 aloqa uzildi, 2 tiklandi) | hodisada | 200 |

Arxiv: birinchi ulanishda `GET hap` → 404 → kontroller `POST hap` yuboradi; keyingi siklda
oxirgi **48 ta** yozuvni (2 kun) yuboradi, keyin faqat yangilarini. Server qaysi yozuv
oxirgisi ekanini eslab qoladi, takror kelganlar qayta yozilmaydi.

Ko'rish: `/__viewer__/` dagi "Sarfo'lchagich" jadvallari, `/admin/rtu/flowmeterinstant/`,
`/admin/rtu/archiverecord/`, `/admin/rtu/flowmetermessage/`; log:
`bash flowlink.sh logs app | grep -E "FM|ARCHIVE|ALARM"`. Qiymatlar AutoPilot Pro da
sozlangan o'lchov birliklarida keladi (`pro/eu` kodlari). `pro/cal/dp` bu firmware'da
yuborilmaydi.

## Vazifalar (kontrollerga masofaviy buyruq)
Server kontrollerga o'zi ulana olmaydi: buyruq `GET /task/2` javobida beriladi, kontroller
uni ~60 soniyada bir so'raydi. Vazifa yo'q bo'lsa javob `404`. Bu odatiy holat, xato emas.

- `/admin/rtu/controllertask/` → **qo'shish**: kontroller manzili (ADDR, odatda 2) va buyruq:
  - **3 — qurilmalar ro'yxatini qayta olish**: kontroller `/task/dev/...` ni qayta so'raydi,
    SD kartaga saqlaydi va qayta yuklanadi (ro'yxat o'zgargach o'chirib-yoqish o'rniga);
  - **2 — qayta yuklash**.
- Javob 9 bayt (`Timestamp` 7 | `taskType` | `status=1`). Kontroller holatni
  `POST /task/2` bilan qaytaradi: **3** qabul qildi → **4** bajarildi (yoki **5** bajarilmadi);
  admin ro'yxatida "holati" ustuni shunga qarab yangilanadi.
- Xavfsizlik: kontroller 3-holatni yuborgach vazifa qayta berilmaydi; javob umuman kelmasa ham
  **ko'pi bilan 3 marta** beriladi (qayta yuklash cheksiz siklga aylanmasin). Bir kontrollerga
  bir vaqtda bitta bajarilmagan vazifa.
- Firmware yangilash (1-tur, 8880-port, OTA) serverda yo'q: `/update/...` doim `404`.

## Protokolni ochish (keyingi qadam)
Bu server **birinchi qadam**: qurilma nima yuborishini ko'rsatadi. Qurilma
ma'lumotni "muvaffaqiyatli yuborildi" deb hisoblashi uchun server FlowLink
protokoli bo'yicha **to'g'ri javob** qaytarishi kerak (tana "MxSerializer"
ikkilik formatida; avval Handshake kerak bo'lishi mumkin).

Real so'rovlarni ko'rgach, javobni shu yerda moslang (keyin `bash flowlink.sh up`):
```
rtu/protocol.py  ->  build_response()
```

## Fayllar tarkibi
```
flowlink.sh                     # Docker boshqaruvi (up/status/logs/manage/backup/down/domain)
docker-compose.yml              # app + nginx, portlar (18088 + 2052/2082/8880), volume, cheklovlar
Dockerfile                      # Django + gunicorn image
docker/entrypoint.sh            # migratsiya, keyin gunicorn
docker/nginx/                   # nginx image: 8080 (qurilma), 8081 (domen proxy'si uchun)
.env                            # TAYYOR sozlamalar (MAXFIY: kalit va admin paroli)
.env.example                    # sozlamalar namunasi
gunicorn.conf.py                # gunicorn sozlamalari
requirements.txt                # Django 5.2, gunicorn, whitenoise
manage.py
flowlink_server/settings.py     # sozlamalar (.env dan o'qiydi)
flowlink_server/urls.py         # catch-all marshrutlash
rtu/views.py                    # capture + dashboard + yuklab olish + health
rtu/models.py                   # RawRequest, Device (RS-485 ro'yxati), Reading (P1/P2)
rtu/protocol.py                 # tahlil (hex/matn/timestamp) + javob
rtu/admin.py                    # admin: so'rovlar, qurilmalar ro'yxati, o'lchovlar
rtu/management/commands/ensure_superuser.py  # admin'ni .env dan avtomatik yaratish
rtu/tests.py                    # testlar
rtu/templates/rtu/*.html        # dashboard va detail sahifalar
```

## Eslatma
Bu qurilma gaz hisobi tizimiga tegishli bo'lishi mumkin. Uni o'z
serveringizga ulashni Hududgaztaminot / ishlab chiqaruvchi bilan kelishib qiling.
