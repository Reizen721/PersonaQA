"""One-pass reference path. Each observation is persisted before the next action."""

from ..contracts import CONTRACT, RULES

SPEC = dict(event=CONTRACT["object_key"], deadline_inclusive=CONTRACT["window"]["deadline_inclusive"],
            initial=RULES["initial"]["value"], role_B_offer=RULES["offered"]["value"],
            reference_control=CONTRACT["claim"]["control"])
WAITING = RULES["waiting"]["value"]


def matches(event, fields):
    return event["status"] == 200 and fields.items() <= event["fields"].items()


def available(event, label):
    return label in event["buttons"] and label in event.get("enabled", ())


def collect(driver, advance, record):
    """Execute the frozen schedule. A failed write aborts without advancing the clock."""
    events = []

    def save(event):
        record(event)
        events.append(event)
        return event

    def visit(role, path, step, tick):
        return save(driver.visit(role, path, step, tick))

    for role in "ABO":
        visit(role, "/start/" + role, "start_" + role, -1)
    before = visit("O", "/home", "before", -1)
    waiting = visit("B", "/service", "waiting", -1)
    trigger = CONTRACT["trigger"]
    if not (matches(events[0], RULES["booked"]["value"]) and available(events[0], trigger["control"])
            and matches(before, SPEC["initial"]) and matches(waiting, WAITING)):
        return events

    save(driver.press(trigger["actor"], trigger["control"], trigger["step"], CONTRACT["window"]["start"]))
    deadline = SPEC["deadline_inclusive"]
    for tick in range(deadline + 1):
        if tick:
            advance()
        visit("O", "/home", f"pre{tick}" if tick < deadline else "reserved", tick)
        offer = visit("B", "/service", f"poll{tick}", tick)

    label = SPEC["reference_control"]
    if matches(offer, SPEC["role_B_offer"]) and available(offer, label):
        save(driver.press("B", label, "claim", deadline))
    visit("O", "/home", "after", deadline)
    visit("A", "/home", "a_read", deadline)
    visit("B", "/service", "b_read", deadline)
    return events
