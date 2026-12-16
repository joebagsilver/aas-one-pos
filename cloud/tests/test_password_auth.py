import time

from aas import password_auth
from conftest import PIN

OWNER = "test owner phrase one"
CFO = "test finance phrase two"
CASHIER = "test cashier phrase three"

def setup_accounts(env):
    for username, role, pw, staff_id in (
        ("owner_test","owner",OWNER,None), ("finance_test","cfo",CFO,None),
        ("cashier_test","cashier",CASHIER,"ana")):
        assert env.call(action="passwordProvision",pin=PIN,username=username,role=role,name=username,
                        password=pw,staffId=staff_id)["ok"]

def login(env, username, pw, **kwargs):
    return env.call(action="passwordSignIn",username=username,password=pw,**kwargs)

def fields(r):
    return {k:r[k] for k in ("accountId","accessKey")}

def test_roles_and_reauthentication(env):
    setup_accounts(env)
    owner=login(env,"OWNER_TEST",OWNER)
    cfo=login(env,"finance_test",CFO)
    cashier=login(env,"cashier_test",CASHIER,**env.device)
    assert [owner["account"]["role"],cfo["account"]["role"],cashier["account"]["role"]]==["owner","cfo","cashier"]
    assert env.call(action="financeView",ownerPin=owner["accessKey"],day="2026-12-12")["ok"]
    assert env.call(action="financeView",**fields(cfo),day="2026-12-12")["ok"]
    assert not env.call(action="financeView",**fields(cashier),day="2026-12-12")["ok"]
    assert not env.call(action="opsMenu",**env.device,**fields(cfo))["ok"]
    assert env.call(action="opsMenu",**env.device,**fields(cashier))["ok"]
    assert not env.call(action="ownerMenu",pin=owner["accessKey"])["ok"]
    assert env.call(action="ownerMenu",pin=OWNER)["ok"]
    assert not env.call(action="passwordAccountList",pin=cfo["accessKey"])["ok"]
    assert env.call(action="passwordAccountList",pin=OWNER)["ok"]
    assert env.call(action="staffSignIn",**env.device,**env.cashier)["ok"]  # legacy remains
    assert all(r["password_hash"] not in (OWNER,CFO,CASHIER) for r in env.conn.execute("SELECT password_hash FROM password_accounts"))

def test_cashier_device_binding_and_revocation(env):
    setup_accounts(env)
    assert not login(env,"cashier_test",CASHIER)["ok"]
    session=login(env,"cashier_test",CASHIER,**env.device)
    other=env.call(action="pairDevice",pin=OWNER,label="Other")
    assert not env.call(action="opsMenu",deviceId=other["deviceId"],token=other["token"],**fields(session))["ok"]
    assert env.call(action="passwordRevoke",pin=OWNER,username="cashier_test")["ok"]
    assert not env.call(action="opsMenu",**env.device,**fields(session))["ok"]
    assert not login(env,"cashier_test",CASHIER,**env.device)["ok"]

def test_password_reset_logout_expiration(env):
    setup_accounts(env)
    first=login(env,"finance_test",CFO)
    assert env.call(action="passwordProvision",pin=OWNER,username="finance_test",role="cfo",name="CFO",
                    password="fresh finance password phrase")["ok"]
    assert not env.call(action="financeView",**fields(first),day="2026-12-12")["ok"]
    new=login(env,"finance_test","fresh finance password phrase")
    assert new["ok"]
    assert env.call(action="passwordSignOut",accessKey=new["accessKey"])["ok"]
    assert not env.call(action="financeView",**fields(new),day="2026-12-12")["ok"]
    new=login(env,"finance_test","fresh finance password phrase")
    env.conn.execute("UPDATE password_sessions SET expires_at=?",(int(time.time())-1,))
    assert not env.call(action="financeView",**fields(new),day="2026-12-12")["ok"]

def test_lockout_and_weak_password_rejection(env):
    setup_accounts(env)
    assert not env.call(action="passwordProvision",pin=OWNER,username="weak_test",role="cfo",name="Test",
                        password="12345")["ok"]
    for _ in range(5):
        assert not login(env,"finance_test","incorrect password")["ok"]
    assert not login(env,"finance_test",CFO)["ok"]
    assert env.conn.execute("SELECT locked_until FROM password_accounts WHERE username='finance_test'").fetchone()[0] > int(time.time())

def test_password_only_rollout_preserves_new_access(env):
    from aas import db
    setup_accounts(env)
    db.set_setting(env.conn,"password_only","1")
    assert not env.call(action="ownerMenu",pin=PIN)["ok"]
    assert not env.call(action="staffSignIn",**env.device,**env.cashier)["ok"]
    assert env.call(action="ownerMenu",pin=OWNER)["ok"]
    cashier=login(env,"cashier_test",CASHIER,**env.device)
    assert env.call(action="opsMenu",**env.device,**fields(cashier))["ok"]

def test_six_character_password_policy(env):
    setup_accounts(env)
    assert env.call(action="passwordProvision",pin=OWNER,username="six_test",role="cfo",name="Six",password="abc123")["ok"]
    assert login(env,"six_test","abc123")["ok"]
    for bad in ("short","      "):
        assert not env.call(action="passwordProvision",pin=OWNER,username="short_test",role="cfo",name="Short",password=bad)["ok"]
