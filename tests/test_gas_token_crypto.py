"""Расшифровка нового токена из заголовка опроса чата. python -I tests/test_gas_token_crypto.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _load  # noqa: E402,F401
from _load import check, finish  # noqa: E402
from kommunalka.gas import token_crypto as tc  # noqa: E402

TOKEN = "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8s9T0"  # 40 символов, как у кабинета
check("имя заголовка как на сайте", tc.TOKEN_HEADER, "pxyk4n47-hlgu2j9d1qz")
check("ключ сайта — 16 байт (AES-128)", len(tc._KEY), 16)
check("туда-обратно", tc.decrypt_token(tc.encrypt_token(TOKEN)), TOKEN)
check("заголовка нет", tc.decrypt_token(None), None)
check("сервер прислал «null»", tc.decrypt_token("null"), None)
check("мусор — не токен", tc.decrypt_token("не base64 !!!"), None)
check("base64 не кратный блоку", tc.decrypt_token("QUJD"), None)
check("короткая строка — не токен", tc.decrypt_token(tc.encrypt_token("abc")), None)
check("с пробелом — не токен", tc.decrypt_token(tc.encrypt_token("x" * 30 + " y")), None)
finish()
