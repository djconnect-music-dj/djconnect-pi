"""Decode the owner-scoped Session For-you projection without exposing playback data."""

from __future__ import annotations

from unicodedata import category


def _text(value, maximum):
    if (not isinstance(value, str) or not value.strip() or len(value) > maximum
            or any(category(character) in ("Cc", "Cs") for character in value)
            or len(value.encode("utf-8")) > maximum):
        return ""
    return value


def _version(value, expected):
    return type(value) is int and value == expected


def _remaining(value):
    return value if type(value) in (float, int) and 0 <= value <= 60 else 0


def _contract(capabilities, name, version):
    if not isinstance(capabilities, dict):
        return False
    flags = capabilities.get("capabilities")
    versions = capabilities.get("contract_versions")
    return (isinstance(flags, dict) and isinstance(versions, dict)
            and flags.get(name) is True and _version(versions.get(name), version))


def for_you_supported(capabilities):
    return (_contract(capabilities, "session_start_actions", 2)
            and _contract(capabilities, "session_first_play_surprise_mix", 3))


def for_you_manual_supported(capabilities):
    return _contract(capabilities, "session_for_you_manual_open", 1)


def _option(value):
    if not isinstance(value, dict):
        return {}
    option = {key: _text(value.get(key), limit) for key, limit in (
        ("option_id", 256), ("action_id", 256), ("genre", 160), ("label", 320),
    )}
    recipe = value.get("visual_recipe")
    if (not all(option.values()) or not isinstance(recipe, dict)
            or not _version(recipe.get("schema_version"), 1) or not _version(recipe.get("revision"), 1)
            or recipe.get("illustrative_not_audio_analysis") is not True
            or recipe.get("genre") != option["genre"] or not _text(recipe.get("variation_id"), 128)
            or not _text(recipe.get("persona"), 80)
            or recipe.get("mood") not in ("chill", "groove", "energy", "party")
            or recipe.get("artistic_direction") not in ("layered_dunes", "misty_valley", "mountain_horizon")):
        return {}
    return {**option, "direction": recipe["artistic_direction"], "mood": recipe["mood"]}


def _context(value, session_id):
    if (not isinstance(value, dict) or set(value) != {"session_id", "thread_id"}
            or value.get("session_id") != session_id or not _text(value.get("thread_id"), 256)):
        return {}
    return dict(value)


def _result(value, kind):
    if not isinstance(value, dict):
        return "", 0, {}
    result_id = _text(value.get("result_set_id"), 256)
    remaining = _remaining(value.get("expires_in"))
    items = value.get("items")
    if (not result_id or not _version(value.get("schema_version"), 1)
            or not isinstance(items, list) or not 1 <= len(items) <= 50):
        return "", 0, {}
    actions = {}
    for item in items:
        if (not isinstance(item, dict) or item.get("kind") != kind
                or item.get("result_set_id") != result_id):
            return "", 0, {}
        action_id = _text(item.get("action_id"), 256)
        if not action_id or action_id in actions:
            return "", 0, {}
        actions[action_id] = item
    return result_id, remaining, actions


def _outputs(value, context, mood_revision):
    if (not context or not isinstance(value, dict) or value.get("conversation_context") != context
            or not _version(value.get("mood_revision"), mood_revision)):
        return "", 0, []
    first = value.get("first_play")
    if (not isinstance(first, dict) or not _version(first.get("schema_version"), 2)
            or first.get("genre_basis") != "music_dna" or first.get("state") != "output"
            or first.get("selection_effect") != "genre_starts_exact_mix"):
        return "", 0, []
    result_id, remaining, items = _result(value.get("result_set"), "output")
    remaining = min(remaining, _remaining(value.get("expires_in")), _remaining(first.get("expires_in")))
    actions = value.get("playback_actions")
    if (not remaining or not isinstance(actions, list) or len(actions) != len(items)
            or any(item.get("command") != "set_output" or item not in actions for item in items.values())):
        return "", 0, []
    choices = []
    for action_id, item in items.items():
        name = (_text(item.get("device_name"), 320) or _text(item.get("title"), 320)
                or _text(item.get("label"), 320))
        if not name:
            return "", 0, []
        choices.append({"action_id": action_id, "label": name})
    return result_id, remaining, choices


