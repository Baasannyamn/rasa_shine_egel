from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional, Text, Tuple

from rasa_sdk import Action, Tracker
from rasa_sdk.executor import CollectingDispatcher
from rasa_sdk.events import (
    AllSlotsReset,
    SlotSet,
)
from rasa_sdk.forms import FormValidationAction
from rasa_sdk.types import DomainDict


# -----------------------------
# 1) Туслах функцууд (алдаа багатай parsing)
# -----------------------------

def _normalize_text(s: Optional[str]) -> str:
    if not s:
        return ""
    return s.strip().lower()


def _extract_int(text: str) -> Optional[int]:
    """
    Текстээс эхний боломжит бүхэл тоог сугална.
    Ж: "7 хоног" -> 7, "10 өдөр" -> 10
    """
    digits = ""
    for ch in text:
        if ch.isdigit():
            digits += ch
        elif digits:
            break
    return int(digits) if digits else None


def _parse_date_yyyy_mm_dd(text: str) -> Optional[datetime]:
    """
    YYYY-MM-DD хэлбэрийг хатуу барина (алдаа багасгана)
    """
    try:
        return datetime.strptime(text.strip(), "%Y-%m-%d")
    except Exception:
        return None


def _days_between(start: datetime, end: datetime) -> int:
    return (end.date() - start.date()).days


def _month_from_date(dt: datetime) -> int:
    return dt.month


def _season_from_month(m: int) -> str:
    # Монголд ерөнхий улирлын ангилал
    if m in (12, 1, 2):
        return "өвөл"
    if m in (3, 4, 5):
        return "хавар"
    if m in (6, 7, 8):
        return "зун"
    return "намар"


def _budget_level_from_text(text: str) -> Optional[str]:
    t = _normalize_text(text)
    if "бага" in t or "low" in t:
        return "бага"
    if "дунд" in t or "mid" in t or "medium" in t:
        return "дунд"
    if "өндөр" in t or "high" in t:
        return "өндөр"
    return None


# -----------------------------
# 2) 21 аймгийн “сан” (MVP: статик)
#   - дараа нь SQLite/API болгоход амархан бүтэцтэй
# -----------------------------

@dataclass
class AimagInfo:
    name: str
    highlights: List[str]          # юу үзэх вэ
    best_seasons: List[str]        # өвөл/хавар/зун/намар
    tags: List[str]                # interest matching: nature/culture/adventure/quiet/city
    sample_budget: str             # ойролцооны үнэ (range) - MVP
    sample_mid: str
    sample_high: str


