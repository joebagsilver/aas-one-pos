import uuid
from conftest import PIN
from test_api import push,sale,T
from test_password_auth import setup_accounts,login,fields,OWNER,CFO,CASHIER
from aas import db

def test_manager_summary_all_devices_and_roles(env):
    setup_accounts(env);db.set_setting(env.conn,"password_only","1")
    accounts=[login(env,u,p) for u,p in (("owner_test",OWNER),("finance_test",CFO),("cashier_test",CASHIER))]
    def event(kind,payload,account):
        return env.call(action="pushEvents",**fields(account),events=[{"id":payload["id"],"kind":kind,"payload":payload}])["results"][0]
    first=sale(model="Toyota Vios")
    assert event("service",first,accounts[0])["status"]=="POSTED"
    second=sale(model="Toyota Vios")
    assert event("service",second,accounts[2])["status"]=="POSTED"
    bad=sale(model="Toyota Hilux")
    assert event("service",bad,accounts[2])["status"].startswith("REVIEW")
    food={"id":str(uuid.uuid4()),"receiptNo":"FNB-1","createdAt":T,"menuVersion":1,"cashier":"Ana",
          "items":[{"id":"coffee","name":"Coffee","price":85.5,"qty":2,"amount":171}],
          "total":171,"payment":"GCash","tendered":None,"change":None,"reference":"123"}
    assert event("food",food,accounts[1])["status"]=="POSTED"
    assert env.call(action="voidSale",pin=accounts[0]["accessKey"],kind="service",saleId=second["id"],reason="Test correction")["ok"]
    for account in accounts[:2]:
        auth=fields(account) if account["account"]["role"]=="cfo" else {"ownerPin":account["accessKey"]}
        result=env.call(action="financeView",day="2026-12-12",**auth)
        assert result["ok"]
        assert result["summary"]=={"day":"2026-12-12","totalCents":57100,"serviceCents":40000,"foodCents":17100,"paidServiceCount":1,"postedCount":2,"paymentCents":{"Cash":40000,"GCash":17100},"reviewCount":1,"voidCount":1}
        assert len(result["sales"])==2
        assert env.call(action="financeView",day="2026-12-13",**auth)["summary"]["totalCents"]==0
    assert not env.call(action="financeView",day="2026-12-12",**fields(accounts[2]))["ok"]
