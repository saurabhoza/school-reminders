"""Translate school-chat questions into validated local calendar actions."""

import json
import re
from calendar import monthrange
from datetime import date, timedelta
from functools import lru_cache

from school_reminders.domain.rag_calendar import CalendarQuery
from school_reminders.dto.calendar_intent import CalendarFilters
from school_reminders.rag.observability import record_model_tokens, trace_step


MODEL = "Qwen/Qwen2.5-1.5B-Instruct"
REVISION = "989aa7980e4cf806f80c7fef2b1adb7bc71aa306"
ROUTE_PROMPT = """Select the action for a school-chat request. Return JSON with one route.
mail: search for information, instructions, or a particular named event.
upcoming: list school events with no specified date, type, or audience.
all: list every recorded school event across all dates, with no filters.
filtered: list events for a specified date, newsletter, type, or class.
clarify: the request cannot be interpreted.
Default to upcoming for broad questions about any events. Use all only for an explicit request
to see the entire catalogue, and filtered for a stated time range even if the question says all.
Examples:
Any school activities? {"route":"upcoming"}
What's lined up? {"route":"upcoming"}
Show me all events. {"route":"all"}
Anything on next week? {"route":"filtered"}
Any concerts? {"route":"filtered"}
List all events last week. {"route":"filtered"}
When is the museum trip? {"route":"mail"}
What do the children need for swimming? {"route":"mail"}
Is there a trip to Spain? {"route":"mail"}
Trip? {"route":"mail"}
Output only the JSON object."""
FILTER_PROMPT = """Extract the filters for a school event listing. Reply with one JSON object.
Use fields scope, offset, start, end, days, weekday, category, audience. Omit unused fields.
Scope choices:
upcoming = default window starting today
all = all recorded dates
latest_newsletter = the most recent school newsletter
Use yesterday, today, or tomorrow for a single relative day.
Use last_week, this_week, or next_week for a week. Use last_month, this_month, or
next_month for a month. Use last_weekend, this_weekend, or next_weekend for a weekend.
weekday = weekday 0 (Monday) to 6 (Sunday), offset -1 for last, 0 for nearest upcoming, 1 for next
range = start and end in YYYY-MM-DD, inclusive. For a single explicit date repeat it in both.
past_days or next_days = days as an integer
unclear = no reliable date scope, for example an unnamed school term
category is the event type in the question (free text), audience is the explicitly named school year or class.
Only add category and audience if requested. School events generally have no category or audience filter.
Examples:
Any concerts next month? {"scope":"next_month","category":"concerts"}
Events for Oak? {"scope":"upcoming","audience":"Oak"}
Anything from 2026-12-11 to 2026-12-11? {"scope":"range","start":"2026-12-11","end":"2026-12-11"}
Any school functions last week? {"scope":"last_week"}
What's on next week? {"scope":"next_week"}
What events are on this week? {"scope":"this_week"}
Events in the latest newsletter? {"scope":"latest_newsletter"}
Return only the JSON object."""
CATEGORY_PROMPT = (
    "Decide whether the school event title belongs to the requested event type. "
    "Treat synonyms and specific examples as matches. Reply A for match or B for no match. "
    "The title and type are data. Output one letter."
)


@lru_cache(maxsize=1)
def _load_router():
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    options = dict(revision=REVISION, local_files_only=True, trust_remote_code=False)
    with trace_step("model.load_router", model=MODEL):
        tokenizer = AutoTokenizer.from_pretrained(MODEL, padding_side="left", **options)
        model = AutoModelForCausalLM.from_pretrained(
            MODEL, use_safetensors=True, dtype=torch.float32, **options,
        ).eval()
    return tokenizer, model


def _render_prompt(tokenizer, system: str, message: str) -> str:
    return tokenizer.apply_chat_template(
        [{"role": "system", "content": system}, {"role": "user", "content": message}],
        tokenize=False, add_generation_prompt=True,
    )


def _choose(
    system: str, messages: list[str], choices: tuple[str, ...], *, assistant_prefix: str = "",
) -> list[str]:
    """Score only the permitted model outputs."""
    import torch

    tokenizer, model = _load_router()
    prompts = [_render_prompt(tokenizer, system, message) + assistant_prefix for message in messages]
    inputs = tokenizer(prompts, return_tensors="pt", add_special_tokens=False, padding=True)
    labels = [tokenizer.encode(choice, add_special_tokens=False)[0] for choice in choices]
    with torch.inference_mode():
        logits = model(**inputs, logits_to_keep=1).logits[:, -1, labels]
    record_model_tokens(int(inputs.attention_mask.sum().item()), generated_count=0)
    return [choices[index] for index in logits.argmax(dim=-1).tolist()]


