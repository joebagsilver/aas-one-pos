"""Regression guard for vehicle identification (Owner requirement, 2026-12-17).

These tests fail if any of the following disappear from a future build:
  * the dependent Brand -> Model selectors on the Service Order screen,
  * automatic body type classification from the model,
  * variant confirmation for ambiguous models,
  * exactly five pricing categories, priced from the existing menu,
  * Owner/CFO-only overrides, signed by the server and recorded in the audit trail.
"""
import copy
import json
import re
from pathlib import Path

import pytest

from aas import admin, auth, db, fresh, service
from aas.rules import valid_order
from conftest import MENU, PIN
from test_api import sale

ROOT = Path(__file__).resolve().parents[2]
HTML = (ROOT / "app/index.html").read_text()
CATALOG = json.loads((ROOT / "cloud/aas/vehicle_catalog.json").read_text())
CLASSES = {"motorcycle", "sedan", "mpv", "suv", "van"}


def js_const(name):
    return json.loads(re.search(r"const " + name + r" = (\{.*?\});", HTML, re.S).group(1))


# ---------------- Browser source: the features must still be there ----------------

def test_dependent_brand_model_selectors_present():
    for marker in ('id="vehicleBrand"', '<select id="model"', 'Select brand first', 'id="vehicleVariant"',
                   "function modelOptionsForBrand(", "function vehicleBrands(", "function selectVehicleModel(",
                   "function classForModel(", "Vehicle type (automatic)"):
        assert marker in HTML, marker
    # The model must be a selector, never a free-text box that bypasses classification.
    assert not re.search(r'<input id="model"', HTML)


def test_catalog_has_exactly_five_categories_and_common_brands():
    assert js_const("vehicleCatalog") == CATALOG
    assert set(CATALOG.values()) == CLASSES
    brands = {name.split()[0] for name in CATALOG}
    for brand in ("Toyota", "Honda", "Mitsubishi", "Nissan", "Ford", "Suzuki", "Hyundai", "Kia", "Isuzu",
                  "Mazda", "Chevrolet", "Geely", "MG", "BYD", "Chery", "Changan", "Foton", "GAC", "Jetour",
                  "Haval", "GWM", "Subaru", "Yamaha", "Kawasaki"):
        assert brand in brands, brand


@pytest.mark.parametrize("model,kind", [
    ("Honda Click 125", "motorcycle"), ("Yamaha NMAX", "motorcycle"),
    ("Toyota Vios", "sedan"), ("Honda City Hatchback", "sedan"),
    ("Toyota Innova", "mpv"), ("Mitsubishi Xpander", "mpv"), ("Honda CR-V", "mpv"),
    ("Toyota Hilux", "suv"), ("Ford Ranger", "suv"), ("Toyota Fortuner", "suv"), ("Isuzu D-Max", "suv"),
    ("Toyota Hiace", "van"), ("Nissan NV350 Urvan", "van"), ("Hyundai Staria", "van"),
])
def test_automatic_classification(model, kind):
    assert service.VEHICLE_CLASSES[service.vehicle_model_key(model)] == kind


def test_ambiguous_models_require_variant_confirmation():
    variants = js_const("vehicleVariants")
    assert len(variants) >= 5
    for base, names in variants.items():
        assert base not in CATALOG, f"{base} must not classify without a confirmed variant"
        assert len(names) >= 2 and all(name in CATALOG for name in names)
        assert len({CATALOG[name] for name in names}) >= 2, f"{base} variants are not ambiguous"
        assert all(name.startswith(base + " ") for name in names)
    # Unconfirmed base model is refused by the server's pricing-class guard.
    assert service.VEHICLE_CLASSES.get(service.vehicle_model_key("Suzuki Carry")) is None


def test_categories_use_existing_prices_only():
    menu = fresh.starter_menu(ROOT / "app")
    assert set(menu["vehicleClasses"]) == CLASSES
    assert {k: v.upper() for k, v in menu["vehicleClasses"].items()} == {
        "motorcycle": "MOTORCYCLE", "sedan": "SEDAN/HATCHBACK", "mpv": "MPV/CROSSOVER",
        "suv": "PICKUP/SUV", "van": "VAN"}
    rows = {r["id"]: r for r in menu["services"]}
    expected = {"Toyota Vios": ("daily", 250), "Toyota Innova": ("daily", 300), "Toyota Hilux": ("daily", 350),
                "Toyota Hiace": ("daily", 400), "Honda Click 125": ("motorcycle_wash", 150)}
    for model, (wash, amount) in expected.items():
        kind = service.VEHICLE_CLASSES[service.vehicle_model_key(model)]
        assert rows[wash]["prices"][kind] == amount
        line = [{"id": wash, "kind": "Main Wash", "name": rows[wash]["name"], "amount": amount}]
        assert valid_order(menu, kind, line, "ticket-0000001")["total"] == amount
    assert rows["tire"]["prices"]["sedan"] == 100 and "tire" not in rows["daily"]["includes"]
    assert rows["motorcycle_wax"]["prices"]["motorcycle"] == 50
    assert rows["motorcycle_tire_black"]["prices"]["motorcycle"] == 50


