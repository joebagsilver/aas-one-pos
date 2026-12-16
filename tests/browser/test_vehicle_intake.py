"""Browser regression tests for the Service Order vehicle section (app/index.html).

Runs the real POS page in headless Chrome with a fake server, so it needs no
network and touches no production data:
    pip install pytest playwright && python -m playwright install chromium
    python -m pytest -q tests/browser
Set CHROME_PATH to use an installed Chrome instead of Playwright's Chromium.
"""
import functools
import http.server
import json
import os
import re
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "cloud"))
from aas import fresh  # noqa: E402

playwright = pytest.importorskip("playwright.sync_api")

ENDPOINT = "https://aas.test/exec"
DEVICE = "device-0000000001"
MENU = fresh.starter_menu(ROOT / "app")
MENU["staff"] = [{"id": "jr", "name": "JR", "active": True, "role": "Detailer"}]
OPS = {"version": MENU["version"], "staff": MENU["staff"], "food": [], "chemicals": []}


@pytest.fixture(scope="module")
def server():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT / "app"))
    handler.log_message = lambda *a: None
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/index.html"
    httpd.shutdown()


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as p:
        path = os.environ.get("CHROME_PATH")
        b = p.chromium.launch(**({"executable_path": path} if path else {}))
        yield b
        b.close()


@pytest.fixture()
def pos(server, browser):
    """A paired cashier device, signed in, on the Service Order screen."""
    page = browser.new_page(viewport={"width": 1280, "height": 1000})
    page.requests = []
    page.alerts = []
    page.errors = []
    page.on("dialog", lambda d: (page.alerts.append(d.message), d.accept()))
    page.on("pageerror", lambda e: page.errors.append(str(e)))

    def fake_server(route):
        body = json.loads(route.request.post_data or "{}")
        page.requests.append(body)
        action = body.get("action")
        reply = {"ok": True}
        if route.request.method == "GET":
            reply["menu"] = MENU
        elif action == "opsMenu":
            reply["ops"] = OPS
        elif action == "approveVehicleClass":
            reply["approval"] = "signed-by-test-server"
        elif action == "pushEvents":
            reply["results"] = [{"accepted": True, "status": "POSTED"} for _ in body["events"]]
        route.fulfill(status=200, content_type="application/json", body=json.dumps(reply))

    page.route("https://aas.test/**", fake_server)
    page.route("http://localhost:4000/**", lambda r: r.abort())
    seed = {
        "aas_paired_cashier_v1": {"endpoint": ENDPOINT, "label": "Front counter", "deviceId": DEVICE, "token": "t"},
        "aas_cashier_session_v1": {"role": "cashier", "name": "Ana", "accountId": "acct", "accessKey": "key",
                                   "endpoint": ENDPOINT, "deviceId": DEVICE},
        "aas_menu_v3": MENU, "aas_ops_cache_v1": OPS,
    }
    page.add_init_script("(" + "s=>{for(const[k,v]of Object.entries(s))localStorage.setItem(k,JSON.stringify(v))}"
                         + ")(" + json.dumps(seed) + ")")
    page.goto(server)
    page.evaluate("setTab('checkout')")
    page.wait_for_selector("#vehicleBrand")
    yield page
    assert page.errors == [], page.errors                                  # no script errors on the page
    page.close()


def options(page, sel):
    return page.eval_on_selector_all(f"{sel} option", "o=>o.map(x=>x.textContent.trim())")


def choose(page, brand, model, variant=None):
    page.select_option("#vehicleBrand", brand)
    page.select_option("#model", model)
    if variant:
        page.select_option("#vehicleVariant", variant)


def vehicle_type(page):
    return page.text_content("#type").strip()


def wash_price(page, wash="daily"):
    text = page.text_content(f'.service[data-id="{wash}"] .cost')
    return float(re.sub(r"[^\d.]", "", text))


def test_brand_then_model_dropdowns(pos):
    brands = options(pos, "#vehicleBrand")
    for brand in ("Toyota", "Honda", "Mitsubishi", "Nissan", "Ford", "Suzuki", "Hyundai", "Kia", "Isuzu"):
        assert brand in brands
    assert pos.is_disabled("#model")
    pos.select_option("#vehicleBrand", "Toyota")
    models = options(pos, "#model")
    assert "Vios" in models and "Hilux" in models and "Hiace" in models
    assert not any(m.startswith("Mitsubishi") for m in models)          # only the chosen brand
    pos.select_option("#vehicleBrand", "Honda")
    assert "Civic" in options(pos, "#model") and "Vios" not in options(pos, "#model")


@pytest.mark.parametrize("brand,model,label,wash,amount", [
    ("Toyota", "Toyota Vios", "SEDAN/HATCHBACK", "daily", 250),
    ("Toyota", "Toyota Innova", "MPV/CROSSOVER", "daily", 300),
    ("Toyota", "Toyota Hilux", "PICKUP/SUV", "daily", 350),
    ("Toyota", "Toyota Hiace", "VAN", "daily", 400),
    ("Honda", "Honda Click 125", "MOTORCYCLE", "motorcycle_wash", 150),
])
def test_automatic_type_and_price(pos, brand, model, label, wash, amount):
    choose(pos, brand, model)
    assert vehicle_type(pos) == label
    assert wash_price(pos, wash) == amount


