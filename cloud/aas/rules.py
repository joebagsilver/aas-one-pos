"""Business rules.

money / menu_id / menu_text / validate_menu / valid_order are line-for-line
ports of the block in app/index.html marked "Shared by the POS and Apps Script".
check_payment / check_food / check_work follow what the POS sends; they must be
compared with backend/Code.gs before go-live (see cloud/README.md).
"""
import json
import math
import re

METHODS = ("Cash", "GCash", "Maya", "Card")
_ID = re.compile(r"[a-z][a-z0-9_-]{0,47}")
MAX_SAFE = 2**53 - 1


class Invalid(ValueError):
    pass


def is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def js_len(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def money(value) -> bool:
    return (is_num(value) and math.isfinite(value) and 0 <= value <= 1_000_000
            and abs(value * 100 - js_round(value * 100)) < 0.000001)


def js_round(x) -> int:
    """JavaScript Math.round (halves round up)."""
    return int(math.floor(x + 0.5))


def cents(value) -> int:
    return js_round(value * 100)


def js_num(v):
    """Number formatting of JSON.stringify for the values the POS sends."""
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e21:
        return int(v)
    return v


def _jsify(v):
    if isinstance(v, dict):
        return {k: _jsify(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_jsify(x) for x in v]
    return js_num(v)


def js_stringify(value) -> str:
    """JSON.stringify(value) for parsed JSON (key order kept)."""
    return json.dumps(_jsify(value), separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def menu_id(value) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def menu_text(value) -> bool:
    return isinstance(value, str) and len(value.strip()) > 0 and js_len(value) <= 150


def safe_int(value) -> bool:
    if isinstance(value, bool) or not is_num(value):
        return False
    if isinstance(value, float) and not value.is_integer():
        return False
    return abs(value) <= MAX_SAFE


def validate_menu(menu):
    def require(ok, label):
        if not ok:
            raise Invalid("Invalid menu: " + label)

    if not isinstance(menu, dict):
        raise Invalid("Invalid menu: vehicle classes")
    vc = menu.get("vehicleClasses")
    classes = list(vc.keys()) if isinstance(vc, dict) else []
    require(len(classes) > 0 and all(menu_id(k) and menu_text(vc[k]) for k in classes), "vehicle classes")
    models = menu.get("vehicleModels", {})
    require(isinstance(models, dict)
            and all(menu_text(label) and isinstance(kind, str) and kind in classes
                    for label, kind in models.items()), "vehicle model classifications")
    for key in ("services", "food", "chemicals", "staff"):
        rows = menu.get(key)
        require(isinstance(rows, list)
                and len({(x or {}).get("id") if isinstance(x, dict) else None for x in rows}) == len(rows)
                and all(isinstance(x, dict) and menu_id(x.get("id")) and menu_text(x.get("name"))
                        and isinstance(x.get("active"), bool) for x in rows),
                key + " IDs, names or active flags")
    services = menu["services"]
    for row in services:
        name = row["name"]
        prices = row.get("prices")
        require(row.get("category") in ("wash", "addon") and isinstance(row.get("starts"), bool)
                and safe_int(row.get("sort"))
                and all(isinstance(prices, dict) and len(prices) == len(classes) and k in prices
                        and (prices[k] is None or money(prices[k])) for k in classes),
                name + " categories or prices")
        inc = row.get("includes")
        require(isinstance(inc, list) and all(
            any(x["id"] == i and x.get("category") == "addon" for x in services) for i in inc),
            name + " inclusions")
        require(all(v is None or (isinstance(v, str) and js_len(v) <= 500)
                    for v in (row.get("desc", None), row.get("group", None)))
                and all(k not in row or row[k] is not None for k in ("desc", "group")),
                name + " display fields")
        require("usesShampoo" not in row or isinstance(row["usesShampoo"], bool), name + " shampoo usage")
        require("incentiveRate" not in row or (money(row["incentiveRate"]) and row["incentiveRate"] <= 40),
                name + " incentive rate")
        require("regularPrice" not in row or money(row["regularPrice"]), name + " regular price")
        mn, mx = row.get("min", "missing"), row.get("max", "missing")
        if row["starts"]:
            ok = row["category"] == "addon" and (
                (mn is None and mx is None) or
                (money(mn) and money(mx) and mx >= mn and
                 all(b is None or mn >= b for b in prices.values())))
        else:
            ok = mn is None and mx is None
        require(ok, name + " minimum and maximum")
    for row in menu["food"]:
        fields = [row.get("price")] if menu.get("publicView") else [
            row.get("price"), row.get("cost"), row.get("stock"), row.get("lowStock")]
        require(all(money(v) for v in fields), row["name"] + " F&B fields")
    for row in menu["chemicals"]:
        require(money(row.get("containerSize")) and row["containerSize"] > 0 and menu_text(row.get("unit"))
                and money(row.get("cost")) and menu_text(row.get("dilution")) and money(row.get("carsPerGallon"))
                and row["carsPerGallon"] > 0 and money(row.get("variancePercent")) and row["variancePercent"] <= 100,
                row["name"] + " chemical fields")
    for row in menu["staff"]:
        require(menu_text(row.get("role")), row["name"] + " staff role")
        r = row.get("incentiveRate")
        require(r is None or (money(r) and r <= 100), row["name"] + " personal main wash incentive rate")
    return menu


def valid_order(menu, vehicle, items, ticket_id, verify_approval=None):
    if (not isinstance(vehicle, str) or vehicle not in menu["vehicleClasses"] or not isinstance(items, list)
            or not items or any(not line for line in items)
            or not all(isinstance(line, dict) for line in items)
            or len({repr(line.get("id")) for line in items}) != len(items)):
        return {"ok": False, "reason": "Invalid vehicle or item list"}
    services = menu["services"]
    wash = next((r for r in services if r["id"] == items[0].get("id") and r["category"] == "wash"), None)
    if not wash:
        return {"ok": False, "reason": "Missing wash package"}
    total = 0
    for index, line in enumerate(items):
        entry = next((r for r in services if r["id"] == line.get("id")), None)
        base = entry["prices"].get(vehicle) if entry else None
        amount = line.get("amount")
        if (not entry or not entry["active"] or line.get("name") != entry["name"] or not money(base)
                or not money(amount)
                or entry["category"] != ("wash" if index == 0 else "addon")
                or line.get("kind") != ("Main Wash" if index == 0 else "Add-on")
                or (index > 0 and entry["id"] in wash["includes"])):
            return {"ok": False, "reason": "Item or price unavailable in this menu version"}
        fixed = not entry["starts"] or entry["min"] is None
        approved = (not fixed and amount > entry["max"] and isinstance(line.get("approval"), str)
                    and (verify_approval(menu["version"], ticket_id, vehicle, line) if verify_approval else True))
        if (amount != base) if fixed else (amount < entry["min"] or (amount > entry["max"] and not approved)):
            return {"ok": False, "reason": "Price outside the published menu or approval missing"}
        total += js_round(amount * 100)
    return {"ok": True, "total": total / 100}


# ---- server-only checks: ports of Code.gs ----

def parse_ms(value):
    """Date.parse for the ISO strings the POS writes; None if invalid."""
    from datetime import datetime, timezone
    if not isinstance(value, str):
        return None
    try:
        d = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp() * 1000


def check_payment(sale):
    total, tendered, change = sale.get("total"), sale.get("tendered"), sale.get("change")
    if (sale.get("payment") not in METHODS or not money(total) or
            (sale["payment"] == "Cash" and (not money(tendered) or tendered < total or not money(change)
                                           or js_round((tendered - total) * 100) != js_round(change * 100)))):
        return "Payment details do not balance"
    return ""


def check_food(menu, sale):
    items = sale.get("items")
    if (not isinstance(items, list) or not items or len(items) > 100 or any(not line for line in items)
            or not all(isinstance(line, dict) for line in items)
            or len({repr(line.get("id")) for line in items}) != len(items)):
        return "Invalid F&B items"
    total = 0
    for line in items:
        item = next((r for r in menu["food"] if r["id"] == line.get("id") and r["active"]), None)
        qty = line.get("qty")
        if (not item or line.get("name") != item["name"] or not is_num(line.get("price"))
                or line["price"] != item["price"]
                or not safe_int(qty) or qty < 1 or qty > 100
                or not money(line.get("amount"))
                or js_round(line["amount"] * 100) != js_round(item["price"] * 100) * qty):
            return "F&B price, quantity, or item differs from the published menu"
        total += js_round(line["amount"] * 100)
    t = sale.get("total")
    return "F&B total does not balance" if not is_num(t) or total != js_round(t * 100) else ""


def check_work(menu, sale, split_proof):
    if "work" not in sale:
        return ""  # Receipts from earlier POS versions.
    work, items = sale["work"], sale.get("items") or []
    done = parse_ms(work.get("doneAt")) if isinstance(work, dict) else None
    created = parse_ms(sale.get("createdAt"))
    if (not isinstance(work, dict) or not isinstance(work.get("lines"), list) or len(work["lines"]) != len(items)
            or not isinstance(work.get("staff"), list) or not work["staff"] or len(work["staff"]) > 50
            or done is None or created is None or done > created):
        return "Invalid service completion or washer assignment"
    staff = work["staff"]
    ids = {repr(p.get("id")) if isinstance(p, dict) else None for p in staff}
    if len(ids) != len(staff) or any(not isinstance(p, dict) or not menu_id(p.get("id")) or not menu_text(p.get("name"))
                                     for p in staff):
        return "Invalid washer list"
    rates = work.get("rates") if isinstance(work.get("rates"), dict) else None
    for index, item in enumerate(items):
        line = work["lines"][index]
        service = next((r for r in menu["services"] if r["id"] == item.get("id")), None)
        rate = None
        if service:
            rate = service.get("incentiveRate")
            if rate is None:
                rate = 40 if service["category"] == "wash" else 0
        shares = line.get("shares") if isinstance(line, dict) else None
        if (not service or rates is None or item.get("id") not in rates or rates[item["id"]] != rate
                or isinstance(rates[item["id"]], bool)
                or not isinstance(line, dict) or line.get("id") != item.get("id")
                or not isinstance(shares, list) or not shares
                or len({repr(s.get("id")) if isinstance(s, dict) else None for s in shares}) != len(shares)
                or any(not isinstance(s, dict) or repr(s.get("id")) not in ids or not safe_int(s.get("bps"))
                       or s["bps"] < 1 for s in shares)
                or sum(s["bps"] for s in shares) != 10000):
            return "Invalid incentive rate or split"
        count = len(shares)
        equal = all(s["bps"] == js_round((i + 1) * 10000 / count) - js_round(i * 10000 / count)
                    for i, s in enumerate(shares))
        if not equal and (index != 0 or not split_proof(sale.get("ticketId"), shares, work.get("splitProof"))):
            return "Custom washer split needs Owner approval"
    return ""
