"""Проба: наша схема ответа ИИ проходит проверку службы ai_task и превращается в JSON-схему — БЕЗ запроса к ИИ.

Запуск в контейнере HA (файлы положить в /config/kommunalka_tools):
    docker exec homeassistant python3 /config/kommunalka_tools/ai_schema_check.py /config/kommunalka_tools/ai_result.py
Повторяет то, что делает встроенная интеграция Anthropic: проверка structure (ai_task/services.py),
to_openapi с селекторами HA (helpers/llm.py), anthropic.transform_schema.
"""
import importlib.util
import json
import sys

from homeassistant.components.ai_task.services import _validate_structure_fields
from homeassistant.helpers import llm

try:
    import probatio as schema_lib
except ImportError:  # старые HA — voluptuous + voluptuous_openapi
    import voluptuous_openapi as schema_lib

spec = importlib.util.spec_from_file_location("ai_result", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

ok = True
for utilities, with_fc, flat in ((["gas", "power", "water"], True, False), (["power"], False, False),
                                 (["gas"], True, True)):
    schema = _validate_structure_fields(mod.structure(utilities, with_fc, flat=flat))
    out = schema_lib.to_openapi(schema, custom_serializer=llm.selector_serializer, openapi_version="3.1.0") \
        if hasattr(schema_lib, "to_openapi") else schema_lib.convert(schema, custom_serializer=llm.selector_serializer)
    try:
        import anthropic

        out = anthropic.transform_schema(out)
    except Exception as err:  # noqa: BLE001
        print("transform_schema недоступен:", type(err).__name__)
    label = f"{utilities} прогноз={with_fc} плоская={flat}"
    print("=" * 10, label)
    print(json.dumps(out, ensure_ascii=False, indent=1)[:2500])
    props = out.get("properties", {})
    if flat:
        good = props.get("gas_plan_units", {}).get("type") == "number"
    else:
        u = utilities[0]
        good = props.get(u, {}).get("properties", {}).get("plan_units", {}).get("type") == "number"
    print(label, "->", "OK" if good else "НЕ ТАК")
    ok = ok and good
print("СХЕМА OK" if ok else "СХЕМА НЕ ПРОШЛА")
sys.exit(0 if ok else 1)