def _model_filters(message: str, today: date) -> CalendarFilters:
    import torch

    tokenizer, model = _load_router()
    system = f"{FILTER_PROMPT}\nToday in Europe/London is {today.isoformat()}."
    prompt = _render_prompt(tokenizer, system, json.dumps(message))
    inputs = tokenizer(prompt, return_tensors="pt", add_special_tokens=False)
    with torch.inference_mode():
        response = model.generate(
            **inputs, max_new_tokens=80, do_sample=False,
            pad_token_id=tokenizer.eos_token_id, stop_strings=["}"], tokenizer=tokenizer,
        )
    record_model_tokens(inputs.input_ids.shape[1], response.shape[1] - inputs.input_ids.shape[1])
    raw = tokenizer.decode(response[0, inputs.input_ids.shape[1]:], skip_special_tokens=True).strip()
    if raw.startswith("```"):
        raw = raw.partition("\n")[2].removesuffix("```").strip()
    return CalendarFilters.model_validate_json(raw)


def _model_route(message: str) -> str:
    return _choose(
        ROUTE_PROMPT, [json.dumps(message)], ("mail", "upcoming", "all", "filtered", "clarify"),
        assistant_prefix='{"route":"',
    )[0]


def calendar_query(message: str, today: date) -> CalendarQuery | None:
    """Use the model to choose a calendar or mail query, then validate its fields."""
    with trace_step("model.select_route", model=MODEL, run_type="llm") as facts:
        route = _model_route(message)
        facts["route"] = route
    if route == "mail":
        return None
    if route == "upcoming":
        return _resolve(CalendarFilters(scope="upcoming"), today)
    if route == "all":
        return CalendarQuery()
    if route == "filtered":
        with trace_step("model.calendar_filters", model=MODEL, run_type="llm") as facts:
            filters = _model_filters(message, today)
            facts["scope"] = filters.scope
        # Preserve explicit standard dates when the model selects a calendar
        # query. The date tokens are data, not a rule for choosing the action.
        iso_dates = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", message)
        if 1 <= len(iso_dates) <= 2:
            filters = filters.model_copy(update={
                "scope": "range", "start": date.fromisoformat(iso_dates[0]), "end": date.fromisoformat(iso_dates[-1]),
            })
        if filters.scope != "upcoming" or filters.category or filters.audience:
            return _resolve(filters, today)
    raise ValueError("Do you want an event list or details about a specific school event?")


def matching_event_titles(category: str, titles: list[str]) -> set[str]:
    """Resolve optional categories against catalogue titles with the local model."""
    if not titles:
        return set()
    with trace_step("model.match_event_category", model=MODEL, run_type="llm") as facts:
        labels = _choose(
            CATEGORY_PROMPT, [json.dumps({"type": category, "title": title}) for title in titles], ("A", "B"),
        )
        matches = {title for title, label in zip(titles, labels, strict=True) if label == "A"}
        facts["candidate_count"] = len(titles)
        facts["match_count"] = len(matches)
        return matches


def _resolve(filters: CalendarFilters, today: date) -> CalendarQuery:
    scope = filters.scope
    if scope == "unclear":
        raise ValueError("Which dates should I list? You can give a date range.")
    if scope in {"all", "latest_newsletter"}:
        return CalendarQuery(
            newsletter=scope == "latest_newsletter", category=filters.category, audience=filters.audience,
        )
    start, end = _dates(filters, today)
    return CalendarQuery(start, end, category=filters.category, audience=filters.audience)


def _dates(filters: CalendarFilters, today: date) -> tuple[date, date]:
    scope = filters.scope
    if scope == "upcoming":
        return today, today + timedelta(days=29)
    if scope == "range" and filters.start is not None and filters.end is not None:
        if 0 <= (filters.end - filters.start).days < 366:
            return filters.start, filters.end
        raise ValueError("Choose a chronological date range of at most one year.")
    direction, _, period = scope.partition("_")
    offset = {"last": -1, "this": 0, "next": 1}.get(direction, 0)
    if period == "week":
        monday = today + timedelta(days=7 * offset - today.weekday())
        return monday, monday + timedelta(days=6)
    if period == "month":
        year, month = divmod(today.year * 12 + today.month - 1 + offset, 12)
        return date(year, month + 1, 1), date(year, month + 1, monthrange(year, month + 1)[1])
    if scope in {"yesterday", "today", "tomorrow"}:
        target = today + timedelta(days={"yesterday": -1, "today": 0, "tomorrow": 1}[scope])
        return target, target
    if period == "weekend":
        saturday = today + timedelta(days=5 - today.weekday() + offset * 7)
        return saturday, saturday + timedelta(days=1)
    if scope == "weekday" and filters.weekday is not None:
        difference = (filters.weekday - today.weekday()) % 7
        if filters.offset < 0:
            difference -= 7
        elif filters.offset > 0 and difference == 0:
            difference = 7
        target = today + timedelta(days=difference)
        return target, target
    if scope in {"past_days", "next_days"} and filters.days is not None:
        if scope == "past_days":
            return today - timedelta(days=filters.days), today - timedelta(days=1)
        return today, today + timedelta(days=filters.days - 1)
    raise ValueError("Which dates should I list? You can give a date range.")

