"""ИИ-разбор: схема ответа, проверка ответа, «важно». python -I -X utf8 tests/test_ai_result.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _load  # noqa: E402,F401
from _load import check, finish  # noqa: E402
from kommunalka.core import ai_result as R  # noqa: E402

UTIL_FIELDS = ["comment", "per_day_units", "plan_sum", "plan_units", "tier_note", "tips"]
AI_FIELDS = ["ai_month_units", "ai_why", "ai_year_units"]

# ---- схема ----
s = R.structure(["gas", "power"], True)
check("поля верхнего уровня", sorted(s), ["gas", "important", "important_text", "power", "summary"])
check("у каждого поля есть selector", all("selector" in v for v in s.values()), True)
check("услуга — объект с полями", sorted(s["gas"]["selector"]["object"]["fields"]), sorted(UTIL_FIELDS + AI_FIELDS))
check("числа необязательны, тексты обязательны",
      (s["gas"]["selector"]["object"]["fields"]["plan_units"]["required"],
       s["gas"]["selector"]["object"]["fields"]["comment"]["required"]), (False, True))
check("без флажка — без ИИ-прогноза", sorted(R.structure(["water"], False)["water"]["selector"]["object"]["fields"]),
      UTIL_FIELDS)
check("неподключённой услуги нет", "water" in s, False)
flat = R.structure(["gas"], False, flat=True)
check("плоская схема", sorted(k for k in flat if k.startswith("gas_")), [f"gas_{k}" for k in UTIL_FIELDS])
check("плоская схема: числа необязательны", flat["gas_plan_units"]["required"], False)

# ---- проверка ответа ----
ours = {"gas": {"month_units": 600.0, "year_units": 3700.0}, "power": {"month_units": 400.0, "year_units": 5200.0}}
raw = {
    "summary": "  Всё спокойно.  ", "important": True, "important_text": "Свет: до ступени 20 кВт·ч.",
    "gas": {"comment": "Холоднее нормы.", "plan_units": 620.4, "plan_sum": 790000, "per_day_units": 18.2,
            "tier_note": "До конца нормы 350 м³.", "tips": "- Ночью 18 °C\n• Проверить окна\nтретий\nчетвёртый",
            "ai_month_units": 640, "ai_year_units": 3900, "ai_why": "Холодный декабрь."},
    "power": {"comment": "", "plan_units": -5, "plan_sum": "много", "per_day_units": None, "tier_note": "x",
              "tips": "", "ai_month_units": 2100, "ai_year_units": 5000, "ai_why": "?"},
}
got = R.clean(raw, ours, ["gas", "power"], True)
g, p = got["utilities"]["gas"], got["utilities"]["power"]
check("вывод без пробелов по краям", got["summary"], "Всё спокойно.")
check("важно", (got["important"], got["important_text"]), (True, "Свет: до ступени 20 кВт·ч."))
check("числа газа", (g["plan_units"], g["plan_sum"], g["per_day_units"]), (620.4, 790000.0, 18.2))
check("советы: до 3, без маркеров", g["tips"], ["Ночью 18 °C", "Проверить окна", "третий"])
check("ИИ-прогноз газа принят", (g["ai_month_units"], g["ai_year_units"], g["forecast_note"]), (640.0, 3900.0, ""))
check("отрицательное и не-число отброшены", (p["plan_units"], p["plan_sum"], p["per_day_units"]), (None, None, None))
check("прогноз в 5+ раз больше нашего не показан", (p["ai_month_units"], p["ai_year_units"], p["forecast_note"]),
      (None, None, R.BAD_NUMBERS))
check("замечание", got["warnings"], ["Свет: ИИ ошибся в числах"])
low = R.clean({"summary": "x", "important": False, "important_text": "",
               "gas": {"comment": "c", "tier_note": "", "tips": "", "ai_month_units": 100, "ai_why": ""}},
              ours, ["gas"], True)
check("в 5+ раз меньше нашего — тоже ошибка", low["utilities"]["gas"]["ai_month_units"], None)
free = R.clean({"summary": "x", "important": False, "important_text": "",
                "water": {"comment": "c", "tier_note": "", "tips": "", "ai_month_units": 12, "ai_why": ""}},
               {}, ["water"], True)
check("нет нашего прогноза — принимаем", free["utilities"]["water"]["ai_month_units"], 12.0)
check("без флажка полей прогноза нет", "ai_month_units" in R.clean(raw, ours, ["gas"], False)["utilities"]["gas"], False)
long = R.clean({"summary": "а" * 1500, "important": False, "important_text": ""}, {}, [], False)
check("длинный вывод обрезан", (len(long["summary"]), long["summary"][-1]), (R.SUMMARY_MAX, "…"))
for bad in (None, "текст", {"summary": "", "important": False, "important_text": ""}):
    try:
        R.clean(bad, {}, ["gas"], False)
        check(f"битый ответ {bad!r}", "без ошибки", "ValueError")
    except ValueError:
        check(f"битый ответ {bad!r}", "ValueError", "ValueError")
flat_raw = {"summary": "s", "important": False, "important_text": "",
            "gas_comment": "c", "gas_plan_units": 10, "gas_tier_note": "", "gas_tips": ""}
check("плоский ответ тоже читается", R.clean(flat_raw, {}, ["gas"], False)["utilities"]["gas"]["plan_units"], 10.0)
check("NaN отброшен", R.clean({"summary": "s", "important": False, "important_text": "",
                               "gas": {"comment": "c", "plan_units": float("nan"), "tier_note": "", "tips": ""}},
                              {}, ["gas"], False)["utilities"]["gas"]["plan_units"], None)

# ---- «важно» → оповещение ----
check("важно → оповещение", R.alert(got), (R.ALERT_TITLE, "Свет: до ступени 20 кВт·ч."))
check("не важно → нет", R.alert({"important": False, "summary": "x"}), None)
check("важно без текста → вывод", R.alert({"important": True, "important_text": "", "summary": "Долг."}),
      (R.ALERT_TITLE, "Долг."))
check("важно и пусто → нет", R.alert({"important": True, "important_text": "", "summary": ""}), None)

if __name__ == "__main__":
    finish()
