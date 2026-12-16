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
    sessions=[]
    for username,field in (("Julesbagtas","ownerPassword"),("Lykaoro","cfoPassword"),("Cashier","cashierPassword")):
        session=call(action="passwordSignIn",username=username,password=p[field])
        assert session["ok"] and session["deviceFree"]
        fields={k:session[k] for k in ("accountId","accessKey")}
        assert call(action="opsMenu",**fields)["ok"]
        sessions.append(session)
    assert not call(action="opsMenu")["ok"]
    assert main.conn().execute("SELECT COUNT(*) FROM devices").fetchone()[0]==0
    for session in sessions[:2]:
        assert call(action="ownerMenu",pin=session["accessKey"])["ok"]
    assert not call(action="ownerMenu",pin=sessions[2]["accessKey"])["ok"]
    assert not call(action="ownerMenu",pin="12345678")["ok"]
    assert not call(action="passwordAccountList",pin=sessions[1]["accessKey"])["ok"]
    assert main.conn().execute("SELECT COUNT(*) FROM events").fetchone()[0]==0
    main._state.clear()
    service._menus.clear()
