from pathlib import Path
from copy import deepcopy
from aas import db, fresh, menu_update, service
from aas.rules import valid_order

def test_official_wash_menu():
    menu=fresh.starter_menu(Path(__file__).resolve().parents[2]/"app")
    rows={r["id"]:r for r in menu["services"]}
    expected={"daily":[250,300,350,400],"premium":[450,550,650,750],
              "signature":[650,800,950,1100],"combo":[750,None,None,None]}
    for sid,prices in expected.items():
        assert [rows[sid]["prices"][k] for k in menu_update.CLASSES]==prices
    assert "tire" not in rows["daily"]["includes"]
    assert all("tire" in rows[s]["includes"] and "wax" in rows[s]["includes"]
               for s in ("premium","signature","combo"))
    assert rows["signature"]["desc"].startswith("FIRST: Pre-wash immediately upon vehicle arrival.")
    assert rows["motorcycle_wash"]["prices"]["motorcycle"]==150
    assert rows["motorcycle_tire_black"]["prices"]["motorcycle"]==50
    assert rows["motorcycle_wash"]["includes"]==["motorcycle_tire_black"]
    assert rows["motorcycle_wax"]["prices"]["motorcycle"]==50 and "motorcycle_wax" not in rows["motorcycle_wash"]["includes"]
    assert rows["underwash"]["prices"]["mpv"] is None
    assert rows["enginewash"]["prices"]["mpv"] is None
    for cls,amt in zip(menu_update.CLASSES, expected["daily"]):
        assert valid_order(menu,cls,[{"id":"daily","kind":"Main Wash","name":rows["daily"]["name"],"amount":amt},
           {"id":"tire","kind":"Add-on","name":"Tire Black","amount":100}],"test-ticket")["total"]==amt+100
    assert not valid_order(menu,"sedan",[{"id":"premium","kind":"Main Wash","name":rows["premium"]["name"],"amount":450},
            {"id":"tire","kind":"Add-on","name":"Tire Black","amount":100}],"test-ticket")["ok"]

def test_versioned_menu_update_preserves_existing_data(tmp_path):
    c=db.connect(str(tmp_path/"test.sqlite"))
    db.init(c)
    service._menus.clear()
    menu=fresh.starter_menu(Path(__file__).resolve().parents[2]/"app")
    rows={r["id"]:r for r in menu["services"]}
    rows["signature"]["desc"]="Previous description"
    rows["daily"]["includes"]=["tire"]
    rows["underwash"]["prices"]["mpv"]=125  # owner-defined, absent from poster
    menu["vehicleModels"]={"Toyota Vios Custom":"sedan"}
    prior=deepcopy(menu)
    with db.write(c):
        service.insert_menu(c,menu)
        db.set_setting(c,"password_only","1")
    menu_update.apply_once(c)
    assert service.latest_version(c)==2
    assert service.version_menu(c,1)==prior
    new=service.latest_menu(c)
    assert new["vehicleModels"]==prior["vehicleModels"]
    assert new["staff"]==prior["staff"] and new["food"]==prior["food"] and new["chemicals"]==prior["chemicals"]
    assert next(r for r in new["services"] if r["id"]=="underwash")["prices"]["mpv"]==125
    menu_update.apply_once(c)
    assert service.latest_version(c)==2
    assert c.execute("SELECT count(*) FROM events").fetchone()[0]==0
    service._menus.clear()
    c.close()