AIMAGS: List[AimagInfo] = [
    AimagInfo("Архангай", ["Тэрхийн Цагаан нуур", "Хоргын тогоо", "Хангайн нуруу"], ["зун", "намар"], ["nature", "quiet", "adventure"], "80k-150k₮/өдөр", "150k-300k₮/өдөр", "300k+₮/өдөр"),
    AimagInfo("Баян-Өлгий", ["Алтай Таван Богд", "Бүргэдийн баяр (улиралтай)", "өндөр уулс"], ["зун", "намар"], ["nature", "adventure"], "100k-180k₮/өдөр", "180k-350k₮/өдөр", "350k+₮/өдөр"),
    AimagInfo("Баянхонгор", ["Баянхонгорын байгаль", "Говь-хангайн зааг", "хад чулуу"], ["зун", "намар"], ["nature", "quiet"], "70k-140k₮/өдөр", "140k-280k₮/өдөр", "280k+₮/өдөр"),
    AimagInfo("Булган", ["Хутаг-Өндөр", "байгалийн үзэмж", "ой мод"], ["зун", "намар"], ["nature", "quiet"], "60k-120k₮/өдөр", "120k-250k₮/өдөр", "250k+₮/өдөр"),
    AimagInfo("Говь-Алтай", ["Алтайн уулс", "элс чулуу хосолсон газар", "өргөн уудам"], ["зун", "намар"], ["nature", "adventure"], "80k-150k₮/өдөр", "150k-300k₮/өдөр", "300k+₮/өдөр"),
    AimagInfo("Говьсүмбэр", ["ойр аялал", "тал нутгийн мэдрэмж"], ["зун", "намар", "хавар"], ["quiet", "nature"], "40k-90k₮/өдөр", "90k-180k₮/өдөр", "180k+₮/өдөр"),
    AimagInfo("Дархан-Уул", ["Дархан хот", "соёлын төвүүд"], ["зун", "намар", "хавар"], ["city", "culture"], "60k-120k₮/өдөр", "120k-250k₮/өдөр", "250k+₮/өдөр"),
    AimagInfo("Дорноговь", ["Хамрын хийд", "Говийн маршрут", "цагаан суварга орчим"], ["хавар", "зун", "намар"], ["nature", "adventure", "quiet"], "80k-150k₮/өдөр", "150k-320k₮/өдөр", "320k+₮/өдөр"),
    AimagInfo("Дорнод", ["Буйр нуур", "тал нутгийн аялал", "байгалийн ажиглалт"], ["зун", "намар"], ["nature", "quiet"], "70k-140k₮/өдөр", "140k-280k₮/өдөр", "280k+₮/өдөр"),
    AimagInfo("Дундговь", ["Цагаан суварга", "Их газрын чулуу"], ["хавар", "зун", "намар"], ["nature", "adventure"], "80k-150k₮/өдөр", "150k-300k₮/өдөр", "300k+₮/өдөр"),
    AimagInfo("Завхан", ["Отгонтэнгэр", "Увс-Завханы байгаль", "нуур, хайрхан"], ["зун", "намар"], ["nature", "adventure", "quiet"], "80k-160k₮/өдөр", "160k-320k₮/өдөр", "320k+₮/өдөр"),
    AimagInfo("Орхон", ["Эрдэнэт хот", "ойр аяллын цэгүүд"], ["зун", "намар", "хавар"], ["city", "culture"], "60k-120k₮/өдөр", "120k-250k₮/өдөр", "250k+₮/өдөр"),
    AimagInfo("Өвөрхангай", ["Хархорум", "Эрдэнэ-Зуу", "Соёлын өв"], ["хавар", "зун", "намар"], ["culture", "nature"], "70k-140k₮/өдөр", "140k-300k₮/өдөр", "300k+₮/өдөр"),
    AimagInfo("Өмнөговь", ["Хонгорын элс", "Баянзаг", "Ёлын ам"], ["хавар", "зун", "намар"], ["nature", "adventure"], "100k-200k₮/өдөр", "200k-400k₮/өдөр", "400k+₮/өдөр"),
    AimagInfo("Сүхбаатар", ["тал нутгийн аялал", "соёл, түүх"], ["зун", "намар"], ["quiet", "culture"], "60k-120k₮/өдөр", "120k-240k₮/өдөр", "240k+₮/өдөр"),
    AimagInfo("Сэлэнгэ", ["амралтын бүсүүд", "ой, мөрөн", "УБ-д ойр аялал"], ["зун", "намар", "хавар"], ["nature", "quiet"], "60k-130k₮/өдөр", "130k-260k₮/өдөр", "260k+₮/өдөр"),
    AimagInfo("Төв", ["Тэрэлж", "Манзушир", "УБ орчим"], ["хавар", "зун", "намар"], ["nature", "adventure", "quiet"], "70k-140k₮/өдөр", "140k-280k₮/өдөр", "280k+₮/өдөр"),
    AimagInfo("Увс", ["Увс нуур", "өргөн уудам байгаль"], ["зун", "намар"], ["nature", "quiet"], "80k-150k₮/өдөр", "150k-300k₮/өдөр", "300k+₮/өдөр"),
    AimagInfo("Ховд", ["Алтайн салбар уулс", "байгалийн сонин тогтоц"], ["зун", "намар"], ["nature", "adventure"], "80k-160k₮/өдөр", "160k-320k₮/өдөр", "320k+₮/өдөр"),
    AimagInfo("Хөвсгөл", ["Хөвсгөл нуур", "тайга", "морин аялал"], ["зун", "намар", "өвөл"], ["nature", "quiet", "adventure"], "90k-180k₮/өдөр", "180k-350k₮/өдөр", "350k+₮/өдөр"),
    AimagInfo("Хэнтий", ["Бурхан Халдун орчим", "түүхэн аялал", "байгаль"], ["зун", "намар", "хавар"], ["culture", "nature", "quiet"], "70k-140k₮/өдөр", "140k-280k₮/өдөр", "280k+₮/өдөр"),
]

# Улаанбаатар (аймаг биш ч хэрэгцээтэй тул тусад нь)
UB_HIGHLIGHTS = ["Чингисийн музей", "Сүхбаатарын талбай", "Зайсан", "Нарангийн/Гандан хийд", "Хотын хоол & кафе"]