# ---------------- Server: Owner/CFO override, signed and audited ----------------

@pytest.fixture()
def conn(tmp_path):
    c = db.connect(str(tmp_path / "t.sqlite"))
    db.init(c)
    service._menus.clear()
    with db.write(c):
        auth.store_owner_pin(c, PIN)
    admin.import_menus(c, [copy.deepcopy(MENU)])
    yield c
    service._menus.clear()
    c.close()


def call(c, **body):
    with db.write(c):
        return service.handle(c, body, data_dir="/tmp", base_url="https://pos.test")


def suv_sale(**over):
    return sale(model="Toyota Vios", vehicleType="suv",
                items=[{"id": "daily", "kind": "Main Wash", "name": "Daily Clean", "amount": 350},
                       {"id": "glass", "kind": "Add-on", "name": "Glass Care", "amount": 150}],
                total=500, tendered=500, change=0, **over)


def test_override_needs_signed_approval(conn):
    receipt = suv_sale()
    assert not service.check_receipt(conn, receipt)["ok"]            # sedan model charged as SUV
    forged = suv_sale(classOverride={"vehicleType": "suv", "approval": "forged"})
    assert not service.check_receipt(conn, forged)["ok"]


def test_owner_override_is_signed_bound_and_audited(conn):
    receipt = suv_sale()
    result = call(conn, action="approveVehicleClass", pin=PIN, version=1, ticketId=receipt["ticketId"],
                  model="Toyota Vios", vehicleType="suv", reason="Lifted with oversized tires")
    receipt["classOverride"] = {"vehicleType": "suv", "approval": result["approval"], "reason": "x", "by": "Owner"}
    assert service.check_receipt(conn, receipt)["ok"]
    # Bound to the order, the model and the class: reuse elsewhere is refused.
    other = suv_sale(classOverride=receipt["classOverride"])
    assert not service.check_receipt(conn, other)["ok"]
    assert not service.check_receipt(conn, {**receipt, "model": "Honda City"})["ok"]
    row = conn.execute("SELECT actor_role,target,result FROM audit_log WHERE action='vehicleClassOverride'").fetchone()
    assert row["actor_role"] == "owner" and row["target"] == receipt["ticketId"]
    assert "Toyota Vios: sedan -> suv" in row["result"] and "oversized" in row["result"]


def test_override_rejects_bad_requests_and_non_managers(conn):
    tid = suv_sale()["ticketId"]
    base = dict(action="approveVehicleClass", version=1, ticketId=tid, model="Toyota Vios",
                vehicleType="suv", reason="Lifted with oversized tires")
    with pytest.raises(auth.Denied):
        call(conn, **{**base, "pin": "00000000"})                      # wrong Owner PIN (cashier cannot)
    for bad in ({"vehicleType": "sedan"}, {"vehicleType": "truck"}, {"reason": "no"},
                {"model": "Unlisted Car"}, {"version": 99}):
        with pytest.raises(service.AppError):
            call(conn, **{**base, "pin": PIN, **bad})


def test_cfo_and_owner_sessions_can_override_but_cashier_cannot(env):
    """Standalone (password) mode: the CFO may override; cashiers may not."""
    from test_password_auth import CASHIER, CFO, OWNER, login, setup_accounts
    setup_accounts(env)
    db.set_setting(env.conn, "password_only", "1")
    for username, password, role in (("owner_test", OWNER, "owner"), ("finance_test", CFO, "cfo"),
                                     ("cashier_test", CASHIER, "cashier")):
        session = login(env, username, password)
        receipt = suv_sale()
        result = env.call(action="approveVehicleClass", pin=session["accessKey"], version=1,
                          ticketId=receipt["ticketId"], model="Toyota Vios", vehicleType="suv",
                          reason="Lifted with oversized tires")
        assert result["ok"] == (role != "cashier"), (role, result)
        if result["ok"]:
            receipt["classOverride"] = {"vehicleType": "suv", "approval": result["approval"]}
            assert service.check_receipt(env.conn, receipt)["ok"]
