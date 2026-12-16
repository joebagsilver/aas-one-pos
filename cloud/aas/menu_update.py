"""Owner-approved AAS wash menu, 2026-12-16. Versioned, one-time update."""
import copy
from . import db, service

KEY = "wash_menu_20261216"
CLASSES = ("sedan", "mpv", "suv", "van")
WASH_RATES = {
    "daily": (250, 300, 350, 400),
    "premium": (450, 550, 650, 750),
    "signature": (650, 800, 950, 1100),
    "combo": (750, None, None, None),
}
DESCRIPTIONS = {
    "daily": "Premium pink foam bath, exterior wash, basic interior vacuum, window cleaning, microfiber dry finish. Tire dressing / tire black is not included.",
    "premium": "Premium pink foam bath, full interior vacuum, blower dry, dashboard wipe down, spray wax protection, tire dressing, window detailing, Bactozero cabin refresh.",
    "signature": "FIRST: Pre-wash immediately upon vehicle arrival. Then premium foam bath, deep wheel cleaning, underwash, full interior vacuum, blower dry, spray wax protection, tire dressing, door jamb cleaning, glass polishing, dashboard detailing, premium Bactozero treatment, final quality inspection.",
    "combo": "Premium Wash + Underwash + Rain Repellent (regular sedan price ₱800).",
}
STARTING = {"rain":250,"wax":150,"enginedetail":500,"headlight":800,"sanitize":300}
FIXED = {"underwash": {"sedan":100,"suv":150,"van":200},
         "enginewash": {"sedan":200,"suv":250,"van":300}}
INCLUDES = {"premium": ("wax","tire"), "signature": ("wax","tire","underwash"),
            "combo": ("wax","tire","underwash","rain")}

def approved_menu(menu):
    result = copy.deepcopy(menu)
    rows = {row["id"]: row for row in result["services"]}
    for sid, rates in WASH_RATES.items():
        row = rows[sid]
        row["prices"].update(zip(CLASSES, rates))
        row["desc"] = DESCRIPTIONS[sid]
        if sid != "daily":
            row["includes"] = list(dict.fromkeys([*row["includes"], *INCLUDES[sid]]))
        else:
            row["includes"] = [x for x in row["includes"] if x != "tire"]
    rows["combo"]["regularPrice"] = 800
    for sid, base in STARTING.items():
        row = rows[sid]
        row["prices"].update({key:base for key in CLASSES})
        # Published prices are starting rates; keep an existing authorized cap,
        # never invent a new one if the owner has disabled rate adjustments.
        cap = row.get("max")
        row.update(starts=True, min=base if cap is not None and cap>=base else None,
                   max=cap if cap is not None and cap>=base else None)
    tire = rows["tire"]
    tire["prices"].update({key:100 for key in CLASSES})
    tire.update(name="Tire Black", starts=False, min=None, max=None)
    for sid, rates in FIXED.items():
        row = rows[sid]
        row["prices"].update(rates)
    # MPV/crossover not priced on the poster; leave any owner-configured value
    # intact, or null if never configured. Motorcycle rates remain untouched.
    return result

def apply_once(conn):
    with db.write(conn):
        if db.get_setting(conn, KEY) or db.get_setting(conn,"password_only","0")!="1":
            return
        old = service.latest_menu(conn)
        updated = service.save_menu(conn, approved_menu(old), old["version"])
        db.set_setting(conn, KEY, updated["version"])
        db.audit(conn, "ownerApprovedWashMenu20261216", "ok", role="owner", target=str(updated["version"]))