# -----------------------------
# 3) Country profile (MVP: жишээ)
#   - уулгүй орны хүмүүст уул/өндөрлөг онцолж өгнө
# -----------------------------
COUNTRY_PROFILE = {
    "монгол": {"flat_like": False},
    "япон": {"flat_like": False},
    "солонгос": {"flat_like": False},
    "анУ": {"flat_like": False},
    "герман": {"flat_like": False},
    "сингапур": {"flat_like": True},
    "нидерланд": {"flat_like": True},
    "danmark": {"flat_like": True},
    "qatar": {"flat_like": True},
}


def _is_flat_country(country: str) -> bool:
    c = _normalize_text(country)
    # жаахан уян хатан тааруулалт
    if c in COUNTRY_PROFILE:
        return bool(COUNTRY_PROFILE[c]["flat_like"])
    # мэдэхгүй бол "unknown" -> False (алдаа багатай)
    return False


# -----------------------------
# 4) Form Validation (slot бүрийг баталгаажуулна)
# -----------------------------

class ValidateTravelPlanForm(FormValidationAction):
    def name(self) -> Text:
        return "validate_travel_plan_form"

    def validate_country(
        self,
        slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: DomainDict,
    ) -> Dict[Text, Any]:
        c = str(slot_value).strip()
        if len(c) < 2:
            dispatcher.utter_message(text="Улсын нэр арай тодорхой биш байна. Жиш: Япон, Солонгос, АНУ гэх мэт.")
            return {"country": None}
        return {"country": c}

    def validate_interest_type(
        self,
        slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: DomainDict,
    ) -> Dict[Text, Any]:
        t = _normalize_text(str(slot_value))
        # хэрэглэгч монголоор бичих боломжтой
        mapping = {
            "байгаль": "nature",
            "соёл": "culture",
            "адал": "adventure",
            "адал явдал": "adventure",
            "тайван": "quiet",
            "хот": "city",
        }
        for k, v in mapping.items():
            if k in t:
                return {"interest_type": v}
        dispatcher.utter_message(text="Сонирхлоо 'байгаль/соёл/адал явдал/тайван/хот' гэж сонгоод бичээрэй.")
        return {"interest_type": None}

    def validate_budget_level(
        self,
        slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: DomainDict,
    ) -> Dict[Text, Any]:
        raw = str(slot_value)
        level = _budget_level_from_text(raw)
        if level:
            return {"budget_level": level, "budget_amount": None}

        # хэрэв тоо бичсэн бол budget_amount-д хадгалж level-г ойролцоогоор таамаглана
        amt = _extract_int(raw.replace(",", "").replace("₮", "").replace("$", ""))
        if amt is None:
            dispatcher.utter_message(text="Төсвөө 'бага/дунд/өндөр' гэж эсвэл тоогоор бичээрэй.")
            return {"budget_level": None}

        # Энгийн дүрэм (MVP): Монгол төгрөг гэж үзье
        # (дараа нь валют таних логик нэмнэ)
        if amt < 1500000:
            level = "бага"
        elif amt < 4000000:
            level = "дунд"
        else:
            level = "өндөр"

        return {"budget_level": level, "budget_amount": str(amt)}

    def validate_duration_days(
        self,
        slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: DomainDict,
    ) -> Dict[Text, Any]:
        text = str(slot_value)
        n = _extract_int(text)
        if n is None or n <= 0 or n > 60:
            dispatcher.utter_message(text="Хоногоо 1–60 дотор тоогоор бичээрэй. Жиш: 7")
            return {"duration_days": None}
        return {"duration_days": float(n)}

    def validate_start_date(
        self,
        slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: DomainDict,
    ) -> Dict[Text, Any]:
        txt = str(slot_value).strip()
        dt = _parse_date_yyyy_mm_dd(txt)
        if not dt:
            dispatcher.utter_message(text="Огноогоо YYYY-MM-DD хэлбэрээр бичээрэй. Жиш: 2026-06-10")
            return {"start_date": None}
        return {"start_date": txt, "travel_month": str(dt.month)}

    def validate_end_date(
        self,
        slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: DomainDict,
    ) -> Dict[Text, Any]:
        txt = str(slot_value).strip()
        dt_end = _parse_date_yyyy_mm_dd(txt)
        if not dt_end:
            dispatcher.utter_message(text="Огноогоо YYYY-MM-DD хэлбэрээр бичээрэй. Жиш: 2026-06-17")
            return {"end_date": None}

        start_txt = tracker.get_slot("start_date")
        dt_start = _parse_date_yyyy_mm_dd(start_txt) if start_txt else None
        if dt_start and dt_end:
            d = _days_between(dt_start, dt_end)
            if d <= 0:
                dispatcher.utter_message(text="Дуусах огноо эхлэхээсээ хойш байх ёстой. Дахин зөв оруулна уу.")
                return {"end_date": None}
            # duration_days-г огноогоор бодсон утгаар update хийж өгнө
            return {"end_date": txt, "duration_days": float(d), "travel_month": str(dt_start.month)}

        return {"end_date": txt}