def decode_for_you(value, session_id, mood_revision):
    if (not isinstance(value, dict) or not _version(value.get("schema_version"), 1)
            or not _text(session_id, 256) or value.get("session_id") != session_id
            or type(mood_revision) is not int or not 0 <= mood_revision < 2**53
            or not _version(value.get("mood_revision"), mood_revision)
            or not _text(value.get("offer_id"), 256) or not _text(value.get("title"), 320)
            or type(value.get("visible")) is not bool):
        return {}
    state = value.get("state")
    if (state not in ("available", "ready", "unavailable", "attempted", "awaiting_output",
                      "uncertain", "confirmed", "dismissed", "closed")
            or value.get("automatic_playback", False) is not False):
        return {}
    if not value["visible"] or state in ("confirmed", "dismissed", "closed"):
        return {"offer_id": value["offer_id"], "state": state, "visible": False}
    raw_options = value.get("options")
    if not isinstance(raw_options, list) or len(raw_options) not in (0, 3):
        return {}
    options = [_option(option) for option in raw_options]
    if (not all(options) or len({o["option_id"] for o in options}) != len(options)
            or len({o["action_id"] for o in options}) != len(options)):
        return {}
    context = _context(value.get("conversation_context"), session_id)
    result_id, result_remaining, actions = _result(value.get("result_set"), "track_mix")
    remaining = _remaining(value.get("expires_in"))
    can_choose = (value.get("actions_available") is True and value.get("automatic_playback") is False
                  and state in ("available", "ready") and bool(context) and len(options) == 3
                  and value.get("queue_effect") == "replace_on_explicit_selection"
                  and result_id == value["offer_id"] and set(actions) == {o["action_id"] for o in options}
                  and min(remaining, result_remaining) > 0)
    output_id, output_remaining, outputs = _outputs(value.get("continuation"), context, mood_revision) if state == "awaiting_output" else ("", 0, [])
    policy = value.get("refresh_policy")
    preparing = (isinstance(policy, dict) and _version(policy.get("schema_version"), 1)
                 and _version(policy.get("mood_revision"), mood_revision)
                 and policy.get("execution") == "server" and policy.get("trigger") == "confirmed_mood_revision"
                 and policy.get("state") == "pending" and policy.get("automatic_playback") is False
                 and policy.get("retry_automatically") is False)
    refresh = value.get("refresh_request")
    prompt = _text(refresh.get("prompt"), 720) if isinstance(refresh, dict) and refresh.get("automatic") is False else ""
    source_withdrawn = (state == "unavailable"
                        and value.get("reason") in ("session_or_source_unavailable", "music_dna_unavailable"))
    settings_withdrawn = value.get("reason") == "session_settings_changed" and value.get("actions_available") is False
    speaker_expired = (state == "unavailable" and value.get("reason") == "choice_expired_or_changed"
                       and type(value.get("expires_in")) in (float, int) and value["expires_in"] == 0
                       and value.get("actions_available") is False and value.get("continuation") is None)
    return {"offer_id": value["offer_id"], "state": state, "visible": True, "title": value["title"],
            "intro": _text(value.get("intro"), 2400), "options": options, "context": context,
            "can_choose": can_choose, "remaining": min(remaining, result_remaining) if can_choose else remaining,
            "refresh_prompt": prompt if context else "", "output_result_id": output_id,
            "outputs": outputs, "output_remaining": min(remaining, output_remaining),
            "preparing": preparing, "speaker_expired": speaker_expired,
            "source_withdrawn": source_withdrawn, "settings_withdrawn": settings_withdrawn}


