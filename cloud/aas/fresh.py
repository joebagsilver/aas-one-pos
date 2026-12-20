"""One-time, secret-protected activation of a fresh independent POS instance."""
import hmac
import json
import os
import time
from pathlib import Path
from . import db, password_auth, service, menu_update
from .auth import Denied
from .rules import validate_menu

def starter_menu(web_dir):
    # Reuse the existing client-approved seed. Financial/stock records are never imported.
    html=Path(web_dir,"index.html").read_text()
    raw=html.split("const STARTER_MENU = ",1)[1]
    menu=json.JSONDecoder().raw_decode(raw)[0]
    menu["publicView"]=False
    menu["vehicleModels"]={}
    menu["updatedAt"]=db.now_iso()
    menu["food"]=[]  # Costs and stock are unknown; owner enters these.
    menu["chemicals"]=[]
    menu["staff"]=[{"id":"cashier","name":"Cashier","active":True,"role":"Cashier"}]
    menu["vehicleClasses"]["motorcycle"]="Motorcycle"
    for s in menu["services"]:
        s["prices"]["motorcycle"]=None
        if s["id"]=="tire":
            s.update(name="Tire Black",starts=False,min=None,max=None)
            s["prices"]={k:100 if k!="motorcycle" else None for k in menu["vehicleClasses"]}
        if s["id"] in ("underwash","enginewash"):
            s["prices"]["mpv"]=None  # Not priced in the approved rate list.
    for i,(sid,name,category,price) in enumerate((
         ("motorcycle_wash","Motorcycle Wash","wash",150),
         ("motorcycle_wax","Motorcycle Wax","addon",50),
         ("motorcycle_tire_black","Motorcycle Tire Black","addon",50)),20):
        menu["services"].append({"id":sid,"name":name,"category":category,"active":True,"starts":False,
            "min":None,"max":None,"sort":i,"includes":[],
            "prices":{k:price if k=="motorcycle" else None for k in menu["vehicleClasses"]}})
    # Motorcycle Wash ₱150 already includes tire black; wax stays a ₱50 add-on.
    wash=next(s for s in menu["services"] if s["id"]=="motorcycle_wash")
    wash["includes"]=["motorcycle_tire_black"]
    return validate_menu(menu_update.approved_menu(menu))

def is_active(conn):
    return bool(conn.execute("SELECT 1 FROM password_accounts WHERE role='owner'").fetchone())

def activate(conn, payload, web_dir, expected):
    if is_active(conn):
        raise Denied("This POS has already been activated.")
    if not isinstance(expected,str) or len(expected)<32:
        raise Denied("Activation is not configured.")
    now=int(time.time())
    if int(db.get_setting(conn,"activation_locked","0"))>now:
        raise Denied("Activation temporarily locked. Please try later.")
    supplied=payload.get("setupCode")
    if not isinstance(supplied,str) or len(supplied)>128 or not hmac.compare_digest(supplied,expected):
        n=int(db.get_setting(conn,"activation_failures","0"))+1
        db.set_setting(conn,"activation_failures",n%5)
        if n>=5: db.set_setting(conn,"activation_locked",now+900)
        raise Denied("Incorrect activation code.")
    accounts=(("Julesbagtas","owner","Jules Bagtas","ownerPassword",None),
              ("Lykaoro","cfo","Lyka Oro","cfoPassword",None),
              ("Cashier","cashier","Cashier","cashierPassword","cashier"))
    for _,_,_,field,_ in accounts: password_auth.validate_password(payload.get(field))
    if len({payload[field] for _,_,_,field,_ in accounts})!=3:
        raise Denied("Choose a different password for each account.")
    if service.latest_version(conn) or conn.execute("SELECT 1 FROM events LIMIT 1").fetchone():
        raise Denied("Activation is available only on an empty database.")
    menu=starter_menu(web_dir)
    for username,role,name,field,staff_id in accounts:
        password_auth.provision(conn,username,role,name,payload[field],staff_id=staff_id)
    service.insert_menu(conn,menu)
    db.set_setting(conn,"password_only","1")
    db.set_setting(conn,"activation_complete","1")
    db.set_setting(conn,menu_update.KEY,menu["version"])
    db.audit(conn,"freshActivation","ok",role="owner")
    return {"ok":True}
