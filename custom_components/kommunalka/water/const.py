"""Константы воды (кабинет cabinet.uzsuv.uz). Чистый stdlib.

API найдено в коде сайта (main-*.js, 05.12.2026): POST {API_BASE}<МЕТОД>?lang=ru, JSON, пропуск
в заголовке `token` (64 символа, без срока внутри). Неверный пропуск — HTTP 500 с пустым телом,
ошибка входа — HTTP 400 {"msg", "err"}. Cloudflare перед API нет (nginx).
"""
from __future__ import annotations

from datetime import timedelta

API_BASE = "https://cabinet.uzsuv.uz/api/web/"
USER_AGENT = "Mozilla/5.0"

# вход
M_IDENTIFY = "PREA"        # {pid} → {"acl": 1 — вход по SMS, 2 — по PIN, 0 — телефон не привязан}
M_SEND_SMS = "TEMP_PSWD"   # {pid} → SMS с временным кодом
M_LOGIN_CODE = "BASIC_AUTH"  # {pid, pswd: код из SMS} → {"token"}
M_LOGIN_PIN = "PIN_AUTH"   # {pid, pin} → {"token"}
# данные (только чтение)
M_PROFILE = "SUB_PRF"      # баланс, тариф, последний платёж
M_SALDO = "SLD_HST"        # сальдо по месяцам (64 мес.)
M_CHARGE = "CHRG_DTL"      # {prd_id} → начисления месяца: м³ и сумма
M_PAYMENTS = "PAY_HST"     # {pid} → платежи
M_METERS = "MTR_PRF"       # счётчики и последнее показание
M_READINGS = "RATE_HST"    # история показаний
# запись — только по явной команде владельца
M_SEND_READING = "MTR_RATE"  # {mdt: "ГГГГ-ММ-ДД", mrt: [{loc, rt}]}

ACL_SMS = 1
ACL_PIN = 2
SMS_WAIT_ERRORS = (601, 257)  # сайт показывает текст сервера (обычно «подождите / лимит SMS»)

CONF_ACCOUNT = "account"
CONF_PIN = "pin"
CONF_TOKEN = "token"

SCAN_INTERVAL = timedelta(hours=1)
TIYIN = 100
CHARGE_PROGRAM = "По водомеру"  # строка начисления за воду по счётчику (вторая — «Полив»)

# показания: только целые м³ («цифры чёрного цвета»), раз в месяц
REMIND_FROM_DAY = 20       # с какого числа напоминать, если в этом месяце показаний не было
MAX_JUMP_M3 = 100          # больше — подозрительно (лишняя цифра?): отправка только с force

STATUS_REGULAR = "Штатные показания"
STATUS_INSTALL = "Установка счетчика"
STATUS_REMOVE = "Снятие счетчика"
STATUS_CANCELLED = "Отменено"
