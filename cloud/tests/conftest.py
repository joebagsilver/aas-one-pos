import copy
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

MENU = {
    "vehicleClasses": {"sedan": "Sedan", "suv": "SUV"},
    "services": [
        {"id": "daily", "name": "Daily Clean", "desc": "Wash", "prices": {"sedan": 250, "suv": 350},
         "category": "wash", "active": True, "starts": False, "min": None, "max": None, "sort": 0,
         "includes": ["tire"], "incentiveRate": 40, "usesShampoo": True},
        {"id": "tire", "name": "Tire Black", "prices": {"sedan": 50, "suv": 60}, "category": "addon",
         "active": True, "starts": False, "min": None, "max": None, "sort": 1, "includes": [], "group": "Extras"},
        {"id": "wax", "name": "Hand Wax", "prices": {"sedan": 300, "suv": 400}, "category": "addon",
         "active": True, "starts": True, "min": 400, "max": 800, "sort": 2, "includes": [], "incentiveRate": 10},
        {"id": "glass", "name": "Glass Care", "prices": {"sedan": 150, "suv": 150}, "category": "addon",
         "active": True, "starts": False, "min": None, "max": None, "sort": 3, "includes": []},
    ],
    "food": [{"id": "coffee", "name": "Coffee", "active": True, "price": 85.5, "cost": 30, "stock": 50, "lowStock": 5},
             {"id": "water", "name": "Water", "active": True, "price": 25, "cost": 10, "stock": 100, "lowStock": 10}],
    "chemicals": [{"id": "foam", "name": "Foam Shampoo", "active": True, "containerSize": 20, "unit": "L",
                   "cost": 1500, "dilution": "1:10", "carsPerGallon": 30, "variancePercent": 10}],
    "staff": [{"id": "jr", "name": "JR", "active": True, "role": "Detailer"},
              {"id": "jay", "name": "JAY", "active": True, "role": "Detailer", "incentiveRate": 50},
              {"id": "ana", "name": "Ana", "active": True, "role": "Cashier"}],
    "version": 1, "updatedAt": "2026-12-01T00:00:00.000Z",
}
PIN = "12345678"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("AAS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AAS_WORKERS", "0")
    import importlib
    from aas import admin, auth, db, main, service
    importlib.reload(main)
    main.DATA_DIR = str(tmp_path)
    service._menus.clear()
    from fastapi.testclient import TestClient
    client = TestClient(main.app)
    conn = main.conn()
    with db.write(conn):
        auth.store_owner_pin(conn, PIN)
    admin.import_menus(conn, [copy.deepcopy(MENU)])

    class Env:
        pass
    e = Env()
    e.client, e.conn, e.dir = client, conn, str(tmp_path)

    def call(**body):
        r = client.post("/exec", content=__import__("json").dumps(body),
                        headers={"Content-Type": "text/plain;charset=UTF-8", "Origin": "app://pos"})
        assert r.status_code == 200
        return r.json()
    e.call = call
    paired = call(action="pairDevice", label="Front counter", pin=PIN)
    assert paired["ok"], paired
    e.device = {"deviceId": paired["deviceId"], "token": paired["token"]}
    cred = call(action="issueAccess", pin=PIN, role="cashier", staffId="ana")["credential"]
    a, k = cred.split(".")
    e.cashier = {"accountId": a, "accessKey": k}
    yield e
    main._state.clear()