def test_ambiguous_model_asks_for_variant(pos):
    pos.select_option("#vehicleBrand", "Suzuki")
    models = options(pos, "#model")
    assert "Carry (choose variant)" in models
    assert not any(m.startswith("Carry Pickup") or m.startswith("Carry Van") for m in models)
    pos.select_option("#model", "Suzuki Carry")
    assert vehicle_type(pos) == "Confirm the variant first"
    assert pos.is_visible("#vehicleVariant")
    assert pos.is_disabled('.service[data-id="daily"]')                    # no price until confirmed
    pos.select_option("#vehicleVariant", "Suzuki Carry Van")
    assert vehicle_type(pos) == "VAN" and wash_price(pos) == 400
    pos.select_option("#vehicleVariant", "Suzuki Carry Pickup")
    assert vehicle_type(pos) == "PICKUP/SUV" and wash_price(pos) == 350


def test_unconfirmed_variant_cannot_be_ticketed(pos):
    pos.fill("#customerName", "Juan")
    pos.fill("#plate", "ABC 1234")
    choose(pos, "Suzuki", "Suzuki Carry")
    pos.evaluate("createTicket()")
    assert pos.evaluate("db.tickets.length") == 0
    assert any("variant" in m.lower() for m in pos.alerts)


def test_cashier_cannot_override(pos):
    choose(pos, "Toyota", "Toyota Vios")
    assert pos.locator('[data-action="overrideClass"]').count() == 0
    pos.evaluate("classOverrideDialog()")                                  # even if called directly
    assert pos.locator("#overrideClass").count() == 0


@pytest.mark.parametrize("role", ["owner", "cfo"])
def test_manager_override_is_approved_and_recorded(pos, role):
    pos.evaluate("r=>{access={role:r,name:r==='owner'?'Owner':'CFO',pin:'12345678',accountId:'a',accessKey:'k'};"
                 "accessEndpoint=pairing.endpoint;setTab('checkout')}", role)
    if role == "cfo":                                    # CFO approvals use a password session (hosted POS)
        pos.evaluate("managerSignedIn=()=>true")
    choose(pos, "Toyota", "Toyota Vios")
    assert vehicle_type(pos) == "SEDAN/HATCHBACK"
    pos.click('[data-action="overrideClass"]')
    pos.select_option("#overrideClass", "suv")
    pos.fill("#overrideReason", "Lifted with oversized tires")
    pos.click("#dialog .btn.gold")
    if pos.locator("#ownerPin").count():
        pos.fill("#ownerPin", "12345678")
    pos.click("#dialog .btn.gold")
    pos.wait_for_function("document.getElementById('type').textContent.includes('OVERRIDE')")
    assert vehicle_type(pos) == "PICKUP/SUV (OVERRIDE)" and wash_price(pos) == 350
    sent = [r for r in pos.requests if r.get("action") == "approveVehicleClass"][-1]
    assert sent["model"] == "Toyota Vios" and sent["vehicleType"] == "suv" and sent["reason"].startswith("Lifted")
    assert sent["ticketId"] == pos.evaluate("pendingTicketId")
    # The order carries the approval and leaves a local audit entry.
    pos.fill("#customerName", "Juan")
    pos.fill("#plate", "ABC 1234")
    pos.click('.service[data-id="daily"]')
    pos.evaluate("createTicket()")
    ticket = pos.evaluate("db.tickets.at(-1)")
    assert ticket["draft"]["type"] == "suv" and ticket["amount"] == 350
    assert ticket["draft"]["classOverride"]["approval"] == "signed-by-test-server"
    assert pos.evaluate("db.audit.some(a=>a.kind==='VEHICLE_TYPE_OVERRIDE')")


def test_changing_model_clears_override(pos):
    pos.evaluate("access={role:'owner',name:'Owner',pin:'12345678'};setTab('checkout')")
    choose(pos, "Toyota", "Toyota Vios")
    pos.evaluate("cart.type='suv';cart.classOverride={vehicleType:'suv',approval:'x',reason:'test reason',by:'Owner'};render()")
    choose(pos, "Toyota", "Toyota Innova")
    assert pos.evaluate("cart.classOverride") is None and vehicle_type(pos) == "MPV/CROSSOVER"


def test_returning_vehicle_restores_brand_and_model(pos):
    pos.evaluate("db.vehicles.push({id:'v1',plate:'XYZ 999',model:'Mitsubishi L300 Van',type:'van'});"
                 "pickVehicle('v1')")
    assert pos.input_value("#vehicleBrand") == "Mitsubishi"
    assert pos.input_value("#model") == "Mitsubishi L300"
    assert pos.input_value("#vehicleVariant") == "Mitsubishi L300 Van"
    assert vehicle_type(pos) == "VAN"