class ForYouCard:
    """Keep local presentation and single-use actions attached to one Core offer."""

    def __init__(self):
        self.scope = None
        self.offer = {}
        self.pending = None
        self._deadlines = {}
        self._submitted = set()
        self._selected_offers = set()
        self._terminal_offers = set()
        self._withdrawn_offers = set()
        self._speaker_continuation = None
        self._observed_at = 0

    def observe(self, scope, offer, observed_at):
        if scope is None:
            self.offer = {}
            self.pending = None
            return
        if scope != self.scope:
            self.__init__()
            self.scope = scope
        if observed_at < self._observed_at:
            return
        offer_id = offer.get("offer_id")
        if offer_id in self._terminal_offers:
            return
        source_withdrawn = offer.get("source_withdrawn")
        if (offer_id in self._withdrawn_offers and offer.get("visible")
                and not (self.offer.get("offer_id") == offer_id and source_withdrawn)):
            return
        self._observed_at = observed_at
        if offer.get("state") in ("confirmed", "closed", "dismissed"):
            self._terminal_offers.add(offer_id)
        if source_withdrawn or offer.get("settings_withdrawn"):
            self._withdrawn_offers.add(offer_id)
            offer = {**offer, "can_choose": False, "outputs": []}
        if self.offer.get("offer_id") != offer_id:
            self.pending = None
            self._speaker_continuation = None
        if offer.get("state") in ("attempted", "uncertain"):
            self._speaker_continuation = None
        self.offer = offer
        if not offer.get("visible"):
            return
        self._observe_deadline(offer["offer_id"], observed_at + offer["remaining"])
        if offer["output_result_id"] and offer["output_remaining"] > 0:
            output_id = offer["output_result_id"]
            self._observe_deadline(output_id, observed_at + offer["output_remaining"])
            self._speaker_continuation = (offer_id, offer["context"], output_id)

    def _observe_deadline(self, result_id, deadline):
        self._deadlines[result_id] = min(self._deadlines.get(result_id, deadline), deadline)

    def state(self, scope, now, *, available):
        offer = self.offer
        if scope is None or scope != self.scope or offer.get("offer_id") in self._terminal_offers or not offer.get("visible"):
            return {}
        offer_id = offer["offer_id"]
        available = available and self.pending is None
        selection_started = offer_id in self._selected_offers
        can_choose = (available and offer["can_choose"] and now < self._deadlines.get(offer_id, 0)
                      and not selection_started)
        output_id = offer["output_result_id"]
        outputs = (offer["outputs"] if available and now < self._deadlines.get(output_id, 0)
                   and not any(op == "select" and result_id == output_id
                               for op, result_id, _ in self._submitted) else [])
        recover = False
        if offer["speaker_expired"] and self._speaker_continuation:
            original, context, speakers = self._speaker_continuation
            recover = (offer_id == original and offer["context"] == context
                       and not any(op == "select" and result_id == speakers
                                   for op, result_id, _ in self._submitted))
        refresh = (available and bool(offer["refresh_prompt"]) and (not selection_started or recover)
                   and offer["state"] not in ("attempted", "awaiting_output", "uncertain")
                   and ("refresh", offer_id, "") not in self._submitted)
        expired = now >= self._deadlines.get(offer_id, 0)
        unresolved = ((selection_started or offer["state"] in ("attempted", "awaiting_output", "uncertain"))
                      and not outputs and not recover)
        return {"offer_id": offer_id, "visible": True, "title": offer["title"], "intro": offer["intro"],
                "options": offer["options"], "outputs": outputs, "can_choose": can_choose,
                "can_refresh": refresh, "can_dismiss": bool(offer["context"]), "busy": self.pending is not None,
                "state": offer["state"], "preparing": offer["preparing"], "expired": expired,
                "awaiting_confirmation": unresolved, "waiting_for_confirmation": unresolved and not expired}

    def begin(self, scope, now, offer_id, operation, action_id="", *, available):
        state = self.state(scope, now, available=available)
        if state.get("offer_id") != offer_id:
            return
        offer = self.offer
        result_id = offer_id
        text = ""
        if operation == "select":
            choices = state["options"] if state["can_choose"] else state["outputs"]
            selected = next((option for option in choices if option["action_id"] == action_id), None)
            if selected is None:
                return
            result_id = offer_id if state["can_choose"] else offer["output_result_id"]
            text = selected["label"]
        elif operation == "refresh" and state["can_refresh"]:
            text = offer["refresh_prompt"]
        elif operation == "dismiss" and state["can_dismiss"]:
            self._terminal_offers.add(offer_id)
        else:
            return
        key = (operation, result_id, action_id)
        self._submitted.add(key)
        if operation == "select":
            self._selected_offers.add(offer_id)
        request = {"context": offer["context"], "operation": operation, "result_id": result_id,
                   "action_id": action_id, "text": text}
        self.pending = request
        return request

    def current(self, scope, request, now):
        return (scope is not None and scope == self.scope and request is self.pending
                and (request["operation"] != "select" or now < self._deadlines.get(request["result_id"], 0)))

    def finish(self, request):
        if self.pending is not request:
            return False
        self.pending = None
        return True
