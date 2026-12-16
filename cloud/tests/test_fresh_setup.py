import importlib
from pathlib import Path

from fastapi.testclient import TestClient

def test_fresh_setup(tmp_path, monkeypatch):
    from aas import main, service
    monkeypatch.setenv("AAS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AAS_WORKERS","0")
    monkeypatch.setenv("AAS_FRESH_SETUP","1")
    monkeypatch.setenv("AAS_WEB_DIR",str(Path(__file__).resolve().parents[2]/"app"))
    code="local-test-only-setup-code-not-for-deployment"
    monkeypatch.setenv("AAS_SETUP_CODE",code)
    importlib.reload(main)
    service._menus.clear()
    client=TestClient(main.app)
    p={"setupCode":code,"ownerPassword":"test owner only phrases","cfoPassword":"test finance only phrases","cashierPassword":"test cashier only phrases"}
    assert client.get("/",follow_redirects=False).headers["location"]=="/setup"
    assert client.post("/activate",json={**p,"setupCode":"bad"}).status_code==400
    assert client.post("/activate",json=p).json()["ok"]
    assert client.post("/activate",json=p).status_code==400
    assert client.get("/",follow_redirects=False).headers["location"]=="/pos/"
    assert client.get("/pos/").status_code==200
    assert main.conn().execute("SELECT COUNT(*) FROM events").fetchone()[0]==0
    def call(**body):return client.post("/exec",json=body).json()
    assert call(action="passwordSignIn",username="Julesbagtas",password=p["ownerPassword"])["ok"]
    assert call(action="passwordSignIn",username="Lykaoro",password=p["cfoPassword"])["ok"]
    assert not call(action="passwordSignIn",username="Cashier",password=p["cashierPassword"])["ok"]
    dev=call(action="pairDevice",pin=p["ownerPassword"],label="Test register")
    assert dev["ok"]
    cashier=call(action="passwordSignIn",username="Cashier",password=p["cashierPassword"],deviceId=dev["deviceId"],token=dev["token"])
    assert cashier["ok"]
    assert not call(action="ownerMenu",pin="12345678")["ok"]
    assert main.conn().execute("SELECT COUNT(*) FROM events").fetchone()[0]==0
    main._state.clear()
    service._menus.clear()