# -----------------------------
# 5) Коммандууд: help/menu/restart/back
# -----------------------------

class ActionHelp(Action):
    def name(self) -> Text:
        return "action_help"

    def run(self, dispatcher, tracker, domain):
        dispatcher.utter_message(response="utter_help")
        dispatcher.utter_message(response="utter_menu")
        return []


class ActionMenu(Action):
    def name(self) -> Text:
        return "action_menu"

    def run(self, dispatcher, tracker, domain):
        dispatcher.utter_message(response="utter_menu")
        return []


class ActionRestart(Action):
    def name(self) -> Text:
        return "action_restart"

    def run(self, dispatcher, tracker, domain):
        dispatcher.utter_message(text="За, бүх мэдээллийг цэвэрлээд шинээр эхэлье ✅")
        return [AllSlotsReset()]


class ActionBack(Action):
    """
    Form дотор буцах:
    - required_slots дарааллын дагуу нэг алхам ухрааж,
    - тухайн slot-ыг None болгож дахин асуулгана.
    """
    def name(self) -> Text:
        return "action_back"

    def run(self, dispatcher, tracker, domain):
        required = ["country", "interest_type", "budget_level", "duration_days", "start_date", "end_date"]
        requested = tracker.get_slot("requested_slot")

        # Хэрэв одоогоор аль slot асууж байгааг мэдэхгүй бол country руу буцаая
        if not requested or requested not in required:
            dispatcher.utter_message(text="За, эхнээс нь улсын асуулт руу буцлаа.")
            return [SlotSet("requested_slot", "country")]

        idx = required.index(requested)
        prev_idx = max(0, idx - 1)
        prev_slot = required[prev_idx]

        dispatcher.utter_message(text=f"За, нэг алхам буцлаа ✅ (өмнөх асуулт: {prev_slot})")

        # өмнөх slot-оо дахин авахын тулд None болгоно
        events = [
            SlotSet(requested, None),
            SlotSet("requested_slot", prev_slot),
            SlotSet("last_asked_slot", prev_slot),
        ]
        return events


# -----------------------------
# 6) Recommendation logic
# -----------------------------

def _weather_advice(season: str) -> str:
    if season == "өвөл":
        return "Өвөл маш хүйтэн (-15…-35°C хүрч болдог) тул дулаан куртик, дулаан гутал, бээлий/малгай, арьс хамгаалах тос заавал."
    if season == "хавар":
        return "Хавар салхи их, температур хэлбэлзэлтэй. Давхарлаж өмсөх, салхины хамгаалалттай хүрэм тохиромжтой."
    if season == "зун":
        return "Зун өдөр дулаан, орой сэрүүхэн. Нимгэн хүрэм, нарны тос, ус авч явах хэрэгтэй."
    return "Намар сэрүүсдэг, салхи багагүй. Давхар хувцас, борооны нимгэн хүрэм бэлдээрэй."


def _score_aimag(aimag: AimagInfo, interest: str, season: str, want_mountains: bool) -> int:
    score = 0
    if interest in aimag.tags:
        score += 3
    if season in aimag.best_seasons:
        score += 2
    # уул/өндөрлөг онцлох (уулгүй орны хүн гэх мэт)
    if want_mountains:
        if aimag.name in ("Баян-Өлгий", "Ховд", "Говь-Алтай", "Завхан", "Архангай", "Хөвсгөл"):
            score += 2
    return score


def _price_hint(aimag: AimagInfo, budget_level: str) -> str:
    if budget_level == "бага":
        return f"Үнэ (бага төсөв): {aimag.sample_budget}"
    if budget_level == "дунд":
        return f"Үнэ (дунд төсөв): {aimag.sample_mid}"
    return f"Үнэ (өндөр төсөв): {aimag.sample_high}"


def _build_itinerary_text(days: int, picks: List[AimagInfo]) -> str:
    """
    Хугацаанаас хамаарч маршрутын хэлбэр гаргана.
    """
    if days <= 3:
        # УБ + ойр (Төв) эсвэл 1 аймаг
        top = picks[0].name
        return f"Маршрут санал (≈{days} хоног): Улаанбаатар (1 өдөр) + {top} (2 өдөр орчим)."
    if days <= 7:
        a = picks[0].name
        b = picks[1].name if len(picks) > 1 else picks[0].name
        return f"Маршрут санал (≈{days} хоног): Улаанбаатар (1–2 өдөр) + {a} (2–3 өдөр) + {b} (2–3 өдөр)."
    # 8+ өдөр: 3 аймаг
    a = picks[0].name
    b = picks[1].name if len(picks) > 1 else picks[0].name
    c = picks[2].name if len(picks) > 2 else picks[0].name
    return f"Маршрут санал (≈{days} хоног): Улаанбаатар (2 өдөр) + {a} (2–3 өдөр) + {b} (2–3 өдөр) + {c} (2–3 өдөр)."


class ActionBuildRecommendation(Action):
    def name(self) -> Text:
        return "action_build_recommendation"

    def run(self, dispatcher: CollectingDispatcher, tracker: Tracker, domain: DomainDict):
        country = tracker.get_slot("country") or ""
        interest = tracker.get_slot("interest_type") or "nature"
        budget_level = tracker.get_slot("budget_level") or "дунд"
        duration_days = int(tracker.get_slot("duration_days") or 5)

        start_date_txt = tracker.get_slot("start_date")
        travel_month_txt = tracker.get_slot("travel_month")

        # season тодорхойлох (start_date байвал тэндээс, үгүй бол travel_month)
        season = "зун"
        dt_start = _parse_date_yyyy_mm_dd(start_date_txt) if start_date_txt else None
        if dt_start:
            season = _season_from_month(_month_from_date(dt_start))
        elif travel_month_txt and travel_month_txt.isdigit():
            season = _season_from_month(int(travel_month_txt))

        want_mountains = _is_flat_country(country)

        # aimag score
        scored: List[Tuple[int, AimagInfo]] = []
        for a in AIMAGS:
            s = _score_aimag(a, interest, season, want_mountains)
            scored.append((s, a))
        scored.sort(key=lambda x: x[0], reverse=True)

        # top 3-5 сонгох
        picks = [x[1] for x in scored[:5]]
        top3 = picks[:3]

        # Хариу текстүүд
        interest_label = {
            "nature": "Байгаль",
            "culture": "Соёл/Түүх",
            "adventure": "Адал явдал",
            "quiet": "Тайван амралт",
            "city": "Хотын аялал",
        }.get(interest, interest)

        dispatcher.utter_message(
            text=(
                f"Таны мэдээлэл:\n"
                f"• Улс: {country}\n"
                f"• Сонирхол: {interest_label}\n"
                f"• Төсөв: {budget_level}\n"
                f"• Хугацаа: ~{duration_days} хоног\n"
                f"• Улирал: {season}\n"
            )
        )

        if want_mountains:
            dispatcher.utter_message(
                text="Та уул багатай/нам дор орны хүн байж магадгүй тул Монголын **уул, өндөрлөгийн туршлага**-ыг түлхүү санал болголоо."
            )

        dispatcher.utter_message(text=_build_itinerary_text(duration_days, top3))

        # УБ + 21 аймгийн дундаас тохирох 3-г дэлгэрэнгүй
        dispatcher.utter_message(text=f"Улаанбаатар санал: {', '.join(UB_HIGHLIGHTS)}")

        lines = []
        for a in top3:
            lines.append(
                f"— {a.name}: {', '.join(a.highlights)} | { _price_hint(a, budget_level) }"
            )
        dispatcher.utter_message(text="Санал болгож буй аймгууд:\n" + "\n".join(lines))

        dispatcher.utter_message(text="Цаг агаар/бэлтгэл зөвлөгөө: " + _weather_advice(season))

        dispatcher.utter_message(
            text=(
                "Хэрвээ хүсвэл:\n"
                "• 'буцах' гэж бичээд өмнөх асуултуудаа засаж болно\n"
                "• эсвэл 'дахин эхлэх' гэж бичээд шинэ нөхцлөөр зөвлөмж авна\n"
                "• дараагийн шатанд би 'guide + байрлах газар' жагсаалтыг илүү нарийвчилж (байршил/үнэ/сайт/холбогдох) DB-д хийж өгч болно."
            )
        )

        return []
